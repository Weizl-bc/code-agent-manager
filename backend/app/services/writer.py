"""服务层 — stdin 写入器.

每实例一个 ``StreamWriter``: 用锁保证跨线程 (API 线程并发) 写入 stdin 的顺序,
统一从 json_utils 取紧凑序列化并在行尾补换行 (一次 payload 恰好一条 NDJSON)。
stdin 断裂 (进程终止/管道关闭) 时置 closed 标志并抛 WriterError, 便于上层感知。
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from ..utils.json_utils import dumps_compact

logger = logging.getLogger(__name__)


class WriterError(Exception):
    """stdin 写入失败 (不可恢复, 通常源于进程已退出)."""


class WriterClosedError(WriterError):
    """stdin 已关闭, 不能继续写入."""


class StreamWriter:
    """线程安全的 stdin 写入器."""

    def __init__(self, instance_id: str, proc: Any) -> None:
        self._instance_id = instance_id
        self._stdin = proc.stdin
        self._lock = threading.RLock()
        self._closed = self._stdin is None or self._stdin.closed

    # ------------------------------------------------------------ 写入

    def write_payload(self, payload: dict[str, Any]) -> None:
        """序列化一个协议 payload 并写入一行 NDJSON."""
        self.write_line(dumps_compact(payload))

    def write_line(self, line: str) -> None:
        """写入一行文本 (自带换行)."""
        if self._closed:
            raise WriterClosedError(f"stdin closed for instance {self._instance_id}")
        stdin = self._stdin
        if stdin is None or stdin.closed:
            self._closed = True
            raise WriterClosedError(f"stdin closed for instance {self._instance_id}")
        with self._lock:
            try:
                stdin.write(line)
                stdin.write("\n")
                stdin.flush()
            except (ValueError, OSError) as exc:
                self._closed = True
                raise WriterError(f"stdin write failed: instance={self._instance_id} err={exc}") from exc

    # ------------------------------------------------------------ 状态

    @property
    def closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        """标记关闭 (进程终止时由上层调用, 之后的写入直接抛 WriterClosedError)."""
        self._closed = True

    def ensure_open(self) -> None:
        """API 写入前的防御性检查, 提前暴露已关闭的管道."""
        if self._closed or self._stdin is None or getattr(self._stdin, "closed", False):
            raise WriterClosedError(f"stdin closed for instance {self._instance_id}")