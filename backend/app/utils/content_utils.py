"""内容块归一化工具 — 把协议 content 转成前端/钉钉可渲染的 blocks.

协议中 assistant content 是 list[dict], tool_result content 可能是字符串或
list[dict]。所有消息记录统一归一化为 list[dict] (text / tool_use / tool_result)。
"""

from __future__ import annotations

from typing import Any


def normalize_content_blocks(raw: Any) -> list[dict[str, Any]]:
    """把原始 content 归一化为统一 blocks 列表.

    - None → []
    - str  → [{"type": "text", "text": <str>}]
    - dict → [<dict>]
    - list → 逐项: dict 原样保留, str 转 text 块;
    """
    if raw is None:
        return []
    if isinstance(raw, str):
        return [{"type": "text", "text": raw}]
    if isinstance(raw, dict):
        return [raw]
    if isinstance(raw, list):
        blocks: list[dict[str, Any]] = []
        for item in raw:
            if isinstance(item, dict):
                blocks.append(item)
            elif isinstance(item, str):
                blocks.append({"type": "text", "text": item})
        return blocks
    return []


def normalize_usage(raw: Any) -> dict[str, int]:
    """把 assistant 消息携带的 usage 投影成稳定结构.

    协议中 usage 的字段随 provider/流式分片而变 (deepseek 与 anthropic 风格混用),
    这里一律宽容取值、缺省归零, 并派生 ``context_tokens`` 作为"当前上下文规模"
    的单一度量 (input + cache_read + cache_creation), 供前端渲染用量条。

    None / 非 dict → 全零结构, 与"该帧没有 usage"语义一致。
    """
    zero = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
        "context_tokens": 0,
    }
    if not isinstance(raw, dict):
        return zero
    input_tokens = _as_int(raw.get("input_tokens"))
    output_tokens = _as_int(raw.get("output_tokens"))
    cache_read = _as_int(raw.get("cache_read_input_tokens"))
    cache_creation = _as_int(raw.get("cache_creation_input_tokens"))
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_input_tokens": cache_read,
        "cache_creation_input_tokens": cache_creation,
        # 提示词侧总量 = 新输入 + 命中缓存 + 新建缓存
        "context_tokens": input_tokens + cache_read + cache_creation,
    }


def _as_int(value: Any) -> int:
    """把协议里的 token 计数宽容地转成 int (None/字符串/float 都兜住)."""
    if value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def has_tool_use(blocks: list[dict[str, Any]]) -> bool:
    """blocks 中是否含 tool_use 块 (用于判定"正在执行工具")."""
    return any(block.get("type") == "tool_use" for block in blocks)


def blocks_to_text(blocks: list[dict[str, Any]]) -> str:
    """把 blocks 拼接成纯文本 (用于日志/摘要)."""
    parts: list[str] = []
    for block in blocks:
        text = block.get("text")
        if text is not None:
            parts.append(str(text))
        elif block.get("type") == "tool_result":
            content = block.get("content")
            if isinstance(content, str):
                parts.append(content)
    return "\n".join(parts)