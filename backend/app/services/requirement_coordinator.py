"""需求协调器 — 子实例完成/退出 → 写需求事件 → 一次性唤醒编排实例."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from ..core.global_state import GlobalInstanceState
from ..core.instance_registry import InstanceNotFoundError
from ..core.process_manager import ProcessManager
from ..models.instance_status import InstanceStatus
from ..orchestrator import prompt
from .messaging import MessagingService
from .requirement_service import RequirementService

logger = logging.getLogger(__name__)

_DEFAULT_WATCH_TIMEOUT = 7200
_MAX_WATCH_TIMEOUT = 86_400


class RequirementCoordinator:
    """监听 worker 的 result/进程退出, 维护一次性 watch 并唤醒父实例.

    通知走 MessagingService 的 queue 模式: 父实例正在跑就排队, 空闲就立即开新轮。
    所有 watch 操作在同一把锁内完成状态判定, 避免"注册前刚好完成"的竞态。
    """

    def __init__(
        self,
        *,
        service: RequirementService,
        process_manager: ProcessManager,
        state: GlobalInstanceState,
        messaging: MessagingService,
    ) -> None:
        self._service = service
        self._pm = process_manager
        self._state = state
        self._messaging = messaging
        # parent_id -> {child_id: expires_at}
        self._watches: dict[str, dict[str, float]] = {}
        # child_id -> 已消费的事件键 (runtime_status, last_event_seq)
        self._consumed: dict[str, tuple[str, int]] = {}
        self._lock = threading.RLock()
        self._closed = False

    # ------------------------------------------------------------ lifecycle

    def start(self) -> None:
        self._state.add_result_listener(self._on_result)
        self._pm.add_exit_listener(self._on_exit)

    def stop(self) -> None:
        self._closed = True
        self._state.remove_result_listener(self._on_result)
        self._pm.remove_exit_listener(self._on_exit)
        with self._lock:
            self._watches.clear()

    # -------------------------------------------------------------- watches

    def watch(
        self,
        parent_id: str,
        requirement_id: str,
        child_ids: list[str],
        *,
        timeout_seconds: int = _DEFAULT_WATCH_TIMEOUT,
    ) -> dict[str, Any]:
        if not parent_id:
            raise ValueError("编排实例不存在")
        timeout = max(30, min(int(timeout_seconds or _DEFAULT_WATCH_TIMEOUT), _MAX_WATCH_TIMEOUT))
        deadline = time.monotonic() + timeout
        watching: list[str] = []
        ended: list[dict[str, Any]] = []
        with self._lock:
            self._prune_expired_locked()
            bucket = self._watches.setdefault(parent_id, {})
            for child_id in child_ids:
                try:
                    child = self._pm.get_instance(child_id)
                except InstanceNotFoundError:
                    continue
                if child.status in (InstanceStatus.STOPPED, InstanceStatus.CRASHED, InstanceStatus.IDLE):
                    payload = self._ended_payload_locked(child_id, child.status)
                    if payload is not None:
                        ended.append(payload)
                    continue
                bucket[child_id] = deadline
                watching.append(child_id)
            if not bucket:
                self._watches.pop(parent_id, None)
        return {
            "ok": True,
            "watching": watching,
            "ended": ended,
            "requirement_id": requirement_id,
            "note": (
                "已注册一次性监听。请结束本轮，子实例完成时你会被自动唤醒；"
                "已经结束的子实例已在 ended 中返回，无需重复 watch。"
            ),
        }

    def clear_requirement_watches(self, requirement_id: str) -> None:
        child_ids = {
            child.id for child in self._service.list_children(requirement_id)
        }
        with self._lock:
            for parent_id in list(self._watches):
                bucket = self._watches[parent_id]
                for child_id in list(bucket):
                    if child_id in child_ids:
                        bucket.pop(child_id, None)
                if not bucket:
                    self._watches.pop(parent_id, None)
        for child_id in child_ids:
            self._consumed.pop(child_id, None)

    def consume_watch(self, child_id: str) -> str | None:
        """移除并返回监听该子实例的父实例 id (无监听返回 None)."""
        with self._lock:
            for parent_id, bucket in self._watches.items():
                if child_id in bucket:
                    bucket.pop(child_id, None)
                    return parent_id
        return None

    # ------------------------------------------------------------ listeners

    def _on_result(self, instance_id: str, result: dict[str, Any]) -> None:
        if self._closed:
            return
        try:
            instance = self._pm.get_instance(instance_id)
        except InstanceNotFoundError:
            return
        if instance.instance_role != "worker" or not instance.requirement_id:
            return
        if not self._requirement_active(instance.requirement_id):
            return
        self._service.record_child_completion(
            instance_id, event="turn_completed", result=result
        )
        self._wake(instance_id, "turn_completed")

    def _on_exit(self, instance_id: str, returncode: int, reason: str) -> None:
        if self._closed:
            return
        try:
            instance = self._pm.get_instance(instance_id)
        except InstanceNotFoundError:
            return
        if instance.instance_role != "worker" or not instance.requirement_id:
            return
        if not self._requirement_active(instance.requirement_id):
            return
        event = "crashed" if instance.status is InstanceStatus.CRASHED else "stopped"
        self._service.record_child_completion(instance_id, event=event, result=None)
        self._wake(instance_id, event)

    # --------------------------------------------------------------- wake

    def _wake(self, child_id: str, event: str) -> None:
        parent_id = self.consume_watch(child_id)
        if parent_id is None:
            return
        payload = self._service.child_event_payload(child_id, event)
        if payload is None:
            return
        try:
            self._messaging.send(
                parent_id, prompt.child_event_message(payload), mode="queue"
            )
            self._mark_consumed(child_id)
            self._service.record_child_completion(
                child_id, event=f"notification_sent_{event}", result=None
            )
        except Exception as exc:
            logger.warning(
                "wake orchestrator failed: child=%s parent=%s: %s",
                child_id, parent_id, exc,
            )
            try:
                self._service.record_child_completion(
                    child_id, event="notification_failed", result=None
                )
            except Exception:
                logger.exception("record notification_failed failed")

    # ------------------------------------------------------------- internals

    def _requirement_active(self, requirement_id: str) -> bool:
        try:
            requirement = self._service.get(requirement_id)
        except Exception:
            return False
        return requirement.status not in ("completed", "cancelled")

    def _ended_payload_locked(
        self, child_id: str, status: InstanceStatus
    ) -> dict[str, Any] | None:
        event = {
            InstanceStatus.IDLE: "turn_completed",
            InstanceStatus.CRASHED: "crashed",
            InstanceStatus.STOPPED: "stopped",
        }.get(status, "stopped")
        key = self._event_key(child_id, status)
        if self._consumed.get(child_id) == key:
            return None
        payload = self._service.child_event_payload(child_id, event)
        if payload is not None:
            self._consumed[child_id] = key
        return payload

    def _mark_consumed(self, child_id: str) -> None:
        try:
            instance = self._pm.get_instance(child_id)
            status = instance.status
        except InstanceNotFoundError:
            status = InstanceStatus.STOPPED
        self._consumed[child_id] = self._event_key(child_id, status)

    def _event_key(self, child_id: str, status: InstanceStatus) -> tuple[str, int]:
        try:
            seq = self._state.latest_seq(child_id) if self._state.has(child_id) else 0
        except Exception:
            seq = 0
        return (status.value, seq)

    def _prune_expired_locked(self) -> None:
        now = time.monotonic()
        for parent_id in list(self._watches):
            bucket = self._watches[parent_id]
            for child_id in list(bucket):
                if bucket[child_id] <= now:
                    bucket.pop(child_id, None)
            if not bucket:
                self._watches.pop(parent_id, None)
