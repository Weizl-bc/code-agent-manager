"""Instance data model — represents a single Claude CLI process."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from .instance_status import InstanceStatus


def _parse_skills(value: Any) -> list[str]:
    """把 skills 归一成 slug 列表.

    DB 里存的是 JSON 文本 (与其余 JSON 列一致), API/内存里是列表; 两条来源都会
    经 from_dict, 故两种形态都接受。非法/空值回退空挂载 —— 挂载集坏掉不该让
    实例读不出来。
    """
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return []
    if not isinstance(value, list):
        return []
    return [str(s) for s in value]


class Instance:
    """A Claude CLI instance managed by the process manager."""

    def __init__(
        self,
        name: str,
        project_path: str,
        permission_mode: str = "default",
        *,
        id: str | None = None,
        status: InstanceStatus | str = InstanceStatus.IDLE,
        pid: int | None = None,
        session_id: str | None = None,
        model: str | None = None,
        total_cost_usd: float = 0.0,
        session_cost_usd: float = 0.0,
        num_turns: int = 0,
        created_at: datetime | None = None,
        last_active_at: datetime | None = None,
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
        start_error: str | None = None,
    ) -> None:
        self.id = id or str(uuid.uuid4())
        self.name = name
        self.project_path = project_path
        self.permission_mode = permission_mode
        self.status = InstanceStatus.from_string(status) if isinstance(status, str) else status
        self.pid = pid
        self.session_id = session_id
        self.model = model
        self.total_cost_usd = total_cost_usd
        #: CLI 上次 result 报出的会话内累计费用, 仅作增量基准 (见 apply_turn_result)
        self.session_cost_usd = session_cost_usd
        self.num_turns = num_turns
        self.created_at = created_at or datetime.now(timezone.utc)
        self.last_active_at = last_active_at or self.created_at
        #: 挂载的 skill slug 列表 (真源在 CAM_CONFIG_DIR/skills/, 这里只存引用)
        self.skills: list[str] = _parse_skills(skills)
        #: 项目来源 —— 从 git 克隆而来时记录 URL/分支; None 表示 project_path 是本地已有目录
        self.git_url = git_url
        self.git_branch = git_branch
        #: 启动所用 Provider id (config/providers.json); None = 未配置, 沿用进程环境
        self.provider_id = provider_id
        # ---- 需求编排 (requirements-orchestration) ----
        #: 归属需求; None = 独立实例
        self.requirement_id = requirement_id
        #: worker 的父编排实例; orchestrator/standalone 为 None
        self.parent_instance_id = parent_instance_id
        #: standalone | orchestrator | worker
        self.instance_role = instance_role or "standalone"
        #: worker 的角色 (frontend/backend/test/...)
        self.worker_role = worker_role
        #: worker 任务状态: none/pending/assigned/done/failed/cancelled
        self.task_status = task_status or "none"
        #: 最近一次派给该 worker 的任务正文 (截断存储)
        self.task_brief = task_brief
        #: 后台创建 (克隆/启动) 失败原因; 成功启动后清空
        self.start_error = start_error

    def touch(self) -> None:
        """Update last_active_at to now."""
        self.last_active_at = datetime.now(timezone.utc)

    def apply_turn_result(self, *, total_cost_usd: float, num_turns: int) -> None:
        """把一条 result 帧的用量落进实例累计值.

        协议里两个量的口径相反: ``total_cost_usd`` 是**会话内累计**(单会话单调增,
        新会话归零重来), ``num_turns`` 是**本轮**的。所以费用取增量、轮次直接加。
        增量靠与上次会话值比大小来判定: 变小即新会话, 全额计入。

        报出值 <= 0 时只累加轮次、不动基准 —— 分不清"provider 不计费"和"这帧没带
        费用", 而把基准清零会让下一条帧的整段会话费用被重复计入。
        """
        self.num_turns += max(0, int(num_turns or 0))
        reported = float(total_cost_usd or 0.0)
        if reported <= 0:
            return
        previous = self.session_cost_usd
        delta = reported - previous if reported >= previous else reported
        self.total_cost_usd = round(self.total_cost_usd + delta, 6)
        self.session_cost_usd = reported

    def to_dict(self) -> dict[str, Any]:
        """Serialize to dictionary for API responses and persistence."""
        return {
            "id": self.id,
            "name": self.name,
            "project_path": self.project_path,
            "permission_mode": self.permission_mode,
            "status": self.status.value,
            "pid": self.pid,
            "session_id": self.session_id,
            "model": self.model,
            "total_cost_usd": self.total_cost_usd,
            "session_cost_usd": self.session_cost_usd,
            "num_turns": self.num_turns,
            "created_at": self.created_at.isoformat(),
            "last_active_at": self.last_active_at.isoformat(),
            "skills": list(self.skills),
            "git_url": self.git_url,
            "git_branch": self.git_branch,
            "provider_id": self.provider_id,
            "requirement_id": self.requirement_id,
            "parent_instance_id": self.parent_instance_id,
            "instance_role": self.instance_role,
            "worker_role": self.worker_role,
            "task_status": self.task_status,
            "task_brief": self.task_brief,
            "start_error": self.start_error,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Instance":
        """Reconstruct an Instance from a dictionary."""
        return cls(
            id=data.get("id"),
            name=data["name"],
            project_path=data["project_path"],
            permission_mode=data.get("permission_mode", "default"),
            status=InstanceStatus.from_string(data["status"]) if "status" in data else InstanceStatus.IDLE,
            pid=data.get("pid"),
            session_id=data.get("session_id"),
            model=data.get("model"),
            total_cost_usd=data.get("total_cost_usd", 0.0),
            session_cost_usd=data.get("session_cost_usd", 0.0),
            num_turns=data.get("num_turns", 0),
            created_at=datetime.fromisoformat(data["created_at"]) if data.get("created_at") else None,
            last_active_at=datetime.fromisoformat(data["last_active_at"]) if data.get("last_active_at") else None,
            skills=data.get("skills"),
            git_url=data.get("git_url"),
            git_branch=data.get("git_branch"),
            provider_id=data.get("provider_id"),
            requirement_id=data.get("requirement_id"),
            parent_instance_id=data.get("parent_instance_id"),
            instance_role=data.get("instance_role") or "standalone",
            worker_role=data.get("worker_role"),
            task_status=data.get("task_status") or "none",
            task_brief=data.get("task_brief"),
            start_error=data.get("start_error"),
        )
