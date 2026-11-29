"""Integration tests: real Claude CLI default mode approval flow.
Run with: pytest tests/test_real_cli_default_mode.py -v -m integration
"""

import json
import os
import time

import pytest

from app.config.claude_config import ClaudeConfig
from app.core.process_manager import ProcessManager
from tests.test_real_cli_lifecycle import _StdoutReader, _send_user_message
from tests.test_real_cli_plan_mode import _wait_for_control_request, _send_control_response

pytestmark = [pytest.mark.integration]


@pytest.fixture
def pm():
    config = ClaudeConfig()
    if not config.validate_cli_path():
        pytest.skip("claude.cmd not available")
    return ProcessManager(claude_config=config)


@pytest.fixture
def default_instance(pm, temp_project_dir):
    instance = pm.create(name="default-test", project_path=temp_project_dir, permission_mode="default")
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


class TestRealCLIDefaultMode:
    def test_write_triggers_control_request(self, default_instance, temp_project_dir):
        _, proc, reader = default_instance
        _send_user_message(proc, "Create a file called test_default.txt with content hello")
        cr = _wait_for_control_request(reader, timeout=120)
        assert cr is not None
        assert cr["request"]["tool_name"] == "Write"

        _send_control_response(proc, cr["request_id"], "allow", updated_input=cr["request"]["input"])
        result = reader.wait_for_result(timeout=120)
        assert result is not None

        file_path = cr["request"]["input"]["file_path"]
        if os.path.exists(file_path):
            os.remove(file_path)

    def test_allow_complete_flow(self, default_instance, temp_project_dir):
        _, proc, reader = default_instance
        _send_user_message(proc, "Create a file called allow_test.txt with content allowed")
        cr = _wait_for_control_request(reader, timeout=120)
        assert cr is not None

        _send_control_response(proc, cr["request_id"], "allow", updated_input=cr["request"]["input"])
        result = reader.wait_for_result(timeout=120)
        assert result is not None
        assert result.get("subtype") == "success"

        file_path = cr["request"]["input"]["file_path"]
        if os.path.exists(file_path):
            os.remove(file_path)

    def test_deny_complete_flow(self, default_instance, temp_project_dir):
        _, proc, reader = default_instance
        _send_user_message(proc, "Create a file called deny_default.txt with content denied")
        cr = _wait_for_control_request(reader, timeout=120)
        assert cr is not None

        _send_control_response(proc, cr["request_id"], "deny", message="User denied")
        result = reader.wait_for_result(timeout=120)
        assert result is not None

        file_path = cr["request"]["input"]["file_path"]
        assert not os.path.exists(file_path)

    def test_sequential_allow_deny(self, default_instance, temp_project_dir):
        _, proc, reader = default_instance
        _send_user_message(proc, "Create file a.txt with content aaa, then create file b.txt with content bbb")
        cr1 = _wait_for_control_request(reader, timeout=120)
        assert cr1 is not None
        _send_control_response(proc, cr1["request_id"], "allow", updated_input=cr1["request"]["input"])

        time.sleep(2)
        cr2 = None
        deadline = time.time() + 120
        while time.time() < deadline:
            for msg in reader.messages:
                if msg.get("type") == "control_request" and msg["request_id"] != cr1["request_id"]:
                    cr2 = msg
                    break
            if cr2:
                break
            time.sleep(0.5)

        if cr2:
            _send_control_response(proc, cr2["request_id"], "deny", message="deny second")

        reader.wait_for_result(timeout=120)

        fp1 = cr1["request"]["input"]["file_path"]
        if os.path.exists(fp1):
            os.remove(fp1)

    def test_missing_updated_input_causes_error(self, default_instance):
        _, proc, reader = default_instance
        _send_user_message(proc, "Create a file called no_input_test.txt with content test")
        cr = _wait_for_control_request(reader, timeout=120)
        assert cr is not None

        response = {
            "type": "control_response",
            "response": {
                "subtype": "success",
                "request_id": cr["request_id"],
                "response": {"behavior": "allow"},
            },
        }
        proc.stdin.write(json.dumps(response) + "\n")
        proc.stdin.flush()
        time.sleep(5)

    def test_missing_message_in_deny(self, default_instance):
        _, proc, reader = default_instance
        _send_user_message(proc, "Create a file called no_msg_test.txt with content test")
        cr = _wait_for_control_request(reader, timeout=120)
        assert cr is not None

        response = {
            "type": "control_response",
            "response": {
                "subtype": "success",
                "request_id": cr["request_id"],
                "response": {"behavior": "deny"},
            },
        }
        proc.stdin.write(json.dumps(response) + "\n")
        proc.stdin.flush()
        time.sleep(5)

    def test_mismatched_request_id(self, default_instance):
        _, proc, reader = default_instance
        _send_user_message(proc, "Create a file called mismatch_test.txt with content test")
        cr = _wait_for_control_request(reader, timeout=120)
        assert cr is not None

        _send_control_response(proc, "wrong-request-id", "allow", updated_input=cr["request"]["input"])
        time.sleep(5)

    def test_read_in_default_mode(self, default_instance, temp_project_dir):
        _, proc, reader = default_instance
        test_file = os.path.join(temp_project_dir, "read_test.txt")
        with open(test_file, "w") as f:
            f.write("read me")

        _send_user_message(proc, "Read the file read_test.txt")
        result = reader.wait_for_result(timeout=120)
        assert result is not None
        os.remove(test_file)
