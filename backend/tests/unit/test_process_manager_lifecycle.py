"""ProcessManager 生命周期钩子单元测试.

用可编程 FakeProc 驱动进程退出 (不 touch 真实 claude.cmd):
    · 崩溃退出 → 状态置 CRASHED, exit hook 触发
    · 用户 terminate → 状态保持 STOPPED, exit hook 仍触发
    · 启动即退出 → create 时即标记 CRASHED
    · clear_exit_hook → 不再触发回调
"""

from __future__ import annotations

import threading
import time

import pytest

from app.config.claude_config import ClaudeConfig
from app.core.global_state import GlobalInstanceState
from app.core.instance_registry import InstanceRegistry
from app.core.process_manager import ProcessManager
from app.models.instance_status import InstanceStatus


def _wait_until(predicate, timeout: float = 3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError("timed out waiting for async lifecycle transition")


class FakeProc:
    """可编程伪进程: poll/wait 由研究方通过 _exit() 驱动."""

    def __init__(self, pid: int = 1000, *, returncode: int | None = None) -> None:
        self.pid = pid
        self._rc: int | None = returncode
        self._event = threading.Event()
        if returncode is not None:
            self._event.set()
        self.stdin = None
        self.stdout = None
        self.stderr = None

    def _exit(self, code: int) -> None:
        self._rc = code
        self._event.set()

    def poll(self) -> int | None:
        return self._rc

    def wait(self, timeout: float | None = None) -> int | None:
        if self._rc is None:
            self._event.wait(timeout)
        return self._rc

    def terminate(self) -> None:
        self._exit(-15)

    def kill(self) -> None:
        self._exit(-9)


@pytest.fixture
def pm() -> tuple[ProcessManager, InstanceRegistry, GlobalInstanceState]:
    registry = InstanceRegistry()
    state = GlobalInstanceState()
    manager = ProcessManager(
        registry=registry,
        claude_config=ClaudeConfig(cli_path="claude"),
        state_store=state,
    )
    manager._popen = lambda command, **kwargs: FakeProc()
    return manager, registry, state


def test_crash_marks_crashed_and_fires_hook(pm: tuple[ProcessManager, InstanceRegistry, GlobalInstanceState]) -> None:
    manager, registry, state = pm
    instance = manager.create("crash", r"D:\work")

    calls: list[tuple[str, int]] = []
    manager.set_exit_hook(instance.id, lambda iid, rc: calls.append((iid, rc)))

    manager.get_process(instance.id)._exit(1)

    assert _wait_until(lambda: None if not calls else calls) == [(instance.id, 1)]
    assert registry.get(instance.id).status == InstanceStatus.CRASHED
    assert state.get(instance.id).lifecycle == InstanceStatus.CRASHED
    assert manager.get_process(instance.id) is None  # watcher 已清理进程表


def test_terminate_stays_stopped_and_still_fires_hook(
    pm: tuple[ProcessManager, InstanceRegistry, GlobalInstanceState],
) -> None:
    manager, registry, _state = pm
    instance = manager.create("stop", r"D:\work")

    calls: list[tuple[str, int]] = []
    manager.set_exit_hook(instance.id, lambda iid, rc: calls.append((iid, rc)))

    stopped = manager.terminate(instance.id)
    assert stopped.status == InstanceStatus.STOPPED

    assert _wait_until(lambda: calls) == [(instance.id, -15)]
    # 用户主动终止不允许被哨兵降级为 CRASHED
    assert registry.get(instance.id).status == InstanceStatus.STOPPED


def test_clear_exit_hook_suppresses_callback(
    pm: tuple[ProcessManager, InstanceRegistry, GlobalInstanceState],
) -> None:
    manager, registry, _state = pm
    instance = manager.create("quiet", r"D:\work")

    calls: list[tuple[str, int]] = []
    manager.set_exit_hook(instance.id, lambda iid, rc: calls.append((iid, rc)))
    manager.clear_exit_hook(instance.id)

    manager.get_process(instance.id)._exit(7)

    _wait_until(lambda: registry.get(instance.id).status is InstanceStatus.CRASHED)
    time.sleep(0.05)  # 给抓取线程一点时间, 确认确实没有回调
    assert calls == []


def test_create_with_already_exited_process_marks_crashed(
    pm: tuple[ProcessManager, InstanceRegistry, GlobalInstanceState],
) -> None:
    manager, registry, state = pm
    manager._popen = lambda command, **kwargs: FakeProc(returncode=2)

    instance = manager.create("dead-on-arrival", r"D:\work")

    assert registry.get(instance.id).status == InstanceStatus.CRASHED
    assert state.get(instance.id).lifecycle == InstanceStatus.CRASHED
    assert manager.is_alive(instance.id) is False