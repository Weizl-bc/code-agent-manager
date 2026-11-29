"""实例消息发送与历史读取 — API 与需求协调器共用的通信门面."""

from __future__ import annotations

import logging
from typing import Any

from ..core.global_state import GlobalInstanceState
from ..core.instance_registry import InstanceNotFoundError
from ..core.process_manager import ProcessManager
from ..models.instance_status import InstanceStatus
from .communicator import (
    InstanceCommunicator,
    create_communicator,
    get_communicator_or_none,
)

logger = logging.getLogger(__name__)

_MESSAGE_TYPES = frozenset({"assistant", "user"})
_TRUNCATED_MARK = "\n…(已截断)"


class InstanceNotRunningError(Exception):
    """实例没有活进程, 无法通信."""


class MessagingService:
    """统一 communicator 获取/消息发送/历史读取.

    - 运行态在册 → 内存事件日志 (低延迟);
    - 实例已停止 → Store 事件历史回退 (重启后仍可读)。
    """

    def __init__(self, process_manager: ProcessManager, state: GlobalInstanceState) -> None:
        self._pm = process_manager
        self._state = state

    # ------------------------------------------------------------ communicator

    def ensure(self, instance_id: str) -> InstanceCommunicator:
        proc = self._pm.get_process(instance_id)
        if proc is None or proc.poll() is not None:
            raise InstanceNotRunningError("实例未在运行, 无法通信")
        comm = get_communicator_or_none(instance_id)
        if comm is not None and comm.is_bound_to(proc):
            return comm
        return create_communicator(instance_id, proc, self._state)

    def send(
        self,
        instance_id: str,
        text: str,
        *,
        mode: str = "queue",
        images: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        comm = self.ensure(instance_id)
        return comm.send_message(text, mode=mode, images=images)

    def interrupt(self, instance_id: str) -> dict[str, Any]:
        return self.ensure(instance_id).interrupt()

    def resolve_approval(
        self,
        instance_id: str,
        request_id: str,
        behavior: str,
        *,
        updated_input: dict[str, Any] | None = None,
        message: str | None = None,
    ) -> dict[str, Any]:
        return self.ensure(instance_id).resolve_approval(
            request_id,
            behavior,
            updated_input=updated_input,
            message=message,
        )

    # --------------------------------------------------------------- runtime

    def is_running(self, instance_id: str) -> bool:
        return self._pm.is_alive(instance_id)

    def instance_status(self, instance_id: str) -> str | None:
        try:
            return self._pm.get_instance(instance_id).status.value
        except InstanceNotFoundError:
            return None

    def pending_approvals(self, instance_id: str) -> list[dict[str, Any]]:
        if not self._state.has(instance_id):
            return []
        return list(self._state.get(instance_id).pending_approvals)

    # --------------------------------------------------------------- history

    def read_messages(
        self,
        instance_id: str,
        *,
        after: int = 0,
        limit: int | None = None,
        tail: int | None = None,
    ) -> list[dict[str, Any]]:
        if self._state.has(instance_id):
            return self._state.message_history(
                instance_id, after=after, limit=limit, tail=tail
            )
        store = self._store()
        if store is None:
            return []
        if tail is not None and tail > 0 and after <= 0:
            events = store.last_message_events(instance_id, tail)
        else:
            events = [
                event
                for event in store.query_events(instance_id, after=after, limit=limit)
                if event.get("type") in _MESSAGE_TYPES
            ]
        return [self._shape(event) for event in events]

    def last_assistant_text(self, instance_id: str, max_chars: int = 6000) -> str:
        messages = self.read_messages(instance_id, tail=40)
        for message in reversed(messages):
            if message.get("type") != "assistant":
                continue
            parts = [
                str(block.get("text"))
                for block in message.get("blocks") or []
                if block.get("type") == "text" and block.get("text")
            ]
            if parts:
                return _truncate("\n".join(parts), max_chars)
        return ""

    def last_result(self, instance_id: str) -> dict[str, Any] | None:
        if self._state.has(instance_id):
            return self._state.get(instance_id).last_result
        store = self._store()
        if store is None:
            return None
        for event in reversed(store.last_events(instance_id, 30)):
            if event.get("type") != "result":
                continue
            return {
                "subtype": event.get("subtype"),
                "total_cost_usd": event.get("total_cost_usd"),
                "num_turns": event.get("num_turns"),
            }
        return None

    # --------------------------------------------------------------- helpers

    def _store(self):
        return self._pm.registry.store

    @staticmethod
    def _shape(event: dict[str, Any]) -> dict[str, Any]:
        shaped = {
            "seq": event["seq"],
            "type": event["type"],
            "subtype": event.get("subtype"),
            "blocks": event.get("blocks", []),
            "created_at": event["created_at"],
            "direction": event.get("direction"),
        }
        if event.get("is_compact_summary"):
            shaped["is_compact_summary"] = True
        return shaped

    def status_is_active(self, instance_id: str) -> bool:
        try:
            return self._pm.get_instance(instance_id).status not in (
                InstanceStatus.STOPPED,
                InstanceStatus.CRASHED,
            )
        except InstanceNotFoundError:
            return False


def _truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + _TRUNCATED_MARK
