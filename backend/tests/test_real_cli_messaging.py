"""Integration tests: real Claude CLI messaging.
Run with: pytest tests/test_real_cli_messaging.py -v -m integration
"""

import json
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
        pytest.skip("claude.cmd not available")
    return ProcessManager(claude_config=config)


@pytest.fixture
def running_instance(pm, temp_project_dir):
    """Start an instance, wait for init, yield, then terminate.

    The fixture sends a trigger message to get system/init, then yields.
    Tests should send their own messages for actual testing.
    The first assistant/result pair (from the trigger) is already collected.
    """
    instance = pm.create(name="test", project_path=temp_project_dir, permission_mode="plan")
    proc = pm.get_process(instance.id)
    reader = _StdoutReader(proc)
    reader.start()
    # CLI only outputs after receiving first message
    _send_user_message(proc, "Say hello")
    init = reader.wait_for_message("system", "init", timeout=30)
    assert init is not None, "No system/init received"
    # Wait for the trigger message's result before yielding
    reader.wait_for_result(timeout=120)
    yield instance, proc, reader
    reader.stop()
    pm.terminate(instance.id)


class TestRealCLIMessaging:
    def test_send_simple_text_receive_assistant(self, running_instance):
        _, proc, reader = running_instance
        _send_user_message(proc, "Reply with exactly the text: hello world")
        assistant = reader.wait_for_message("assistant", timeout=60)
        assert assistant is not None, "No assistant response received"
        content = assistant.get("message", {}).get("content", [])
        # assistant content may contain text blocks
        text_blocks = [b for b in content if b.get("type") == "text"]
        assert len(text_blocks) > 0, f"No text block in assistant content: {content}"

    def test_receive_tool_use(self, running_instance):
        _, proc, reader = running_instance
        _send_user_message(proc, "List files in the current directory")
        deadline = time.time() + 90
        while time.time() < deadline:
            for msg in reader.messages:
                if msg.get("type") == "assistant":
                    for block in msg.get("message", {}).get("content", []):
                        if block.get("type") == "tool_use":
                            assert block["name"] is not None
                            assert block["id"] is not None
                            return
            time.sleep(0.5)
        pytest.skip("No tool_use found (model may have responded differently)")

    def test_receive_tool_result(self, running_instance):
        _, proc, reader = running_instance
        _send_user_message(proc, "List files in the current directory")
        deadline = time.time() + 120
        while time.time() < deadline:
            for msg in reader.messages:
                if msg.get("type") == "user":
                    for block in msg.get("message", {}).get("content", []):
                        if block.get("type") == "tool_result":
                            assert block.get("tool_use_id") is not None
                            return
            time.sleep(0.5)
        pytest.skip("No tool_result found")

    def test_receive_result_event(self, running_instance):
        _, proc, reader = running_instance
        _send_user_message(proc, "Say hello")
        result = reader.wait_for_result(timeout=120)
        assert result is not None, "No result event received"
        assert result.get("subtype") == "success"
        assert result.get("total_cost_usd") is not None
        assert result.get("num_turns", 0) >= 1

    def test_multi_turn_conversation(self, running_instance):
        _, proc, reader = running_instance
        _send_user_message(proc, "Say hello")
        result1 = reader.wait_for_result(timeout=120)
        assert result1 is not None

        reader.messages.clear()
        _send_user_message(proc, "Say goodbye")
        result2 = reader.wait_for_result(timeout=120)
        assert result2 is not None

    def test_empty_message(self, running_instance):
        _, proc, reader = running_instance
        _send_user_message(proc, "")
        time.sleep(5)
        # CLI should not crash
        assert proc.poll() is None or reader.wait_for_result(timeout=30) is not None

    def test_chinese_message(self, running_instance):
        _, proc, reader = running_instance
        _send_user_message(proc, "请用中文回答：你好")
        assistant = reader.wait_for_message("assistant", timeout=60)
        assert assistant is not None

    def test_code_related_task(self, running_instance):
        _, proc, reader = running_instance
        _send_user_message(proc, "Read the file README.md if it exists, otherwise just say 'no readme'")
        result = reader.wait_for_result(timeout=120)
        assert result is not None

    def test_session_id_consistency(self, running_instance):
        """Verify that a single session has only one system/init message."""
        instance, proc, reader = running_instance
        # The fixture already completed one turn (trigger message).
        # Send another message and verify no new system/init appears.
        _send_user_message(proc, "Say goodbye")
        reader.wait_for_result(timeout=120)
        inits = [m for m in reader.messages if m.get("type") == "system" and m.get("subtype") == "init"]
        # Some CLI versions may send multiple inits due to model fallback,
        # but they should all have the same session_id
        if len(inits) > 1:
            session_ids = {i["session_id"] for i in inits}
            assert len(session_ids) == 1, f"Multiple different session_ids: {session_ids}"
        else:
            assert len(inits) >= 1
