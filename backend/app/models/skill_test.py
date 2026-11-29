"""SkillTestRun 数据模型 — 一次 skill 测试运行是一等实体.

每次运行绑定一个独立 Claude Code 实例与独立工作区 (skill 全文拷贝到工作区的
.claude/skills/<slug>/), 运行结束实例停止但记录与对话历史保留, 供页面回看与判定。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

#: 运行生命周期状态
SKILL_TEST_STATUSES = frozenset(
    {"preparing", "running", "succeeded", "failed", "timeout", "stopped"}
)
#: 终态 (不再变化)
TERMINAL_SKILL_TEST_STATUSES = frozenset(
    {"succeeded", "failed", "timeout", "stopped"}
)
#: 人工判定取值
SKILL_TEST_VERDICTS = frozenset({"pending", "pass", "fail"})
#: skill 来源
SKILL_SOURCES = frozenset({"library", "inline"})


def _parse_params(value: Any) -> dict[str, str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return {}
    if not isinstance(value, dict):
        return {}
    return {str(k): str(v) for k, v in value.items()}


def _parse_warnings(value: Any) -> list[str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return []
    if not isinstance(value, list):
        return []
    return [str(item) for item in value]


def _parse_evidence(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return {}
    return value if isinstance(value, dict) else {}


def _as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


class SkillTestRun:
    """一次 skill 测试: skill 快照、入参/模板、运行实例、证据与人工判定."""

    def __init__(
        self,
        name: str,
        skill_slug: str,
        skill_text: str,
        *,
        id: str | None = None,
        skill_name: str = "",
        skill_description: str = "",
        skill_source: str = "inline",
        params: dict[str, str] | None = None,
        template: str = "",
        rendered_prompt: str = "",
        instance_id: str | None = None,
        workspace_path: str = "",
        status: str = "preparing",
        error: str | None = None,
        warnings: list[str] | None = None,
        evidence: dict[str, Any] | None = None,
        verdict: str = "pending",
        verdict_note: str = "",
        cost_usd: float = 0.0,
        num_turns: int = 0,
        provider_id: str | None = None,
        model: str | None = None,
        context_window: int | None = None,
        created_at: datetime | None = None,
        started_at: datetime | None = None,
        finished_at: datetime | None = None,
        iteration_id: str | None = None,
        version_id: str | None = None,
        test_set_id: str | None = None,
        case_id: str | None = None,
        batch_id: str | None = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cache_read_tokens: int = 0,
        cache_creation_tokens: int = 0,
        duration_ms: int = 0,
        final_output: str = "",
        score: float | None = None,
        score_reason: str = "",
        scored_by: str | None = None,
        judge_error: str | None = None,
        judged_at: datetime | None = None,
    ) -> None:
        if status not in SKILL_TEST_STATUSES:
            raise ValueError(f"非法 skill 测试状态: {status}")
        if verdict not in SKILL_TEST_VERDICTS:
            raise ValueError(f"非法判定: {verdict}")
        if skill_source not in SKILL_SOURCES:
            raise ValueError(f"非法 skill 来源: {skill_source}")
        self.id = id or str(uuid.uuid4())
        self.name = name
        self.skill_slug = skill_slug
        self.skill_name = skill_name or skill_slug
        self.skill_description = skill_description
        self.skill_source = skill_source
        self.skill_text = skill_text
        self.params = _parse_params(params)
        self.template = template
        self.rendered_prompt = rendered_prompt
        self.instance_id = instance_id
        self.workspace_path = workspace_path
        self.status = status
        self.error = error
        self.warnings = _parse_warnings(warnings)
        self.evidence = _parse_evidence(evidence)
        self.verdict = verdict
        self.verdict_note = verdict_note
        self.cost_usd = float(cost_usd or 0.0)
        self.num_turns = int(num_turns or 0)
        self.provider_id = provider_id
        self.model = model
        self.context_window = int(context_window) if context_window else None
        now = datetime.now(timezone.utc)
        self.created_at = _as_datetime(created_at) or now
        self.started_at = _as_datetime(started_at)
        self.finished_at = _as_datetime(finished_at)
        self.iteration_id = iteration_id
        self.version_id = version_id
        self.test_set_id = test_set_id
        self.case_id = case_id
        self.batch_id = batch_id
        self.input_tokens = int(input_tokens or 0)
        self.output_tokens = int(output_tokens or 0)
        self.cache_read_tokens = int(cache_read_tokens or 0)
        self.cache_creation_tokens = int(cache_creation_tokens or 0)
        self.duration_ms = int(duration_ms or 0)
        self.final_output = final_output or ""
        self.score = float(score) if score is not None else None
        self.score_reason = score_reason or ""
        self.scored_by = scored_by
        self.judge_error = judge_error
        self.judged_at = _as_datetime(judged_at)

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL_SKILL_TEST_STATUSES

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "skill_slug": self.skill_slug,
            "skill_name": self.skill_name,
            "skill_description": self.skill_description,
            "skill_source": self.skill_source,
            "skill_text": self.skill_text,
            "params": dict(self.params),
            "template": self.template,
            "rendered_prompt": self.rendered_prompt,
            "instance_id": self.instance_id,
            "workspace_path": self.workspace_path,
            "status": self.status,
            "error": self.error,
            "warnings": list(self.warnings),
            "evidence": dict(self.evidence),
            "verdict": self.verdict,
            "verdict_note": self.verdict_note,
            "cost_usd": self.cost_usd,
            "num_turns": self.num_turns,
            "provider_id": self.provider_id,
            "model": self.model,
            "context_window": self.context_window,
            "created_at": self.created_at.isoformat(),
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "iteration_id": self.iteration_id,
            "version_id": self.version_id,
            "test_set_id": self.test_set_id,
            "case_id": self.case_id,
            "batch_id": self.batch_id,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_creation_tokens": self.cache_creation_tokens,
            "duration_ms": self.duration_ms,
            "final_output": self.final_output,
            "score": self.score,
            "score_reason": self.score_reason,
            "scored_by": self.scored_by,
            "judge_error": self.judge_error,
            "judged_at": self.judged_at.isoformat() if self.judged_at else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SkillTestRun":
        return cls(
            id=data.get("id"),
            name=data["name"],
            skill_slug=data["skill_slug"],
            skill_text=data.get("skill_text") or "",
            skill_name=data.get("skill_name") or "",
            skill_description=data.get("skill_description") or "",
            skill_source=data.get("skill_source") or "inline",
            params=data.get("params"),
            template=data.get("template") or "",
            rendered_prompt=data.get("rendered_prompt") or "",
            instance_id=data.get("instance_id"),
            workspace_path=data.get("workspace_path") or "",
            status=data.get("status") or "preparing",
            error=data.get("error"),
            warnings=data.get("warnings"),
            evidence=data.get("evidence"),
            verdict=data.get("verdict") or "pending",
            verdict_note=data.get("verdict_note") or "",
            cost_usd=data.get("cost_usd") or 0.0,
            num_turns=data.get("num_turns") or 0,
            provider_id=data.get("provider_id"),
            model=data.get("model"),
            context_window=data.get("context_window"),
            created_at=data.get("created_at"),
            started_at=data.get("started_at"),
            finished_at=data.get("finished_at"),
            iteration_id=data.get("iteration_id"),
            version_id=data.get("version_id"),
            test_set_id=data.get("test_set_id"),
            case_id=data.get("case_id"),
            batch_id=data.get("batch_id"),
            input_tokens=data.get("input_tokens") or 0,
            output_tokens=data.get("output_tokens") or 0,
            cache_read_tokens=data.get("cache_read_tokens") or 0,
            cache_creation_tokens=data.get("cache_creation_tokens") or 0,
            duration_ms=data.get("duration_ms") or 0,
            final_output=data.get("final_output") or "",
            score=data.get("score"),
            score_reason=data.get("score_reason") or "",
            scored_by=data.get("scored_by"),
            judge_error=data.get("judge_error"),
            judged_at=data.get("judged_at"),
        )