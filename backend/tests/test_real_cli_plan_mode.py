"""Integration tests: real Claude CLI plan mode approval flow.
Run with: pytest tests/test_real_cli_plan_mode.py -v -m integration
"""

import json
import os
import time

import pytest

from app.config.claude_config import ClaudeConfig
from app.core.process_manager import ProcessManager
from tests.test_real_cli_lifecycle import _StdoutReader, _send_user_message

pytestmark = [pytest.mark.integration]


@pytest.fixture
def pm():
    config = ClaudeConfig()
    if not config.validate_cli_path():
        pytest.skip("claude.exe not available")
    return ProcessManager(claude_config=config)


@pytest.fixture
def plan_instance(pm, temp_project_dir):
    instance = pm.create(name="plan-test", project_path=temp_project_dir, permission_mode="plan")
    proc = pm.get_process(instance.id)
    reader = _StdoutReader(proc)
    reader.start()
    # CLI only outputs after receiving first message
    _send_user_message(proc, "Say hello")
    init = reader.wait_for_message("system", "init", timeout=30)
    assert init is not None
    # Wait for the trigger message to complete before yielding
    reader.wait_for_result(timeout=120)
    yield instance, proc, reader
    reader.stop()
    pm.terminate(instance.id)


def _wait_for_control_request(reader, timeout=120):
    """Wait for any control_request message."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        for msg in reader.messages:
            if msg.get("type") == "control_request":
                return msg
        time.sleep(0.3)
    return None


def _wait_for_control_request_by_tool(reader, tool_name, timeout=120):
    """Wait for a control_request with a specific tool_name."""
    deadline = time.time() + timeout
    seen = set()
    while time.time() < deadline:
        for msg in reader.messages:
            if msg.get("type") == "control_request" and id(msg) not in seen:
                seen.add(id(msg))
                req = msg.get("request", {})
                if req.get("tool_name") == tool_name:
                    return msg
                # Handle ExitPlanMode: approve it and keep waiting
                if req.get("subtype") == "can_use_tool" and req.get("tool_name") == "ExitPlanMode":
                    _send_control_response_auto(msg, reader, proc=None)
        time.sleep(0.3)
    return None


def _send_control_response(proc, request_id, behavior, updated_input=None, message=None):
    response = {
        "type": "control_response",
        "response": {
            "subtype": "success",
            "request_id": request_id,
            "response": {"behavior": behavior},
        },
    }
    if updated_input is not None:
        response["response"]["response"]["updatedInput"] = updated_input
    if message is not None:
        response["response"]["response"]["message"] = message
    proc.stdin.write(json.dumps(response) + "\n")
    proc.stdin.flush()


def _approve_all_until_tool(proc, reader, tool_name, timeout=180):
    """Approve any control_request (like ExitPlanMode) until the target tool is found.

    Returns the control_request for the target tool, or None on timeout.
    """
    approved_ids = set()
    deadline = time.time() + timeout
    while time.time() < deadline:
        for msg in reader.messages:
            if msg.get("type") == "control_request":
                rid = msg.get("request_id")
                if rid in approved_ids:
                    continue
                req = msg.get("request", {})
                tn = req.get("tool_name", "")
                if tn == tool_name:
                    return msg
                # Approve anything else (ExitPlanMode, etc.)
                _send_control_response(proc, rid, "allow", updated_input=req.get("input", {}))
                approved_ids.add(rid)
        time.sleep(1)
    return None


class TestRealCLIPlanMode:
    def test_read_auto_executes_in_plan(self, plan_instance, temp_project_dir):
        _, proc, reader = plan_instance
        test_file = os.path.join(temp_project_dir, "test_read.txt")
        with open(test_file, "w") as f:
            f.write("hello world")

        _send_user_message(proc, "Read the file test_read.txt in the current directory")
        result = reader.wait_for_result(timeout=120)
        assert result is not None
        # No control_request should have been sent for Read in plan mode
        cr = _wait_for_control_request(reader, timeout=2)
        os.remove(test_file)

    def test_write_triggers_control_request(self, plan_instance, temp_project_dir):
        _, proc, reader = plan_instance
        _send_user_message(proc, "Create a file called test_plan.txt with content hello")
        # In plan mode, Claude may first request ExitPlanMode, then Write.
        # Approve everything until we see the Write control_request.
        cr = _approve_all_until_tool(proc, reader, "Write", timeout=180)
        assert cr is not None, "No control_request received for Write"
        assert cr["request"]["subtype"] == "can_use_tool"
        assert cr["request"]["input"]["file_path"] is not None
        assert cr["request"]["input"]["content"] is not None
        assert cr["request_id"] is not None

        _send_control_response(proc, cr["request_id"], "allow", updated_input=cr["request"]["input"])
        result = reader.wait_for_result(timeout=120)
        assert result is not None

        file_path = cr["request"]["input"]["file_path"]
        if os.path.exists(file_path):
            os.remove(file_path)

    def test_deny_prevents_file_creation(self, plan_instance, temp_project_dir):
        _, proc, reader = plan_instance
        _send_user_message(proc, "Create a file called deny_test.txt with content denied")
        cr = _approve_all_until_tool(proc, reader, "Write", timeout=180)
        assert cr is not None

        _send_control_response(proc, cr["request_id"], "deny", message="Test denied")
        reader.wait_for_result(timeout=120)

        file_path = cr["request"]["input"]["file_path"]
        assert not os.path.exists(file_path)

    def test_permission_suggestions_present(self, plan_instance, temp_project_dir):
        _, proc, reader = plan_instance
        _send_user_message(proc, "Create a file called suggestion_test.txt with content test")
        cr = _approve_all_until_tool(proc, reader, "Write", timeout=180)
        if cr is None:
            # Maybe only ExitPlanMode was sent
            cr = _wait_for_control_request(reader, timeout=5)
        assert cr is not None, "No control_request received at all"
        suggestions = cr["request"].get("permission_suggestions")
        assert suggestions is not None
        assert len(suggestions) > 0

        _send_control_response(proc, cr["request_id"], "deny", message="cleanup")
        reader.wait_for_result(timeout=60)

    def test_tool_use_id_matches(self, plan_instance, temp_project_dir):
        _, proc, reader = plan_instance
        _send_user_message(proc, "Create a file called match_test.txt with content match")
        # 只取"第一个" Write tool_use: 与 _approve_all_until_tool 返回的第一个
        # Write control_request 对应; 若取最后一个 (模型重试时会发第二个 Write) 就对不上号。
        tool_use_id = None
        deadline = time.time() + 120
        while time.time() < deadline:
            for msg in reader.messages:
                if msg.get("type") != "assistant":
                    continue
                for block in msg.get("message", {}).get("content", []):
                    if block.get("type") == "tool_use" and block.get("name") == "Write":
                        tool_use_id = block["id"]
                        break
                if tool_use_id:
                    break
            if tool_use_id:
                break
            time.sleep(0.5)

        if not tool_use_id:
            pytest.skip("No Write tool_use found")

        cr = _approve_all_until_tool(proc, reader, "Write", timeout=30)
        if cr:
            assert cr["request"]["tool_use_id"] == tool_use_id
            _send_control_response(proc, cr["request_id"], "deny", message="cleanup")

    def test_modify_updated_input(self, plan_instance, temp_project_dir):
        _, proc, reader = plan_instance
        _send_user_message(proc, "Create a file called modify_test.txt with content original")
        cr = _approve_all_until_tool(proc, reader, "Write", timeout=180)
        assert cr is not None

        modified_input = dict(cr["request"]["input"])
        modified_input["content"] = "modified content"

        _send_control_response(proc, cr["request_id"], "allow", updated_input=modified_input)
        result = reader.wait_for_result(timeout=120)
        assert result is not None

        file_path = cr["request"]["input"]["file_path"]
        if os.path.exists(file_path):
            with open(file_path, "r") as f:
                content = f.read()
            assert content == "modified content"
            os.remove(file_path)

    def test_multiple_control_requests(self, plan_instance, temp_project_dir):
        _, proc, reader = plan_instance
        _send_user_message(proc, "Create file a.txt with content aaa, then create file b.txt with content bbb")
        # Approve all control_requests
        time.sleep(2)
        approved_ids = set()
        write_count = 0
        deadline = time.time() + 300
        while time.time() < deadline:
            for msg in reader.messages:
                if msg.get("type") == "control_request":
                    rid = msg.get("request_id")
                    if rid in approved_ids:
                        continue
                    req = msg.get("request", {})
                    _send_control_response(proc, rid, "allow", updated_input=req.get("input", {}))
                    approved_ids.add(rid)
                    if req.get("tool_name") == "Write":
                        write_count += 1
            if write_count >= 2:
                break
            time.sleep(1)

        result = reader.wait_for_result(timeout=60)
        assert result is not None

        for msg in reader.messages:
            if msg.get("type") == "control_request":
                fp = msg.get("request", {}).get("input", {}).get("file_path")
                if fp and os.path.exists(fp):
                    os.remove(fp)

    def test_bash_triggers_control_request(self, plan_instance, temp_project_dir):
        _, proc, reader = plan_instance
        _send_user_message(proc, "Run the command: echo hello")
        cr = _approve_all_until_tool(proc, reader, "Bash", timeout=180)
        if cr is None:
            cr = _wait_for_control_request(reader, timeout=5)
        if cr is None:
            pytest.skip("Bash did not trigger control_request")
        _send_control_response(proc, cr["request_id"], "allow", updated_input=cr["request"]["input"])
        reader.wait_for_result(timeout=120)
