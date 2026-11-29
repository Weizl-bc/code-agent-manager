"""服务层 — 审批协调队列.

每实例一个 ``ApprovalQueue``: 是 dispatcher (stdout 收到 can_use_tool)
与 API (用户做出 allow/deny 决定) 之间的协调层。

设计约束:
    · pending 列表的唯一事实来源是 GlobalInstanceState.pending_approvals;
      本模块只做 "登记一致性" 与 "决策校验 + 通知", 不复制状态。
    · 一次审批只有一个决定响应 (rpc): 收到第二个决定时抛重复决定错误,
      防止向 CLI 写多条 control_response 破坏协议。
    · 为将来前端轮询/等待提供 per-request_id 等待原语 (decision Event)。
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from ..core.global_state import GlobalInstanceState
from ..models.ndjson_messages import build_control_response

logger = logging.getLogger(__name__)

_APPROVAL_STATUS_PENDING = "pending"
_ALLOW = "allow"
_DENY = "deny"


class ApprovalNotFoundError(Exception):
    """request_id 没有对应的挂起审批 (可能已处理或从未存在)."""

    def __init__(self, instance_id: str, request_id: str) -> None:
        super().__init__(f"approval not found or already resolved: instance={instance_id} request_id={request_id}")
        self.instance_id = instance_id
        self.request_id = request_id


class DuplicateDecisionError(Exception):
    """同一 request_id 的批准决定重复提交."""

    def __init__(self, instance_id: str, request_id: str) -> None:
        super().__init__(f"approval already decided: instance={instance_id} request_id={request_id}")
        self.instance_id = instance_id
        self.request_id = request_id


class ApprovalQueue:
    """每实例的审批协调器 (dispatcher 奖励侧与 API 决策侧共用)."""

    def __init__(self, instance_id: str, state: GlobalInstanceState) -> None:
        self._instance_id = instance_id
        self._state = state
        # request_id -> (per-request decision Event)
        self._waiter_events: dict[str, threading.Event] = {}
        self._decided: set[str] = set()
        self._lock = threading.RLock()

    # ------------------------------------------------------------ 登记 (dispatcher 侧)

    def register(
        self,
        *,
        request_id: str,
        tool_name: str,
        description: str,
        input_: dict[str, Any] | None = None,
        permission_suggestions: list[dict[str, Any]] | None = None,
    ) -> None:
        """登记一个挂起审批: 写全局状态并建立一个 per-request 通知事件 (幂等)."""
        self._state.add_approval(
            self._instance_id,
            request_id=request_id,
            tool_name=tool_name,
            description=description,
            input_=input_,
            permission_suggestions=permission_suggestions,
        )
        with self._lock:
            if request_id not in self._waiter_events:
                self._waiter_events[request_id] = threading.Event()

    # ------------------------------------------------------------ 读视图 (API 侧)

    def get(self, request_id: str) -> dict[str, Any] | None:
        """返回挂起审批项 (含 pending 状态), 已处理/不存在返回 None."""
        for item in self.pending():
            if item.get("request_id") == request_id:
                return item
        return None

    def pending(self) -> list[dict[str, Any]]:
        """当前挂起的审批列表 (读全局状态, 升序)."""
        return list(self._state.get(self._instance_id).pending_approvals)

    # ------------------------------------------------------------ 决策 (API 侧)

    def build_response(
        self,
        request_id: str,
        behavior: str,
        *,
        updated_input: dict[str, Any] | None = None,
        message: str | None = None,
    ) -> dict[str, Any]:
        """校验并组装 control_response 载荷 (不写状态, 由上层写入后调用 resolve).

        Raises:
            ApprovalNotFoundError: request_id 无对应挂起审批.
            DuplicateDecisionError: 该请求已被决定过 (防止重复写入 stdout).
            ValueError: allow 缺 updatedInput / deny 缺 message 等协议硬约束违反.
        """
        item = self.get(request_id)
        if item is None:
            with self._lock:
                if request_id in self._decided:
                    raise DuplicateDecisionError(self._instance_id, request_id)
                raise ApprovalNotFoundError(self._instance_id, request_id)
        if behavior not in (_ALLOW, _DENY):
            raise ValueError(f"behavior must be 'allow' or 'deny', got {behavior!r}")
        if behavior == _ALLOW and updated_input is None:
            raise ValueError("allow 响应必须携带 updatedInput (回显或修改后的 input)")
        if behavior == _DENY and not message:
            raise ValueError("deny 响应必须携带 message")
        return build_control_response(
            request_id,
            behavior=behavior,
            updated_input=updated_input,
            message=message,
        )

    def resolve(self, request_id: str, behavior: str, message: str | None = None) -> bool:
        """将审批落账: 从全局状态移除并在事件日志记录结果.

        注意: 应先 build_response + 写入 stdin 成功后再调用本方法, 保证
        "CLI 已收到决定" 与 "状态更新" 的顺序一致.
        """
        self._state.resolve_approval(
            self._instance_id,
            request_id,
            result=behavior,
            message=message,
        )
        with self._lock:
            self._decided.add(request_id)
            event = self._waiter_events.pop(request_id, None)
        if event is not None:
            event.set()
        return True

    # ------------------------------------------------------------ 等待原语 (预留)

    def wait_for_decision(self, request_id: str, timeout: float | None = None) -> bool:
        """阻塞直到该审批被决定 (轮询/前端等待场景预留)."""
        with self._lock:
            if request_id in self._decided:
                return True
            event = self._waiter_events.get(request_id)
        if event is None:
            return False
        return event.wait(timeout)