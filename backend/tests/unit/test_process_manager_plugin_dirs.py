"""ProcessManager 插件目录注入单元测试 (Phase 6).

挂载链路的四条可观察契约, 各有一组断言:

1. create/restart 的命令行里带 ``--plugin-dir <规范化绝对路径>``, 且目录已渲染成库内
   内容 —— 挂载真的生效的唯一证据是启动参数;
2. 未挂载 skill / 未注入渲染器 → 命令不带该标志、也不落目录 (无 skill 库的部署行为
   与挂载功能上线前一致);
3. 渲染在 Popen **之前**: slug 拼错时抛错, 不留半启动的进程, 也不留幽灵实例行;
4. restart 原地复用 instance_id 并按**当前库内容**重渲染 (改库 + 重启即生效);
   purge / 启动时的孤儿清理负责删目录, terminate 不碰目录。

进程用 tests/unit/test_process_manager_lifecycle.py 的 FakeProc 驱动 —— 同一套替身
只写一份, 免得两处各演一遍退出语义。
"""

from __future__ import annotations

import os

import pytest

from app.config.claude_config import ClaudeConfig
from app.config.skill_library import SkillLibrary
from app.core.global_state import GlobalInstanceState
from app.core.instance_registry import InstanceRegistry
from app.core.process_manager import ProcessManager
from app.models.instance_status import InstanceStatus
from app.services.plugin_renderer import PluginDirRenderer, PluginRenderError, plugin_dir

from test_process_manager_lifecycle import FakeProc, _wait_until


@pytest.fixture
def lib(tmp_path) -> SkillLibrary:
    library = SkillLibrary(str(tmp_path / "skills"))
    library.create("demo-skill", "演示用 skill", "技能正文")
    library.create("demo-command", "演示用命令", "命令正文", kind="command")
    return library


class _StubStore:
    """只实现 registry / 孤儿清理用到的三个方法, 让"库里有哪些实例行"完全可控."""

    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}

    def upsert_instance(self, data: dict) -> None:
        self.rows[data["id"]] = data

    def delete_instance(self, instance_id: str) -> None:
        self.rows.pop(instance_id, None)

    def list_instances(self) -> list[dict]:
        return list(self.rows.values())


class Harness:
    """一次性装配 ProcessManager + 渲染器, 并记录每次 Popen 收到的命令行."""

    def __init__(
        self,
        base_dir: str,
        library: SkillLibrary | None = None,
        store: _StubStore | None = None,
    ) -> None:
        self.base_dir = base_dir
        self.renderer = PluginDirRenderer(base_dir, library) if library is not None else None
        self.registry = InstanceRegistry(store=store)
        self.state = GlobalInstanceState()
        self.commands: list[list[str]] = []
        self.manager = ProcessManager(
            registry=self.registry,
            claude_config=ClaudeConfig(cli_path="claude"),
            state_store=self.state,
            plugin_renderer=self.renderer,
        )
        self.manager._popen = self._popen

    def _popen(self, command: list[str], **_kwargs):
        self.commands.append(list(command))
        return FakeProc()

    def plugin_dirs(self, index: int = -1) -> list[str]:
        """第 index 次启动命令里 --plugin-dir 的取值 (缺省最后一次)."""
        command = self.commands[index]
        return [command[i + 1] for i, arg in enumerate(command) if arg == "--plugin-dir"]

    def rendered_root(self, instance_id: str) -> str:
        return plugin_dir(self.base_dir, instance_id)


@pytest.fixture
def harness(tmp_path, lib) -> Harness:
    return Harness(str(tmp_path / "plugins"), library=lib)


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


# ------------------------------------------------------------------ create


class TestCreateInjectsPluginDir:
    def test_renders_mounts_and_passes_plugin_dir(self, harness: Harness):
        instance = harness.manager.create(
            "mounted", r"D:\work", skills=["demo-skill", "demo-command"]
        )

        assert len(harness.commands) == 1
        root = harness.rendered_root(instance.id)
        # 一个实例一个插件目录 (三种 kind 都落在这一个目录里)
        assert harness.plugin_dirs() == [root]
        assert os.path.isfile(os.path.join(root, "skills", "demo-skill", "SKILL.md"))
        assert os.path.isfile(os.path.join(root, "commands", "demo-command.md"))
        # 挂载集落进实例记录 —— 重启与前端卡片都从这儿取
        assert harness.registry.get(instance.id).skills == ["demo-skill", "demo-command"]

    def test_empty_mount_has_no_plugin_flag(self, harness: Harness):
        harness.manager.create("bare", r"D:\work")
        harness.manager.create("empty", r"D:\work", skills=[])

        assert harness.plugin_dirs(0) == []
        assert harness.plugin_dirs(1) == []
        # 空挂载连目录都不该落, 免得 init 清单里多一个没用的插件
        assert harness.renderer.list_rendered_ids() == []

    def test_without_renderer_keeps_old_startup_path(self, tmp_path, lib):
        # 部署里没有 skill 库 → 不注入渲染器: 挂了 skill 也照旧启动, 只是没有插件目录
        harness = Harness(str(tmp_path / "plugins"), library=None)
        instance = harness.manager.create("legacy", r"D:\work", skills=["demo-skill"])

        assert harness.plugin_dirs() == []
        assert harness.registry.get(instance.id).skills == ["demo-skill"]

    def test_render_failure_aborts_before_spawn(self, harness: Harness):
        # 库层 SkillNotFound 在渲染边界已翻译成 PluginRenderError —— 路由只需接住它
        with pytest.raises(PluginRenderError):
            harness.manager.create("typo", r"D:\work", skills=["demo-skil"])

        # 渲染在 Popen 之前: 没有半启动的进程, 也没有幽灵实例行
        assert harness.commands == []
        assert harness.manager.list_instances() == []
        assert harness.renderer.list_rendered_ids() == []


# ----------------------------------------------------------------- restart


class TestRestart:
    def test_rerenders_from_current_library(self, harness: Harness, lib: SkillLibrary):
        instance = harness.manager.create("mounted", r"D:\work", skills=["demo-skill"])
        target = os.path.join(harness.rendered_root(instance.id), "skills", "demo-skill", "SKILL.md")
        assert "技能正文" in _read(target)

        lib.update("demo-skill", body="改过的正文")  # 运行期间改库
        restarted = harness.manager.restart(instance.id)

        assert restarted.id == instance.id
        # 重启即生效: 目录按当前库内容重渲染
        assert "改过的正文" in _read(target)
        assert harness.plugin_dirs() == [harness.rendered_root(instance.id)]

    def test_keeps_id_mode_model_and_mounts(self, harness: Harness):
        instance = harness.manager.create(
            "mounted",
            r"D:\work",
            permission_mode="auto",
            model="claude-sonnet-5",
            skills=["demo-skill"],
        )
        restarted = harness.manager.restart(instance.id)

        # 重启取记录里的值: 不悄悄改掉用户选的模式/模型/挂载集
        assert restarted.id == instance.id
        assert restarted.permission_mode == "auto"
        assert restarted.model == "claude-sonnet-5"
        assert restarted.skills == ["demo-skill"]
        command = harness.commands[-1]
        assert "--model" in command and command[command.index("--model") + 1] == "claude-sonnet-5"
        assert harness.plugin_dirs() == [harness.rendered_root(instance.id)]

    def test_old_process_exit_does_not_mark_new_one_crashed(self, harness: Harness):
        instance = harness.manager.create("mounted", r"D:\work", skills=["demo-skill"])
        calls: list[tuple[str, int]] = []
        harness.manager.set_exit_hook(instance.id, lambda iid, rc: calls.append((iid, rc)))

        harness.manager.restart(instance.id)

        # 旧进程退出已收尾 (hook 收到一次通知), 但状态归新进程管: 不许被降级成 CRASHED
        assert _wait_until(lambda: calls) == [(instance.id, -15)]
        assert harness.registry.get(instance.id).status is InstanceStatus.IDLE
        assert harness.manager.is_alive(instance.id) is True


# ----------------------------------------------------- purge / 孤儿目录清理


class TestPurgeAndCleanup:
    def test_purge_removes_plugin_dir(self, harness: Harness):
        instance = harness.manager.create("mounted", r"D:\work", skills=["demo-skill"])
        root = harness.rendered_root(instance.id)
        assert os.path.isdir(root)

        harness.manager.purge(instance.id)

        assert not os.path.exists(root)
        assert harness.renderer.list_rendered_ids() == []

    def test_terminate_keeps_plugin_dir_for_restart(self, harness: Harness):
        instance = harness.manager.create("mounted", r"D:\work", skills=["demo-skill"])
        root = harness.rendered_root(instance.id)

        harness.manager.terminate(instance.id)

        # 停进程不删目录: 挂载是实例的属性, 只有删除实例才清
        assert os.path.isdir(root)

    def test_cleanup_orphans_keeps_instances_in_store(self, tmp_path, lib):
        store = _StubStore()
        harness = Harness(str(tmp_path / "plugins"), library=lib, store=store)
        kept = harness.manager.create("keep", r"D:\work", skills=["demo-skill"])
        # 模拟上一轮进程遗留的目录: 库内已无对应实例行
        harness.renderer.render("ghost-instance", ["demo-skill"])

        assert harness.manager.cleanup_orphan_plugin_dirs() == ["ghost-instance"]

        assert os.path.isdir(harness.rendered_root(kept.id))
        assert not os.path.exists(harness.rendered_root("ghost-instance"))

    def test_cleanup_without_store_is_noop(self, harness: Harness):
        # 纯内存部署: 没有真源可比, 宁可留着目录也不猜 (猜错就是把在跑的实例删了)
        harness.renderer.render("ghost-instance", ["demo-skill"])

        assert harness.manager.cleanup_orphan_plugin_dirs() == []
        assert os.path.isdir(harness.rendered_root("ghost-instance"))