"""Skill 迭代测试数据模型 — 迭代任务 / 版本 / 测试集 / 用例 / 批次.

迭代任务持有一个固定入参 schema (param_keys, 创建后键名/数量不可变, 仅取值可变),
skill 按版本 (仅 SKILL.md 文本快照) 演进; 测试集管理多用例取值; 一次"版本×测试集"
批量运行产生一个批次与若干 SkillTestRun (复用既有运行引擎)。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

SKILL_ITERATION_STATUSES = frozenset(
    {"preparing", "running", "succeeded", "failed", "stopped"}
)
TERMINAL_BATCH_STATUSES = frozenset({"succeeded", "failed", "stopped"})


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _parse_str_list(value: Any) -> list[str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return []
    if not isinstance(value, list):
        return []
    return [str(item) for item in value]


def _parse_params(value: Any) -> dict[str, str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return {}
    if not isinstance(value, dict):
        return {}
    return {str(k): str(v) for k, v in value.items()}


def _parse_case_snapshots(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return []
    if not isinstance(value, list):
        return []
    out: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        case_id = str(item.get("case_id") or "")
        if not case_id:
            continue
        out.append(
            {
                "case_id": case_id,
                "name": str(item.get("name") or ""),
                "params": _parse_params(item.get("params")),
                "expected": str(item.get("expected") or ""),
            }
        )
    return out


class SkillIteration:
    """一个 skill 迭代任务: 固定入参 schema + 模板 + 评判设置."""

    def __init__(
        self,
        name: str,
        *,
        id: str | None = None,
        slug: str = "",
        description: str = "",
        param_keys: list[str] | None = None,
        template: str = "",
        skill_source: str = "inline",
        default_provider_id: str | None = None,
        default_model: str | None = None,
        timeout_seconds: int = 600,
        context_window: int | None = None,
        judge_enabled: bool = True,
        judge_provider_id: str | None = None,
        judge_model: str | None = None,
        judge_rubric: str = "",
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
    ) -> None:
        self.id = id or str(uuid.uuid4())
        self.name = name
        self.slug = slug
        self.description = description
        self.param_keys = _parse_str_list(param_keys)
        self.template = template
        self.skill_source = skill_source
        self.default_provider_id = default_provider_id
        self.default_model = default_model
        self.timeout_seconds = int(timeout_seconds or 600)
        self.context_window = int(context_window) if context_window else None
        self.judge_enabled = bool(judge_enabled)
        self.judge_provider_id = judge_provider_id
        self.judge_model = judge_model
        self.judge_rubric = judge_rubric
        now = _now()
        self.created_at = _as_datetime(created_at) or now
        self.updated_at = _as_datetime(updated_at) or now

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "slug": self.slug,
            "description": self.description,
            "param_keys": list(self.param_keys),
            "template": self.template,
            "skill_source": self.skill_source,
            "default_provider_id": self.default_provider_id,
            "default_model": self.default_model,
            "timeout_seconds": self.timeout_seconds,
            "context_window": self.context_window,
            "judge_enabled": self.judge_enabled,
            "judge_provider_id": self.judge_provider_id,
            "judge_model": self.judge_model,
            "judge_rubric": self.judge_rubric,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SkillIteration":
        return cls(
            id=data.get("id"),
            name=data["name"],
            slug=data.get("slug") or "",
            description=data.get("description") or "",
            param_keys=data.get("param_keys"),
            template=data.get("template") or "",
            skill_source=data.get("skill_source") or "inline",
            default_provider_id=data.get("default_provider_id"),
            default_model=data.get("default_model"),
            timeout_seconds=data.get("timeout_seconds") or 600,
            context_window=data.get("context_window"),
            judge_enabled=data.get("judge_enabled", True),
            judge_provider_id=data.get("judge_provider_id"),
            judge_model=data.get("judge_model"),
            judge_rubric=data.get("judge_rubric") or "",
            created_at=data.get("created_at"),
            updated_at=data.get("updated_at"),
        )


class SkillVersion:
    """迭代内一个 skill 版本 (SKILL.md 文本快照)."""

    def __init__(
        self,
        iteration_id: str,
        version: int,
        skill_text: str,
        *,
        id: str | None = None,
        skill_name: str = "",
        skill_slug: str = "",
        change_note: str = "",
        created_at: datetime | None = None,
    ) -> None:
        self.id = id or str(uuid.uuid4())
        self.iteration_id = iteration_id
        self.version = int(version)
        self.skill_text = skill_text
        self.skill_name = skill_name
        self.skill_slug = skill_slug
        self.change_note = change_note
        self.created_at = _as_datetime(created_at) or _now()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "iteration_id": self.iteration_id,
            "version": self.version,
            "skill_text": self.skill_text,
            "skill_name": self.skill_name,
            "skill_slug": self.skill_slug,
            "change_note": self.change_note,
            "created_at": self.created_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SkillVersion":
        return cls(
            id=data.get("id"),
            iteration_id=data["iteration_id"],
            version=data.get("version") or 1,
            skill_text=data.get("skill_text") or "",
            skill_name=data.get("skill_name") or "",
            skill_slug=data.get("skill_slug") or "",
            change_note=data.get("change_note") or "",
            created_at=data.get("created_at"),
        )


class SkillTestSet:
    """一个测试集 (命名用例集合)."""

    def __init__(
        self,
        iteration_id: str,
        name: str,
        *,
        id: str | None = None,
        description: str = "",
        created_at: datetime | None = None,
    ) -> None:
        self.id = id or str(uuid.uuid4())
        self.iteration_id = iteration_id
        self.name = name
        self.description = description
        self.created_at = _as_datetime(created_at) or _now()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "iteration_id": self.iteration_id,
            "name": self.name,
            "description": self.description,
            "created_at": self.created_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SkillTestSet":
        return cls(
            id=data.get("id"),
            iteration_id=data["iteration_id"],
            name=data["name"],
            description=data.get("description") or "",
            created_at=data.get("created_at"),
        )


class SkillTestCase:
    """测试集内一个用例: 固定键的取值 + 期望输出 (引导评委)."""

    def __init__(
        self,
        test_set_id: str,
        *,
        id: str | None = None,
        name: str = "",
        params: dict[str, str] | None = None,
        expected: str = "",
        sort_order: int = 0,
        created_at: datetime | None = None,
    ) -> None:
        self.id = id or str(uuid.uuid4())
        self.test_set_id = test_set_id
        self.name = name
        self.params = _parse_params(params)
        self.expected = expected
        self.sort_order = int(sort_order or 0)
        self.created_at = _as_datetime(created_at) or _now()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "test_set_id": self.test_set_id,
            "name": self.name,
            "params": dict(self.params),
            "expected": self.expected,
            "sort_order": self.sort_order,
            "created_at": self.created_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SkillTestCase":
        return cls(
            id=data.get("id"),
            test_set_id=data["test_set_id"],
            name=data.get("name") or "",
            params=data.get("params"),
            expected=data.get("expected") or "",
            sort_order=data.get("sort_order") or 0,
            created_at=data.get("created_at"),
        )


class SkillTestBatch:
    """一次"版本×测试集"批量运行: 串行执行若干用例运行."""

    def __init__(
        self,
        iteration_id: str,
        version_id: str,
        test_set_id: str,
        *,
        id: str | None = None,
        case_ids: list[str] | None = None,
        case_snapshots: list[dict[str, Any]] | None = None,
        status: str = "preparing",
        total_cases: int = 0,
        finished_cases: int = 0,
        provider_id: str | None = None,
        model: str | None = None,
        context_window: int | None = None,
        timeout_seconds: int = 600,
        error: str | None = None,
        created_at: datetime | None = None,
        started_at: datetime | None = None,
        finished_at: datetime | None = None,
    ) -> None:
        if status not in SKILL_ITERATION_STATUSES:
            raise ValueError(f"非法批次状态: {status}")
        self.id = id or str(uuid.uuid4())
        self.iteration_id = iteration_id
        self.version_id = version_id
        self.test_set_id = test_set_id
        self.case_snapshots = _parse_case_snapshots(case_snapshots)
        self.case_ids = _parse_str_list(case_ids) or [
            s["case_id"] for s in self.case_snapshots
        ]
        self.status = status
        self.total_cases = int(total_cases or 0)
        self.finished_cases = int(finished_cases or 0)
        self.provider_id = provider_id
        self.model = model
        self.context_window = int(context_window) if context_window else None
        self.timeout_seconds = int(timeout_seconds or 600)
        self.error = error
        now = _now()
        self.created_at = _as_datetime(created_at) or now
        self.started_at = _as_datetime(started_at)
        self.finished_at = _as_datetime(finished_at)

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL_BATCH_STATUSES

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "iteration_id": self.iteration_id,
            "version_id": self.version_id,
            "test_set_id": self.test_set_id,
            "case_ids": list(self.case_ids),
            "case_snapshots": [
                {**snap, "params": dict(snap["params"])} for snap in self.case_snapshots
            ],
            "status": self.status,
            "total_cases": self.total_cases,
            "finished_cases": self.finished_cases,
            "provider_id": self.provider_id,
            "model": self.model,
            "context_window": self.context_window,
            "timeout_seconds": self.timeout_seconds,
            "error": self.error,
            "created_at": self.created_at.isoformat(),
            "started_at": _iso(self.started_at),
            "finished_at": _iso(self.finished_at),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SkillTestBatch":
        return cls(
            id=data.get("id"),
            iteration_id=data["iteration_id"],
            version_id=data["version_id"],
            test_set_id=data["test_set_id"],
            case_ids=data.get("case_ids"),
            case_snapshots=data.get("case_snapshots"),
            status=data.get("status") or "preparing",
            total_cases=data.get("total_cases") or 0,
            finished_cases=data.get("finished_cases") or 0,
            provider_id=data.get("provider_id"),
            model=data.get("model"),
            context_window=data.get("context_window"),
            timeout_seconds=data.get("timeout_seconds") or 600,
            error=data.get("error"),
            created_at=data.get("created_at"),
            started_at=data.get("started_at"),
            finished_at=data.get("finished_at"),
        )


class SkillVersionFile:
    """版本技能包内的一个附加文件 (scripts/reference 等); 内容存磁盘, 本模型是清单条目."""

    def __init__(
        self,
        version_id: str,
        path: str,
        *,
        id: str | None = None,
        size: int = 0,
        encoding: str = "text",
        created_at: datetime | None = None,
    ) -> None:
        self.id = id or str(uuid.uuid4())
        self.version_id = version_id
        self.path = path
        self.size = int(size or 0)
        self.encoding = encoding or "text"
        self.created_at = _as_datetime(created_at) or _now()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "version_id": self.version_id,
            "path": self.path,
            "size": self.size,
            "encoding": self.encoding,
            "created_at": self.created_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SkillVersionFile":
        return cls(
            id=data.get("id"),
            version_id=data["version_id"],
            path=data["path"],
            size=data.get("size") or 0,
            encoding=data.get("encoding") or "text",
            created_at=data.get("created_at"),
        )