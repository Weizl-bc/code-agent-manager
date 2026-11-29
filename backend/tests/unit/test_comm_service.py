"""服务层端到端单元测试 — 用内存管道伪造 CLI 子进程进程.

覆盖: NDJSON 解析 (含 control_request 嵌套 subtype)、事件日志扁平化读视图、
send_message → init → approval → resolve_approval → result 的完整链路。
设计上不接触真正的 claude.cmd (那属于 integration 测试)。

与 GitHub Actions Windows runner 同级的方式构建线程安全断言:
每个用例自行 new 一套管道/实例, 互不共享。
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
from app.services.communicator import InstanceCommunicator
from app.models.ndjson_messages import parse_stream_line


def _pipe_text(fd: int, mode: str):
    return os.fdopen(fd, mode, encoding="utf-8", newline="\n")


def _wait_until(cond, timeout: float = 3.0, interval: float = 0.02) -> bool:
    """轮询等待条件成立 (管道线程不可 join 到断言, 用它做收敛)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(interval)
    return False


class FakeCli:
    """用 os.pipe 模拟 claude.cmd 子进程 (stdout=pipe, stdin=pipe)."""

    def __init__(self) -> None:
        r_stdout, w_stdout = os.pipe()
        r_stdin, w_stdin = os.pipe()
        self.stdout = _pipe_text(r_stdout, "r")
        self.stdin = _pipe_text(w_stdin, "w")
        self._sim_in = _pipe_text(r_stdin, "r")
        self._sim_out = _pipe_text(w_stdout, "w")
        self.received: list[str] = []
        self._lock = threading.Lock()

    def start(self, replies: list[dict]) -> None:
        """读侧线程持续收集 stdin 行; 写侧线程在收到首条 user 消息后顺序写出 replies."""

        def _read_loop():
            try:
                for line in self._sim_in:
                    with self._lock:
                        self.received.append(line)
            finally:
                try:
                    self._sim_in.close()
                except OSError:
                    pass

        def _write():
            while True:
                with self._lock:
                    has_user = any('"user"' in l for l in self.received)
                if has_user:
                    break
                time.sleep(0.01)
            for r in replies:
                self._sim_out.write(json.dumps(r) + "\n")
                self._sim_out.flush()
            self._sim_out.close()

        reader = threading.Thread(target=_read_loop, daemon=True)
        writer = threading.Thread(target=_write, daemon=True)
        reader.start()
        writer.start()
        self.thread = reader

    def close_pipes(self) -> None:
        for f in (self.stdout, self.stdin, self._sim_in, self._sim_out):
            try:
                f.close()
            except (OSError, ValueError):
                pass


@pytest.fixture
def store() -> GlobalInstanceState:
    registry = InstanceRegistry()
    registry.register(Instance(name="t", project_path=".", permission_mode="plan", id="i1"))
    gs = GlobalInstanceState(registry=registry)
    gs.register("i1", permission_mode="plan")
    return gs


def test_parse_control_request_nested_subtype():
    """control_request 的 subtype 嵌在 request 内, 必须被解析出来 (回归)."""
    raw = json.dumps(
        {
            "type": "control_request",
            "request_id": "r-1",
            "request": {"subtype": "can_use_tool", "tool_name": "Read", "input": {"file_path": "a.txt"}},
        }
    )
    msg = parse_stream_line(raw)
    assert msg is not None
    assert msg.msg_type == "control_request"
    assert msg.subtype == "can_use_tool"


def test_message_history_uses_flattened_blocks(store):
    """ConversationEvent.data 被扁平化到顶层, message_history 必须能读到 blocks (回归)."""
    gs: GlobalInstanceState = store
    gs.append_event("i1", "assistant", None, data={"blocks": [{"type": "text", "text": "hi"}]})
    msgs = gs.message_history("i1")
    assert len(msgs) == 1
    assert msgs[0]["blocks"] == [{"type": "text", "text": "hi"}]


def test_full_messaging_roundtrip(store):
    """完整链路: 发消息 → init 落库 → 审批挂起 → allow → 结果记入 last_result."""
    gs: GlobalInstanceState = store
    cli = FakeCli()
    cli.start(
        [
            {"type": "system", "subtype": "init", "session_id": "s1", "model": "model-x"},
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": "planning"},
                        {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "a.txt"}},
                    ],
                },
            },
            {
                "type": "control_request",
                "request_id": "a-1",
                "request": {"subtype": "can_use_tool", "tool_name": "Read", "input": {"file_path": "a.txt"}},
            },
            {"type": "result", "subtype": "success", "total_cost_usd": 0.05, "num_turns": 2},
        ]
    )
    comm = InstanceCommunicator("i1", cli, gs).start()
    try:
        comm.send_message("读一下 a.txt")

        assert _wait_until(lambda: gs.get("i1").last_result is not None)

        # init 消息注册到 Instance
        assert gs.registry.get("i1").model == "model-x"
        # 审批挂起
        approvals = comm.approvals()
        assert len(approvals) == 1 and approvals[0]["request_id"] == "a-1"
        # 事件全链路
        types = [(e["type"], e.get("subtype")) for e in comm.events()]
        assert ("user", None) in types
        assert ("system", "init") in types
        assert ("assistant", None) in types
        assert ("control_request", "can_use_tool") in types
        assert ("result", "success") in types
        # 消息视图带 blocks
        msgs = {m["type"]: m["blocks"] for m in comm.messages()}
        assert any(b["type"] == "tool_use" for b in msgs["assistant"])
        # 落库 last_result
        assert gs.get("i1").last_result["total_cost_usd"] == 0.05

        # allow → control_response 写回 stdin
        comm.resolve_approval("a-1", "allow", updated_input={"file_path": "a.txt"})
        assert _wait_until(lambda: len(cli.received) >= 2)
        resp = json.loads(cli.received[1])
        assert resp["type"] == "control_response"
        assert resp["response"]["response"]["behavior"] == "allow"
        assert comm.approvals() == []
    finally:
        comm.close()
        cli.close_pipes()


def test_init_event_passes_through_slash_commands_and_tools(store):
    """init 事件透传 slash_commands/tools/agents 给前端 (为 slash 菜单提供数据)."""
    gs: GlobalInstanceState = store
    # 按真实创建流程注册实例 (registry 元数据 + 运行时状态)
    gs.registry.register(Instance(name="t-init", project_path=".", permission_mode="plan", id="i-init"))
    gs.register("i-init", permission_mode="plan")
    cli = FakeCli()
    cli.start(
        [
            {
                "type": "system",
                "subtype": "init",
                "session_id": "s-init",
                "model": "model-x",
                "permissionMode": "default",
                "cwd": r"D:\tmp\probe",
                "tools": ["Read", "Grep"],
                "slash_commands": ["demo-skill", "/clear", "deep-research"],
                "agents": ["general-purpose"],
            },
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "idle"}],
                },
            },
            {"type": "result", "subtype": "success", "total_cost_usd": 0.0, "num_turns": 1},
        ]
    )
    comm = InstanceCommunicator("i-init", cli, gs).start()
    try:
        comm.send_message("hi")
        assert _wait_until(lambda: gs.get("i-init").last_result is not None)

        init_ev = next(
            e for e in comm.events()
            if e["type"] == "system" and e.get("subtype") == "init"
        )
        # 事件 dict 是扁平结构: projection 字段 (data) 展开到顶层
        assert init_ev["slash_commands"] == ["demo-skill", "/clear", "deep-research"]
        assert init_ev["tools"] == ["Read", "Grep"]
        assert init_ev["agents"] == ["general-purpose"]
        assert init_ev["cwd"] == r"D:\tmp\probe"
        # 注册表同时固化了会话信息
        assert gs.registry.get("i-init").session_id == "s-init"
    finally:
        comm.close()
        cli.close_pipes()


def test_deny_approval_writes_deny_response(store):
    """deny → control_response 携带 reason 写回 stdin, 审批清空."""
    gs: GlobalInstanceState = store
    cli = FakeCli()
    cli.start(
        [
            {
                "type": "control_request",
                "request_id": "d-1",
                "request": {"subtype": "can_use_tool", "tool_name": "Bash", "input": {"command": "rm -rf /"}},
            }
        ]
    )
    comm = InstanceCommunicator("i1", cli, gs).start()
    try:
        comm.send_message("执行命令")
        assert _wait_until(lambda: len(comm.approvals()) == 1)
        comm.resolve_approval("d-1", "deny", message="危险命令")
        assert _wait_until(lambda: len(cli.received) >= 2)
        resp = json.loads(cli.received[1])
        assert resp["response"]["response"]["behavior"] == "deny"
        assert resp["response"]["response"]["message"] == "危险命令"
        assert comm.approvals() == []
    finally:
        comm.close()
        cli.close_pipes()