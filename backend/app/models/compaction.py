"""上下文压缩协议投影 — compact_boundary / status / isCompactSummary.

协议事实 (Claude CLI v2.1.x stream-json):
    · 开始: {"type":"system","subtype":"status","status":"compacting"} (约 30s 复报)
    · 结束: {"type":"system","subtype":"status","status":null,
             "compact_result":"success"|"failed","compact_error"?:...}
    · 边界: {"type":"system","subtype":"compact_boundary",
             "compact_metadata":{trigger, pre_tokens, post_tokens, ...}}
    · 摘要: 普通 user 帧, 顶层 isCompactSummary=true (可能带 repeatsCompactSummary)

本模块只做纯投影, 不碰状态与存储, 方便单测覆盖字段兼容性。
"""

from __future__ import annotations

from typing import Any

from ..utils.content_utils import blocks_to_text, normalize_content_blocks


def is_compact_summary(data: dict[str, Any] | None) -> bool:
    """user 帧是否为上下文压缩摘要 (兼容 message 内层标记)."""
    if not isinstance(data, dict):
        return False
    if data.get("isCompactSummary"):
        return True
    message = data.get("message")
    return bool(isinstance(message, dict) and message.get("isCompactSummary"))


def repeats_compact_summary(data: dict[str, Any] | None) -> bool:
    if not isinstance(data, dict):
        return False
    if data.get("repeatsCompactSummary"):
        return True
    message = data.get("message")
    return bool(isinstance(message, dict) and message.get("repeatsCompactSummary"))


def compaction_summary_text(content: Any) -> str:
    """摘要正文: content 可能是字符串或 text blocks, 统一拼成纯文本."""
    return blocks_to_text(normalize_content_blocks(content)).strip()


def status_view(data: dict[str, Any]) -> dict[str, Any]:
    """结束 status 帧的完整投影 (落在压缩记录的 payload.status)."""
    return dict(data)
