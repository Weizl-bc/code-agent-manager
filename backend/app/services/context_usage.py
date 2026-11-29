"""服务层 — 上下文用量查询协调器.

每实例一个 ``ContextUsageCoordinator``: API 发起 ``get_context_usage`` 控制请求,
dispatcher 把 CLI 的 ``control_response`` 交回这里, 调用方在发送锁之外等待回执。

与 ModelSwitchCoordinator 的差异:
  1. 查询只读且幂等 —— 用 dict 按 request_id 记账, 允许并发, 不设单飞门禁;
  2. 超时即丢弃登记 (迟到的回执没有落账语义, 直接忽略), 不做"在途保留";
  3. 回执只交给等待方, 不写事件流, 避免大对象污染界面与内存日志。
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

from ..models.states import ControlResponseSubtype

logger = logging.getLogger(__name__)

# 登记后迟迟没有回执 → 泄漏清理阈值 (每次 begin 顺带清扫)
_STALE_SECONDS = 60.0


class ContextUsageError(Exception):
    """上下文用量查询相关的通用失败 (由路由层翻译成中文 HTTP 错误)."""


class ContextUsageTimeoutError(ContextUsageError):
    """等待 CLI 回执超时 (请求可能被吞, 或进程卡死)."""


class ContextUsageRejectedError(ContextUsageError):
    """CLI 明确拒绝查询, 或回执里没有可用的用量对象."""

    def __init__(
        self,
        instance_id: str,
        error_type: str | None = None,
        message: str | None = None,
        *,
        reason: str | None = None,
    ) -> None:
        detail = reason or message or error_type or "未知原因"
        super().__init__(f"无法获取上下文用量: {detail}")
        self.instance_id = instance_id
        self.error_type = error_type
        self.message = message


@dataclass
class _UsageRequest:
    """一次在途查询的全部上下文."""

    request_id: str
    created_at: float
    event: threading.Event
    verdict: str | None = None     # success / error
    payload: dict[str, Any] | None = None
    error_type: str | None = None
    message: str | None = None


class ContextUsageCoordinator:
    """串联 "API 发起 → CLI 回执 → 调用方取数" 三跳."""

    def __init__(self, instance_id: str) -> None:
        self._instance_id = instance_id
        self._lock = threading.Lock()
        self._inflight: dict[str, _UsageRequest] = {}

    # ------------------------------------------------------------- 发起侧

    def begin(self, request_id: str) -> None:
        """登记一次在途查询 (顺带清扫超时未回执的陈旧登记)."""
        now = time.monotonic()
        with self._lock:
            self._purge_stale(now)
            self._inflight[request_id] = _UsageRequest(
                request_id=request_id, created_at=now, event=threading.Event()
            )

    def discard(self, request_id: str) -> None:
        """撤销登记 —— 用于载荷根本没写出去的情况 (写 stdin 失败)."""
        with self._lock:
            self._inflight.pop(request_id, None)

    # ------------------------------------------------------------- 回执侧

    def resolve(
        self,
        request_id: str,
        subtype: str | None,
        payload: dict[str, Any] | None = None,
        error_type: str | None = None,
        message: str | None = None,
    ) -> bool:
        """处理一条回执; 未命中返回 False 且不改任何状态."""
        with self._lock:
            request = self._inflight.get(request_id)
            if request is None:
                return False
            if request.verdict is not None:
                logger.debug(
                    "duplicate context usage response ignored: instance=%s request_id=%s",
                    self._instance_id, request_id,
                )
                return True
            request.verdict = subtype or ControlResponseSubtype.ERROR.value
            request.payload = payload
            request.error_type = error_type
            request.message = message
            request.event.set()
        logger.info(
            "context usage response: instance=%s request_id=%s subtype=%s",
            self._instance_id, request_id, request.verdict,
        )
        return True

    # ------------------------------------------------------------- 等待侧

    def await_usage(self, request_id: str, timeout: float) -> dict[str, Any]:
        """阻塞等待回执 (调用方须在线程池里跑, 且不得持发送锁).

        Raises:
            ContextUsageTimeoutError: 超时未回执 (登记随之丢弃)。
            ContextUsageRejectedError: CLI 拒绝, 或回执缺少用量对象。
        """
        with self._lock:
            request = self._inflight.get(request_id)
        if request is None:
            raise ContextUsageTimeoutError(
                f"上下文查询未登记或已被清理: instance={self._instance_id}"
            )
        if not request.event.wait(timeout):
            self.discard(request_id)
            logger.warning(
                "context usage timeout: instance=%s request_id=%s timeout=%.1fs",
                self._instance_id, request_id, timeout,
            )
            raise ContextUsageTimeoutError(
                f"获取上下文用量超时 ({timeout:.0f}s), 请稍后重试"
            )
        with self._lock:
            self._inflight.pop(request_id, None)
        if request.verdict != ControlResponseSubtype.SUCCESS.value:
            raise ContextUsageRejectedError(
                self._instance_id, request.error_type, request.message
            )
        if not isinstance(request.payload, dict):
            raise ContextUsageRejectedError(
                self._instance_id, reason="CLI 回执缺少用量数据"
            )
        return request.payload

    # ------------------------------------------------------------- 内部

    def _purge_stale(self, now: float) -> None:
        stale = [
            request_id
            for request_id, request in self._inflight.items()
            if now - request.created_at > _STALE_SECONDS
        ]
        for request_id in stale:
            logger.warning(
                "dropping stale context usage request: instance=%s request_id=%s",
                self._instance_id, request_id,
            )
            del self._inflight[request_id]


__all__ = [
    "ContextUsageCoordinator",
    "ContextUsageError",
    "ContextUsageTimeoutError",
    "ContextUsageRejectedError",
]
