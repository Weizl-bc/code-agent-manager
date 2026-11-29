"""全局运行态存储 — 进程内存活实例的对话级状态 (单一写入口).

职责划分:
    · instance_registry / instance      → 实例元数据 + 生命周期 (谁能管理)
    · 本模块 global_state               → 对话运行态 (正在做什么、卡在哪)

未来 message_dispatcher / communicator 对状态的**唯一写入口**就是本模块;
`/messages` `/approvals` `/events` API 全部是本模块的读视图。
线程安全: 内部 RLock, reader 线程 (stdout) 与 API 线程可并发访问。
"""

from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from ..models.conversation_events import ConversationEvent, is_message_event
from ..models.event_log import EventLog
from ..models.instance_status import InstanceStatus
from ..models.states import PermissionMode, ResultSubtype, TurnActivity
from ..models.task_events import TERMINAL_TASK_STATUSES
from ..utils.time_utils import to_iso, utc_now
from .instance_registry import InstanceNotFoundError, InstanceRegistry

logger = logging.getLogger(__name__)

# 审批项在队列中的挂起状态
_APPROVAL_PENDING = "pending"

# query_events 返回的扁平事件 dict 中由协议占用的顶层键 (其余键归入 data)
_EVENT_FIXED_KEYS = frozenset({"seq", "type", "subtype", "created_at"})


def _now() -> datetime:
    return utc_now()


def _iso(dt: datetime) -> str:
    return to_iso(dt)


@dataclass
class RuntimeState:
    """Per-instance runtime state (composite of the turn-level dimensions)."""

    instance_id: str
    permission_mode: str = PermissionMode.DEFAULT.value
    lifecycle: InstanceStatus = InstanceStatus.IDLE
    turn_activity: TurnActivity = TurnActivity.IDLE
    conversation_active: bool = False
    pending_approvals: list[dict[str, Any]] = field(default_factory=list)
    current_request_ids: list[str] = field(default_factory=list)
    queued_messages: list[dict[str, Any]] = field(default_factory=list)
    """当前轮运行期间排队的用户消息 (排队模式); 轮次结束后由通信层按序发送."""
    tasks: dict[str, dict[str, Any]] = field(default_factory=dict)
    """子 agent 任务视图: task_id → 任务记录 (由 dispatcher 增量 upsert)."""
    subagent_stats: dict[str, Any] | None = None
    """最近一轮 result 的 subagent_stats 轮次聚合."""
    session_skills: list[str] | None = None
    """本会话 init 实报的 skill 调用令牌 (cam-managed:<slug>).

    挂载集 (instance.skills) 是**意图**, 这里是**事实**: 只由 dispatcher 从 init 载荷
    写入。None = init 尚未到达 ("还不知道"), [] = init 实报了空清单 —— 两者必须分得开,
    否则刚启动的实例会被误报成"挂了却没生效"。
    """
    last_event_seq: int = 0
    last_result: dict[str, Any] | None = None
    last_usage: dict[str, Any] | None = None
    """最近一条 assistant 帧的 token 用量 (归一化结构, 见 content_utils.normalize_usage).

    只覆盖主线对话; 子 agent 的用量走 result.subagent_stats, 不混入此处。None = 尚未
    收到任何 assistant 帧 (刚启动), 与全零 (收到帧但 provider 没报 usage) 区分开。
    """
    message_count: int = 0
    # ---- 上下文压缩 (dispatcher 从 system/status + compact_boundary 写入) ----
    compacting: bool = False
    """CLI 当前是否正在压缩上下文 (status=compacting 起, 结束 status/boundary 止)."""
    compaction_started_at: str | None = None
    compaction_count: int = 0
    """该实例累计压缩尝试次数 (含 failed/interrupted, 与 compactions 表行数一致)."""
    last_compaction: dict[str, Any] | None = None
    """最近一次压缩记录 (进行中的 running 也是有效值); 供详情页概览."""
    active_compaction_id: int | None = None
    """当前/最近一次压缩的 DB id (boundary 后保留, 供迟到的结束 status 落账)."""
    updated_at: datetime = field(default_factory=_now)

    def to_dict(self) -> dict[str, Any]:
        """Serialize runtime fields for API responses."""
        return {
            "conversation_active": self.conversation_active,
            "turn_activity": self.turn_activity.value,
            "pending_approvals": list(self.pending_approvals),
            "current_request_ids": list(self.current_request_ids),
            "queued_messages": [dict(item) for item in self.queued_messages],
            "last_event_seq": self.last_event_seq,
            "last_result": self.last_result,
            "last_usage": self.last_usage,
            "message_count": self.message_count,
            "compacting": self.compacting,
            "compaction_started_at": self.compaction_started_at,
            "compaction_count": self.compaction_count,
            "last_compaction": self.last_compaction,
            "session_skills": None if self.session_skills is None else list(self.session_skills),
            "last_active_at": _iso(self.updated_at),
        }

    def touch(self) -> None:
        self.updated_at = _now()


class GlobalInstanceState:
    """Process-wide, thread-safe store of per-instance runtime state.

    Optional `registry` keeps `instance.status` in sync whenever the runtime
    lifecycle changes (single-write semantics going forward).
    """

    def __init__(self, registry: InstanceRegistry | None = None, store: Any | None = None) -> None:
        self._registry = registry
        self._store = store
        self._states: dict[str, RuntimeState] = {}
        self._event_logs: dict[str, EventLog] = {}
        self._lock = threading.RLock()
        # 轮次结果监听 (需求编排): (instance_id, result_dict)
        self._result_listeners: list[Callable[[str, dict[str, Any]], None]] = []

    @property
    def registry(self) -> InstanceRegistry | None:
        """只读暴露注册表, 供 API 层合并实例元数据与运行时快照."""
        return self._registry

    @property
    def store(self) -> Any | None:
        """只读暴露注入的持久化 store (供装配/审计环节判断)."""
        return self._store

    def _persist_for(self, operation: str, instance_id: str, fn: Callable[[Any], None]) -> None:
        """持久化写路径的统一容错包装: store 未注入则为 no-op, 写入失败不阻断内存."""
        if self._store is None:
            return
        try:
            fn(self._store)
        except Exception:
            logger.exception("persist %s failed (instance_id=%r)", operation, instance_id)

    # ------------------------------------------------------------------ CRUD

    def register(self, instance_id: str, permission_mode: str = "default") -> RuntimeState:
        """Register a fresh runtime entry for an instance (called on create)."""
        with self._lock:
            state = RuntimeState(instance_id=instance_id, permission_mode=permission_mode)
            self._states[instance_id] = state
            self._event_logs[instance_id] = EventLog()
            return state

    def unregister(self, instance_id: str) -> None:
        """Drop the runtime entry for an instance (called on terminate)."""
        with self._lock:
            if instance_id not in self._states:
                raise InstanceNotFoundError(instance_id)
            # 进程结束即压缩中断: 在途 running 行收为终态, 免得记录永远"压缩中"
            self._persist_for(
                "finalize_compactions",
                instance_id,
                lambda store: store.finalize_stale_compactions(
                    instance_id, completed_at=_iso(_now())
                ),
            )
            del self._states[instance_id]
            self._event_logs.pop(instance_id, None)

    def get(self, instance_id: str) -> RuntimeState:
        with self._lock:
            if instance_id not in self._states:
                raise InstanceNotFoundError(instance_id)
            return self._states[instance_id]

    def list_all(self) -> list[RuntimeState]:
        with self._lock:
            return list(self._states.values())

    def add_result_listener(
        self, listener: Callable[[str, dict[str, Any]], None]
    ) -> None:
        """注册轮次结果监听; 回调在 state 更新后、锁外调用."""
        with self._lock:
            if listener not in self._result_listeners:
                self._result_listeners.append(listener)

    def remove_result_listener(
        self, listener: Callable[[str, dict[str, Any]], None]
    ) -> None:
        with self._lock:
            if listener in self._result_listeners:
                self._result_listeners.remove(listener)

    def has(self, instance_id: str) -> bool:
        with self._lock:
            return instance_id in self._states

    def snapshot(self, instance_id: str) -> dict[str, Any]:
        """Runtime dict for API response merging."""
        return self.get(instance_id).to_dict()

    def update(self, instance_id: str, fn: Callable[[RuntimeState], None]) -> RuntimeState:
        """Apply a mutation to the runtime state under lock."""
        with self._lock:
            state = self.get(instance_id)
            fn(state)
            state.touch()
            return state

    # -------------------------------------------------------- event log / messages

    def append_event(self, instance_id: str, msg_type: str, subtype: str | None = None, *, data: dict[str, Any] | None = None) -> int:
        """Append one event with a fresh seq; return the seq (also bumps message_count)."""
        with self._lock:
            state = self.get(instance_id)
            seq = state.last_event_seq + 1
            state.last_event_seq = seq
            state.touch()
            event = ConversationEvent(seq=seq, type=msg_type, subtype=subtype, created_at=_iso(_now()), data=data or {})
            self._event_logs[instance_id].append(event)
            if is_message_event(msg_type):
                state.message_count += 1
            self._persist_for(
                "append_event",
                instance_id,
                lambda store: store.append_event(
                    instance_id,
                    {"seq": seq, "type": msg_type, "subtype": subtype,
                     "created_at": event.created_at, "data": event.data},
                ),
            )
            return seq

    def latest_seq(self, instance_id: str) -> int:
        """Current max event seq for the instance (0 if none)."""
        return self.get(instance_id).last_event_seq

    def query_events(self, instance_id: str, after: int = 0, limit: int | None = None) -> list[dict[str, Any]]:
        """返回 seq > after 的全量事件 (扁平 dict, 升序)."""
        with self._lock:
            log = self._event_logs.get(instance_id)
            if log is None:
                raise InstanceNotFoundError(instance_id)
            return [e.to_dict() for e in log.query(after=after, limit=limit)]

    def message_history(self, instance_id: str, after: int = 0, limit: int | None = None, tail: int | None = None) -> list[dict[str, Any]]:
        """返回对话消息类事件视图: {seq, type, subtype, blocks, created_at}.

        tail: 首屏窗口 — 只回最近的 tail 条消息 (与 after 互斥, after>0 时按增量语义忽略它)。
        """
        if tail is not None and tail > 0 and after <= 0:
            events = [e.to_dict() for e in self._tail_message_events(instance_id, tail)]
        else:
            events = self.query_events(instance_id, after=after, limit=limit)
        return [
            {
                "seq": event["seq"],
                "type": event["type"],
                "subtype": event.get("subtype"),
                "blocks": event.get("blocks", []),
                "created_at": event["created_at"],
                # 压缩摘要 user 帧: 前端据此折叠渲染, 不当作新提问切轮
                **({"is_compact_summary": True} if event.get("is_compact_summary") else {}),
                # outbound = 用户主动发送; 缺省 = CLI 内部事件 (tool_result 等)
                "direction": event.get("direction"),
            }
            for event in events
            if is_message_event(event["type"])
        ]

    def _tail_message_events(self, instance_id: str, n: int) -> list[ConversationEvent]:
        """逆序扫描取最近 n 条消息类事件 (升序返回): 收满即停, 不物化整段日志."""
        log = self._event_logs.get(instance_id)
        if log is None:
            raise InstanceNotFoundError(instance_id)
        picked: list[ConversationEvent] = []
        for event in log.iter_desc():
            if not is_message_event(event.type):
                continue
            picked.append(event)
            if len(picked) >= n:
                break
        picked.reverse()
        return picked

    def set_session_info(self, instance_id: str, *, session_id: str | None = None, model: str | None = None) -> None:
        """Write init 消息里的会话信息到实例元数据 (沿用 update 的 touch/幂等语义)."""
        if self._registry is None:
            return
        def _apply(inst) -> None:
            if session_id:
                inst.session_id = session_id
            if model:
                inst.model = model
        self._registry.update(instance_id, _apply)

    def set_session_skills(self, instance_id: str, tokens: list[str]) -> None:
        """写 init 载荷实报的 skill 令牌 (会话级事实, 与 session_id/model 同类).

        只由 dispatcher 在 init 上调用 —— 挂载对照的"事实"一侧全靠这里, 别的路径不许
        伪造它。空列表是**合法事实** ("init 实报里一个 skill 都没有"), 与字段初始的
        None ("还不知道") 语义不同, 所以这里不做"空就跳过"的省略。
        """
        def _apply(s: RuntimeState) -> None:
            s.session_skills = [str(t) for t in tokens]
        self.update(instance_id, _apply)

    # ------------------------------------------------------ lifecycle helpers

    def _set_lifecycle(self, instance_id: str, status: InstanceStatus) -> RuntimeState:
        def _apply(s: RuntimeState) -> None:
            s.lifecycle = status
            if status is not InstanceStatus.RUNNING:
                s.turn_activity = TurnActivity.IDLE
                s.conversation_active = False
                s.current_request_ids.clear()
                # 生命周期离开 running 时 (stopped/crashed/starting) 排队消息失去载体
                s.queued_messages.clear()
                s.compacting = False
                s.compaction_started_at = None
                s.active_compaction_id = None

        state = self.update(instance_id, _apply)
        # 保持 instance.status 与运行态一致 (若有注入 registry)
        if self._registry is not None:
            self._registry.update_status(instance_id, status)
        return state

    def mark_starting(self, instance_id: str) -> RuntimeState:
        return self._set_lifecycle(instance_id, InstanceStatus.STARTING)

    def mark_idle(self, instance_id: str) -> RuntimeState:
        return self._set_lifecycle(instance_id, InstanceStatus.IDLE)

    def mark_crashed(self, instance_id: str) -> RuntimeState:
        return self._set_lifecycle(instance_id, InstanceStatus.CRASHED)

    def mark_stopped(self, instance_id: str) -> RuntimeState:
        return self._set_lifecycle(instance_id, InstanceStatus.STOPPED)

    # ----------------------------------------------------------- turn stats

    def start_turn(self, instance_id: str) -> RuntimeState:
        """A user message was written to stdin — the turn is now active."""
        state = self.update(instance_id, _begin_turn_fn)
        if self._registry is not None:
            self._registry.update_status(instance_id, InstanceStatus.RUNNING)
        return state

    def set_turn_activity(self, instance_id: str, activity: TurnActivity) -> RuntimeState:
        """Refine activity mid-turn: THINKING / EXECUTING / WAITING_APPROVAL."""
        return self.update(
            instance_id,
            lambda s: setattr(s, "turn_activity", activity),
        )

    def record_result(
        self,
        instance_id: str,
        *,
        subtype: str | ResultSubtype,
        total_cost_usd: float,
        num_turns: int,
        **extra: Any,
    ) -> RuntimeState:
        """A result message arrived — the turn ended, instance returns idle."""
        result: dict[str, Any] = {
            "subtype": subtype.value if isinstance(subtype, ResultSubtype) else subtype,
            "total_cost_usd": total_cost_usd,
            "num_turns": num_turns,
            **extra,
        }

        def _apply(s: RuntimeState) -> None:
            s.last_result = result
            s.lifecycle = InstanceStatus.IDLE
            s.turn_activity = TurnActivity.IDLE
            s.conversation_active = False
            s.current_request_ids.clear()
            s.compacting = False
            s.compaction_started_at = None
            s.active_compaction_id = None

        state = self.update(instance_id, _apply)
        if self._registry is not None:
            # 费用/轮次与 idle 状态合并成一次 upsert —— 走 update_status 只会把
            # 实例里仍是初始值的 total_cost_usd 再写一遍, 账永远落不下来
            def _settle(instance: Any) -> None:
                instance.status = InstanceStatus.IDLE
                instance.apply_turn_result(
                    total_cost_usd=total_cost_usd, num_turns=num_turns
                )

            self._registry.update(instance_id, _settle)
        # 轮次已结束却仍是 running 的压缩记录 (结束帧缺失/进程异常) 收为中断
        finished_at = _iso(_now())
        self._persist_for(
            "finalize_compactions",
            instance_id,
            lambda store: store.finalize_stale_compactions(
                instance_id, completed_at=finished_at
            ),
        )
        with self._lock:
            listeners = list(self._result_listeners)
        for listener in listeners:
            try:
                listener(instance_id, dict(result))
            except Exception:
                logger.exception("result listener failed: instance=%s", instance_id)
        return state

    def next_event_seq(self, instance_id: str) -> int:
        """Allocate the next global event sequence number for the instance."""
        with self._lock:
            state = self.get(instance_id)
            state.last_event_seq += 1
            seq = state.last_event_seq
            state.touch()
            return seq

    # ------------------------------------------------------------ tasks / subagents

    def upsert_task(self, instance_id: str, task_id: str, *, tool_use_id: str | None = None, **fields: Any) -> RuntimeState:
        """合并 (upsert) 一条子 agent 任务记录.

        关联键默认 task_id; 若 task_id 尚无记录但带 tool_use_id, 允许回查
        tool_use_id 已存在的记录 (tool_use_result 兜底路径). 终态自动补 completed_at.
        内存更新后同步落库 (同一 record 全量覆盖, DB 侧为任务历史).
        """
        target_holder: dict[str, str] = {}

        def _apply(s: RuntimeState) -> None:
            tasks = s.tasks
            target_key = task_id
            if target_key not in tasks and tool_use_id:
                target_key = next(
                    (k for k, v in tasks.items() if v.get("tool_use_id") == tool_use_id),
                    task_id,
                )
            previous = tasks.get(target_key)
            if fields.get("status") in TERMINAL_TASK_STATUSES and previous is not None and "completed_at" not in previous:
                fields.setdefault("completed_at", _iso(_now()))
            record = dict(previous or {})
            record.update(fields)
            if tool_use_id:
                record.setdefault("tool_use_id", tool_use_id)
            record["task_id"] = record.get("task_id") or target_key
            record.setdefault("status", "running")
            record.setdefault("started_at", _iso(_now()))
            record.setdefault("updated_at", _iso(_now()))
            tasks[target_key] = record
            s.tasks = tasks
            target_holder["key"] = target_key

        state = self.update(instance_id, _apply)
        record = state.tasks.get(target_holder["key"])
        if record is not None:
            self._persist_for(
                "upsert_task",
                instance_id,
                lambda store: store.upsert_task({**record, "instance_id": instance_id}),
            )
        return state

    def record_subagent_stats(self, instance_id: str, stats: dict[str, Any]) -> RuntimeState:
        """记录最近一轮 result 的 subagent_stats 聚合 (只保留最新一轮)."""
        return self.update(instance_id, lambda s: setattr(s, "subagent_stats", dict(stats) if stats else None))

    def record_usage(self, instance_id: str, usage: dict[str, Any]) -> RuntimeState:
        """记录最近一条 assistant 帧的 token 用量 (归一化结构).

        由 dispatcher 在收到 assistant 消息时调用; None 表示该帧未携带 usage
        (provider 未报), 此时保留上一次的值而非清零, 免得一条空帧抹掉有效度量。
        """
        def _apply(s: RuntimeState) -> None:
            if usage:
                s.last_usage = usage
        return self.update(instance_id, _apply)

    def finalize_active_tasks(
        self, instance_id: str, *, status: str = "killed", reason: str = ""
    ) -> list[dict[str, Any]]:
        """把实例仍处于非终态的子任务全部收为终态 (进程/会话结束时的收割).

        用于进程退出或用户终止后, 避免子任务永远停留在 running。返回被
        收割的任务记录, 后续由调用方按需追加系统事件; 收割结果同步落库。
        """
        changed: list[dict[str, Any]] = []

        def _apply(s: RuntimeState) -> None:
            tasks = s.tasks
            now = _iso(_now())
            for key, rec in tasks.items():
                if rec.get("status") in TERMINAL_TASK_STATUSES:
                    continue
                nxt = dict(rec)
                nxt["status"] = status
                nxt.setdefault("completed_at", now)
                nxt["updated_at"] = now
                if reason:
                    nxt["close_reason"] = reason
                tasks[key] = nxt
                changed.append(nxt)

        self.update(instance_id, _apply)
        for rec in changed:
            self._persist_for(
                "finalize_task",
                instance_id,
                lambda store, rec=rec: store.upsert_task({**rec, "instance_id": instance_id}),
            )
        return changed

    def tasks_snapshot(self, instance_id: str) -> dict[str, Any]:
        """tasks 读视图: 任务列表 + 活跃数 + 最近一轮聚合, 供 /tasks API."""
        with self._lock:
            state = self.get(instance_id)
            records = [dict(rec) for rec in state.tasks.values()]
            active = 0
            for rec in records:
                rec.setdefault("status", "running")
                if rec["status"] not in TERMINAL_TASK_STATUSES:
                    active += 1
            records.sort(key=lambda t: t.get("started_at") or t.get("updated_at") or "")
            return {
                "tasks": records,
                "active_count": active,
                "stats": dict(state.subagent_stats) if state.subagent_stats else None,
                "updated_at": _iso(state.updated_at),
            }

    # ------------------------------------------------------- queued messages

    def enqueue_message(
        self,
        instance_id: str,
        text: str,
        *,
        images: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Append a user message to the turn queue (排队模式); returns its record."""
        item: dict[str, Any] = {
            "id": uuid.uuid4().hex[:12],
            "text": text,
            "created_at": _iso(_now()),
        }
        if images:
            item["images"] = images
        self.update(instance_id, lambda s: s.queued_messages.append(item))
        return item

    def pop_queued_message(self, instance_id: str) -> dict[str, Any] | None:
        """Pop the head of the queue (atomic); None when empty."""
        with self._lock:
            state = self.get(instance_id)
            if not state.queued_messages:
                return None
            item = state.queued_messages.pop(0)
            state.touch()
            return item

    def restore_queued_message(self, instance_id: str, item: dict[str, Any]) -> None:
        """Put a message back at the head after a failed stdin write."""
        self.update(instance_id, lambda s: s.queued_messages.insert(0, item))

    def remove_queued_message(self, instance_id: str, message_id: str) -> dict[str, Any] | None:
        """Remove a queued message by id; None when not found."""
        removed: list[dict[str, Any]] = []

        def _apply(s: RuntimeState) -> None:
            for idx, item in enumerate(s.queued_messages):
                if item.get("id") == message_id:
                    removed.append(s.queued_messages.pop(idx))
                    break

        self.update(instance_id, _apply)
        return removed[0] if removed else None

    # ------------------------------------------------------------ approvals

    def cancel_pending_approvals(
        self, instance_id: str, *, reason: str = ""
    ) -> list[dict[str, Any]]:
        """Drop every pending approval (turn interrupted/ended) and persist it.

        返回被取消的审批记录。审批被中断后 CLI 不会再等待这些 can_use_tool 回执,
        内存与持久化两侧都必须收成终态, 否则重启回灌会把它们当成仍挂起。
        """
        cancelled: list[dict[str, Any]] = []
        resolved_at = _iso(_now())

        def _apply(s: RuntimeState) -> None:
            if not s.pending_approvals:
                return
            for item in s.pending_approvals:
                record = dict(item)
                record["status"] = "cancelled"
                record["resolved_at"] = resolved_at
                record["message"] = reason
                cancelled.append(record)
            s.pending_approvals = []
            s.current_request_ids = []
            if s.conversation_active:
                s.lifecycle = InstanceStatus.RUNNING
                s.turn_activity = TurnActivity.EXECUTING

        state = self.update(instance_id, _apply)
        for record in cancelled:
            self._persist_for(
                "cancel_approval",
                instance_id,
                lambda store, rec=record: store.upsert_approval(
                    {**rec, "instance_id": instance_id}
                ),
            )
        if cancelled and self._registry is not None:
            self._registry.update_status(instance_id, state.lifecycle)
        return cancelled

    def add_approval(
        self,
        instance_id: str,
        *,
        request_id: str,
        tool_name: str,
        description: str,
        input_: dict[str, Any] | None = None,
        permission_suggestions: list[dict[str, Any]] | None = None,
    ) -> RuntimeState:
        """Queue a pending control_request; lifecycle → WAITING_APPROVAL."""
        def _apply(s: RuntimeState) -> None:
            s.lifecycle = InstanceStatus.WAITING_APPROVAL
            s.turn_activity = TurnActivity.WAITING_APPROVAL
            s.pending_approvals.append(
                {
                    "request_id": request_id,
                    "tool_name": tool_name,
                    "description": description,
                    "input": input_ or {},
                    "permission_suggestions": permission_suggestions or [],
                    "received_at": _iso(_now()),
                    "status": _APPROVAL_PENDING,
                }
            )
            s.current_request_ids.append(request_id)

        state = self.update(instance_id, _apply)
        if self._registry is not None:
            self._registry.update_status(instance_id, InstanceStatus.WAITING_APPROVAL)
        pending = state.pending_approvals[-1] if state.pending_approvals else {"request_id": request_id}
        self._persist_for(
            "add_approval",
            instance_id,
            lambda store: store.upsert_approval({**pending, "instance_id": instance_id}),
        )
        return state

    def resolve_approval(self, instance_id: str, request_id: str, *, result: str, message: str | None = None) -> RuntimeState:
        """Remove an approval from the queue; resume RUNNING if none left."""
        resolved: list[dict[str, Any]] = []

        def _apply(s: RuntimeState) -> None:
            kept: list[dict[str, Any]] = []
            for item in s.pending_approvals:
                if item.get("request_id") == request_id:
                    item["status"] = result
                    item["resolved_at"] = _iso(_now())
                    item["message"] = message
                    resolved.append(dict(item))
                else:
                    kept.append(item)
            s.pending_approvals = kept
            s.current_request_ids = [rid for rid in s.current_request_ids if rid != request_id]
            if s.current_request_ids:
                s.lifecycle = InstanceStatus.WAITING_APPROVAL
                s.turn_activity = TurnActivity.WAITING_APPROVAL
            else:
                s.lifecycle = InstanceStatus.RUNNING
                s.turn_activity = TurnActivity.EXECUTING

        state = self.update(instance_id, _apply)
        if self._registry is not None:
            if state.current_request_ids:
                self._registry.update_status(instance_id, InstanceStatus.WAITING_APPROVAL)
            else:
                self._registry.update_status(instance_id, InstanceStatus.RUNNING)
        if resolved:
            self._persist_for(
                "resolve_approval",
                instance_id,
                lambda store, rec=resolved[0]: store.upsert_approval({**rec, "instance_id": instance_id}),
            )
        return state

    # ---------------------------------------------------------- permissions

    def set_permission_mode(self, instance_id: str, mode: str) -> RuntimeState:
        """Update the effective permission mode (dynamic switch)."""
        return self.update(
            instance_id,
            lambda s: setattr(s, "permission_mode", mode),
        )

    # ---------------------------------------------------------- compactions

    def begin_compaction(self, instance_id: str) -> RuntimeState:
        """收到 status=compacting: 开启记录并置压缩中 (30s 心跳重复调用无副作用)."""
        with self._lock:
            if self.get(instance_id).compacting:
                return self._states[instance_id]
        started_at = _iso(_now())
        record_id: int | None = None
        if self._store is not None:
            try:
                record_id = self._store.start_compaction(
                    instance_id, started_at=started_at
                )
            except Exception:
                logger.exception("persist begin_compaction failed (instance_id=%r)", instance_id)
        self.update(
            instance_id,
            lambda s: _begin_compaction_fn(s, started_at, record_id),
        )
        self._refresh_compaction_stats(instance_id)
        return self.get(instance_id)

    def finish_compaction(
        self,
        instance_id: str,
        *,
        result: str,
        error: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> RuntimeState:
        """收到结束 status: success 保留 active id 等 boundary 补元数据."""
        completed_at = _iso(_now())
        state = self.get(instance_id)
        active_id = state.active_compaction_id
        if active_id is None and result == "success":
            # boundary 已先到且 active 已被轮次收尾清掉: 只补写"已是 success"的
            # 最近记录; latest 为 running/failed 时说明不是同一轮, 不碰。
            latest = state.last_compaction or {}
            if latest.get("status") == "success":
                active_id = latest.get("id")
        if active_id is not None and self._store is not None:
            try:
                self._store.record_compaction_status(
                    active_id,
                    status="success" if result == "success" else "failed",
                    completed_at=completed_at,
                    error=error,
                    data=data,
                )
            except Exception:
                logger.exception("persist finish_compaction failed (instance_id=%r)", instance_id)
        # 没有在途记录时不补造行: success 多半是 boundary 先到后的重复帧
        self.update(instance_id, lambda s: _finish_compaction_fn(s, result))
        self._refresh_compaction_stats(instance_id)
        return self.get(instance_id)

    def apply_compaction_boundary(
        self, instance_id: str, data: dict[str, Any]
    ) -> RuntimeState:
        """收到 compact_boundary: 完整元数据落库, 并结束压缩中状态."""
        completed_at = _iso(_now())
        state = self.get(instance_id)
        if self._store is not None:
            try:
                self._store.apply_compaction_boundary(
                    instance_id,
                    completed_at=completed_at,
                    data=data,
                    compaction_id=state.active_compaction_id,
                    started_at=state.compaction_started_at,
                )
            except Exception:
                logger.exception("persist compact_boundary failed (instance_id=%r)", instance_id)
        self.update(instance_id, _end_compaction_fn)
        self._refresh_compaction_stats(instance_id)
        return self.get(instance_id)

    def attach_compaction_summary(
        self,
        instance_id: str,
        *,
        summary: str,
        summary_seq: int,
        repeats: bool = False,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """把 isCompactSummary 正文挂到压缩记录 (并行写入摘要帧原文)."""
        if self._store is None:
            return None
        state = self.get(instance_id)
        try:
            record = self._store.attach_compaction_summary(
                instance_id,
                summary=summary,
                summary_seq=summary_seq,
                repeats=repeats,
                received_at=_iso(_now()),
                compaction_id=state.active_compaction_id,
                data=data,
            )
        except Exception:
            logger.exception("persist compaction_summary failed (instance_id=%r)", instance_id)
            return None
        self._refresh_compaction_stats(instance_id)
        return record

    def compactions_snapshot(self, instance_id: str, *, limit: int = 100) -> dict[str, Any]:
        """压缩列表读视图: 记录 + 计数 + 实时压缩中标记 (无 store 时退化为内存视图)."""
        with self._lock:
            state = self._states.get(instance_id)
            compacting = bool(state and state.compacting)
            started_at = state.compaction_started_at if state else None
            memory_count = state.compaction_count if state else 0
        items: list[dict[str, Any]] = []
        count = memory_count
        if self._store is not None:
            try:
                items = self._store.list_compactions(instance_id, limit=limit)
                count = self._store.count_compactions(instance_id)
            except Exception:
                logger.exception("read compactions failed (instance_id=%r)", instance_id)
        return {
            "instance_id": instance_id,
            "items": items,
            "count": count,
            "compacting": compacting,
            "compaction_started_at": started_at,
        }

    def _refresh_compaction_stats(self, instance_id: str) -> None:
        if self._store is None:
            return
        try:
            count = self._store.count_compactions(instance_id)
            latest = self._store.latest_compaction(instance_id)
        except Exception:
            logger.exception("refresh compaction stats failed (instance_id=%r)", instance_id)
            return
        self.update(
            instance_id,
            lambda s: _set_compaction_stats_fn(s, count, latest),
        )

    # ------------------------------------------------------------ restoration

    def restore_from_db(self, instance_id: str) -> RuntimeState:
        """从持久化存储回溯落库的任务/审批/事件到内存视图 (增量, 幂等).

        设计用途:
            · 进程/连接重启后补回上次持久化的运行态 (任务与挂起审批), 避免丢失;
            · 事件日志为 "seq 递增 + 有界内存", 掉线期间 DB 里新写入的事件
              可借此补齐, 保证 /events /messages 不断档。
        合并语义: 任务按 task_id 以 DB 为权威覆盖 (历史保留); pending 审批
        去重补入, 且不打断已进行的对话 (仅空闲实例会置回 WAITING_APPROVAL);
        事件按 seq 增量回灌, last_event_seq / message_count 同步续增。
        """
        if self._store is None:
            return self.get(instance_id)
        with self._lock:
            state = self.get(instance_id)

            for rec in self._store.list_tasks(instance_id):
                state.tasks[rec["task_id"]] = dict(rec)

            existing = {item["request_id"] for item in state.pending_approvals}
            for appr in self._store.list_pending_approvals(instance_id):
                rid = appr.get("request_id")
                if not rid or rid in existing:
                    continue
                pending = {**appr, "status": _APPROVAL_PENDING}
                pending.setdefault("received_at", _iso(_now()))
                state.pending_approvals.append(pending)
                state.current_request_ids.append(rid)
                existing.add(rid)
                if state.turn_activity == TurnActivity.IDLE:
                    state.lifecycle = InstanceStatus.WAITING_APPROVAL
                    state.turn_activity = TurnActivity.WAITING_APPROVAL

            log = self._event_logs[instance_id]
            db_max = self._store.max_event_seq(instance_id)
            if db_max > state.last_event_seq:
                for event in self._store.query_events(instance_id, after=state.last_event_seq):
                    data = {k: v for k, v in event.items() if k not in _EVENT_FIXED_KEYS}
                    log.append(
                        ConversationEvent(
                            seq=event["seq"],
                            type=event["type"],
                            subtype=event.get("subtype"),
                            created_at=event["created_at"],
                            data=data,
                        )
                    )
                    if is_message_event(event["type"]):
                        state.message_count += 1
                state.last_event_seq = db_max

            # 压缩历史回灌: 上一个进程残留的 running 行先收为中断, 再续上计数/最近一条。
            # 进程刚重启时不可能仍在压缩, compacting 必须归零。
            if hasattr(self._store, "list_compactions"):
                try:
                    self._store.finalize_stale_compactions(
                        instance_id, completed_at=_iso(_now())
                    )
                    state.compaction_count = self._store.count_compactions(instance_id)
                    state.last_compaction = self._store.latest_compaction(instance_id)
                except Exception:
                    logger.exception(
                        "restore compactions failed (instance_id=%r)", instance_id
                    )
            state.compacting = False
            state.compaction_started_at = None
            state.active_compaction_id = None

            state.touch()
            return state


def _begin_turn_fn(s: RuntimeState) -> None:
    s.lifecycle = InstanceStatus.RUNNING
    s.turn_activity = TurnActivity.THINKING
    s.conversation_active = True
    # 新一轮开始: 子 agent 视图只反映当前轮, 上一轮的任务与聚合作废
    s.tasks = {}
    s.subagent_stats = None


def _begin_compaction_fn(
    s: RuntimeState, started_at: str, record_id: int | None
) -> None:
    s.compacting = True
    s.compaction_started_at = started_at
    s.active_compaction_id = record_id


def _finish_compaction_fn(s: RuntimeState, result: str) -> None:
    s.compacting = False
    s.compaction_started_at = None
    # success 保留 active id: boundary 可能晚于结束 status 到达, 需要落到同一行
    if result != "success":
        s.active_compaction_id = None


def _end_compaction_fn(s: RuntimeState) -> None:
    s.compacting = False
    s.compaction_started_at = None
    # 保留 active_compaction_id: 结束 status 可能晚于 boundary, 仍需补写同一行;
    # 下一次 begin_compaction / 轮次结束会覆盖或清空它。


def _set_compaction_stats_fn(
    s: RuntimeState, count: int, latest: dict[str, Any] | None
) -> None:
    s.compaction_count = count
    s.last_compaction = latest


# ------------------------------------------------ module-level singleton (app)

_global_state: GlobalInstanceState | None = None
_global_state_created: threading.Lock = threading.Lock()


def get_global_state() -> GlobalInstanceState:
    """Return the application-wide global state store (lazily created)."""
    global _global_state
    if _global_state is None:
        with _global_state_created:
            if _global_state is None:
                _global_state = GlobalInstanceState()
    return _global_state


def set_global_state(store: GlobalInstanceState | None) -> None:
    """Install the store wired with the real registry (called on app startup)."""
    global _global_state
    _global_state = store