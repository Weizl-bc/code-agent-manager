"""Process manager for Claude CLI subprocess lifecycle."""

from __future__ import annotations

import logging
import os
import subprocess
import threading
from typing import Any, Callable, TYPE_CHECKING
from uuid import uuid4

from ..config.claude_config import ClaudeConfig
from ..config.provider_settings import (
    ProviderSettings,
    get_provider_settings,
    provider_env,
)
from ..models.instance import Instance
from ..models.instance_status import InstanceStatus
from ..utils.subprocess_utils import build_claude_command, get_popen_kwargs
from ..utils.threading_utils import start_daemon
from .global_state import GlobalInstanceState
from .instance_registry import InstanceNotFoundError, InstanceRegistry

if TYPE_CHECKING:  # 仅为类型标注: 避免 core → services 的运行时依赖
    from ..services.plugin_renderer import PluginDirRenderer

logger = logging.getLogger(__name__)


class ProcessManager:
    """Manages Claude CLI subprocess creation, termination, and querying.

    生命周期钩子: 每个进程在 ``create()`` / ``restart()`` 时启动一个退出哨兵线程;
    进程一旦退出 (崩溃或终止), 依次:
        1. 更新生命周期状态 (非用户终止则标记 CRASHED)
        2. 触发该实例注册的 exit hook ``(instance_id, returncode)``
           供上层收尾 (例如通信器落账、通知 API 订阅方)。

    用户终止 vs 自行崩溃的判据是**状态**: ``terminate()`` 先把状态落成 STOPPED 再
    杀进程, 哨兵见到 STOPPED 就只收尾不改状态。曾用一个持久集合记"用户终止过的
    id", 但实例 restart 后该标记仍留着, 新进程崩了会被误判成用户终止 (状态停在
    IDLE 且不报崩溃) —— 改成随状态走, 重启自然复位。

    插件目录 (可选注入 ``plugin_renderer``): 实例挂载的 skill 在启动前渲染成
    ``--plugin-dir`` 目录。目录内容随库内容变, 故每次起进程 (create/restart) 都
    重渲染; 实例彻底删除 (purge) 时删掉该目录。
    """

    def __init__(
        self,
        registry: InstanceRegistry | None = None,
        claude_config: ClaudeConfig | None = None,
        state_store: GlobalInstanceState | None = None,
        plugin_renderer: PluginDirRenderer | None = None,
        provider_settings: ProviderSettings | None = None,
    ) -> None:
        self._registry = registry or InstanceRegistry()
        self._claude_config = claude_config or ClaudeConfig()
        self._state_store = state_store
        # 缺省 None = 不渲染插件目录、命令里也不带 --plugin-dir (无 skill 库的部署
        # 走这条路径, 行为与挂载功能上线前一致)
        self._plugin_renderer = plugin_renderer
        # 缺省 None = 取全局单例; 未配置 Provider 时子进程照旧继承本进程环境
        self._provider_settings = provider_settings
        self._processes: dict[str, subprocess.Popen] = {}
        # instance_id -> Callable[[str, int], None]; 进程退出时触发
        self._exit_hooks: dict[str, Callable[[str, int], None]] = {}
        # 全局退出监听 (需求编排): (instance_id, returncode, reason)
        self._exit_listeners: list[Callable[[str, int, str], None]] = []
        # 编排实例的额外启动参数 (MCP config/系统提示词/工具白名单)
        self._launch_extras: dict[str, dict[str, Any]] = {}
        # 重启时按实例记录解析编排启动参数 (由 RequirementService 注入, 负责轮换 token)
        self._launch_options_resolver: Callable[[Instance], dict[str, Any] | None] | None = None
        self._lock = threading.Lock()
        self._popen: Callable[..., subprocess.Popen] | None = None

    @property
    def registry(self) -> InstanceRegistry:
        return self._registry

    @property
    def plugin_renderer(self) -> PluginDirRenderer | None:
        """暴露渲染器 (只读): 挂载 API 要算实例插件目录路径, 必须与启动时用的同一个.

        未注入时为 None —— 调用方按"没有插件体系"处理, 不要自己另算路径。
        """
        return self._plugin_renderer

    def load_persisted(self) -> int:
        """启动时把 DB 里残留的实例记录回载到内存 registry。

        服务重启后内存清空, 但持久化记录仍在; 不回载会导致历史实例从列表里消失、且
        restart/terminate 因 registry.get 找不到而 404。详见 InstanceRegistry.load_persisted。
        """
        return self._registry.load_persisted()

    def create(
        self,
        name: str,
        project_path: str,
        permission_mode: str = "default",
        model: str | None = None,
        skills: list[str] | None = None,
        git_url: str | None = None,
        git_branch: str | None = None,
        provider_id: str | None = None,
        requirement_id: str | None = None,
        parent_instance_id: str | None = None,
        instance_role: str = "standalone",
        worker_role: str | None = None,
        task_status: str = "none",
        task_brief: str | None = None,
        launch_extras: dict[str, Any] | None = None,
        extra_env: dict[str, str] | None = None,
        instance_id: str | None = None,
    ) -> Instance:
        """Start a new Claude CLI subprocess and register it.

        skills 非空时先渲染实例插件目录并把 ``--plugin-dir`` 拼进启动命令。
        渲染失败 (库中无此 slug / 目标目录被他人占用) 直接抛出 —— 挂错 skill 是配置
        错误, 起一个"少一个技能"的进程只会更难排查。

        git_url/git_branch 仅作来源记录 (实例 cwd 一律取 project_path, 见 _spawn);
        project_path 为克隆结果时由路由层先调 clone_repo 解析好再传入。

        provider_id 缺省取系统设置的活动 Provider, 并把解析结果**固化**到实例记录上
        (之后全局默认再切也不影响已有实例); 显式传入不存在时抛 ValueError。没有
        任何 Provider 配置时两者都是 None, 子进程照旧继承本进程环境。

        extra_env 追加到子进程环境 (可覆盖 Provider 投影的同名项), 用于按实例注入
        上下文窗口等 CLI 开关。
        """
        provider = self._provider_settings_or_none().resolve(provider_id)
        instance_id = instance_id or str(uuid4())
        plugin_dirs = self._resolve_plugin_dirs(instance_id, skills)
        instance = Instance(
            id=instance_id,
            name=name,
            project_path=project_path,
            permission_mode=permission_mode,
            status=InstanceStatus.IDLE,
            model=model,
            skills=list(skills or []),
            git_url=git_url,
            git_branch=git_branch,
            provider_id=provider["id"] if provider else None,
            requirement_id=requirement_id,
            parent_instance_id=parent_instance_id,
            instance_role=instance_role,
            worker_role=worker_role,
            task_status=task_status,
            task_brief=task_brief,
        )
        if launch_extras:
            self._launch_extras[instance.id] = dict(launch_extras)
        command = build_claude_command(
            self._claude_config.cli_path,
            permission_mode,
            model=model,
            plugin_dirs=plugin_dirs,
            **(launch_extras or {}),
        )
        logger.info(
            "Starting Claude CLI: name=%s, project=%s, mode=%s, model=%s,"
            " provider=%s, plugin_dirs=%s",
            name, project_path, permission_mode, model,
            provider["id"] if provider else None, plugin_dirs or [],
        )
        return self._spawn(
            instance, command,
            {**provider_env(provider), **(extra_env or {})},
        )

    def create_pending(
        self,
        name: str,
        project_path: str,
        permission_mode: str = "default",
        model: str | None = None,
        skills: list[str] | None = None,
        git_url: str | None = None,
        git_branch: str | None = None,
        provider_id: str | None = None,
        instance_id: str | None = None,
    ) -> Instance:
        """先登记一条 starting 占位记录, 供后台克隆/启动使用 (API 立即返回)."""
        instance = Instance(
            id=instance_id or str(uuid4()),
            name=name,
            project_path=project_path,
            permission_mode=permission_mode,
            status=InstanceStatus.STARTING,
            model=model,
            skills=list(skills or []),
            git_url=git_url,
            git_branch=git_branch,
            provider_id=provider_id,
        )
        self._registry.register(instance)
        logger.info("Pending instance registered: id=%s, name=%s", instance.id, name)
        return instance

    def provision_pending(
        self,
        instance_id: str,
        *,
        name: str,
        project_path: str,
        permission_mode: str,
        model: str | None,
        skills: list[str] | None,
        git_url: str | None,
        git_branch: str | None,
        provider_id: str | None,
    ) -> None:
        """后台完成: 克隆 → spawn. 失败时把占位实例落为 crashed 并记录原因."""
        try:
            self._registry.get(instance_id)
            if git_url:
                from ..utils.git_utils import clone_repo

                project_path = clone_repo(git_url, git_branch)
                self._registry.update(
                    instance_id,
                    lambda inst: setattr(inst, "project_path", project_path),
                )
            current = self._registry.get(instance_id)
            if current.status is InstanceStatus.STOPPED:
                # 后台准备期间用户已停止/删除: 不再拉起进程
                return
            self.create(
                instance_id=instance_id,
                name=name,
                project_path=project_path,
                permission_mode=permission_mode,
                model=model,
                skills=skills,
                git_url=git_url,
                git_branch=git_branch,
                provider_id=provider_id,
            )
        except InstanceNotFoundError:
            logger.warning("Pending instance disappeared before provision: %s", instance_id)
        except Exception as exc:
            logger.exception("Provision instance failed: id=%s", instance_id)
            try:
                self._registry.update(
                    instance_id,
                    lambda inst: (
                        setattr(inst, "status", InstanceStatus.CRASHED),
                        setattr(inst, "pid", None),
                        setattr(inst, "start_error", str(exc)),
                    ),
                )
            except InstanceNotFoundError:
                pass

    def _spawn(
        self,
        instance: Instance,
        command: list[str],
        extra_env: dict[str, str] | None = None,
    ) -> Instance:
        """唯一进进程路径 (create / restart 共用): Popen → 登记 → 起哨兵.

        顺序有讲究:
        · 渲染在 Popen **之前** (调用方做), 渲染失败就没有半启动的进程;
        · 登记在 Popen **之后**, 启动失败即抛, 内存与库里都不留幽灵实例;
        · ``_processes[id] = proc`` 与状态落 IDLE 在同一把锁内完成, 且先于 register ——
          restart 场景下老哨兵要么看见新进程 (认定自己过时, 不再落状态), 要么看见
          None 但状态仍是 STOPPED, 两条路都不会把新进程误标成 CRASHED。

        extra_env 是 Provider 投影出的 ANTHROPIC_* 覆盖项; 非空时与 ``os.environ``
        合并 (PATH 等父进程变量必须保留), 为空则沿用建立原样继承。
        """
        popen_kwargs = get_popen_kwargs()
        popen_kwargs["cwd"] = instance.project_path
        if extra_env:
            popen_kwargs["env"] = {**os.environ, **extra_env}
        # 运行时解析启动器: 外部可注入 (测试用 MockCliPopen 等), 缺省时取当前
        # subprocess.Popen, 便于单元测试用 patch 拦截而不受 __init__ 捕获绑定影响.
        popen = self._popen or subprocess.Popen
        proc = popen(command, **popen_kwargs)
        instance.pid = getattr(proc, "pid", None)

        with self._lock:
            self._processes[instance.id] = proc
            instance.status = InstanceStatus.IDLE
        self._registry.register(instance)
        if self._state_store is not None:
            self._state_store.register(instance.id, instance.permission_mode)
            # 回灌必须在 register **之后**: register 装的是全新空状态, 而库里还留着
            # 上次会话的事件/任务/挂起审批。不回灌则 last_event_seq 从 0 重起, 新事件
            # 与库中旧 seq 撞号被持久化层静默丢弃 (INSERT OR IGNORE), 历史、子任务、
            # 待批在运行态视图里凭空消失 (库里其实还在)。restart / set_skills 都是
            # terminate→_spawn, 必经这里, 是"进程重启"的补课点。
            self._state_store.restore_from_db(instance.id)

        if proc.poll() is not None:
            # 启动即退出 — 无需哨兵, 直接标记崩溃
            instance = self._registry.update_status(instance.id, InstanceStatus.CRASHED)
            if self._state_store is not None and self._state_store.has(instance.id):
                self._state_store.mark_crashed(instance.id)
            logger.warning(
                "Instance exited immediately after create: id=%s, code=%s",
                instance.id, proc.poll(),
            )
            self._notify_exit_listeners(instance.id, proc.poll() or 0, "process-exited")
        else:
            self._start_exit_watcher(instance.id, proc)

        logger.info("Instance spawned: id=%s, pid=%s", instance.id, getattr(proc, "pid", None))
        return instance

    # ------------------------------------------------------ 生命周期哨兵

    def set_exit_hook(self, instance_id: str, hook: Callable[[str, int], None]) -> None:
        """注册实例的退出回调 (进程退出后由哨兵线程触发, 与终止原因无关)."""
        with self._lock:
            self._exit_hooks[instance_id] = hook

    def clear_exit_hook(self, instance_id: str) -> None:
        with self._lock:
            self._exit_hooks.pop(instance_id, None)

    def add_exit_listener(self, listener: Callable[[str, int, str], None]) -> None:
        """注册全局退出监听 (不覆盖 per-instance hook, 二者并存)."""
        with self._lock:
            if listener not in self._exit_listeners:
                self._exit_listeners.append(listener)

    def remove_exit_listener(self, listener: Callable[[str, int, str], None]) -> None:
        with self._lock:
            if listener in self._exit_listeners:
                self._exit_listeners.remove(listener)

    def set_launch_options_resolver(
        self, resolver: Callable[[Instance], dict[str, Any] | None] | None
    ) -> None:
        """注入编排实例的启动参数解析器 (重启时调用, 负责轮换 token)."""
        self._launch_options_resolver = resolver

    # ---------------------------------------------------- 编排启动参数

    def _resolved_launch_extras(self, instance: Instance) -> dict[str, Any]:
        """取实例的额外启动参数: 编排实例优先走 resolver (可轮换凭证)."""
        resolver = self._launch_options_resolver
        if resolver is not None and instance.instance_role == "orchestrator":
            try:
                resolved = resolver(instance)
            except Exception:
                logger.exception("launch options resolver failed: instance=%s", instance.id)
                resolved = None
            if resolved is not None:
                self._launch_extras[instance.id] = dict(resolved)
                return dict(resolved)
        return dict(self._launch_extras.get(instance.id) or {})

    def _build_command_for(
        self, instance: Instance, plugin_dirs: list[str] | None
    ) -> list[str]:
        """按实例记录 + 启动参数构建命令 (create/restart/set_* 共用)."""
        return build_claude_command(
            self._claude_config.cli_path,
            instance.permission_mode,
            model=instance.model,
            plugin_dirs=plugin_dirs,
            **self._resolved_launch_extras(instance),
        )

    def _start_exit_watcher(self, instance_id: str, proc: subprocess.Popen) -> None:
        start_daemon(
            name=f"cam-procwatch-{instance_id[:8]}",
            target=self._watch_exit,
            args=(instance_id, proc),
        )

    def _watch_exit(self, instance_id: str, proc: subprocess.Popen) -> None:
        """哨兵线程: 阻塞到进程退出, 落账状态并触发 exit hook."""
        try:
            returncode = proc.wait()
        except Exception:
            logger.exception("exit watcher wait failed: instance=%s", instance_id)
            return

        if not isinstance(returncode, int):
            # 非真实退出码 (如测试替身的 MagicMock.wait() 不阻塞返回对象) —
            # 视为进程仍在运行, 不做状态落账, 避免误判 CRASHED.
            return

        with self._lock:
            # 进程登记已被换成别的 proc = 本次退出属于**上一代**进程 (restart), 实例
            # 现状由新哨兵负责: 这里照旧收尾, 但不落状态。
            superseded = self._processes.get(instance_id) is not proc
            if not superseded:
                self._processes.pop(instance_id, None)
            hook = self._exit_hooks.get(instance_id)
            # 状态在同一把锁里读: _spawn 装新进程与落 IDLE 是原子的, 老哨兵读不到
            # "新进程 + 旧状态" 的中间态。
            user_initiated = self._is_user_terminated(instance_id)

        if user_initiated:
            reason = "user-terminated"
            logger.info("Instance %s terminated by user", instance_id)
        elif superseded:
            # 老进程死在重启过程中 (terminate 前它已经自己退了), 新进程的状态不归它管
            reason = "process-exited"
            logger.info("Instance %s exited during restart (code %s)", instance_id, returncode)
        else:
            reason = "process-exited"
            self._mark_crashed(instance_id, returncode)

        # 进程已退出: 收割仍处于非终态的子任务, 避免永远停留在 running
        if self._state_store is not None and self._state_store.has(instance_id):
            try:
                self._state_store.finalize_active_tasks(instance_id, reason=reason)
            except Exception:
                logger.exception("finalize tasks failed: instance=%s", instance_id)

        if hook is not None:
            try:
                hook(instance_id, returncode)
            except Exception:
                logger.exception("exit hook failed: instance=%s", instance_id)

        # 编排协调器据此感知 worker 崩溃/停止; 重启过程中被替换的老进程不上报
        if not superseded:
            self._notify_exit_listeners(instance_id, returncode, reason)

    def _notify_exit_listeners(self, instance_id: str, returncode: int, reason: str) -> None:
        with self._lock:
            listeners = list(self._exit_listeners)
        for listener in listeners:
            try:
                listener(instance_id, returncode, reason)
            except Exception:
                logger.exception("exit listener failed: instance=%s", instance_id)

    def _is_user_terminated(self, instance_id: str) -> bool:
        """STOPPED 是 terminate() 的落账, 也就是"用户终止"的唯一证据 (调用方持有锁)."""
        try:
            instance = self._registry.get(instance_id)
        except InstanceNotFoundError:
            return True  # 已被 purge: 无状态可落, 按用户终止的口径收尾
        return instance.status is InstanceStatus.STOPPED

    def _mark_crashed(self, instance_id: str, returncode: int) -> None:
        """进程自行退出: 落 CRASHED 并标记运行时状态."""
        self._registry.update_status(instance_id, InstanceStatus.CRASHED)
        if self._state_store is not None and self._state_store.has(instance_id):
            self._state_store.mark_crashed(instance_id)
        logger.warning(
            "Instance %s exited on its own (code %s) — marked crashed",
            instance_id,
            returncode,
        )

    def terminate(self, instance_id: str) -> Instance:
        """Terminate a Claude CLI subprocess.

        先落 STOPPED 再动进程: 哨兵以状态区分"用户终止"与"自行崩溃", 先落账才能
        保证被杀进程的退出不被覆盖成 CRASHED。
        """
        self._registry.get(instance_id)  # 不存在则抛 InstanceNotFoundError
        self._registry.update_status(instance_id, InstanceStatus.STOPPED)

        proc = self._processes.get(instance_id)
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                logger.warning("Process %d did not exit, killing", proc.pid)
                proc.kill()
                proc.wait(timeout=5)
            finally:
                self._close_pipes(proc)
                with self._lock:
                    self._processes.pop(instance_id, None)
        else:
            logger.warning("No process found for instance %s", instance_id)

        if self._state_store is not None and self._state_store.has(instance_id):
            self._state_store.unregister(instance_id)
        logger.info("Terminated instance: id=%s", instance_id)
        return self._registry.get(instance_id)

    def restart(self, instance_id: str) -> Instance:
        """就地重启实例: 换新进程, instance_id / 创建时间 / 挂载集都不变.

        参数一律取**记录里现有的**值 (permission_mode / model / skills), 所以重启不会
        悄悄改掉用户的选择; 而插件目录每次都按当前库内容重渲染 —— 库或挂载在运行
        期间改过, 重启即生效。

        渲染与命令构建都在 terminate **之前**: 运行期切过 acceptEdits/bypass 的实例
        曾因启动参数校验失败在停掉旧进程后才抛 500, 先构建即可把这类配置错误挡在
        停机之前.

        退出 hook 在旧进程退出时照常触发一次 (订阅方会看到一次"结束"), 之后由新进程
        重新开始 —— 用 hook 的上层需要能承受同一实例的多次退出通知。
        """
        instance = self._registry.get(instance_id)
        if instance.status is InstanceStatus.STARTING:
            raise ValueError("实例正在创建中, 请等待后台准备完成")
        # 先渲染/构建后停 (同 set_skills): 挂载集里引用的 slug 已从库中删除时, 抛 422
        # 的代价只是"这次没重启成", 而不是把跑着的会话停掉再报错。
        plugin_dirs = self._resolve_plugin_dirs(instance_id, instance.skills)
        command = self._build_command_for(instance, plugin_dirs)
        provider = self._provider_profile(instance.provider_id)
        logger.info(
            "Restarting instance: id=%s, provider=%s, plugin_dirs=%s",
            instance_id, instance.provider_id, plugin_dirs or [],
        )
        self.terminate(instance_id)
        return self._spawn(instance, command, provider_env(provider))

    def set_skills(self, instance_id: str, skills: list[str]) -> Instance:
        """整集替换挂载集; 进程正在跑就就地重启让新配置生效, 没跑只改记录.

        顺序是"先渲染后停" (与 create 的"渲染在 Popen 之前"同一条原则): slug 拼错时
        抛错的代价只是"这次没改成", 而不是把正在跑的会话停掉再报错 —— 挂载集保持原样,
        用户可以改对再来。

        渲染结果就是下一个进程要用的目录内容, 正在跑的进程早已把插件清单读进内存, 先落
        新目录对它无害。整集为空时顺手删掉旧目录: "空挂载不留插件目录"是 create 侧就有的
        形态 (见 _resolve_plugin_dirs), 清空挂载后不该留个没人引用的目录。

        返回值是记录 (跑着的那条路径下 status 已回到 IDLE)。
        """
        instance = self._registry.get(instance_id)  # 不存在则抛 InstanceNotFoundError
        plugin_dirs = self._resolve_plugin_dirs(instance_id, skills)  # 校验+渲染, 失败不动任何状态
        if not skills:
            self._remove_plugin_dir(instance_id)
        instance = self._registry.update(
            instance_id, lambda inst: setattr(inst, "skills", list(skills))
        )
        if self._processes.get(instance_id) is None:
            return instance  # 没在跑: 记录即生效, 下次启动自然带上新挂载

        # 先构建后停: 启动参数非法时不要先杀掉跑着的会话
        command = self._build_command_for(instance, plugin_dirs)
        provider = self._provider_profile(instance.provider_id)
        logger.info("Skills changed, restarting instance: id=%s, plugin_dirs=%s", instance_id, plugin_dirs or [])
        self.terminate(instance_id)
        return self._spawn(instance, command, provider_env(provider))

    def set_provider(self, instance_id: str, provider_id: str | None) -> Instance:
        """切换实例绑定的 Provider; 进程正在跑就就地重启让新连接配置生效.

        provider_id=None 表示解除绑定, 之后启动沿用本进程环境。未知 id 抛 ValueError
        —— 校验与命令构建都在 terminate 之前, 坏配置不会停掉跑着的会话。

        绑定关系落在实例记录上: 全局活动 Provider 后续再切, 已有实例照旧用自己的。
        """
        instance = self._registry.get(instance_id)
        profile: dict[str, Any] | None = None
        if provider_id is not None:
            profile = self._provider_settings_or_none().get(provider_id)
            if profile is None:
                raise ValueError(f"Provider 不存在: {provider_id}")

        running = self._processes.get(instance_id) is not None
        command: list[str] | None = None
        if running:
            plugin_dirs = self._resolve_plugin_dirs(instance_id, instance.skills)
            command = self._build_command_for(instance, plugin_dirs)
        instance = self._registry.update(
            instance_id, lambda inst: setattr(inst, "provider_id", provider_id)
        )
        if not running:
            return instance  # 没在跑: 记录即生效, 下次启动自然带上新 Provider

        logger.info(
            "Provider changed, restarting instance: id=%s, provider=%s",
            instance_id, provider_id,
        )
        self.terminate(instance_id)
        return self._spawn(instance, command, provider_env(profile))

    def purge(self, instance_id: str) -> None:
        """彻底删除实例: 停进程 → 清登记 (含库内行与历史) → 删渲染出的插件目录.

        顺序不能反: 先停, 让 exit hook 与子任务收尾跑完, 之后再无人引用这个 id,
        此时删目录才安全 (还有活进程指着的目录删了会让那个进程的技能凭空消失)。
        """
        # 延迟导入: communicator 反向引用 core.global_state, 顶层导入会成环
        from ..services.communicator import remove_communicator

        self._registry.get(instance_id)  # 不存在则抛 InstanceNotFoundError
        if self._processes.get(instance_id) is not None:
            self.terminate(instance_id)
        elif self._state_store is not None and self._state_store.has(instance_id):
            # 已崩/已停的实例无人 terminate, 但运行时状态与事件日志还挂在内存里
            self._state_store.unregister(instance_id)
        # terminate 不清 communicator, reader/dispatcher 线程会泄漏 —— 这里收尾
        remove_communicator(instance_id)
        self._registry.purge(instance_id)
        self._remove_plugin_dir(instance_id)
        with self._lock:
            self._launch_extras.pop(instance_id, None)
            self._exit_hooks.pop(instance_id, None)

    def cleanup_orphan_plugin_dirs(self) -> list[str]:
        """启动时清理孤儿插件目录: 库内已无对应实例行的一律删掉, 返回删掉的 id.

        比对基准必须是**库里的实例行**, 不是内存登记 —— 启动时内存是空的, 拿它比对
        会把所有目录删光。没有 store (纯内存部署) 时直接跳过: 没有真源可比, 不猜。
        """
        if self._plugin_renderer is None:
            return []
        store = self._registry.store
        if store is None:
            logger.debug("skip orphan plugin cleanup: no store to compare against")
            return []
        known = {row["id"] for row in store.list_instances()}
        removed: list[str] = []
        for instance_id in self._plugin_renderer.list_rendered_ids():
            if instance_id in known:
                continue
            try:
                if self._plugin_renderer.remove(instance_id):
                    removed.append(instance_id)
            except Exception:
                # 清不掉一个孤儿目录不该拦住启动
                logger.warning("Failed to remove orphan plugin dir: %s", instance_id, exc_info=True)
        if removed:
            logger.info("Removed %d orphan plugin dir(s): %s", len(removed), removed)
        return removed

    # ------------------------------------------------------------- Provider

    def _provider_settings_or_none(self) -> ProviderSettings:
        """取 Provider 单例; 测试可注入独立实例, 缺省用全局单例."""
        return self._provider_settings or get_provider_settings()

    def _provider_profile(self, provider_id: str | None) -> dict[str, Any] | None:
        """按实例绑定的 id 取 Provider 配置.

        未绑定 → None (沿用进程环境)。绑定了但配置里已找不到 (例如手工改过
        providers.json) → 同样回退进程环境并告警, 不让实例因此无法重启。
        """
        if not provider_id:
            return None
        profile = self._provider_settings_or_none().get(provider_id)
        if profile is None:
            logger.warning(
                "Provider %s not found — instance falls back to process env", provider_id
            )
        return profile

    # -------------------------------------------------------- 插件目录

    def _resolve_plugin_dirs(self, instance_id: str, skills: list[str] | None) -> list[str] | None:
        """渲染实例插件目录; 未注入渲染器或未挂载 skill 时返回 None (命令不带标志).

        渲染异常直接冒出: 挂载了库里没有的 slug 属配置错误, 宁可不启动。
        """
        if self._plugin_renderer is None or not skills:
            return None
        return [self._plugin_renderer.render(instance_id, list(skills))]

    def _remove_plugin_dir(self, instance_id: str) -> None:
        """删除实例的插件目录; 失败只告警 —— 删实例是主诉求, 残留目录无害."""
        if self._plugin_renderer is None:
            return
        try:
            self._plugin_renderer.remove(instance_id)
        except Exception:
            logger.exception("Failed to remove plugin dir: instance=%s", instance_id)

    def get_instance(self, instance_id: str) -> Instance:
        """Return instance metadata."""
        return self._registry.get(instance_id)

    def list_instances(self) -> list[Instance]:
        """Return all instances."""
        return self._registry.list_all()

    def get_process(self, instance_id: str) -> subprocess.Popen | None:
        """Return the raw Popen object for an instance."""
        return self._processes.get(instance_id)

    def check_health(self, instance_id: str) -> bool:
        """Check if the subprocess is still alive; update status on crash."""
        instance = self._registry.get(instance_id)
        proc = self._processes.get(instance_id)

        if proc is None:
            return False

        if proc.poll() is not None:
            self._registry.update_status(instance_id, InstanceStatus.CRASHED)
            if self._state_store is not None and self._state_store.has(instance_id):
                self._state_store.mark_crashed(instance_id)
            logger.warning("Instance %s crashed (exit code %s)", instance_id, proc.returncode)
            return False
        return True

    def is_alive(self, instance_id: str) -> bool:
        """Return True if the subprocess is still running."""
        proc = self._processes.get(instance_id)
        if proc is None:
            return False
        return proc.poll() is None

    def terminate_all(self) -> None:
        """Terminate all active instances (for shutdown)."""
        for instance_id in list(self._processes.keys()):
            try:
                self.terminate(instance_id)
            except Exception:
                logger.exception("Error terminating instance %s", instance_id)

    @staticmethod
    def _close_pipes(proc: subprocess.Popen) -> None:
        """Close stdin/stdout/stderr pipes safely."""
        for stream_name in ("stdin", "stdout", "stderr"):
            stream = getattr(proc, stream_name, None)
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    logger.debug("Failed to close %s", stream_name, exc_info=True)
