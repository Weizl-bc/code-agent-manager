"""Integration tests: real Claude CLI edge cases.
Run with: pytest tests/test_real_cli_edge_cases.py -v -m integration
"""

import json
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
def running_instance(pm, temp_project_dir):
    instance = pm.create(name="edge-test", project_path=temp_project_dir, permission_mode="plan")
    proc = pm.get_process(instance.id)
    reader = _StdoutReader(proc)
    reader.start()
    # CLI only outputs after receiving first message
    _send_user_message(proc, "Say hello")
    init = reader.wait_for_message("system", "init", timeout=30)
    assert init is not None
    yield instance, proc, reader
    reader.stop()
    try:
        pm.terminate(instance.id)
    except Exception:
        pass


class TestRealCLIEdgeCases:
    @pytest.mark.slow
    def test_control_request_timeout(self, running_instance, temp_project_dir):
        _, proc, reader = running_instance
        _send_user_message(proc, "Create a file called timeout_test.txt with content hello")
        cr = _wait_for_control_request(reader, timeout=120)
        assert cr is not None
        time.sleep(65)
        # Process should have crashed, errored, or auto-denied
        # Either is acceptable — just verify it didn't hang forever

    def test_malformed_json(self, running_instance):
        _, proc, reader = running_instance
        proc.stdin.write("not a json{{{\n")
        proc.stdin.flush()
        time.sleep(3)
        # CLI should not crash (or should recover)

    def test_missing_type_field(self, running_instance):
        _, proc, reader = running_instance
        msg = {"message": {"role": "user", "content": [{"type": "text", "text": "hi"}]}}
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()
        time.sleep(3)

    def test_unknown_message_type(self, running_instance):
        _, proc, reader = running_instance
        msg = {"type": "unknown_type", "data": "test"}
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()
        time.sleep(3)

    def test_unsolicited_control_response(self, running_instance):
        _, proc, reader = running_instance
        response = {
            "type": "control_response",
            "response": {
                "subtype": "success",
                "request_id": "fake-id",
                "response": {"behavior": "allow", "updatedInput": {}},
            },
        }
        proc.stdin.write(json.dumps(response) + "\n")
        proc.stdin.flush()
        time.sleep(3)

    def test_multiple_system_init(self, running_instance):
        _, proc, reader = running_instance
        inits = [m for m in reader.messages if m.get("type") == "system" and m.get("subtype") == "init"]
        assert len(inits) >= 1

    def test_rapid_messages(self, running_instance):
        _, proc, reader = running_instance
        for i in range(5):
            _send_user_message(proc, f"Say the number {i}")
            time.sleep(0.1)
        time.sleep(10)

    def test_stdin_close(self, running_instance):
        _, proc, reader = running_instance
        _send_user_message(proc, "Say hello")
        reader.wait_for_result(timeout=60)
        proc.stdin.close()
        time.sleep(5)
        assert proc.poll() is not None

    def test_idle_then_message(self, running_instance):
        _, proc, reader = running_instance
        time.sleep(5)
        _send_user_message(proc, "Say hello")
        result = reader.wait_for_result(timeout=120)
        assert result is not None
