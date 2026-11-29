"""子 agent 任务事件归一化 — 描述 NDJSON 协议里的 task_* 系统事件.

CLI 在派生子 agent (local_agent / background 任务) 时会流式下发四类 system 事件:

    task_started      → 任务建档 (task_id/tool_use_id/类型/深度/描述)
    task_progress     → 执行中进度 (last_tool_name + usage)
    task_updated      → 状态变更 (patch.status)
    task_notification → 终态通知 (summary/output_file + usage)

另有两处兜底信息来源:
    · user 消息顶层 tool_use_result (Agent 工具的最终回执, 含 agentId/tokens/时长)
    · 每轮 result 的 subagent_stats (轮次级聚合)

本模块只负责"结构知识"(事件集合/终态集合/归一化), 无副作用;
解析写入由 dispatcher + global_state 完成。
"""

from __future__ import annotations

from typing import Any

# 归我们管理的 system 事件 subtype
TASK_SUBTYPES = frozenset({"task_started", "task_progress", "task_updated", "task_notification"})

# 终态: 前端据此判定"还在跑" (running/pending 视为活跃)
TERMINAL_TASK_STATUSES = frozenset({"completed", "failed", "killed", "refused", "cancelled", "skipped"})

# tool_use_result / subagent_stats 里的状态 → 统一任务状态
_STATUS_FIXUP = {
    "completed": "completed",
    "success": "completed",
    "failed": "failed",
    "cancelled": "failed",
    "killed": "killed",
    "aborted": "killed",
    "refused": "refused",
    "skipped": "refused",
}


TASK_STARTED_FIELDS = (
    "tool_use_id",
    "subagent_type",
    "task_type",
    "description",
    "is_backgrounded",
    "spawn_depth",
)
"""task_started 里投影进任务记录的字段 (prompt 单独透传, 避免过大)."""


def is_terminal(status: str | None) -> bool:
    """给定的任务状态字符串是否为终态."""
    return status in TERMINAL_TASK_STATUSES


def normalize_task_status(status: str | None) -> str:
    """把协议各种状态表述归一到任务状态的受控词表, 未知值原样返回."""
    if not status:
        return "running"
    return _STATUS_FIXUP.get(status, status)


def task_fields_from_started(data: dict[str, Any]) -> dict[str, Any]:
    """task_started → 建档字段 (status=running)."""
    fields: dict[str, Any] = {"status": "running"}
    for key in TASK_STARTED_FIELDS:
        value = data.get(key)
        if value is not None:
            fields[key] = value
    prompt = data.get("prompt")
    if isinstance(prompt, str) and prompt.strip():
        fields["prompt"] = prompt
    return fields


def task_fields_from_progress(data: dict[str, Any]) -> dict[str, Any]:
    """task_progress → {status, current_tool} + usage 投影."""
    fields: dict[str, Any] = {
        "status": normalize_task_status(data.get("status")),
        "current_tool": data.get("last_tool_name"),
    }
    fields.update(_usage_fields(data.get("usage")))
    return fields


def task_fields_from_updated(data: dict[str, Any]) -> dict[str, Any]:
    """task_updated → patch 里的终态投影 (patch.status / patch.end_time)."""
    patch = data.get("patch")
    if not isinstance(patch, dict):
        return {}
    status = normalize_task_status(patch.get("status"))
    fields: dict[str, Any] = {"status": status}
    end_time_ms = patch.get("end_time") or data.get("end_time")
    if end_time_ms:
        fields["completed_at"] = end_time_ms
    return fields


def task_fields_from_notification(data: dict[str, Any]) -> dict[str, Any]:
    """task_notification → 终态 + 摘要/输出文件 + usage."""
    fields: dict[str, Any] = {"status": normalize_task_status(data.get("status"))}
    for key in ("summary", "output_file"):
        value = data.get(key)
        if value is not None:
            fields[key] = value
    fields.update(_usage_fields(data.get("usage")))
    return fields


def task_fields_from_tool_result(result: dict[str, Any]) -> dict[str, Any]:
    """Agent 工具最终回执 tool_use_result → 终态 + 聚合用量.

    ``status`` 缺失时默认 ``completed``: 回执到达本身代表该次 agent 执行已
    产生结果 (前台 local_agent 另有 task_notification 携带真正终态, 缺省只
    发生在代理链路不补 status 的兜底场景), 避免任务永远停在 running.
    """
    status = result.get("status") or "completed"
    fields: dict[str, Any] = {"status": normalize_task_status(status)}
    if result.get("is_error"):
        fields["status"] = "failed"
    if result.get("error"):
        fields["error"] = str(result["error"])
    if result.get("totalDurationMs") is not None:
        fields["duration_ms"] = int(result["totalDurationMs"])
    if result.get("totalTokens") is not None:
        fields["total_tokens"] = int(result["totalTokens"])
    if result.get("totalToolUseCount") is not None:
        fields["tool_uses"] = int(result["totalToolUseCount"])
    if result.get("agentType"):
        fields["subagent_type"] = result["agentType"]
    return fields


def _usage_fields(usage: Any) -> dict[str, Any]:
    """usage → {duration_ms, total_tokens, tool_uses} (缺省跳过)."""
    if not isinstance(usage, dict):
        return {}
    out: dict[str, Any] = {}
    if usage.get("duration_ms") is not None:
        out["duration_ms"] = int(usage["duration_ms"])
    if usage.get("total_tokens") is not None:
        out["total_tokens"] = int(usage["total_tokens"])
    if usage.get("tool_uses") is not None:
        out["tool_uses"] = int(usage["tool_uses"])
    return out