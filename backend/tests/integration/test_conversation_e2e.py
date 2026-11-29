"""端到端集成测试 — 全栈 HTTP ↔ 双向 NDJSON 协议.

不依赖真实 claude CLI: 用 ``MockCliPopen`` 提供真实 OS 管道 + 脚本化响应线程,
以 ``subprocess.Popen`` 同款接口驱动 ProcessManager, 串联:
    instances API (create/get/list/terminate)
    + conversation API (send_message / resolve_approval / set_permission_mode)
    + 服务层 (reader 线程 → dispatcher → global_state / writer → stdin)

覆盖链路:
    create → send_message → approval pending → resolve(allow/deny) → result/idle
    → 第二轮 send_message → busy(有挂起审批时拒绝) → terminate → communicate 关闭
"""

from __future__ import annotations

import json
import os
import random
import subprocess
import threading
import time
from io import StringIO

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.conversation import (
    router as conversation_router,
    set_global_state as conversation_set_global_state,
    set_process_manager as conversation_set_process_manager,
)
from app.api.instances import (
    router as instances_router,
    set_global_state as instances_set_global_state,
    set_process_manager as instances_set_process_manager,
)
from app.config.claude_config import ClaudeConfig
from app.core.global_state import GlobalInstanceState
from app.core.instance_registry import InstanceRegistry
from app.core.process_manager import ProcessManager


def wait_until(predicate, timeout: float = 5.0, interval: float = 0.02) -> bool:
    """Poll *predicate* until truthy or timeout elapses."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


class MockCliPopen:
    """在真实 OS 管道上运行的脚本化 "claude CLI" 进程替身.

    对 ProcessManager 只暴露它与 ``subprocess.Popen`` 相同的表面 (pid / poll /
    wait / stdin / stdout / terminate...), 内部用一个 daemon 线程按收到的 payload
    逐行回写剧本化的 NDJSON, 与 API 侧 reader/writer 全链路打通:

    · type=user             → system.init + assistant + can_use_tool 审批
    · type=control_response → user(tool_result) + assistant + result(回合结束)
    · type=control_request  (set_permission_mode) → result 回执
    · type=control_request  (set_model) → control_response, 行为由 ``model_switch_mode`` 决定
    """

    # set_model 剧本: success (回执+佐证 init) / error (拒绝) / silence (吞掉不回)
    model_switch_mode = "success"

    def __init__(self, *args, **kwargs) -> None:
        # 两组真实匿名管道: stdin(API→CLI), stdout(CLI→API)
        stdin_read_fd, stdin_write_fd = os.pipe()
        stdout_read_fd, stdout_write_fd = os.pipe()
        self.stdin = os.fdopen(stdin_write_fd, "w", encoding="utf-8", buffering=1)
        self.stdout = os.fdopen(stdout_read_fd, "r", encoding="utf-8", buffering=1)
        self.stderr = StringIO()  # 本测试不使用 stderr, 保持 Popen 表面完整
        self.pid = random.randint(1000, 60000)

        self._cli_stdin = os.fdopen(stdin_read_fd, "r", encoding="utf-8")
        self._cli_stdout = os.fdopen(stdout_write_fd, "w", encoding="utf-8", buffering=1)
        self._returncode: int | None = None
        self._stop = threading.Event()
        self._req_counter = 0
        self._lock = threading.Lock()
        self._thread = threading.Thread(
            target=self._run,
            name=f"mock-cli-{self.pid}",
            daemon=True,
        )
        self._thread.start()

    # ------------------------------------------------------------ Popen 表面

    def poll(self) -> int | None:
        return self._returncode

    def wait(self, timeout: float | None = None) -> int:
        if timeout is not None and not self._stop.wait(timeout):
            raise subprocess.TimeoutExpired(self.pid, timeout)
        self._stop.wait()
        return self._returncode if self._returncode is not None else (0 if self._stop.is_set() else 127)

    def terminate(self) -> None:
        self._shutdown(0)

    def kill(self) -> None:
        self._shutdown(0)

    # ------------------------------------------------------------ 脚本化协议

    def _run(self) -> None:
        for line in self._cli_stdin:
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except ValueError:
                continue
            ptype = payload.get("type")
            if ptype == "user":
                self._on_user_message()
            elif ptype == "control_response":
                self._on_control_response()
            elif ptype == "control_request":
                request = payload.get("request") or {}
                if request.get("subtype") == "set_model":
                    self._on_set_model(payload.get("request_id"), request.get("model"))
                    continue
                # set_permission_mode 等主动控制 → 回一帧 result 结束
                self._write_line(
                    {"type": "result", "subtype": "success", "total_cost_usd": 0.0, "num_turns": 0}
                )

    def _on_set_model(self, request_id: str | None, model: str | None) -> None:
        mode = type(self).model_switch_mode
        if mode == "silence":
            return
        if mode == "error":
            self._write_line(
                {
                    "type": "control_response",
                    "response": {
                        "subtype": "error",
                        "request_id": request_id,
                        "error_type": "invalid_model",
                        "message": f"model {model} not available",
                    },
                }
            )
            return
        self._write_line(
            {
                "type": "control_response",
                "response": {
                    "subtype": "success",
                    "request_id": request_id,
                    "response": {"subtype": "set_model", "model": model},
                },
            }
        )
        # 真机实测: 切换成功后 CLI 重发一帧 system/init, model 是解析后的具体模型名
        self._write_line(
            {
                "type": "system",
                "subtype": "init",
                "session_id": "sess-switch-1",
                "model": "claude-opus-5",
                "permissionMode": "default",
            }
        )

    def _on_user_message(self) -> None:
        with self._lock:
            self._req_counter += 1
            rid = f"req-{self._req_counter}"
        self._write_line(
            {"type": "system", "subtype": "init", "session_id": f"sess-{rid}", "model": "claude-sonnet-5"}
        )
        self._write_line(
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "正在处理请求……"}],
                },
            }
        )
        self._write_line(
            {
                "type": "control_request",
                "request_id": rid,
                "request": {
                    "subtype": "can_use_tool",
                    "tool_name": "Bash",
                    "description": "列出目录内容",
                    "input": {"command": "ls -la"},
                    "permission_suggestions": [{"tool_name": "Bash", "suggestion": "allowOnce"}],
                },
            }
        )

    def _on_control_response(self) -> None:
        self._write_line(
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [{"type": "tool_result", "content": "模拟命令执行成功"}],
                },
            }
        )
        self._write_line(
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "已确认, 继续执行。"}],
                },
            }
        )
        self._write_line(
            {"type": "result", "subtype": "success", "total_cost_usd": 0.02, "num_turns": 2}
        )

    # ------------------------------------------------------------ 内部工具

    def _write_line(self, payload: dict) -> None:
        self._cli_stdout.write(json.dumps(payload, ensure_ascii=False))
        self._cli_stdout.write("\n")
        self._cli_stdout.flush()

    def _shutdown(self, code: int) -> None:
        if self._returncode is not None:
            return
        self._returncode = code
        self._stop.set()
        try:
            # 关闭 API 侧写端 → CLI 线程 stdin 读 EOF 后退出
            self.stdin.close()
            self._cli_stdout.close()
        except OSError:
            pass
        self._thread.join(timeout=5)


@pytest.fixture
def api_layer(tmp_path):
    """构造 FastAPI 应用并注入 fake-Popen 的 PM/GS, 返回 (client, pm)."""
    registry = InstanceRegistry()
    state = GlobalInstanceState(registry=registry)
    pm = ProcessManager(registry=registry, claude_config=ClaudeConfig(), state_store=state)
    pm._popen = MockCliPopen

    instances_set_process_manager(pm)
    instances_set_global_state(state)
    conversation_set_process_manager(pm)
    conversation_set_global_state(state)

    app = FastAPI(docs_url=None, redoc_url=None)
    app.include_router(instances_router)
    app.include_router(conversation_router)

    with TestClient(app) as client:
        yield client, pm
    pm.terminate_all()


def _create(client, project_path: str, name: str = "e2e") -> str:
    resp = client.post(
        "/api/instances",
        json={"name": name, "project_path": project_path, "permission_mode": "default"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _wait_approval(client, instance_id: str, expect_count: int = 1) -> list[dict]:
    ok = wait_until(
        lambda: len(client.get(f"/api/instances/{instance_id}/approvals").json()) == expect_count
    )
    assert ok, "approval 未在超时时间内到达"
    return client.get(f"/api/instances/{instance_id}/approvals").json()


class TestConversationE2E:
    def test_full_flow_create_send_approve_terminate(self, api_layer, tmp_path):
        client, _ = api_layer
        instance_id = _create(client, str(tmp_path))

        # 1) 发送消息 -> 回合激活
        resp = client.post(f"/api/instances/{instance_id}/messages", json={"text": "读取当前目录"})
        assert resp.status_code == 200, resp.text
        snap = resp.json()
        assert snap["conversation_active"] is True
        # Mock CLI 可能在响应返回前就发出审批帧, 两种中间态都合法
        assert snap["turn_activity"] in ("thinking", "executing", "waiting_approval")

        # 2) 审批挂起; 消息视图已有 user+assistant
        approvals = _wait_approval(client, instance_id)
        assert approvals[0]["tool_name"] == "Bash"
        assert approvals[0]["status"] == "pending"

        msg_types = [m["type"] for m in client.get(f"/api/instances/{instance_id}/messages").json()]
        assert msg_types == ["user", "assistant"]

        events = client.get(f"/api/instances/{instance_id}/events", params={"after": 0}).json()
        event_types = [e["type"] for e in events]
        assert "system" in event_types, "应已记录 system/init 事件"
        assert "control_request" in event_types
        assert any(e.get("subtype") == "init" for e in events if e["type"] == "system")

        # 3) allow 审批 -> CLI 回 result -> 回到 idle
        req_id = approvals[0]["request_id"]
        resp = client.post(
            f"/api/instances/{instance_id}/approvals/{req_id}/resolve",
            json={"behavior": "allow", "updated_input": {"command": "ls -la"}},
        )
        assert resp.status_code == 200, resp.text

        ok = wait_until(lambda: client.get(f"/api/instances/{instance_id}").json()["status"] == "idle")
        assert ok, "allow 后未在超时时间内回到 idle"
        snap = client.get(f"/api/instances/{instance_id}").json()
        assert snap["conversation_active"] is False
        assert snap["last_result"] is not None
        assert snap["last_result"]["subtype"] == "success"
        assert client.get(f"/api/instances/{instance_id}/approvals").json() == []

        # 回合结束后消息视图完整 (user/assistant/user(tool_result)/assistant)
        msg_types = [m["type"] for m in client.get(f"/api/instances/{instance_id}/messages").json()]
        assert msg_types == ["user", "assistant", "user", "assistant"]

        # 4) 第二轮: 有新审批挂起时, 消息被 BusyError 拒绝
        resp = client.post(f"/api/instances/{instance_id}/messages", json={"text": "继续执行"})
        assert resp.status_code == 200, resp.text
        approvals = _wait_approval(client, instance_id, expect_count=1)
        assert approvals[0]["request_id"] != req_id

        resp = client.post(f"/api/instances/{instance_id}/messages", json={"text": "应该在忙"})
        assert resp.status_code == 409, resp.text

        # 5) terminate -> 状态停机, 通信随即不可用
        resp = client.delete(f"/api/instances/{instance_id}")
        assert resp.status_code == 200
        assert resp.json()["status"] == "stopped"

        resp = client.post(f"/api/instances/{instance_id}/messages", json={"text": "hi"})
        assert resp.status_code == 409, "实例已停止, 通信应被拒绝"

    def test_deny_approval_round(self, api_layer, tmp_path):
        client, _ = api_layer
        instance_id = _create(client, str(tmp_path))

        resp = client.post(f"/api/instances/{instance_id}/messages", json={"text": "执行命令"})
        assert resp.status_code == 200
        approvals = _wait_approval(client, instance_id)
        req_id = approvals[0]["request_id"]

        resp = client.post(
            f"/api/instances/{instance_id}/approvals/{req_id}/resolve",
            json={"behavior": "deny", "message": "不允许执行该命令"},
        )
        assert resp.status_code == 200, resp.text
        assert wait_until(lambda: client.get(f"/api/instances/{instance_id}").json()["status"] == "idle")
        assert client.get(f"/api/instances/{instance_id}/approvals").json() == []

    def test_steer_mode_dispatches_to_steer(self, api_layer, tmp_path):
        """POST /messages mode=steer 必须走 steer 中断链路 (回归: 曾被 send_message 拒绝)."""
        client, _ = api_layer
        instance_id = _create(client, str(tmp_path))
        client.post(f"/api/instances/{instance_id}/messages", json={"text": "第一个任务"})
        _wait_approval(client, instance_id)

        resp = client.post(
            f"/api/instances/{instance_id}/messages",
            json={"text": "改成这个任务", "mode": "steer"},
        )
        assert resp.status_code == 200, resp.text
        snap = resp.json()
        assert snap["conversation_active"] is True
        assert snap["queued_messages"] == []

        events = client.get(f"/api/instances/{instance_id}/events", params={"after": 0}).json()
        assert any(
            e["type"] == "control_request" and e.get("subtype") == "interrupt"
            for e in events
        )
        outbound = [e for e in events if e["type"] == "user" and e.get("direction") == "outbound"]
        assert outbound[-1]["blocks"][0]["text"] == "改成这个任务"
        # 中断作废旧审批, 新一轮重新挂起
        approvals = _wait_approval(client, instance_id)
        assert len(approvals) == 1

    def test_approval_already_resolved_conflict(self, api_layer, tmp_path):
        """同一 request_id 重复决策 → 409 (防重复向 CLI 写 control_response)."""
        client, _ = api_layer
        instance_id = _create(client, str(tmp_path))
        client.post(f"/api/instances/{instance_id}/messages", json={"text": "执行命令"})
        approvals = _wait_approval(client, instance_id)
        req_id = approvals[0]["request_id"]

        resp = client.post(
            f"/api/instances/{instance_id}/approvals/{req_id}/resolve",
            json={"behavior": "deny", "message": "拒绝"},
        )
        assert resp.status_code == 200

        resp = client.post(
            f"/api/instances/{instance_id}/approvals/{req_id}/resolve",
            json={"behavior": "allow", "updated_input": {}},
        )
        assert resp.status_code == 409, resp.text

    def test_set_permission_mode_round(self, api_layer, tmp_path):
        client, _ = api_layer
        instance_id = _create(client, str(tmp_path))

        resp = client.patch(
            f"/api/instances/{instance_id}/permission", json={"mode": "auto"}
        )
        assert resp.status_code == 200, resp.text

        snap = client.get(f"/api/instances/{instance_id}").json()
        assert snap["permission_mode"] == "auto"

    def test_send_message_empty_rejected(self, api_layer, tmp_path):
        client, _ = api_layer
        instance_id = _create(client, str(tmp_path))
        resp = client.post(
            f"/api/instances/{instance_id}/messages", json={"text": "  \n "}
        )
        assert resp.status_code == 422, resp.text

    def test_restart_rebuilds_stale_communicator(self, api_layer, tmp_path):
        """回归: restart 只换底层 Popen, 不清模块级通信器注册表.

        第一轮发过消息后, 旧通信器 (绑定 proc1) 残留在注册表里; terminate 又把
        proc1 的 stdin 关掉了。修复前, _ensure_communicator 见注册表有通信器即直接复用,
        写 stdin 触发 ensure_open → "实例 stdio 已关闭" (410), 表现为"重启了还起不来"。
        修复后用 is_bound_to 比对进程同一性, 不一致即重建绑定到新 proc2 的通信器。
        """
        client, _ = api_layer
        instance_id = _create(client, str(tmp_path))

        # 第一轮: 发消息 → allow → idle, 通信器就此登记 (绑定 proc1)
        client.post(f"/api/instances/{instance_id}/messages", json={"text": "读取当前目录"})
        approvals = _wait_approval(client, instance_id)
        req_id = approvals[0]["request_id"]
        client.post(
            f"/api/instances/{instance_id}/approvals/{req_id}/resolve",
            json={"behavior": "allow", "updated_input": {"command": "ls -la"}},
        )
        assert wait_until(
            lambda: client.get(f"/api/instances/{instance_id}").json()["status"] == "idle"
        )

        # restart: terminate 关掉 proc1 stdin → _spawn 起新 proc2
        resp = client.post(f"/api/instances/{instance_id}/restart")
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "idle"

        # 再发消息: 修复前这里 410 "实例 stdio 已关闭"; 修复后重建到 proc2, 正常开新轮
        resp = client.post(f"/api/instances/{instance_id}/messages", json={"text": "再读一次目录"})
        assert resp.status_code == 200, resp.text
        assert resp.json()["conversation_active"] is True


class _FakeModelSettings:
    """不碰数据库的模型清单替身: 只放行 opus[1m] (路由校验用)."""

    def resolve_request_model(self, model: str | None) -> str:
        if model != "opus[1m]":
            raise ValueError(f"模型 {model} 不在可用清单内")
        return model


@pytest.fixture
def fake_model_settings(monkeypatch) -> None:
    from app.api import conversation as conversation_module

    monkeypatch.setattr(conversation_module, "get_model_settings", lambda: _FakeModelSettings())


@pytest.fixture
def model_switch_mode(request, monkeypatch) -> str:
    """按参数设置 MockCliPopen 的 set_model 剧本, 测试结束自动还原."""
    mode = request.param
    monkeypatch.setattr(MockCliPopen, "model_switch_mode", mode)
    return mode


class TestModelSwitchE2E:
    """PATCH /api/instances/{id}/model 的全链路 (CLI 裁决 → 落账)."""

    @pytest.mark.parametrize("model_switch_mode", ["success"], indirect=True)
    def test_switch_applies_on_success_verdict(self, api_layer, tmp_path, fake_model_settings, model_switch_mode):
        client, _ = api_layer
        instance_id = _create(client, str(tmp_path))
        initial_model = client.get(f"/api/instances/{instance_id}").json()["model"]

        # 回合进行中发起切换: 真机已证 set_model 不必等回合, 200 应同步返回
        client.post(f"/api/instances/{instance_id}/messages", json={"text": "先忙起来"})
        resp = client.patch(f"/api/instances/{instance_id}/model", json={"model": "opus[1m]"})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "applied"
        # 响应里带的是"当前档位": 佐证 init 若先到, 这里已精修成 CLI 实报名, 两种都算对
        assert body["model"] in ("opus[1m]", "claude-opus-5")

        # success 回执先落 opus[1m], 佐证 init 再精修成 CLI 实报的具体名
        ok = wait_until(
            lambda: client.get(f"/api/instances/{instance_id}").json()["model"] == "claude-opus-5"
        )
        assert ok, "佐证 init 未把档位精修到 CLI 实报模型"
        assert initial_model != "claude-opus-5"

    @pytest.mark.parametrize("model_switch_mode", ["error"], indirect=True)
    def test_switch_rejected_returns_502_and_keeps_model(self, api_layer, tmp_path, fake_model_settings, model_switch_mode):
        client, _ = api_layer
        instance_id = _create(client, str(tmp_path))
        initial_model = client.get(f"/api/instances/{instance_id}").json()["model"]

        resp = client.patch(f"/api/instances/{instance_id}/model", json={"model": "opus[1m]"})
        assert resp.status_code == 502, resp.text
        assert "rejected" in resp.json()["detail"]
        snap = client.get(f"/api/instances/{instance_id}").json()
        assert snap["model"] == initial_model, "CLI 拒绝后档位必须保持原值"

    @pytest.mark.parametrize("model_switch_mode", ["silence"], indirect=True)
    def test_invalid_model_is_422_before_reaching_cli(self, api_layer, tmp_path, fake_model_settings, model_switch_mode):
        """清单外的模型名在路由校验层拦截 (silence 剧本下也不该触发任何 CLI 等待)."""
        client, _ = api_layer
        instance_id = _create(client, str(tmp_path))
        initial_model = client.get(f"/api/instances/{instance_id}").json()["model"]

        started = time.monotonic()
        resp = client.patch(f"/api/instances/{instance_id}/model", json={"model": "gpt-5"})
        assert resp.status_code == 422, resp.text
        assert time.monotonic() - started < 1.0, "校验失败应立刻返回, 不该等 CLI"
        assert client.get(f"/api/instances/{instance_id}").json()["model"] == initial_model


class TestMessageTailE2E:
    """GET /messages 的 tail 首屏窗口 (after 增量语义不受影响)."""

    def test_tail_window_returns_recent_messages(self, api_layer, tmp_path):
        client, _ = api_layer
        instance_id = _create(client, str(tmp_path))
        client.post(f"/api/instances/{instance_id}/messages", json={"text": "读取当前目录"})
        _wait_approval(client, instance_id)

        url = f"/api/instances/{instance_id}/messages"
        full = client.get(url).json()
        assert [m["type"] for m in full] == ["user", "assistant"], full

        # 窗口小于历史: 只回最近 N 条, 升序且是全量的尾部
        resp = client.get(url, params={"tail": 1})
        assert resp.status_code == 200, resp.text
        assert resp.json() == full[-1:]

        # 窗口大于历史: 等价于全量
        assert client.get(url, params={"tail": 10}).json() == full

    def test_tail_ignored_when_after_cursor_present(self, api_layer, tmp_path):
        client, _ = api_layer
        instance_id = _create(client, str(tmp_path))
        client.post(f"/api/instances/{instance_id}/messages", json={"text": "读取当前目录"})
        _wait_approval(client, instance_id)

        url = f"/api/instances/{instance_id}/messages"
        full = client.get(url).json()
        assert len(full) == 2

        # 游标已到末尾时, 增量结果必须是空 — tail=1 若生效会错误地回 1 条
        resp = client.get(url, params={"after": full[-1]["seq"], "tail": 1})
        assert resp.status_code == 200, resp.text
        assert resp.json() == []

        # 游标在中间: 只回游标之后的消息
        resp = client.get(url, params={"after": full[0]["seq"], "tail": 1})
        assert [m["seq"] for m in resp.json()] == [full[1]["seq"]]

    def test_tail_out_of_bounds_rejected(self, api_layer, tmp_path):
        client, _ = api_layer
        instance_id = _create(client, str(tmp_path))
        url = f"/api/instances/{instance_id}/messages"

        assert client.get(url, params={"tail": 0}).status_code == 422
        assert client.get(url, params={"tail": 1001}).status_code == 422
        # 未给 tail 时行为不变: 空历史回空列表而不是 422
        assert client.get(url).json() == []
