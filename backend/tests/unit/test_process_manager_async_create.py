"""后台创建实例: 占位记录 → 克隆/启动 → idle 或 crashed+start_error."""

from __future__ import annotations

from unittest.mock import MagicMock

from app.core.process_manager import ProcessManager
from app.core.instance_registry import InstanceRegistry
from app.models.instance_status import InstanceStatus


def _fake_popen():
    proc = MagicMock()
    proc.pid = 12345
    proc.poll.return_value = None
    return proc


def test_pending_instance_provisions_with_local_path(registry, claude_config, tmp_path):
    pm = ProcessManager(registry=registry, claude_config=claude_config)
    pending = pm.create_pending(name="local", project_path=str(tmp_path), model="m")
    assert pending.status is InstanceStatus.STARTING

    pm._popen = lambda *args, **kwargs: _fake_popen()
    pm.provision_pending(
        pending.id,
        name="local",
        project_path=str(tmp_path),
        permission_mode="default",
        model="m",
        skills=[],
        git_url=None,
        git_branch=None,
        provider_id=None,
    )
    instance = pm.get_instance(pending.id)
    assert instance.status is InstanceStatus.IDLE
    assert instance.start_error is None
    assert pm.get_process(pending.id) is not None


def test_pending_instance_clones_git_then_starts(registry, claude_config, tmp_path, monkeypatch):
    cloned = tmp_path / "cloned"
    cloned.mkdir()
    monkeypatch.setattr(
        "app.utils.git_utils.clone_repo",
        lambda url, branch=None, dest=None: str(cloned),
    )
    pm = ProcessManager(registry=registry, claude_config=claude_config)
    pending = pm.create_pending(
        name="git", project_path="", model="m", git_url="https://example.com/x.git"
    )
    pm._popen = lambda *args, **kwargs: _fake_popen()
    pm.provision_pending(
        pending.id,
        name="git",
        project_path="",
        permission_mode="default",
        model="m",
        skills=[],
        git_url="https://example.com/x.git",
        git_branch=None,
        provider_id=None,
    )
    instance = pm.get_instance(pending.id)
    assert instance.status is InstanceStatus.IDLE
    assert instance.project_path == str(cloned)


def test_provision_failure_marks_crashed_with_error(registry, claude_config, monkeypatch):
    def _fail(url, branch=None, dest=None):
        raise ValueError("clone failed")

    monkeypatch.setattr("app.utils.git_utils.clone_repo", _fail)
    pm = ProcessManager(registry=registry, claude_config=claude_config)
    pending = pm.create_pending(
        name="bad", project_path="", model="m", git_url="https://example.com/bad.git"
    )
    pm.provision_pending(
        pending.id,
        name="bad",
        project_path="",
        permission_mode="default",
        model="m",
        skills=[],
        git_url="https://example.com/bad.git",
        git_branch=None,
        provider_id=None,
    )
    instance = pm.get_instance(pending.id)
    assert instance.status is InstanceStatus.CRASHED
    assert "clone failed" in (instance.start_error or "")
