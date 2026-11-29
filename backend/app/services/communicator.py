"""服务层 — 每实例通信协调器 (reader / writer / dispatcher / approval_queue).

一个 ``InstanceCommunicator`` 汇总单个 Claude CLI 进程的双向 NDJSON 通信:
    · reader      线程 — stdout → 有界队列 (EOF/崩溃自动停止)
    · dispatcher  线程 — 队列 → 协议副作用 (事件/审批/结果落账)
    · writer      锁内 — 串行写 stdin (user / control_response / control_request)
    · approval_queue — 审批登记/校验/决定 (与全局状态同源的协调层)

对外 (API 路由) 只暴露高层操作: send_message / resolve_approval /
set_permission_mode / approvals / events / messages。

模块级注册表 _INSTANCES 供 API 层按 instance_id 取回通信器; 生命周期由
ProcessManager 钩子 (create → attach, terminate → detach) 维护。
"""

from __future__ import annotations

import logging
import queue
import threading
import uuid
from typing import Any

from ..core.global_state import GlobalInstanceState
from ..models.ndjson_messages import (
    build_control_request,
    build_get_context_usage_request,
    build_interrupt_request,
    build_set_model_request,
    build_user_message,
    user_text_blocks,
)
from ..utils.threading_utils import make_stop_event, start_daemon
from .approval_queue import ApprovalQueue
from .context_usage import ContextUsageCoordinator
from .dispatcher import MessageDispatcher
from .model_switch import (
    ModelSwitchCoordinator,
    ModelSwitchPendingError,
    ModelSwitchStatus,
)
from .reader import ReaderStopped, StreamReader
from .writer import StreamWriter, WriterClosedError, WriterError

logger = logging.getLogger(__name__)

_DRAIN_POLL_SECONDS = 0.5
# 等 CLI set_model 裁决的默认时长 (实测为秒级往返, 这里给冷路径留足余量; 超时不判失败)
_MODEL_SWITCH_TIMEOUT_SECONDS = 15.0
# get_context_usage 回执实测约 1s (含 full 明细), 10s 足够; 超时即失败, 可安全重试
_CONTEXT_USAGE_TIMEOUT_SECONDS = 10.0
# interrupt 后 CLI 实测 ~100ms 落 result; 15s 覆盖工具收尾等慢路径
_STEER_TIMEOUT_SECONDS = 15.0


class CommunicatorError(Exception):
    """通信层基类错误 (上层转成 HTTPException)."""


class BusyError(CommunicatorError):
    """实例正忙 (上一轮对话尚未结束 / 有挂起审批), 不能接受新消息."""


class ClosedCommunicatorError(CommunicatorError):
    """通信器已关闭 (实例已终止), 不能继续操作."""


class SendingError(CommunicatorError):
    """stdin 写入失败 (进程可能已退出)."""


class SteerTimeoutError(CommunicatorError):
    """已发出 interrupt, 但当前轮在时限内未结束; 引导消息未发送."""


class QueuedMessageNotFoundError(CommunicatorError):
    """要取消的排队消息不存在 (可能已被发送或已取消)."""

    def __init__(self, instance_id: str, message_id: str) -> None:
        super().__init__(
            f"queued message not found: instance={instance_id} message_id={message_id}"
        )
        self.instance_id = instance_id
        self.message_id = message_id


class InstanceCommunicator:
    """单个 Claude CLI 进程的双向通信协调器."""

    def __init__(self, instance_id: str, proc: Any, state: GlobalInstanceState) -> None:
        self._instance_id = instance_id
        self._state = state
        # 绑定的进程对象本身 (同一性判据, 见 is_bound_to): restart 换了新 Popen 后,
        # 残留在注册表里的旧通信器仍指向上代 proc, 用 ``is`` 比较即可识破陈旧。
        self._proc = proc
        self._reader = StreamReader(instance_id, proc)
        self._writer = StreamWriter(instance_id, proc)
        self._approvals = ApprovalQueue(instance_id, state)
        # 模型切换在途账本 (set_model 是实例级操作, 不占对话 busy 判据)
        self._model_switch = ModelSwitchCoordinator(instance_id, state)
        # 上下文查询账本 (只读、可并发, 与模型切换共用 control_response 通道)
        self._context_usage = ContextUsageCoordinator(instance_id)
        self._send_lock = threading.Lock()   # stdin 写入与状态推进的串行化
        # 轮次结束信号: steer 等待 interrupt 真正落 result 后再写引导消息.
        # 初始为 set (空闲); 每次开始新轮前 clear.
        self._turn_end = threading.Event()
        self._turn_end.set()
        # 正在等待 steer 的线程数: >0 时 result 回调暂不推进排队消息,
        # 否则队列会抢在引导消息之前开始下一轮.
        self._steer_pending = 0
        self._dispatcher = MessageDispatcher(
            instance_id,
            state,
            self._approvals,
            self._model_switch,
            self._context_usage,
            on_turn_end=self._handle_turn_end,
        )
        self._drain_stop = make_stop_event()
        self._closed = False

    # ------------------------------------------------------------ 生命周期

    def start(self) -> "InstanceCommunicator":
        """启动 reader + dispatcher 线程 (幂等)."""
        self._reader.start()
        start_daemon(
            name=f"cam-dispatch-{self._instance_id[:8]}",
            target=self._drain_loop,
            args=(self._drain_stop,),
        )
        return self

    def close(self) -> None:
        """停止通信线程并标记关闭 (进程终止时的收尾)."""
        if self._closed:
            return
        self._closed = True
        self._drain_stop.set()
        self._turn_end.set()  # 唤醒可能在等 result 的 steer 线程, 让它在锁内看到 closed
        self._reader.stop()
        self._drain_stop.wait(timeout=_DRAIN_POLL_SECONDS)

    def _check_open(self) -> None:
        if self._closed:
            raise ClosedCommunicatorError(f"通信器已关闭: {self._instance_id}")

    # ------------------------------------------------------------ 对外操作

    def send_message(
        self,
        text: str,
        *,
        mode: str = "send",
        images: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """发送一条用户消息 (可选附带图片).

        mode:
            send  — 空闲时立即发送; 运行中有未决轮次则 409 (前端会先让用户选择).
            queue — 运行中追加到队尾, 当前轮结束后按序发送; 空闲时与 send 相同.
        """
        if not text.strip() and not images:
            raise ValueError("消息内容不能为空")
        if mode not in ("send", "queue"):
            raise ValueError(f"非法发送模式: {mode}")
        with self._send_lock:
            self._check_open()
            if self._steer_pending:
                if mode == "queue":
                    self._state.enqueue_message(self._instance_id, text, images=images)
                    return self._state.snapshot(self._instance_id)
                raise BusyError("正在中断当前轮以发送引导消息, 请稍候")
            pending_model = self._model_switch.pending_model()
            if pending_model is not None:
                raise BusyError(f"模型切换尚未确认, 暂不能发送消息 (目标档位: {pending_model})")
            state = self._state.get(self._instance_id)
            if state.pending_approvals and mode != "queue":
                raise BusyError("有挂起的审批, 请先处理后再发送新消息")
            if state.conversation_active or state.queued_messages:
                if mode == "queue":
                    self._state.enqueue_message(self._instance_id, text, images=images)
                    # 上一轮已结束但队列尚未推进的窄窗口: 保持 FIFO, 立即补发队首
                    if not state.conversation_active:
                        self._flush_next_queued_locked()
                    return self._state.snapshot(self._instance_id)
                raise BusyError("上一轮对话尚未结束, 请等待 result 后再发送")

            self._send_now_locked(text, images=images)
            return self._state.snapshot(self._instance_id)

    def interrupt(self) -> dict[str, Any]:
        """中止当前对话轮次 (不结束进程, 会话可继续).

        实测 CLI v2.1.303: interrupt control_request 立即回 success, 随后以
        ``result/error_during_execution`` 结束该轮; 挂起审批随中断作废。
        """
        with self._send_lock:
            self._check_open()
            state = self._state.get(self._instance_id)
            if not state.conversation_active:
                return self._state.snapshot(self._instance_id)
            request_id = str(uuid.uuid4())
            self._write_payload(build_interrupt_request(request_id))
            self._state.cancel_pending_approvals(
                self._instance_id, reason="用户停止了当前轮"
            )
            self._state.append_event(
                self._instance_id,
                "control_request",
                "interrupt",
                data={"direction": "outbound", "request_id": request_id},
            )
            return self._state.snapshot(self._instance_id)

    def steer(
        self,
        text: str,
        *,
        timeout: float = _STEER_TIMEOUT_SECONDS,
        images: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """直接引导: 运行中先中断当前轮, 等 result 落账后立即发送本条消息.

        中断与发送拆成两步, 避开"result 尚未到达仍属 busy"的窗口。等待期间放锁,
        不冻结其他操作; 等待时令 ``_steer_pending`` >0, 让队列暂缓推进, 保证引导
        消息先于排队消息执行。
        """
        if not text.strip() and not images:
            raise ValueError("消息内容不能为空")
        with self._send_lock:
            self._check_open()
            pending_model = self._model_switch.pending_model()
            if pending_model is not None:
                raise BusyError(f"模型切换尚未确认, 暂不能发送消息 (目标档位: {pending_model})")
            state = self._state.get(self._instance_id)
            if not state.conversation_active:
                # 已经自然结束: 无需中断, 直接发送
                self._send_now_locked(text, images=images)
                return self._state.snapshot(self._instance_id)

            self._steer_pending += 1
            try:
                request_id = str(uuid.uuid4())
                self._write_payload(build_interrupt_request(request_id))
                self._state.cancel_pending_approvals(
                    self._instance_id, reason="用户以引导消息中断当前轮"
                )
                self._state.append_event(
                    self._instance_id,
                    "control_request",
                    "interrupt",
                    data={"direction": "outbound", "request_id": request_id},
                )
            except Exception:
                self._steer_pending -= 1
                raise

        ended = self._turn_end.wait(timeout)

        with self._send_lock:
            try:
                self._check_open()
                if not ended:
                    raise SteerTimeoutError(
                        "已发出停止请求, 但当前轮在时限内未结束; 引导消息未发送, 请稍后重试"
                    )
                if self._state.get(self._instance_id).conversation_active:
                    raise BusyError("当前轮刚刚结束并开始了新轮次, 引导消息未发送")
                pending_model = self._model_switch.pending_model()
                if pending_model is not None:
                    raise BusyError(
                        f"模型切换尚未确认, 暂不能发送消息 (目标档位: {pending_model})"
                    )
                self._send_now_locked(text, images=images)
                return self._state.snapshot(self._instance_id)
            finally:
                self._steer_pending -= 1
                if self._steer_pending == 0:
                    try:
                        self._flush_next_queued_locked()
                    except Exception:
                        logger.warning(
                            "flush queued message after steer failed: instance=%s",
                            self._instance_id,
                            exc_info=True,
                        )

    def cancel_queued_message(self, message_id: str) -> dict[str, Any]:
        """取消一条尚未发送的排队消息."""
        with self._send_lock:
            self._check_open()
            removed = self._state.remove_queued_message(self._instance_id, message_id)
            if removed is None:
                raise QueuedMessageNotFoundError(self._instance_id, message_id)
            return self._state.snapshot(self._instance_id)

    def set_model(
        self, model: str, *, timeout: float = _MODEL_SWITCH_TIMEOUT_SECONDS
    ) -> dict[str, Any]:
        """运行时切换模型档位 (取值 = 系统设置里的可用模型, 由路由层校验).

        实测 ``set_model`` 是**实例级**控制请求, 不依赖轮次状态 —— 因此这里不查
        ``pending_approvals`` / ``conversation_active`` (与 :meth:`set_permission_mode` 同款)。
        唯一门禁是"同一时刻只允许一条在途切换": CLI 回执是全局 FIFO 且不带轮次标记,
        并发两条会互相顶替 request_id。

        锁内登记并写帧, **放锁后**等裁决 (否则等 15s 期间会把发送通道整个冻住)。

        Returns:
            dict: ``{"status": "applied", "model": 生效模型, "instance": 快照}``。

        Raises:
            ModelSwitchPendingError: 已有在途切换, 或本次超时未落账 (账本保留, 期间不能发消息)。
            ClosedCommunicatorError / SendingError: 通信器关闭或 stdin 写入失败。
            ModelSwitchRejectedError: CLI 明确拒绝。
        """
        request_id = str(uuid.uuid4())
        with self._send_lock:
            self._check_open()
            # begin() 在有一条未裁决时直接抛 ModelSwitchPendingError —— 即"同一时刻只允许一条"
            self._model_switch.begin(request_id, model)
            try:
                self._write_payload(build_set_model_request(request_id, model))
            except CommunicatorError:
                # 没写出去就不留账: 否则在途表挂到一个永远等不到的 request_id
                self._model_switch.discard(request_id)
                raise
        # 锁外等裁决; applied / rejected 之后槽位自然由下一次 begin() 回收,
        # 且 applied 后还要留一条记录接 CLI 重发的佐证 init, 所以这里不主动撤销。
        status = self._model_switch.await_verdict(request_id, timeout)
        if status is ModelSwitchStatus.PENDING:
            raise ModelSwitchPendingError(self._instance_id, model, request_id=request_id, timeout=timeout)
        return {
            "status": status.value,
            "model": self._model_switch.current_model(),
            "instance": self._state.snapshot(self._instance_id),
        }

    def get_context_usage(
        self, detail: str = "summary", *, timeout: float = _CONTEXT_USAGE_TIMEOUT_SECONDS
    ) -> dict[str, Any]:
        """向 CLI 查询当前上下文窗口用量 (只读, 不产生对话轮次).

        与 set_model 同款: 锁内登记并写帧, 放锁后等回执 —— 等 10s 期间不能让该实例
        的发送通道冻结。查询可与对话进行中并发, 不占 busy 判据, 也不改任何运行态。

        Returns:
            dict: CLI 原始用量对象 (camelCase), 由 schema 层归一化。

        Raises:
            ContextUsageTimeoutError / ContextUsageRejectedError: 见协调器。
            ClosedCommunicatorError / SendingError: 通信器关闭或 stdin 写入失败。
        """
        request_id = str(uuid.uuid4())
        with self._send_lock:
            self._check_open()
            self._context_usage.begin(request_id)
            try:
                self._write_payload(build_get_context_usage_request(request_id, detail))
            except CommunicatorError:
                # 没写出去就撤账, 否则等满 10s 才报超时
                self._context_usage.discard(request_id)
                raise
        return self._context_usage.await_usage(request_id, timeout)

    def resolve_approval(
        self,
        request_id: str,
        behavior: str,
        *,
        updated_input: dict[str, Any] | None = None,
        message: str | None = None,
    ) -> dict[str, Any]:
        """对一个挂起审批做出 allow/deny 决定并回写 CLI."""
        with self._send_lock:
            self._check_open()
            payload = self._approvals.build_response(
                request_id,
                behavior,
                updated_input=updated_input,
                message=message,
            )
            self._write_payload(payload)
            # CLI 已收到决定之后才落账状态, 保证顺序一致
            self._approvals.resolve(request_id, behavior, message=message)
            return self._state.snapshot(self._instance_id)

    def set_permission_mode(self, mode: str) -> dict[str, Any]:
        """主动切换权限模式 (发送 set_permission_mode 请求, 状态乐观更新)."""
        if mode not in ("plan", "default", "auto", "acceptEdits", "bypass"):
            raise ValueError(f"非法权限模式: {mode}")
        request_id = str(uuid.uuid4())
        with self._send_lock:
            self._check_open()
            self._write_payload(build_control_request(request_id, "set_permission_mode", mode))
            self._state.set_permission_mode(self._instance_id, mode)
            return self._state.snapshot(self._instance_id)

    def approvals(self) -> list[dict[str, Any]]:
        """当前挂起的审批列表."""
        self._check_open()
        return self._approvals.pending()

    def events(self, after: int = 0, limit: int | None = None) -> list[dict[str, Any]]:
        """增量事件日志 (seq > after)."""
        self._check_open()
        return self._state.query_events(self._instance_id, after=after, limit=limit)

    def messages(self, after: int = 0, limit: int | None = None) -> list[dict[str, Any]]:
        """对话消息视图 (messages 类事件)."""
        self._check_open()
        return self._state.message_history(self._instance_id, after=after, limit=limit)

    def tasks(self) -> dict[str, Any]:
        """子 agent 任务视图 (任务列表 + 活跃数 + 最近一轮聚合)."""
        self._check_open()
        return self._state.tasks_snapshot(self._instance_id)

    @property
    def is_closed(self) -> bool:
        return self._closed

    def is_bound_to(self, proc: Any) -> bool:
        """本通信器是否绑定在该进程对象上 (用 ``is`` 同一性判定).

        restart 换了新进程后, 旧通信器仍残留在模块级注册表里且不会被回收; 此时
        ``get_communicator_or_none`` 会返回那个**绑定在上代 proc** 上的陈旧通信器,
        复用它写 stdin 即触发"stdio 已关闭"。调用方拿到当前活进程后用本方法比对:
        不一致即陈旧, 应走 ``create_communicator`` 重建一个绑定到新 proc 的通信器。
        """
        return self._proc is proc

    # ------------------------------------------------------------ 内部

    def _send_now_locked(
        self, text: str, *, images: list[dict[str, Any]] | None = None
    ) -> None:
        """写 user 帧并推进运行态 (调用方必须持有 _send_lock)."""
        # 先清 turn-end 信号: 新轮从第一帧起就必须处于"未结束"状态
        self._turn_end.clear()
        try:
            self._write_payload(build_user_message(text, images=images))
        except Exception:
            self._turn_end.set()  # 没写出去 = 没有新轮, 别让等待者空等到超时
            raise
        # 写成功后才推进状态 (失败则实例保持 idle, 便于重试)
        self._state.start_turn(self._instance_id)
        self._state.append_event(
            self._instance_id,
            "user",
            None,
            data={"blocks": user_text_blocks(text, images=images), "direction": "outbound"},
        )

    def _flush_next_queued_locked(self) -> None:
        """若空闲且有排队消息, 发送队首 (调用方必须持有 _send_lock)."""
        if self._steer_pending:
            return
        self._check_open()
        state = self._state.get(self._instance_id)
        if state.conversation_active or not state.queued_messages:
            return
        if self._model_switch.pending_model() is not None:
            return
        item = self._state.pop_queued_message(self._instance_id)
        if item is None:
            return
        try:
            self._send_now_locked(item["text"], images=item.get("images"))
        except CommunicatorError:
            # 写失败: 放回队首, 等下一次轮次结束/发送再试
            self._state.restore_queued_message(self._instance_id, item)
            raise

    def _handle_turn_end(self) -> None:
        """dispatcher 收到 result 后的回调: 唤醒 steer 等待者并推进队列."""
        self._turn_end.set()
        with self._send_lock:
            if self._steer_pending:
                return
            try:
                self._flush_next_queued_locked()
            except Exception:
                logger.warning(
                    "flush queued message failed: instance=%s",
                    self._instance_id,
                    exc_info=True,
                )

    def _write_payload(self, payload: dict[str, Any]) -> None:
        try:
            self._writer.ensure_open()
            self._writer.write_payload(payload)
        except WriterClosedError as exc:
            raise ClosedCommunicatorError(f"实例 stdio 已关闭: {self._instance_id}") from exc
        except WriterError as exc:
            raise SendingError(f"写入 stdin 失败: {exc}") from exc

    def _drain_loop(self, stop_event) -> None:
        """消费 reader 队列并交给 dispatcher; reader 停止且队列空时退出."""
        while not stop_event.is_set():
            try:
                message = self._reader.get(timeout=_DRAIN_POLL_SECONDS)
            except queue.Empty:
                if self._reader.peek_stopped():
                    break
                continue
            except ReaderStopped:
                break
            try:
                self._dispatcher.handle(message)
            except Exception:
                logger.exception("dispatch error: instance=%s", self._instance_id)


# ---------------------------------------------------------------- 模块级注册表

_INSTANCES: dict[str, InstanceCommunicator] = {}
_REGISTRY_LOCK = threading.Lock()


def create_communicator(instance_id: str, proc: Any, state: GlobalInstanceState) -> InstanceCommunicator:
    """创建并启动一个实例的通信器 (ProcessManager create 后调用)."""
    communicator = InstanceCommunicator(instance_id, proc, state).start()
    with _REGISTRY_LOCK:
        previous = _INSTANCES.get(instance_id)
        if previous is not None:
            previous.close()
        _INSTANCES[instance_id] = communicator
    return communicator


def get_communicator(instance_id: str) -> InstanceCommunicator:
    """取回实例的通信器; 不存在抛 KeyError (上层转 404)."""
    with _REGISTRY_LOCK:
        return _INSTANCES[instance_id]


def get_communicator_or_none(instance_id: str) -> InstanceCommunicator | None:
    with _REGISTRY_LOCK:
        return _INSTANCES.get(instance_id)


def remove_communicator(instance_id: str) -> bool:
    """移除并关闭实例的通信器 (ProcessManager terminate 后调用)."""
    with _REGISTRY_LOCK:
        communicator = _INSTANCES.pop(instance_id, None)
    if communicator is not None:
        communicator.close()
        return True
    return False


def communicator_count() -> int:
    with _REGISTRY_LOCK:
        return len(_INSTANCES)


def close_all_communicators() -> None:
    """关闭全部通信器 (应用 shutdown 收尾)."""
    with _REGISTRY_LOCK:
        items = list(_INSTANCES.items())
        _INSTANCES.clear()
    for _, communicator in items:
        communicator.close()