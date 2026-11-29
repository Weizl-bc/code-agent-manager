"""服务层 — 会话内模型切换协调器.

每实例一个 ``ModelSwitchCoordinator``: 是 API (用户请求换模型) 与 dispatcher
(stdout 收到 CLI 的 control_response 裁决) 之间的协调层。

设计约束:
  1. CLI **会**拒绝模型名 (实测 error_type=invalid_request), 所以 ``Instance.model``
     只在收到 success 裁决之后写一次, 不做乐观写 —— 被拒即什么都不变, 界面永远显示
     服务端真值, "回滚"这个需求从根上不存在。
  2. 超时 **不撤销** 登记: 裁决可能只是迟到, 迟到者到达时照样落账, 由前端轮询自然反映。
  3. 同一实例同时只允许一次在途切换, 第二次直接抛错 —— 否则两个 request_id 互相覆盖,
     落账值可能与实际生效的模型不一致。
  4. 不 import communicator / dispatcher (避免循环依赖): 落账只经
     ``GlobalInstanceState.set_session_info``, 由它统一走 registry 持久化。
  5. 等待裁决必须在调用方的 ``_send_lock`` **之外** —— 持锁等 15s 会堵死该实例所有发送。
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

from ..core.global_state import GlobalInstanceState
from ..core.instance_registry import InstanceNotFoundError
from ..models.states import ControlResponseSubtype, ModelSwitchStatus

logger = logging.getLogger(__name__)

# 登记超过此时长仍无裁决 → 视为泄漏 (进程被杀 / CLI 吞了请求), 在下次 begin 时清掉。
# 实测裁决约 2.6s 返回, 60s 已给足迟到裁决的宽限, 同时把"超时后需等待才能重试"压到 1 分钟内。
_STALE_SECONDS = 60.0
# success 裁决之后, 允许 CLI 重发的 system/init 用其解析出的具体模型名覆盖落账值的窗口。
_INIT_CORROBORATION_SECONDS = 10.0


class ModelSwitchError(Exception):
    """模型切换相关的通用失败 (由路由层翻译成中文 HTTP 错误)."""


class ModelSwitchPendingError(ModelSwitchError):
    """上一次切换尚未裁决 (并发), 或本次切换超时未落账 —— 都按 504 报给前端.

    超时故意不判失败: 实测 CLI 回执是秒级, 超时意味着对端状态未知 (请求可能还排在
    FIFO 里), 乐观回滚会写错账。在途记录保留 (发消息门禁继续生效), 由
    :meth:`ModelSwitchCoordinator.begin` 的陈旧清理 (60s) 或迟到的裁决回收。
    """

    def __init__(
        self,
        instance_id: str,
        model: str,
        *,
        request_id: str | None = None,
        timeout: float | None = None,
    ) -> None:
        detail = (
            f"model switch still pending: instance={instance_id} model={model} "
            f"request_id={request_id}"
            if timeout is None
            else f"model switch not settled within {timeout:.0f}s: "
            f"instance={instance_id} model={model}"
        )
        super().__init__(detail)
        self.instance_id = instance_id
        self.model = model
        self.request_id = request_id
        self.timeout = timeout


class ModelSwitchRejectedError(ModelSwitchError):
    """CLI 拒绝了这次切换 (模型名不存在 / 网关不允许等)."""

    def __init__(self, instance_id: str, model: str, error_type: str | None, message: str | None) -> None:
        super().__init__(
            f"model switch rejected: instance={instance_id} model={model} "
            f"error_type={error_type} message={message}"
        )
        self.instance_id = instance_id
        self.model = model
        self.error_type = error_type
        self.message = message


@dataclass
class _SwitchRequest:
    """一次在途切换的全部上下文."""

    request_id: str
    model: str
    created_at: float
    event: threading.Event
    verdict: str | None = None          # ControlResponseSubtype 的值: success / error
    error_type: str | None = None
    message: str | None = None
    confirmed_at: float | None = None   # 已确认, 正在等 CLI 重发的 init 佐证具体模型名


class ModelSwitchCoordinator:
    """串联 "API 发起 → CLI 裁决 → 落账" 三跳.

    落账只发生在 :meth:`resolve` (收到 success) 与 :meth:`confirm_from_init`
    (收到佐证 init) 两处, 且都在本实例锁内完成。
    """

    def __init__(self, instance_id: str, state: GlobalInstanceState) -> None:
        self._instance_id = instance_id
        self._state = state
        self._lock = threading.RLock()
        self._inflight: _SwitchRequest | None = None

    # ------------------------------------------------------------- 发起侧

    def begin(self, request_id: str, model: str) -> _SwitchRequest:
        """登记一次在途切换.

        Raises:
            ModelSwitchPendingError: 上一次切换还没裁决。
        """
        now = time.monotonic()
        with self._lock:
            request = self._inflight
            if request is not None and request.verdict is not None:
                # 上一次已裁决 (applied / rejected) → 槽位释放, 允许再次切换。
                # 佐证 init 的窄窗口随之作废: 新一次切换自己的裁决会重新定值, 自我纠正。
                self._inflight = None
            elif request is not None and now - request.created_at > _STALE_SECONDS:
                logger.warning(
                    "dropping stale model switch: instance=%s request_id=%s model=%s age=%.1fs",
                    self._instance_id, request.request_id, request.model, now - request.created_at,
                )
                self._inflight = None
            if self._inflight is not None:
                raise ModelSwitchPendingError(
                    self._instance_id,
                    self._inflight.model,
                    request_id=self._inflight.request_id,
                )
            self._inflight = _SwitchRequest(
                request_id=request_id, model=model, created_at=now, event=threading.Event()
            )
            return self._inflight

    def discard(self, request_id: str) -> None:
        """撤销登记 —— 仅用于载荷根本没写出去的情况 (写 stdin 失败), 保证可重试."""
        with self._lock:
            request = self._inflight
            if request is not None and request.request_id == request_id:
                self._inflight = None

    def pending_model(self) -> str | None:
        """在途 (未裁决) 切换的目标模型, 供发送门禁使用."""
        with self._lock:
            request = self._inflight
            if request is not None and request.verdict is None:
                return request.model
            return None

    # ------------------------------------------------------------- 裁决侧

    def resolve(
        self,
        request_id: str,
        subtype: str | None,
        error_type: str | None = None,
        message: str | None = None,
    ) -> bool:
        """处理一条 control_response 裁决.

        Returns:
            bool: 是否命中本实例在途的切换请求。未命中 (其它 request_id、已超时清账、
            或 CLI 发来的其它控制应答) 一律 False 且不改任何状态。
        """
        with self._lock:
            request = self._inflight
            if request is None or request.request_id != request_id:
                return False
            if request.verdict is not None:
                logger.debug(
                    "duplicate model switch verdict ignored: instance=%s request_id=%s",
                    self._instance_id, request_id,
                )
                return True
            request.verdict = subtype or ControlResponseSubtype.ERROR.value
            request.error_type = error_type
            request.message = message
            if request.verdict == ControlResponseSubtype.SUCCESS.value:
                # 唯一落账点之一: 先写档位, 等 CLI 的重发 init 用具体模型名精修。
                request.confirmed_at = time.monotonic()
                self._state.set_session_info(self._instance_id, model=request.model)
            logger.info(
                "model switch verdict: instance=%s request_id=%s model=%s subtype=%s error_type=%s",
                self._instance_id, request_id, request.model, request.verdict, error_type,
            )
            request.event.set()
            return True

    def confirm_from_init(self, model: str | None) -> None:
        """CLI 在切换成功后会重发一帧 system/init, 其 model 是解析后的具体模型名.

        用它精修落账值 (界面显示 CLI 实报的名字, 而不是我们请求的档位别名)。只在
        :meth:`resolve` 成功后的窄窗口内生效, 其余任何 init 一律不碰 —— 那是刻意保留的
        "重复 init 不覆盖会话信息" 策略 (防模型 fallback 把界面带偏)。
        """
        if not model:
            return
        now = time.monotonic()
        with self._lock:
            request = self._inflight
            if request is None or request.confirmed_at is None:
                return
            if now - request.confirmed_at > _INIT_CORROBORATION_SECONDS:
                request.confirmed_at = None
                return
            request.confirmed_at = None
            current = self.current_model()
            if current is not None and current != model:
                self._state.set_session_info(self._instance_id, model=model)
                logger.info(
                    "model switch corroborated by init: instance=%s requested=%s actual=%s",
                    self._instance_id, request.model, model,
                )

    def current_model(self) -> str | None:
        """实例元数据 (registry) 里的当前模型; 实例不在册时 None.

        模型的真相只有一份, 就在 ``Instance.model`` 上 —— 它随实例持久化, 重启时
        ``--resume`` 也按它续接, 所以切换落账必须写这里而不是只写内存快照。
        """
        registry = self._state.registry
        if registry is None:
            return None
        try:
            return registry.get(self._instance_id).model
        except InstanceNotFoundError:
            return None

    # ------------------------------------------------------------- 等待侧

    def await_verdict(self, request_id: str, timeout: float) -> ModelSwitchStatus:
        """阻塞等待 CLI 裁决 (调用方须在线程池里跑, 且不得持发送锁).

        Returns:
            ModelSwitchStatus: APPLIED 已落账; PENDING 超时未落账但登记保留。

        Raises:
            ModelSwitchRejectedError: CLI 明确拒绝。
        """
        with self._lock:
            request = self._inflight
        if request is None or request.request_id != request_id:
            # 已被超时清理或从未登记: 无法判定, 按未落账处理。
            return ModelSwitchStatus.PENDING
        if not request.event.wait(timeout):
            logger.warning(
                "model switch verdict timeout: instance=%s request_id=%s model=%s timeout=%.1fs",
                self._instance_id, request_id, request.model, timeout,
            )
            return ModelSwitchStatus.PENDING
        if request.verdict != ControlResponseSubtype.SUCCESS.value:
            raise ModelSwitchRejectedError(
                self._instance_id, request.model, request.error_type, request.message
            )
        return ModelSwitchStatus.APPLIED


__all__ = [
    "ModelSwitchCoordinator",
    "ModelSwitchError",
    "ModelSwitchPendingError",
    "ModelSwitchRejectedError",
]
