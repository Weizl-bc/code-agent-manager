"""停止 / 排队 / 直接引导 的服务层测试 (可交互的假 CLI).

与 test_comm_service.FakeCli 的"一次性脚本"不同, 这里的假 CLI 允许测试在任意
时刻注入 stdout 帧 —— interrupt 的 result、排队的轮次结束都发生在我们写帧之后。
"""

from __future__ import annotations

import json
import os
import threading
import time

import pytest

from app.core.global_state import GlobalInstanceState
from app.core.instance_registry import InstanceRegistry
from app.models.instance import Instance
from app.models.ndjson_messages import build_interrupt_request
from app.services.communicator import (
    InstanceCommunicator,
    QueuedMessageNotFoundError,
    SteerTimeoutError,
)


def _pipe_text(fd: int, mode: str):
    return os.fdopen(fd, mode, encoding="utf-8", newline="\n")


def _wait_until(cond, timeout: float = 3.0, interval: float = 0.02) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(interval)
    return False


class InteractiveFakeCli:
    """双向管道假进程: 测试随时 emit stdout 帧, 随时读 stdin 帧."""

    def __init__(self) -> None:
        r_stdout, w_stdout = os.pipe()
        r_stdin, w_stdin = os.pipe()
        self.stdout = _pipe_text(r_stdout, "r")
        self.stdin = _pipe_text(w_stdin, "w")
        self._sim_in = _pipe_text(r_stdin, "r")
        self._sim_out = _pipe_text(w_stdout, "w")
        self.received: list[dict] = []
        self._lock = threading.Lock()

    def start(self) -> "InteractiveFakeCli":
        def _read_loop():
            try:
                for line in self._sim_in:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        payload = json.loads(line)
                    except ValueError:
                        continue
                    with self._lock:
                        self.received.append(payload)
            finally:
                try:
                    self._sim_in.close()
                except OSError:
                    pass

        threading.Thread(target=_read_loop, daemon=True).start()
        return self

    def emit(self, payload: dict) -> None:
        with self._lock:
            self._sim_out.write(json.dumps(payload) + "\n")
            self._sim_out.flush()

    def snapshot_received(self) -> list[dict]:
        with self._lock:
            return list(self.received)

    def user_texts(self) -> list[str]:
        texts = []
        for payload in self.snapshot_received():
            if payload.get("type") != "user":
                continue
            content = (payload.get("message") or {}).get("content") or []
            texts.append("".join(b.get("text", "") for b in content if isinstance(b, dict)))
        return texts

    def control_subtypes(self) -> list[str]:
        return [
            (p.get("request") or {}).get("subtype")
            for p in self.snapshot_received()
            if p.get("type") == "control_request"
        ]

    def close_output(self) -> None:
        """先关 stdout 写端让 reader 读到 EOF — 否则 Windows 上 close(stdout) 会等锁."""
        try:
            self._sim_out.close()
        except (OSError, ValueError):
            pass

    def close_pipes(self) -> None:
        for f in (self.stdout, self.stdin, self._sim_in, self._sim_out):
            try:
                f.close()
            except (OSError, ValueError):
                pass


@pytest.fixture
def gs() -> GlobalInstanceState:
    registry = InstanceRegistry()
    registry.register(Instance(name="t", project_path=".", permission_mode="plan", id="i1"))
    state = GlobalInstanceState(registry=registry)
    state.register("i1", permission_mode="plan")
    return state


@pytest.fixture
def cli() -> InteractiveFakeCli:
    fake = InteractiveFakeCli().start()
    yield fake
    fake.close_pipes()


def _make_comm(gs: GlobalInstanceState, cli: InteractiveFakeCli) -> InstanceCommunicator:
    return InstanceCommunicator("i1", cli, gs).start()


def _result(subtype: str = "success") -> dict:
    return {
        "type": "result",
        "subtype": subtype,
        "total_cost_usd": 0.01,
        "num_turns": 1,
        "is_error": subtype != "success",
    }


def test_build_interrupt_request_shape():
    assert build_interrupt_request("r-1") == {
        "type": "control_request",
        "request_id": "r-1",
        "request": {"subtype": "interrupt"},
    }


def test_interrupt_cancels_approvals_and_ends_turn(gs, cli):
    comm = _make_comm(gs, cli)
    try:
        comm.send_message("first")
        cli.emit(
            {
                "type": "control_request",
                "request_id": "a-1",
                "request": {"subtype": "can_use_tool", "tool_name": "Bash", "input": {}},
            }
        )
        assert _wait_until(lambda: len(comm.approvals()) == 1)

        comm.interrupt()

        # 挂起审批立即作废; interrupt 信封已写入 (fake 读侧线程异步, 需等待)
        assert comm.approvals() == []
        assert _wait_until(lambda: "interrupt" in cli.control_subtypes())
        interrupt_id = next(
            p["request_id"]
            for p in cli.snapshot_received()
            if p.get("type") == "control_request"
            and (p.get("request") or {}).get("subtype") == "interrupt"
        )
        cli.emit(
            {
                "type": "control_response",
                "response": {
                    "subtype": "success",
                    "request_id": interrupt_id,
                    "response": {"still_queued": []},
                },
            }
        )
        cli.emit(_result("error_during_execution"))

        assert _wait_until(lambda: not gs.get("i1").conversation_active)
        assert gs.get("i1").last_result["subtype"] == "error_during_execution"
        assert gs.get("i1").pending_approvals == []
    finally:
        cli.close_output()
        comm.close()


def test_queue_waits_for_result_then_sends(gs, cli):
    comm = _make_comm(gs, cli)
    try:
        comm.send_message("first")
        snapshot = comm.send_message("second", mode="queue")

        assert snapshot["queued_messages"][0]["text"] == "second"
        assert _wait_until(lambda: cli.user_texts() == ["first"])

        cli.emit(_result())

        assert _wait_until(lambda: cli.user_texts() == ["first", "second"])
        # 队列清空并进入新一轮
        assert gs.get("i1").queued_messages == []
        assert gs.get("i1").conversation_active is True
    finally:
        cli.close_output()
        comm.close()


def test_steer_interrupts_then_sends_before_queue(gs, cli):
    comm = _make_comm(gs, cli)
    try:
        comm.send_message("first")
        comm.send_message("queued", mode="queue")

        outcome: list[object] = []

        def _run_steer() -> None:
            try:
                outcome.append(comm.steer("guide", timeout=5.0))
            except Exception as exc:  # pragma: no cover - 失败时用作断言信息
                outcome.append(exc)

        worker = threading.Thread(target=_run_steer, daemon=True)
        worker.start()
        assert _wait_until(lambda: "interrupt" in cli.control_subtypes())

        cli.emit(_result("error_during_execution"))
        worker.join(timeout=5)

        assert outcome and not isinstance(outcome[0], Exception)
        # 引导消息先发; 排队消息仍保留, 等引导轮结束后再发
        assert _wait_until(lambda: cli.user_texts() == ["first", "guide"])
        assert [item["text"] for item in gs.get("i1").queued_messages] == ["queued"]

        cli.emit(_result())
        assert _wait_until(lambda: cli.user_texts() == ["first", "guide", "queued"])
    finally:
        worker.join(timeout=5)
        cli.close_output()
        comm.close()


def test_steer_times_out_without_losing_message(gs, cli):
    comm = _make_comm(gs, cli)
    try:
        comm.send_message("first")
        with pytest.raises(SteerTimeoutError):
            comm.steer("guide", timeout=0.1)
        assert _wait_until(lambda: cli.user_texts() == ["first"])
        # 中断仍已发出, 轮次结束后可继续
        cli.emit(_result("error_during_execution"))
        assert _wait_until(lambda: not gs.get("i1").conversation_active)
    finally:
        cli.close_output()
        comm.close()


def test_cancel_queued_message(gs, cli):
    comm = _make_comm(gs, cli)
    try:
        comm.send_message("first")
        snapshot = comm.send_message("second", mode="queue")
        message_id = snapshot["queued_messages"][0]["id"]

        comm.cancel_queued_message(message_id)
        assert gs.get("i1").queued_messages == []
        with pytest.raises(QueuedMessageNotFoundError):
            comm.cancel_queued_message(message_id)
    finally:
        cli.close_output()
        comm.close()
