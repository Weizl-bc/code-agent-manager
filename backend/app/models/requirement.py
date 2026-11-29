"""Requirement data model — 需求是一等实体, 编排实例只是它的主实例."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

#: 需求生命周期状态
REQUIREMENT_STATUSES = frozenset(
    {"draft", "planning", "running", "review", "completed", "failed", "cancelled"}
)
#: 需求终态 (不可再派活)
TERMINAL_REQUIREMENT_STATUSES = frozenset({"completed", "cancelled"})
#: 可以继续派活/恢复的状态
ACTIVE_REQUIREMENT_STATUSES = frozenset({"draft", "planning", "running", "review"})

#: 子实例任务状态 (与 instances.task_status 对齐)
WORKER_TASK_STATUSES = frozenset(
    {"none", "pending", "assigned", "done", "failed", "cancelled"}
)
ASSIGNABLE_TASK_STATUSES = frozenset({"assigned", "done", "failed", "cancelled"})


def _parse_repos(value: Any) -> list[dict[str, Any]]:
    """归一化 Git 仓库清单: [{url, branch, name, path}]."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return []
    if not isinstance(value, list):
        return []
    repos: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        repos.append(
            {
                "url": url,
                "branch": (str(item.get("branch")).strip() or None)
                if item.get("branch") is not None
                else None,
                "name": str(item.get("name") or "").strip() or None,
                "path": str(item.get("path") or "").strip() or None,
            }
        )
    return repos


def _parse_skills(value: Any) -> list[str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return []
    if not isinstance(value, list):
        return []
    return [str(item) for item in value]


def _as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


class Requirement:
    """一条需求: 描述、状态、工作区、默认运行参数与编排实例 id."""

    def __init__(
        self,
        title: str,
        description: str = "",
        *,
        id: str | None = None,
        status: str = "draft",
        workspace_path: str = "",
        git_url: str | None = None,
        git_branch: str | None = None,
        git_repos: list[dict[str, Any]] | None = None,
        orchestrator_instance_id: str | None = None,
        plan: str = "",
        summary: str = "",
        default_provider_id: str | None = None,
        default_model: str | None = None,
        default_permission_mode: str = "default",
        default_skills: list[str] | None = None,
        allow_orchestrator_create_children: bool = False,
        max_children: int = 8,
        orchestrator_token_hash: str | None = None,
        provisioning: bool = False,
        provision_error: str | None = None,
        brief_sent_at: datetime | None = None,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
        completed_at: datetime | None = None,
    ) -> None:
        if status not in REQUIREMENT_STATUSES:
            raise ValueError(f"非法需求状态: {status}")
        self.id = id or str(uuid.uuid4())
        self.title = title
        self.description = description
        self.status = status
        self.workspace_path = workspace_path
        self.git_url = git_url
        self.git_branch = git_branch
        #: 需求工作区内的多个 Git 仓库 (每个克隆到 workspace_path 下独立子目录)
        self.git_repos = _parse_repos(git_repos)
        self.orchestrator_instance_id = orchestrator_instance_id
        self.plan = plan
        self.summary = summary
        self.default_provider_id = default_provider_id
        self.default_model = default_model
        self.default_permission_mode = default_permission_mode
        self.default_skills = _parse_skills(default_skills)
        self.allow_orchestrator_create_children = bool(allow_orchestrator_create_children)
        self.max_children = int(max_children)
        self.orchestrator_token_hash = orchestrator_token_hash
        #: 后台正在克隆 Git 工作区 (此时 workspace_path 可能为空)
        self.provisioning = bool(provisioning)
        #: 后台准备工作区失败原因
        self.provision_error = provision_error
        now = datetime.now(timezone.utc)
        self.created_at = _as_datetime(created_at) or now
        self.updated_at = _as_datetime(updated_at) or self.created_at
        self.completed_at = _as_datetime(completed_at)
        self.brief_sent_at = _as_datetime(brief_sent_at)

    def touch(self) -> None:
        self.updated_at = datetime.now(timezone.utc)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "status": self.status,
            "workspace_path": self.workspace_path,
            "git_url": self.git_url,
            "git_branch": self.git_branch,
            "git_repos": [dict(repo) for repo in self.git_repos],
            "orchestrator_instance_id": self.orchestrator_instance_id,
            "plan": self.plan,
            "summary": self.summary,
            "default_provider_id": self.default_provider_id,
            "default_model": self.default_model,
            "default_permission_mode": self.default_permission_mode,
            "default_skills": list(self.default_skills),
            "allow_orchestrator_create_children": self.allow_orchestrator_create_children,
            "max_children": self.max_children,
            "orchestrator_token_hash": self.orchestrator_token_hash,
            "provisioning": self.provisioning,
            "provision_error": self.provision_error,
            "brief_sent_at": self.brief_sent_at.isoformat() if self.brief_sent_at else None,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Requirement":
        return cls(
            id=data.get("id"),
            title=data["title"],
            description=data.get("description") or "",
            status=data.get("status") or "draft",
            workspace_path=data.get("workspace_path") or "",
            git_url=data.get("git_url"),
            git_branch=data.get("git_branch"),
            git_repos=data.get("git_repos"),
            orchestrator_instance_id=data.get("orchestrator_instance_id"),
            plan=data.get("plan") or "",
            summary=data.get("summary") or "",
            default_provider_id=data.get("default_provider_id"),
            default_model=data.get("default_model"),
            default_permission_mode=data.get("default_permission_mode") or "default",
            default_skills=data.get("default_skills"),
            allow_orchestrator_create_children=bool(
                data.get("allow_orchestrator_create_children") or False
            ),
            max_children=int(data.get("max_children") or 8),
            orchestrator_token_hash=data.get("orchestrator_token_hash"),
            provisioning=bool(data.get("provisioning") or False),
            provision_error=data.get("provision_error"),
            brief_sent_at=data.get("brief_sent_at"),
            created_at=data.get("created_at"),
            updated_at=data.get("updated_at"),
            completed_at=data.get("completed_at"),
        )
