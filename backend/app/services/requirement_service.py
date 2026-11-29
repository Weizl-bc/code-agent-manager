"""需求领域服务 — CRUD、生命周期、子实例、聚合与 MCP 调用入口.

所有需求写操作都从这里走: API 与 MCP 工具共用同一套校验。
"""

from __future__ import annotations

import logging
import os
import shutil
import stat
import subprocess
import uuid
from typing import Any, Callable, TYPE_CHECKING

from ..config.app_config import AppConfig
from ..config.model_settings import get_model_settings
from ..core.global_state import GlobalInstanceState
from ..core.instance_registry import InstanceNotFoundError
from ..core.process_manager import ProcessManager
from ..models.instance import Instance
from ..models.instance_status import InstanceStatus
from ..models.requirement import (
    ACTIVE_REQUIREMENT_STATUSES,
    ASSIGNABLE_TASK_STATUSES,
    REQUIREMENT_STATUSES,
    TERMINAL_REQUIREMENT_STATUSES,
    Requirement,
)
from ..orchestrator import mcp_config, prompt
from ..utils.time_utils import to_iso, utc_now
from .messaging import InstanceNotRunningError, MessagingService

if TYPE_CHECKING:
    from .requirement_coordinator import RequirementCoordinator

logger = logging.getLogger(__name__)


class RequirementError(Exception):
    """需求领域错误基类."""


class RequirementNotFoundError(RequirementError):
    pass


class RequirementConflictError(RequirementError):
    """当前状态不允许该操作 (HTTP 409)."""


class RequirementValidationError(RequirementError):
    """入参/路径/继承配置非法 (HTTP 422)."""


class ChildOwnershipError(RequirementError):
    """子实例不属于当前需求 (越权)."""


class RequirementService:
    _TASK_BRIEF_LIMIT = 20_000
    _PLAN_LIMIT = 50_000
    _ASSISTANT_SNIPPET = 2000

    def __init__(
        self,
        *,
        store: Any,
        process_manager: ProcessManager,
        state: GlobalInstanceState,
        mcp_config_dir: str,
        mcp_url: str,
        messaging: MessagingService | None = None,
        model_resolver: Callable[[str | None], str] | None = None,
        repos_dir: str | None = None,
    ) -> None:
        self._store = store
        self._pm = process_manager
        self._state = state
        self._mcp_config_dir = mcp_config_dir
        self._mcp_url = mcp_url
        self._repos_dir = repos_dir or AppConfig.REPOS_DIR
        self._messaging = messaging or MessagingService(process_manager, state)
        self._model_resolver = model_resolver or (
            lambda raw: get_model_settings().resolve_request_model(raw)
        )
        self._coordinator: "RequirementCoordinator | None" = None

    def set_coordinator(self, coordinator: "RequirementCoordinator") -> None:
        self._coordinator = coordinator

    # ---------------------------------------------------------------- read

    def get(self, requirement_id: str) -> Requirement:
        record = self._store.get_requirement(requirement_id)
        if record is None:
            raise RequirementNotFoundError(f"需求不存在: {requirement_id}")
        return Requirement.from_dict(record)

    def list(self) -> list[Requirement]:
        return [Requirement.from_dict(row) for row in self._store.list_requirements()]

    def list_children(self, requirement_id: str) -> list[Instance]:
        items = [
            instance
            for instance in self._pm.list_instances()
            if instance.requirement_id == requirement_id and instance.instance_role == "worker"
        ]
        items.sort(key=lambda item: item.created_at)
        return items

    def aggregate(self, requirement: Requirement) -> dict[str, Any]:
        children = self.list_children(requirement.id)
        orchestrator = self._orchestrator(requirement)
        approvals: list[dict[str, Any]] = []
        instances = ([orchestrator] if orchestrator else []) + children
        total_cost = 0.0
        for instance in instances:
            total_cost += float(instance.total_cost_usd or 0.0)
            for approval in self._messaging.pending_approvals(instance.id):
                approvals.append(
                    {
                        **approval,
                        "instance_id": instance.id,
                        "instance_name": instance.name,
                        "worker_role": instance.worker_role,
                        "instance_role": instance.instance_role,
                    }
                )

        non_cancelled = [c for c in children if c.task_status != "cancelled"]
        done = sum(1 for c in children if c.task_status == "done")
        failed = sum(1 for c in children if c.task_status == "failed")
        cancelled = sum(1 for c in children if c.task_status == "cancelled")
        active = sum(
            1
            for c in children
            if c.status not in (InstanceStatus.STOPPED, InstanceStatus.CRASHED)
        )
        orchestrator_running = bool(orchestrator and self._pm.is_alive(orchestrator.id))
        needs_resume = (
            requirement.status in {"planning", "running", "review"}
            and orchestrator is not None
            and orchestrator.status in (InstanceStatus.STOPPED, InstanceStatus.CRASHED)
        )
        return {
            "children_total": len(non_cancelled),
            "children_active": active,
            "children_done": done,
            "children_failed": failed,
            "children_cancelled": cancelled,
            "worker_roles": sorted(
                {c.worker_role for c in children if c.worker_role}
            ),
            "progress": round(done / len(non_cancelled), 4) if non_cancelled else 0.0,
            "total_cost_usd": round(total_cost, 6),
            "pending_approval_count": len(approvals),
            "needs_resume": needs_resume,
            "orchestrator_running": orchestrator_running,
            "approvals": approvals,
            "orchestrator": orchestrator,
            "children": children,
        }

    def query_events(
        self, requirement_id: str, *, after: int = 0, limit: int | None = None
    ) -> list[dict[str, Any]]:
        self.get(requirement_id)
        return self._store.query_requirement_events(
            requirement_id, after=after, limit=limit
        )

    def describe(self, requirement: Requirement) -> dict[str, Any]:
        data = requirement.to_dict()
        data.pop("orchestrator_token_hash", None)
        data.update(self.aggregate(requirement))
        return data

    # --------------------------------------------------------------- create

    def create(
        self,
        *,
        title: str,
        description: str,
        project_path: str | None,
        git_url: str | None,
        git_branch: str | None,
        permission_mode: str,
        model: str | None,
        provider_id: str | None,
        skills: list[str],
        max_children: int,
        auto_start: bool = False,
        git_repos: list[dict[str, Any]] | None = None,
        background: bool = False,
    ) -> Requirement:
        requirement_id = str(uuid.uuid4())
        resolved_model = self._resolve_model(model)
        if git_repos:
            cleaned = self._clean_repos(git_repos)
            if background:
                # 立即返回: 先落需求, 工作区路径/实际克隆由 provision() 后台补全
                placeholder_repos = [
                    {
                        **item,
                        "name": self._preview_repo_name(item["url"]),
                        "path": None,
                    }
                    for item in cleaned
                ]
                requirement = Requirement(
                    id=requirement_id,
                    title=title.strip(),
                    description=description or "",
                    status="draft",
                    workspace_path="",
                    git_url=placeholder_repos[0]["url"] if placeholder_repos else None,
                    git_branch=placeholder_repos[0]["branch"] if placeholder_repos else None,
                    git_repos=placeholder_repos,
                    default_provider_id=provider_id,
                    default_model=resolved_model,
                    default_permission_mode=permission_mode,
                    default_skills=skills,
                    max_children=max_children,
                    provisioning=True,
                )
                self._save(requirement)
                self._event(requirement.id, "created", {"title": requirement.title})
                self._event(requirement.id, "provisioning_started", {})
                return requirement
            workspace, prepared_repos = self._prepare_git_workspace(
                requirement_id, cleaned
            )
        else:
            workspace = self._resolve_source(project_path, git_url, git_branch)
            prepared_repos = (
                [
                    {
                        "url": git_url,
                        "branch": git_branch,
                        "name": None,
                        "path": workspace,
                    }
                ]
                if git_url
                else []
            )
        primary_url = prepared_repos[0]["url"] if prepared_repos else git_url
        primary_branch = prepared_repos[0]["branch"] if prepared_repos else git_branch
        requirement = Requirement(
            id=requirement_id,
            title=title.strip(),
            description=description or "",
            status="draft",
            workspace_path=workspace,
            git_url=primary_url,
            git_branch=primary_branch,
            git_repos=prepared_repos,
            default_provider_id=provider_id,
            default_model=resolved_model,
            default_permission_mode=permission_mode,
            default_skills=skills,
            max_children=max_children,
        )
        try:
            self._save(requirement)
        except Exception:
            if git_repos:
                _remove_tree(workspace)
            raise
        self._event(requirement.id, "created", {"title": requirement.title})
        if auto_start:
            self.start(requirement.id)
            requirement = self.get(requirement.id)
        return requirement

    def provision(self, requirement_id: str, *, auto_start: bool = False) -> None:
        """后台准备多仓库工作区; 完成后按需启动编排实例."""
        try:
            requirement = self.get(requirement_id)
        except RequirementNotFoundError:
            return
        if not requirement.provisioning:
            return
        try:
            workspace, prepared = self._prepare_git_workspace(
                requirement.id, requirement.git_repos
            )
        except Exception as exc:
            logger.exception("requirement provisioning failed: %s", requirement_id)
            try:
                latest = self.get(requirement_id)
            except RequirementNotFoundError:
                return
            latest.provisioning = False
            latest.provision_error = str(exc)
            latest.touch()
            self._save(latest)
            self._event(requirement.id, "provision_failed", {"error": str(exc)})
            return

        try:
            latest = self.get(requirement_id)
        except RequirementNotFoundError:
            _remove_tree(workspace)
            return
        if latest.status in TERMINAL_REQUIREMENT_STATUSES:
            _remove_tree(workspace)
            return
        latest.workspace_path = workspace
        latest.git_repos = prepared
        latest.git_url = prepared[0]["url"] if prepared else latest.git_url
        latest.git_branch = prepared[0]["branch"] if prepared else latest.git_branch
        latest.provisioning = False
        latest.provision_error = None
        latest.touch()
        self._save(latest)
        self._event(
            requirement.id,
            "provisioned",
            {"workspace": workspace, "repos": [repo["name"] for repo in prepared]},
        )
        if auto_start and latest.status == "draft":
            try:
                self.start(latest.id)
            except Exception as exc:
                logger.exception("auto start after provisioning failed: %s", requirement_id)
                self._event(requirement.id, "auto_start_failed", {"error": str(exc)})

    def retry_provision(self, requirement_id: str) -> Requirement:
        requirement = self.get(requirement_id)
        if requirement.provisioning:
            raise RequirementConflictError("工作区正在准备中")
        if requirement.status in TERMINAL_REQUIREMENT_STATUSES:
            raise RequirementConflictError("需求已结束, 不能重新准备")
        if not requirement.git_repos:
            raise RequirementConflictError("该需求没有 Git 仓库可准备")
        requirement.provisioning = True
        requirement.provision_error = None
        requirement.touch()
        self._save(requirement)
        self._event(requirement.id, "provisioning_started", {"retry": True})
        return requirement

    def recover_interrupted_provisioning(self) -> int:
        """服务重启后, 把中断的后台准备标记为失败 (线程已随进程消失)."""
        recovered = 0
        for requirement in self.list():
            if not requirement.provisioning:
                continue
            requirement.provisioning = False
            requirement.provision_error = "服务重启导致工作区准备中断，请点击「重试准备」"
            requirement.touch()
            self._save(requirement)
            self._event(
                requirement.id,
                "provision_failed",
                {"error": requirement.provision_error},
            )
            recovered += 1
        return recovered

    def update(
        self, requirement_id: str, *, title: str | None, description: str | None
    ) -> Requirement:
        requirement = self.get(requirement_id)
        if requirement.status not in {"draft", "planning"}:
            raise RequirementConflictError("只有 draft/planning 状态允许编辑需求正文")
        if title is not None:
            requirement.title = title.strip()
        if description is not None:
            requirement.description = description
        requirement.touch()
        self._save(requirement)
        self._event(requirement.id, "updated", {})
        return requirement

    # ------------------------------------------------------------ lifecycle

    def start(self, requirement_id: str) -> Requirement:
        requirement = self.get(requirement_id)
        if requirement.provisioning:
            raise RequirementConflictError("工作区正在准备中, 请稍候再启动编排实例")
        if not requirement.workspace_path:
            raise RequirementConflictError("工作区未就绪, 请先重试准备")
        if requirement.status in TERMINAL_REQUIREMENT_STATUSES:
            raise RequirementConflictError("需求已结束, 请先重新打开")
        orchestrator = self._orchestrator(requirement)
        if orchestrator is not None and self._pm.is_alive(orchestrator.id):
            if requirement.brief_sent_at is None:
                self._send_initial_brief(requirement, orchestrator)
            if requirement.status == "draft":
                requirement.status = "planning"
                requirement.touch()
                self._save(requirement)
            return requirement
        if orchestrator is not None:
            # 已存在但进程停止: 走恢复流程 (会轮换 token 并发送恢复 brief)
            return self.resume(requirement_id)

        model = self._resolve_model(requirement.default_model)
        requirement.default_model = model
        orchestrator_id = str(uuid.uuid4())
        requirement.orchestrator_instance_id = orchestrator_id
        extras = self._rotate_token(requirement)
        try:
            instance = self._pm.create(
                instance_id=orchestrator_id,
                name=f"{requirement.title[:80]} · 编排",
                project_path=requirement.workspace_path,
                permission_mode=requirement.default_permission_mode,
                model=model,
                skills=requirement.default_skills,
                provider_id=requirement.default_provider_id,
                requirement_id=requirement.id,
                instance_role="orchestrator",
                task_status="none",
                launch_extras=extras,
            )
        except Exception:
            requirement.orchestrator_instance_id = None
            requirement.orchestrator_token_hash = None
            mcp_config.remove_config(self._mcp_config_dir, orchestrator_id)
            self._save(requirement)
            raise
        requirement.orchestrator_instance_id = instance.id
        requirement.status = "planning"
        requirement.touch()
        self._save(requirement)
        # 需求启动前创建的子实例 parent 还是 NULL, 编排实例就绪后补挂
        self._bind_children_parent(requirement)
        self._event(
            requirement.id,
            "orchestrator_spawned",
            {"instance_id": instance.id, "pid": instance.pid},
        )
        self._send_initial_brief(requirement, instance)
        return self.get(requirement.id)

    def resume(self, requirement_id: str) -> Requirement:
        requirement = self.get(requirement_id)
        if requirement.status in TERMINAL_REQUIREMENT_STATUSES:
            raise RequirementConflictError("需求已结束, 请先重新打开")
        orchestrator = self._orchestrator(requirement)
        if orchestrator is None:
            return self.start(requirement_id)
        if self._pm.is_alive(orchestrator.id):
            return requirement
        instance = self._pm.restart(orchestrator.id)
        # restart 期间 resolver 轮换了 token 并写库; 重新读取避免旧对象覆盖新 hash
        requirement = self.get(requirement_id)
        self._bind_children_parent(requirement)
        children = self.list_children(requirement.id)
        events = self._store.query_requirement_events(requirement.id)
        try:
            self._messaging.send(
                instance.id,
                prompt.resume_brief(requirement.to_dict(), [self._child_view(c) for c in children], events),
                mode="queue",
            )
        except Exception as exc:
            self._event(requirement.id, "resume_brief_failed", {"error": str(exc)})
            raise RequirementConflictError(f"编排实例已重启, 但恢复消息发送失败: {exc}") from exc
        if requirement.status == "draft":
            requirement.status = "planning"
        requirement.touch()
        self._save(requirement)
        self._event(requirement.id, "resumed", {"instance_id": instance.id})
        return self.get(requirement.id)

    def cancel(self, requirement_id: str) -> Requirement:
        requirement = self.get(requirement_id)
        if requirement.status in TERMINAL_REQUIREMENT_STATUSES:
            return requirement
        # 先落终态, 再终止实例: Coordinator 看到 terminal 后不再尝试唤醒父实例,
        # 避免取消过程中产生一串 notification_failed 噪音事件。
        requirement.status = "cancelled"
        requirement.touch()
        self._save(requirement)
        if self._coordinator is not None:
            self._coordinator.clear_requirement_watches(requirement.id)
        self._event(requirement.id, "cancelled", {})
        for instance in self._all_instances(requirement):
            if instance.status in (InstanceStatus.STOPPED, InstanceStatus.CRASHED):
                continue
            try:
                self._pm.terminate(instance.id)
            except InstanceNotFoundError:
                continue
            except Exception:
                logger.exception("terminate requirement instance failed: %s", instance.id)
        return requirement

    def complete(self, requirement_id: str) -> Requirement:
        requirement = self.get(requirement_id)
        if requirement.status not in {"review", "running"}:
            raise RequirementConflictError("只有 review/running 状态可以验收完成")
        requirement.status = "completed"
        requirement.completed_at = utc_now()
        requirement.touch()
        self._save(requirement)
        if self._coordinator is not None:
            self._coordinator.clear_requirement_watches(requirement.id)
        self._event(requirement.id, "completed", {})
        return requirement

    def reopen(self, requirement_id: str) -> Requirement:
        requirement = self.get(requirement_id)
        if requirement.status not in {"failed", "cancelled", "completed"}:
            raise RequirementConflictError("只有 failed/cancelled/completed 可以重新打开")
        requirement.status = "running"
        requirement.completed_at = None
        requirement.touch()
        self._save(requirement)
        self._event(requirement.id, "reopened", {})
        orchestrator = self._orchestrator(requirement)
        if orchestrator is None:
            return self.start(requirement.id)
        if not self._pm.is_alive(orchestrator.id):
            self.resume(requirement.id)
        return self.get(requirement.id)

    def delete(self, requirement_id: str, *, cascade: bool = False) -> None:
        requirement = self.get(requirement_id)
        children = self.list_children(requirement.id)
        if children and not cascade:
            raise RequirementConflictError(
                f"需求下还有 {len(children)} 个子实例, 必须 cascade=true 才能删除"
            )
        instances = self._all_instances(requirement)
        for instance in instances:
            try:
                self._pm.purge(instance.id)
            except InstanceNotFoundError:
                self._store.delete_instance_history(instance.id)
                self._store.delete_instance(instance.id)
            except Exception:
                logger.exception("purge requirement instance failed: %s", instance.id)
        if self._coordinator is not None:
            self._coordinator.clear_requirement_watches(requirement.id)
        if requirement.orchestrator_instance_id:
            mcp_config.remove_config(
                self._mcp_config_dir, requirement.orchestrator_instance_id
            )
        self._store.delete_requirement_events(requirement.id)
        self._store.delete_requirement(requirement.id)
        self._remove_generated_workspace(requirement)

    def _remove_generated_workspace(self, requirement: Requirement) -> None:
        """只清理本系统克隆出来的多仓库工作区, 绝不动用户本地目录."""
        if not requirement.git_repos:
            return
        root = os.path.abspath(requirement.workspace_path)
        base = os.path.abspath(os.path.join(self._repos_dir, "requirements"))
        try:
            if root == base or os.path.commonpath([root, base]) != base:
                return
        except ValueError:
            return
        _remove_tree(root)

    # --------------------------------------------------------------- children

    def create_child(
        self,
        requirement_id: str,
        *,
        name: str,
        project_path: str | None,
        git_url: str | None,
        git_branch: str | None,
        permission_mode: str | None,
        model: str | None,
        skills: list[str] | None,
        provider_id: str | None,
        worker_role: str,
        task_brief: str | None,
    ) -> Instance:
        requirement = self.get(requirement_id)
        if requirement.provisioning:
            raise RequirementConflictError("工作区正在准备中, 请稍候再创建子实例")
        if requirement.status in TERMINAL_REQUIREMENT_STATUSES:
            raise RequirementConflictError("需求已结束, 不能继续创建子实例")
        if not requirement.workspace_path:
            raise RequirementConflictError("工作区未就绪, 请先重试准备")
        children = self.list_children(requirement.id)
        if len(children) >= requirement.max_children:
            raise RequirementConflictError(
                f"子实例数已达上限 {requirement.max_children}"
            )
        workspace = self._resolve_source(project_path, git_url, git_branch)
        self._check_repo_conflict(requirement, workspace)
        resolved_model = self._resolve_model(model or requirement.default_model)
        effective_mode = permission_mode or requirement.default_permission_mode
        effective_skills = list(skills) if skills else list(requirement.default_skills)
        effective_provider = (
            provider_id if provider_id is not None else requirement.default_provider_id
        )
        brief = (task_brief or "").strip()[: self._TASK_BRIEF_LIMIT] or None
        instance = self._pm.create(
            name=name,
            project_path=workspace,
            permission_mode=effective_mode,
            model=resolved_model,
            skills=effective_skills,
            git_url=git_url,
            git_branch=git_branch,
            provider_id=effective_provider,
            requirement_id=requirement.id,
            parent_instance_id=requirement.orchestrator_instance_id,
            instance_role="worker",
            worker_role=worker_role.strip(),
            task_status="pending",
            task_brief=brief,
        )
        if requirement.status in {"draft", "planning"}:
            requirement.status = "running"
        requirement.touch()
        self._save(requirement)
        self._event(
            requirement.id,
            "child_created",
            {
                "child_id": instance.id,
                "child_name": instance.name,
                "worker_role": instance.worker_role,
            },
        )
        if brief:
            try:
                self._messaging.send(instance.id, brief, mode="send")
                self._pm.registry.update(
                    instance.id,
                    lambda inst: setattr(inst, "task_status", "assigned"),
                )
                self._event(
                    requirement.id,
                    "task_sent",
                    {"child_id": instance.id, "source": "user_brief"},
                )
            except Exception as exc:
                self._event(
                    requirement.id,
                    "task_send_failed",
                    {"child_id": instance.id, "error": str(exc)},
                )
        self._notify_child_added(requirement)
        return self._pm.get_instance(instance.id)

    def _check_repo_conflict(self, requirement: Requirement, workspace: str) -> None:
        target_root = _repo_root(workspace)
        for child in self.list_children(requirement.id):
            if child.status in (InstanceStatus.STOPPED, InstanceStatus.CRASHED):
                continue
            if _repo_root(child.project_path) == target_root:
                raise RequirementValidationError(
                    f"同一需求内活动子实例不能共用同一仓库/目录: {target_root}; "
                    "请为每个子实例使用独立目录 (worktree 模式将在后续版本提供)"
                )

    # ----------------------------------------------------------- orchestrator

    def send_orchestrator_message(
        self,
        requirement_id: str,
        *,
        text: str,
        mode: str = "queue",
        images: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        requirement = self.get(requirement_id)
        if requirement.provisioning:
            raise RequirementConflictError("工作区正在准备中, 请稍候再发送消息")
        if requirement.status in TERMINAL_REQUIREMENT_STATUSES:
            raise RequirementConflictError("需求已结束, 不能继续发送消息")
        orchestrator = self._orchestrator(requirement)
        if orchestrator is None or not self._pm.is_alive(orchestrator.id):
            raise RequirementConflictError("编排实例未运行, 请先启动/恢复")
        if requirement.status == "review":
            requirement.status = "running"
            requirement.touch()
            self._save(requirement)
        try:
            snapshot = self._messaging.send(
                orchestrator.id, text, mode=mode, images=images
            )
        except InstanceNotRunningError as exc:
            raise RequirementConflictError(str(exc)) from exc
        self._event(
            requirement.id,
            "orchestrator_message",
            {"mode": mode, "preview": text[:200]},
        )
        return snapshot

    def read_orchestrator_messages(
        self,
        requirement_id: str,
        *,
        after: int = 0,
        limit: int | None = None,
        tail: int | None = None,
    ) -> list[dict[str, Any]]:
        requirement = self.get(requirement_id)
        orchestrator = self._orchestrator(requirement)
        if orchestrator is None:
            return []
        return self._messaging.read_messages(
            orchestrator.id, after=after, limit=limit, tail=tail
        )

    def _send_initial_brief(self, requirement: Requirement, instance: Instance) -> None:
        children = self.list_children(requirement.id)
        try:
            self._messaging.send(
                instance.id,
                prompt.initial_brief(
                    requirement.to_dict(), [self._child_view(c) for c in children]
                ),
                mode="queue",
            )
        except Exception as exc:
            self._event(requirement.id, "initial_brief_failed", {"error": str(exc)})
            raise RequirementConflictError(f"编排实例已启动, 但初始消息发送失败: {exc}") from exc
        requirement.brief_sent_at = utc_now()
        requirement.touch()
        self._save(requirement)
        self._event(requirement.id, "started", {"instance_id": instance.id})

    def _notify_child_added(self, requirement: Requirement) -> None:
        if not requirement.orchestrator_instance_id or requirement.brief_sent_at is None:
            return
        if not self._pm.is_alive(requirement.orchestrator_instance_id):
            return
        children = self.list_children(requirement.id)
        try:
            self._messaging.send(
                requirement.orchestrator_instance_id,
                prompt.child_added_message(
                    requirement.to_dict(), [self._child_view(c) for c in children]
                ),
                mode="queue",
            )
            self._event(requirement.id, "child_added_notified", {})
        except Exception as exc:
            self._event(requirement.id, "notification_failed", {"error": str(exc)})

    # ------------------------------------------------------------ coordinator

    def record_child_completion(
        self, child_id: str, *, event: str, result: dict[str, Any] | None
    ) -> None:
        try:
            child = self._pm.get_instance(child_id)
        except InstanceNotFoundError:
            return
        requirement_id = child.requirement_id
        if not requirement_id or child.instance_role != "worker":
            return
        self._event(
            requirement_id,
            f"child_{event}",
            {
                "child_id": child_id,
                "child_name": child.name,
                "worker_role": child.worker_role,
                "runtime_status": child.status.value,
                "task_status": child.task_status,
                "last_result": _compact_result(result),
            },
        )

    def child_event_payload(self, child_id: str, event: str) -> dict[str, Any] | None:
        try:
            child = self._pm.get_instance(child_id)
        except InstanceNotFoundError:
            return None
        if not child.requirement_id or child.instance_role != "worker":
            return None
        return {
            "requirement_id": child.requirement_id,
            "child_id": child.id,
            "child_name": child.name,
            "worker_role": child.worker_role,
            "event": event,
            "runtime_status": child.status.value,
            "task_status": child.task_status,
            "last_result": _compact_result(self._messaging.last_result(child.id)),
            "last_assistant": self._messaging.last_assistant_text(
                child.id, max_chars=self._ASSISTANT_SNIPPET
            ),
            "pending_approvals": len(self._messaging.pending_approvals(child.id)),
        }

    # ---------------------------------------------------------- MCP helpers

    def authenticate_token(self, token: str) -> Requirement | None:
        if not token:
            return None
        requirement = None
        try:
            record = self._store.get_requirement_by_token_hash(mcp_config.hash_token(token))
            if record:
                requirement = Requirement.from_dict(record)
        except Exception:
            logger.exception("token lookup failed")
            return None
        if requirement is None or not requirement.orchestrator_instance_id:
            return None
        if requirement.status in TERMINAL_REQUIREMENT_STATUSES:
            return None
        try:
            instance = self._pm.get_instance(requirement.orchestrator_instance_id)
        except InstanceNotFoundError:
            return None
        if instance.instance_role != "orchestrator" or instance.requirement_id != requirement.id:
            return None
        if instance.status in (InstanceStatus.STOPPED, InstanceStatus.CRASHED):
            return None
        return requirement

    def mcp_get_requirement(self, requirement: Requirement) -> dict[str, Any]:
        children = self.list_children(requirement.id)
        return {
            "requirement_id": requirement.id,
            "title": requirement.title,
            "description": requirement.description,
            "status": requirement.status,
            "workspace": requirement.workspace_path,
            "git_repos": [dict(repo) for repo in requirement.git_repos],
            "plan": requirement.plan,
            "summary": requirement.summary,
            "default_model": requirement.default_model,
            "default_provider_id": requirement.default_provider_id,
            "default_permission_mode": requirement.default_permission_mode,
            "max_children": requirement.max_children,
            "children_count": len(children),
        }

    def mcp_list_children(self, requirement: Requirement) -> list[dict[str, Any]]:
        return [self._child_view(child) for child in self.list_children(requirement.id)]

    def mcp_send_task(
        self,
        requirement: Requirement,
        *,
        child_id: str,
        task: str,
        mode: str = "queue",
    ) -> dict[str, Any]:
        child = self._child_or_raise(requirement, child_id)
        task = (task or "").strip()
        if not task:
            raise RequirementValidationError("task 不能为空")
        if len(task) > self._TASK_BRIEF_LIMIT:
            raise RequirementValidationError(
                f"task 超长 (>{self._TASK_BRIEF_LIMIT} 字符), 请拆分后下发"
            )
        if mode not in ("send", "queue"):
            raise RequirementValidationError("mode 只能是 send 或 queue")
        if child.status in (InstanceStatus.STOPPED, InstanceStatus.CRASHED):
            raise RequirementConflictError("子实例未运行, 请用户先启动后再下发任务")
        try:
            snapshot = self._messaging.send(child.id, task, mode=mode)
        except InstanceNotRunningError as exc:
            raise RequirementConflictError(str(exc)) from exc
        self._pm.registry.update(
            child.id,
            lambda inst: (
                setattr(inst, "task_brief", task[: self._TASK_BRIEF_LIMIT]),
                setattr(
                    inst,
                    "task_status",
                    "assigned" if inst.task_status in ("none", "pending") else inst.task_status,
                ),
            ),
        )
        if requirement.status in {"draft", "planning"}:
            requirement.status = "running"
            requirement.touch()
            self._save(requirement)
        self._event(
            requirement.id,
            "task_sent",
            {"child_id": child.id, "source": "orchestrator", "chars": len(task)},
        )
        return {"ok": True, "child_id": child.id, "task_status": "assigned", "snapshot": {
            "conversation_active": snapshot.get("conversation_active"),
            "queued_messages": len(snapshot.get("queued_messages") or []),
        }}

    def mcp_get_child_output(
        self, requirement: Requirement, *, child_id: str, max_chars: int = 6000
    ) -> dict[str, Any]:
        child = self._child_or_raise(requirement, child_id)
        max_chars = max(500, min(int(max_chars or 6000), 20_000))
        text = self._messaging.last_assistant_text(child.id, max_chars=max_chars)
        return {
            "child_id": child.id,
            "name": child.name,
            "worker_role": child.worker_role,
            "runtime_status": child.status.value,
            "task_status": child.task_status,
            "task_brief": (child.task_brief or "")[:1000],
            "last_result": self._messaging.last_result(child.id),
            "last_assistant": text,
            "truncated": text.endswith("…(已截断)"),
            "pending_approvals": self._messaging.pending_approvals(child.id),
            "git": _git_summary(child.project_path),
        }

    def mcp_update_child_task(
        self,
        requirement: Requirement,
        *,
        child_id: str,
        task_status: str,
        note: str | None = None,
    ) -> dict[str, Any]:
        if task_status not in ASSIGNABLE_TASK_STATUSES:
            raise RequirementValidationError(
                f"task_status 只能是 {sorted(ASSIGNABLE_TASK_STATUSES)}"
            )
        child = self._child_or_raise(requirement, child_id)
        self._pm.registry.update(
            child.id, lambda inst: setattr(inst, "task_status", task_status)
        )
        self._event(
            requirement.id,
            "child_task_updated",
            {"child_id": child.id, "task_status": task_status, "note": (note or "")[:500]},
        )
        return {"ok": True, "child_id": child.id, "task_status": task_status}

    def mcp_update_plan(self, requirement: Requirement, *, plan: str) -> dict[str, Any]:
        plan = plan or ""
        if len(plan) > self._PLAN_LIMIT:
            raise RequirementValidationError(f"plan 超长 (>{self._PLAN_LIMIT} 字符)")
        current = self.get(requirement.id)
        current.plan = plan
        current.touch()
        self._save(current)
        self._event(requirement.id, "plan_updated", {"chars": len(plan)})
        return {"ok": True, "chars": len(plan)}

    def mcp_finish_requirement(
        self, requirement: Requirement, *, summary: str, outcome: str = "review"
    ) -> dict[str, Any]:
        if outcome not in ("review", "failed"):
            raise RequirementValidationError("outcome 只能是 review 或 failed")
        current = self.get(requirement.id)
        if current.status in TERMINAL_REQUIREMENT_STATUSES:
            raise RequirementConflictError("需求已结束")
        current.summary = (summary or "")[:50_000]
        current.status = "review" if outcome == "review" else "failed"
        current.touch()
        self._save(current)
        self._event(
            requirement.id,
            "finish_requested",
            {"outcome": outcome, "summary": current.summary[:1000]},
        )
        return {"ok": True, "status": current.status}

    def mcp_watch_children(
        self, requirement: Requirement, child_ids: list[str] | None, timeout_seconds: int
    ) -> dict[str, Any]:
        if self._coordinator is None:
            raise RequirementError("需求协调器未初始化")
        if child_ids:
            for child_id in child_ids:
                self._child_or_raise(requirement, child_id)
            targets = child_ids
        else:
            targets = [child.id for child in self.list_children(requirement.id)]
        if len(targets) > 50:
            raise RequirementValidationError("一次最多监听 50 个子实例")
        return self._coordinator.watch(
            requirement.orchestrator_instance_id or "",
            requirement.id,
            targets,
            timeout_seconds=timeout_seconds,
        )

    # ------------------------------------------------------------- internals

    def launch_options_for(self, instance: Instance) -> dict[str, Any] | None:
        """ProcessManager 重启编排实例时解析启动参数 (轮换 token)."""
        if not instance.requirement_id:
            return None
        try:
            requirement = self.get(instance.requirement_id)
        except RequirementNotFoundError:
            return None
        return self._rotate_token(requirement)

    def _rotate_token(self, requirement: Requirement) -> dict[str, Any]:
        if not requirement.orchestrator_instance_id:
            raise RequirementConflictError("需求还没有编排实例")
        token = mcp_config.generate_token()
        path = mcp_config.write_config(
            self._mcp_config_dir,
            requirement.orchestrator_instance_id,
            url=self._mcp_url,
            token=token,
        )
        requirement.orchestrator_token_hash = mcp_config.hash_token(token)
        requirement.touch()
        self._save(requirement)
        return {
            "mcp_config": path,
            "strict_mcp_config": True,
            "append_system_prompt": prompt.system_prompt(requirement.workspace_path),
            "allowed_tools": mcp_config.client_tool_names(),
        }

    def _bind_children_parent(self, requirement: Requirement) -> None:
        if not requirement.orchestrator_instance_id:
            return
        for child in self.list_children(requirement.id):
            if child.parent_instance_id == requirement.orchestrator_instance_id:
                continue
            try:
                self._pm.registry.update(
                    child.id,
                    lambda inst: setattr(
                        inst,
                        "parent_instance_id",
                        requirement.orchestrator_instance_id,
                    ),
                )
            except Exception:
                logger.exception("bind child parent failed: %s", child.id)

    def _orchestrator(self, requirement: Requirement) -> Instance | None:
        if not requirement.orchestrator_instance_id:
            return None
        try:
            return self._pm.get_instance(requirement.orchestrator_instance_id)
        except InstanceNotFoundError:
            return None

    def _all_instances(self, requirement: Requirement) -> list[Instance]:
        orchestrator = self._orchestrator(requirement)
        return ([orchestrator] if orchestrator else []) + self.list_children(requirement.id)

    def _child_or_raise(self, requirement: Requirement, child_id: str) -> Instance:
        try:
            child = self._pm.get_instance(child_id)
        except InstanceNotFoundError as exc:
            raise RequirementNotFoundError(f"子实例不存在: {child_id}") from exc
        if (
            child.requirement_id != requirement.id
            or child.instance_role != "worker"
            or (child.parent_instance_id and child.parent_instance_id != requirement.orchestrator_instance_id)
        ):
            raise ChildOwnershipError("该子实例不属于当前需求")
        return child

    def _child_view(self, child: Instance) -> dict[str, Any]:
        last_result = self._messaging.last_result(child.id)
        return {
            "id": child.id,
            "name": child.name,
            "worker_role": child.worker_role,
            "status": child.status.value,
            "task_status": child.task_status,
            "task_brief": (child.task_brief or "")[:500],
            "project_path": child.project_path,
            "total_cost_usd": child.total_cost_usd,
            "num_turns": child.num_turns,
            "last_active_at": child.last_active_at.isoformat(),
            "last_result": _compact_result(last_result),
            "pending_approvals": len(self._messaging.pending_approvals(child.id)),
        }

    @staticmethod
    def _preview_repo_name(url: str) -> str:
        from ..utils.git_utils import repo_dir_name

        return repo_dir_name(url)

    def _clean_repos(self, repos: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cleaned: list[dict[str, Any]] = []
        for item in repos:
            url = str(item.get("url") or "").strip()
            if not url:
                raise RequirementValidationError("Git 仓库 URL 不能为空")
            branch = str(item.get("branch") or "").strip() or None
            cleaned.append({"url": url, "branch": branch})
        if not cleaned:
            raise RequirementValidationError("至少需要一个 Git 仓库")
        if len(cleaned) > 10:
            raise RequirementValidationError("一个需求最多配置 10 个 Git 仓库")
        return cleaned

    def _prepare_git_workspace(
        self, requirement_id: str, repos: list[dict[str, Any]]
    ) -> tuple[str, list[dict[str, Any]]]:
        """把多个 Git 仓库浅克隆到需求工作区的独立子目录.

        布局: <REPOS_DIR>/requirements/req-<shortid>/<repo-name>/
        任一仓库克隆失败 → 删除整个需求工作区并抛 422, 不留下半成品。
        """
        from ..utils.git_utils import clone_repo, repo_dir_name

        cleaned = self._clean_repos(repos)

        root = os.path.join(
            self._repos_dir,
            "requirements",
            f"req-{requirement_id[:8]}",
        )
        prepared: list[dict[str, Any]] = []
        try:
            # 重试/服务重启后可能残留半成品目录, 先清掉再克隆
            if os.path.isdir(root):
                _remove_tree(root)
            os.makedirs(root, exist_ok=False)
            used_names: set[str] = set()
            for item in cleaned:
                base = repo_dir_name(item["url"])
                name = base
                suffix = 2
                while name in used_names:
                    name = f"{base}-{suffix}"
                    suffix += 1
                used_names.add(name)
                dest = os.path.join(root, name)
                clone_repo(item["url"], item["branch"], dest=dest)
                prepared.append(
                    {
                        "url": item["url"],
                        "branch": item["branch"],
                        "name": name,
                        "path": os.path.abspath(dest),
                    }
                )
        except RequirementValidationError:
            _remove_tree(root)
            raise
        except Exception as exc:
            _remove_tree(root)
            raise RequirementValidationError(f"准备需求工作区失败: {exc}") from exc
        return os.path.abspath(root), prepared

    def _resolve_source(
        self, project_path: str | None, git_url: str | None, git_branch: str | None
    ) -> str:
        if git_url:
            from ..utils.git_utils import clone_repo

            try:
                return clone_repo(git_url, git_branch)
            except ValueError as exc:
                raise RequirementValidationError(str(exc)) from exc
        path = (project_path or "").strip()
        if not path or not os.path.isdir(path):
            raise RequirementValidationError(f"工作区路径不存在: {path}")
        return os.path.abspath(path)

    def _resolve_model(self, raw: str | None) -> str:
        try:
            return self._model_resolver(raw)
        except ValueError as exc:
            raise RequirementValidationError(str(exc)) from exc

    def _save(self, requirement: Requirement) -> None:
        self._store.upsert_requirement(requirement.to_dict())

    def _event(self, requirement_id: str, event_type: str, data: dict[str, Any]) -> None:
        try:
            self._store.append_requirement_event(
                requirement_id, event_type, data, to_iso(utc_now())
            )
        except Exception:
            logger.exception("append requirement event failed: %s %s", requirement_id, event_type)


def _remove_tree(path: str) -> None:
    """递归删除目录; Windows 下 .git 对象是只读的, 需要先补写权限."""
    def _on_error(func, target, _exc_info):  # type: ignore[no-untyped-def]
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except Exception:
            logger.warning("remove path failed: %s", target, exc_info=True)

    shutil.rmtree(path, onerror=_on_error)


def _repo_root(path: str) -> str:
    """解析 git 仓库根; 非 git 目录回退规范化绝对路径."""
    try:
        proc = subprocess.run(
            ["git", "-C", path, "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=5,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return os.path.normcase(os.path.abspath(proc.stdout.strip()))
    except (OSError, subprocess.TimeoutExpired):
        pass
    return os.path.normcase(os.path.abspath(path))


def _git_summary(path: str) -> dict[str, Any]:
    """子实例工作区的轻量 git 状态 (失败/非 git 返回空)."""
    result: dict[str, Any] = {"status": "", "diff_stat": ""}
    try:
        status = subprocess.run(
            ["git", "-C", path, "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=5,
            encoding="utf-8",
            errors="replace",
        )
        if status.returncode == 0:
            result["status"] = status.stdout[:4000]
        stat = subprocess.run(
            ["git", "-C", path, "diff", "--stat"],
            capture_output=True,
            text=True,
            timeout=5,
            encoding="utf-8",
            errors="replace",
        )
        if stat.returncode == 0:
            result["diff_stat"] = stat.stdout[-4000:]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return result


def _compact_result(result: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(result, dict):
        return None
    return {
        key: result.get(key)
        for key in ("subtype", "total_cost_usd", "num_turns")
        if result.get(key) is not None
    }
