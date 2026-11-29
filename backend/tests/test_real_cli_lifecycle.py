"""Integration tests: real Claude CLI lifecycle.
Run with: pytest tests/test_real_cli_lifecycle.py -v -m integration
"""

import json
import os
import select
import sys
import threading
import time

import pytest

from app.config.claude_config import ClaudeConfig
from app.core.process_manager import ProcessManager
from app.models.instance_status import InstanceStatus

pytestmark = [pytest.mark.integration]


@pytest.fixture
def pm():
    config = ClaudeConfig()
    if not config.validate_cli_path():
        pytest.skip("claude.cmd not available")
    return ProcessManager(claude_config=config)


class _StdoutReader:
    """Background thread that reads stdout lines into a list."""

    def __init__(self, proc):
        self._proc = proc
        self.messages: list[dict] = []
        self.raw_lines: list[str] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.is_set():
            try:
                line = self._proc.stdout.readline()
            except Exception:
                break
            if not line:
                break
            line = line.strip()
            if not line:
                continue
            self.raw_lines.append(line)
            try:
                msg = json.loads(line)
                self.messages.append(msg)
            except json.JSONDecodeError:
                pass

    def wait_for_message(
        self, msg_type: str, subtype: str | None = None, timeout: int = 60
    ) -> dict | None:
        """Wait for a message of the given type (and optional subtype)."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            for msg in self.messages:
                if msg.get("type") == msg_type:
                    if subtype is None or msg.get("subtype") == subtype:
                        return msg
            time.sleep(0.2)
        return None

    def wait_for_result(self, timeout: int = 120) -> dict | None:
        return self.wait_for_message("result", timeout=timeout)

    @property
    def is_stopped(self) -> bool:
        return not self._thread.is_alive()


def _send_user_message(proc, text: str):
    """Send a user message to the CLI via stdin."""
    msg = {
        "type": "user",
        "message": {
            "role": "user",
            "content": [{"type": "text", "text": text}],
        },
    }
    proc.stdin.write(json.dumps(msg) + "\n")
    proc.stdin.flush()


@pytest.fixture
def running_instance(pm, temp_project_dir):
    """Start an instance, wait for init, yield (instance, proc, reader), then terminate.

    Note: Claude CLI only outputs system/init after receiving the first user message
    via stdin. We send a trivial message to trigger init.
    """
    instance = pm.create(name="test", project_path=temp_project_dir, permission_mode="plan")
    proc = pm.get_process(instance.id)
    reader = _StdoutReader(proc)
    reader.start()

    # Send a trivial message to trigger system/init output
    _send_user_message(proc, "Say hello")
    init = reader.wait_for_message("system", "init", timeout=30)
    assert init is not None, "No system/init received after sending trigger message"

    yield instance, proc, reader
    reader.stop()
    pm.terminate(instance.id)


class TestRealCLILifecycle:
    def test_start_and_receive_init(self, pm, temp_project_dir):
        instance = pm.create(name="test", project_path=temp_project_dir, permission_mode="default")
        proc = pm.get_process(instance.id)
        assert proc is not None
        assert proc.poll() is None

        reader = _StdoutReader(proc)
        reader.start()
        # CLI only outputs after receiving first message
        _send_user_message(proc, "Say hello")
        init = reader.wait_for_message("system", "init", timeout=30)
        reader.stop()

        assert init is not None, "No system/init received"
        assert init["session_id"] is not None
        assert init["model"] is not None
        assert isinstance(init["tools"], list) and len(init["tools"]) > 0
        assert init["permissionMode"] == "default"
        pm.terminate(instance.id)

    def test_terminate_exits_process(self, pm, temp_project_dir):
        instance = pm.create(name="test", project_path=temp_project_dir)
        proc = pm.get_process(instance.id)
        reader = _StdoutReader(proc)
        reader.start()
        _send_user_message(proc, "Say hello")
        reader.wait_for_message("system", "init", timeout=30)
        reader.stop()

        pm.terminate(instance.id)
        assert instance.status == InstanceStatus.STOPPED

    def test_crash_detection(self, pm, temp_project_dir):
        instance = pm.create(name="test", project_path=temp_project_dir)
        proc = pm.get_process(instance.id)
        reader = _StdoutReader(proc)
        reader.start()
        _send_user_message(proc, "Say hello")
        reader.wait_for_message("system", "init", timeout=30)
        reader.stop()

        proc.kill()
        proc.wait(timeout=5)
        pm.check_health(instance.id)
        assert instance.status == InstanceStatus.CRASHED

    def test_multiple_instances_same_path(self, pm, temp_project_dir):
        inst1 = pm.create(name="a", project_path=temp_project_dir)
        inst2 = pm.create(name="b", project_path=temp_project_dir)
        assert inst1.id != inst2.id
        assert pm.is_alive(inst1.id)
        assert pm.is_alive(inst2.id)
        pm.terminate(inst1.id)
        pm.terminate(inst2.id)

    def test_different_permission_modes(self, pm, temp_project_dir):
        inst_plan = pm.create(name="plan", project_path=temp_project_dir, permission_mode="plan")
        proc = pm.get_process(inst_plan.id)
        reader = _StdoutReader(proc)
        reader.start()
        _send_user_message(proc, "Say hello")
        init = reader.wait_for_message("system", "init", timeout=30)
        reader.stop()
        assert init["permissionMode"] == "plan"
        pm.terminate(inst_plan.id)

        inst_def = pm.create(name="def", project_path=temp_project_dir, permission_mode="default")
        proc = pm.get_process(inst_def.id)
        reader = _StdoutReader(proc)
        reader.start()
        _send_user_message(proc, "Say hello")
        init = reader.wait_for_message("system", "init", timeout=30)
        reader.stop()
        assert init["permissionMode"] == "default"
        pm.terminate(inst_def.id)

    def test_idle_no_messages(self, pm, temp_project_dir):
        instance = pm.create(name="test", project_path=temp_project_dir)
        proc = pm.get_process(instance.id)
        # Without sending a message, CLI stays quiet — this is expected
        time.sleep(3)
        assert pm.is_alive(instance.id)
        pm.terminate(instance.id)

    def test_long_running_stability(self, pm, temp_project_dir):
        instance = pm.create(name="test", project_path=temp_project_dir)
        proc = pm.get_process(instance.id)
        reader = _StdoutReader(proc)
        reader.start()
        _send_user_message(proc, "Say hello")
        reader.wait_for_message("system", "init", timeout=30)
        time.sleep(10)
        assert pm.is_alive(instance.id)
        reader.stop()
        pm.terminate(instance.id)

    def test_nonexistent_project_path(self, pm):
        # subprocess.Popen raises NotADirectoryError when cwd doesn't exist
        with pytest.raises(NotADirectoryError):
            pm.create(name="test", project_path="D:/nonexistent/xyz", permission_mode="default")
