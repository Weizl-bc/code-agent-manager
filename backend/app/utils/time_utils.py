"""时间工具 — 全项目统一 UTC 时间戳与 ISO 序列化.

业务模块需要时间戳/时间字符串时只准引用这里, 不各自 datetime.now。
"""

from __future__ import annotations

from datetime import datetime, timezone


def utc_now() -> datetime:
    """返回当前 UTC 时间 (带时区)."""
    return datetime.now(timezone.utc)


def to_iso(dt: datetime | None = None) -> str:
    """把时间转成 ISO 字符串 (缺省取当前 UTC 时间)."""
    return (dt or utc_now()).isoformat()


def to_unix(dt: datetime | None = None) -> float:
    """把时间转成 unix 秒数 (缺省取当前 UTC 时间)."""
    return (dt or utc_now()).timestamp()