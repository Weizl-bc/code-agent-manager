"""上下文用量链路: 请求构造 / 协调器 / dispatcher 路由 / schema 归一化."""

from __future__ import annotations

import json
import os
import threading

import pytest

from app.api.schemas import ContextUsageResponse
from app.core.global_state import GlobalInstanceState
from app.models.ndjson_messages import (
    build_get_context_usage_request,
    parse_stream_line,
)
from app.services.communicator import InstanceCommunicator
from app.services.context_usage import (
    ContextUsageCoordinator,
    ContextUsageRejectedError,
    ContextUsageTimeoutError,
)
from app.services.dispatcher import MessageDispatcher
from app.storage.base import create_storage


class _NoopApprovals:
    def register(self, **kwargs) -> None:
        return None


@pytest.fixture
def env(tmp_path):
    store = create_storage("sqlite", db_path=str(tmp_path / "cam.db"))
    store.connect()
    store.migrate()
    state = GlobalInstanceState(store=store)
    state.register("i1")
    coordinator = ContextUsageCoordinator("i1")
    dispatcher = MessageDispatcher(
        "i1", state, _NoopApprovals(), context_usage=coordinator
    )
    yield store, state, coordinator, dispatcher
    store.close()


def _send(dispatcher: MessageDispatcher, payload: dict) -> None:
    message = parse_stream_line(json.dumps(payload))
    assert message is not None
    dispatcher.handle(message)


def _success(request_id: str, usage: dict) -> dict:
    return {
        "type": "control_response",
        "response": {"subtype": "success", "request_id": request_id, "response": usage},
    }


def _error(request_id: str, message: str = "unsupported") -> dict:
    return {
        "type": "control_response",
        "response": {
            "subtype": "error",
            "request_id": request_id,
            "error_type": "invalid_request",
            "message": message,
        },
    }


# ------------------------------------------------------------------ 请求构造

def test_build_request_summary_and_full():
    summary = build_get_context_usage_request("r1")
    assert summary == {
        "type": "control_request",
        "request_id": "r1",
        "request": {"subtype": "get_context_usage", "detail": "summary"},
    }
    full = build_get_context_usage_request("r2", "full")
    assert full["request"]["detail"] == "full"


def test_build_request_rejects_unknown_detail():
    with pytest.raises(ValueError):
        build_get_context_usage_request("r1", "everything")


# -------------------------------------------------------------------- 协调器

class TestCoordinator:
    def test_success_returns_payload(self):
        coordinator = ContextUsageCoordinator("i1")
        coordinator.begin("r1")
        assert coordinator.resolve("r1", "success", {"totalTokens": 42}) is True
        assert coordinator.await_usage("r1", timeout=0.1) == {"totalTokens": 42}

    def test_unknown_request_is_noop(self):
        coordinator = ContextUsageCoordinator("i1")
        assert coordinator.resolve("r-other", "success", {"totalTokens": 1}) is False

    def test_concurrent_requests_do_not_collide(self):
        coordinator = ContextUsageCoordinator("i1")
        coordinator.begin("r1")
        coordinator.begin("r2")
        coordinator.resolve("r1", "success", {"totalTokens": 1})
        coordinator.resolve("r2", "success", {"totalTokens": 2})
        assert coordinator.await_usage("r1", timeout=0.1) == {"totalTokens": 1}
        assert coordinator.await_usage("r2", timeout=0.1) == {"totalTokens": 2}

    def test_error_response_raises_rejected(self):
        coordinator = ContextUsageCoordinator("i1")
        coordinator.begin("r1")
        coordinator.resolve("r1", "error", error_type="invalid_request", message="nope")
        with pytest.raises(ContextUsageRejectedError) as exc_info:
            coordinator.await_usage("r1", timeout=0.1)
        assert exc_info.value.error_type == "invalid_request"

    def test_success_without_payload_is_rejected(self):
        coordinator = ContextUsageCoordinator("i1")
        coordinator.begin("r1")
        coordinator.resolve("r1", "success", None)
        with pytest.raises(ContextUsageRejectedError):
            coordinator.await_usage("r1", timeout=0.1)

    def test_timeout_discards_request(self):
        coordinator = ContextUsageCoordinator("i1")
        coordinator.begin("r1")
        with pytest.raises(ContextUsageTimeoutError):
            coordinator.await_usage("r1", timeout=0.01)
        # 超时后登记已清, 迟到的回执不再命中, 也不会泄漏
        assert coordinator.resolve("r1", "success", {"totalTokens": 1}) is False


# --------------------------------------------------------- dispatcher 路由

def test_dispatcher_resolves_context_and_skips_event_stream(env):
    store, _state, coordinator, dispatcher = env
    coordinator.begin("ctx-1")
    _send(dispatcher, _success("ctx-1", {"totalTokens": 123, "maxTokens": 1000}))

    assert coordinator.await_usage("ctx-1", timeout=0.1)["totalTokens"] == 123
    assert store.query_events("i1") == [], "上下文回执不应写事件流"


def test_dispatcher_records_error_for_context(env):
    _store, _state, coordinator, dispatcher = env
    coordinator.begin("ctx-2")
    _send(dispatcher, _error("ctx-2"))

    with pytest.raises(ContextUsageRejectedError):
        coordinator.await_usage("ctx-2", timeout=0.1)


def test_dispatcher_ignores_unmatched_control_response(env):
    store, _state, _coordinator, dispatcher = env
    _send(dispatcher, _success("ctx-unknown", {"totalTokens": 1}))
    assert store.query_events("i1") == []


# ------------------------------------------------------------- schema 归一化

_RAW_FULL = {
    "categories": [
        {"name": "System prompt", "tokens": 1876, "color": "promptBorder", "kind": "used"},
        {"name": "Free space", "tokens": 960703, "color": "promptBorder", "kind": "free"},
    ],
    "totalTokens": 39297,
    "maxTokens": 1000000,
    "rawMaxTokens": 1000000,
    "percentage": 4,
    "model": "claude-sonnet-4-5",
    "autocompactSource": "auto",
    "autoCompactThreshold": 967000,
    "isAutoCompactEnabled": True,
    "memoryFiles": [
        {"path": "C:\\tmp\\MEMORY.md", "type": "AutoMem", "tokens": 677},
    ],
    "mcpTools": [],
    "agents": [{"name": "general-purpose", "tokens": 12}],
    "slashCommands": {"totalCommands": 13, "includedCommands": 13, "tokens": 2},
    "skills": {
        "totalSkills": 13,
        "includedSkills": 13,
        "tokens": 1966,
        "skillFrontmatter": [{"name": "dataviz", "source": "built-in", "tokens": 482}],
    },
    "messageBreakdown": {
        "toolCallTokens": 10,
        "toolResultTokens": 20,
        "attachmentTokens": 0,
        "assistantMessageTokens": 30,
        "userMessageTokens": 40,
        "redirectedContextTokens": 0,
        "unattributedTokens": 2,
        "toolCallsByType": [],
        "attachmentsByType": [],
    },
    "apiUsage": None,
    "gridRows": [[{"categoryName": "System prompt"}]],
}


def test_response_maps_camel_case_and_derives_category_percentage():
    response = ContextUsageResponse.from_cli("i1", "full", _RAW_FULL)

    assert response.instance_id == "i1"
    assert response.detail == "full"
    assert response.model == "claude-sonnet-4-5"
    assert response.total_tokens == 39297
    assert response.max_tokens == 1000000
    assert response.percentage == 3.9
    assert response.auto_compact_threshold == 967000
    assert response.is_auto_compact_enabled is True
    assert [c.name for c in response.categories] == ["System prompt", "Free space"]
    assert response.categories[0].percentage == 0.2
    assert response.categories[1].percentage == 96.1
    assert response.memory_files == [
        {"path": "C:\\tmp\\MEMORY.md", "type": "AutoMem", "tokens": 677}
    ]
    assert response.skills is not None
    assert response.skills["total_skills"] == 13
    assert response.skills["skill_frontmatter"][0]["name"] == "dataviz"
    assert response.slash_commands == {
        "total_commands": 13, "included_commands": 13, "tokens": 2
    }
    assert response.message_breakdown is not None
    assert response.message_breakdown["assistant_message_tokens"] == 30
    assert len(response.agents) == 1


def test_response_summary_mode_defaults_missing_detail():
    raw = {
        "categories": [{"name": "System prompt", "tokens": 500, "kind": "used"}],
        "totalTokens": 500,
        "maxTokens": 1000,
        "percentage": 50,
    }
    response = ContextUsageResponse.from_cli("i1", "summary", raw)

    assert response.categories[0].percentage == 50.0
    assert response.categories[0].is_deferred is False
    assert response.skills is None
    assert response.message_breakdown is None
    assert response.memory_files == []
    assert response.auto_compact_threshold is None


# ------------------------------------------------------- communicator 往返

class _ContextCli:
    """最小 CLI 替身: 收到 get_context_usage 后按同一 request_id 回执."""

    def __init__(self) -> None:
        r_stdout, w_stdout = os.pipe()
        r_stdin, w_stdin = os.pipe()
        self.stdout = os.fdopen(r_stdout, "r", encoding="utf-8", newline="\n")
        self.stdin = os.fdopen(w_stdin, "w", encoding="utf-8", newline="\n")
        self._sim_in = os.fdopen(r_stdin, "r", encoding="utf-8", newline="\n")
        self._sim_out = os.fdopen(w_stdout, "w", encoding="utf-8", newline="\n")
        self.received: list[str] = []

    def start(self, usage: dict) -> None:
        def _loop():
            for line in self._sim_in:
                self.received.append(line)
                data = json.loads(line)
                if (data.get("request") or {}).get("subtype") != "get_context_usage":
                    continue
                self._sim_out.write(
                    json.dumps(_success(data["request_id"], usage)) + "\n"
                )
                self._sim_out.flush()
                break
            # 写完即 EOF: reader 线程退出后 close() 才不会卡在阻塞读的锁上
            self._sim_out.close()

        threading.Thread(target=_loop, daemon=True).start()

    def close_pipes(self) -> None:
        for pipe in (self.stdout, self.stdin, self._sim_in, self._sim_out):
            try:
                pipe.close()
            except (OSError, ValueError):
                pass


def test_communicator_sends_request_and_returns_usage(tmp_path):
    store = create_storage("sqlite", db_path=str(tmp_path / "cam.db"))
    store.connect()
    store.migrate()
    state = GlobalInstanceState(store=store)
    state.register("i1")
    cli = _ContextCli()
    cli.start({"totalTokens": 7, "maxTokens": 10, "categories": []})
    comm = InstanceCommunicator("i1", cli, state).start()
    try:
        usage = comm.get_context_usage("summary", timeout=1.0)
        assert usage["totalTokens"] == 7

        request = json.loads(cli.received[0])
        assert request["type"] == "control_request"
        assert request["request"] == {
            "subtype": "get_context_usage", "detail": "summary"
        }
    finally:
        comm.close()
        cli.close_pipes()
        store.close()
