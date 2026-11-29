"""JSON 编解码工具 — 通信层统一从这里取能力.

NDJSON 逐行解析与紧凑序列化集中于此, 避免各模块重复手写 try/except json.loads。
"""

from __future__ import annotations

import json
from typing import Any


def loads_line(line: str) -> Any | None:
    """解析一行 (可能为 NDJSON), 失败返回 None 而不是抛异常."""
    try:
        return json.loads(line)
    except (json.JSONDecodeError, TypeError):
        return None


def safe_loads(text: str) -> Any | None:
    """解析任意文本, 失败返回 None."""
    return loads_line(text)


def dumps_compact(obj: Any) -> str:
    """紧凑序列化 (无空格、保留非 ASCII), 用于 stdin 写入."""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def is_dict(value: Any) -> bool:
    """判断解析结果是否为 JSON 对象."""
    return isinstance(value, dict)