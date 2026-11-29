"""Tests for core/health_checker.py."""

from unittest.mock import MagicMock

from app.core.instance_registry import InstanceRegistry
from app.core.process_manager import ProcessManager
from app.core.health_checker import HealthChecker
from app.models.instance import Instance
from app.models.instance_status import InstanceStatus


class TestHealthChecker:
    def test_alive_instance_returns_healthy(self, process_manager, temp_project_dir):
        """Register an instance with a mock process that is alive."""
        inst = Instance(name="t", project_path=temp_project_dir)
        process_manager.registry.register(inst)
        # Inject a mock process
        mock_proc = MagicMock()
        mock_proc.poll.return_value = None
        process_manager._processes[inst.id] = mock_proc

        result = process_manager.check_health(inst.id)
        assert result is True
        assert inst.status == InstanceStatus.IDLE

    def test_terminated_instance_returns_unhealthy(self, process_manager, temp_project_dir):
        inst = Instance(name="t", project_path=temp_project_dir, status=InstanceStatus.STOPPED)
        process_manager.registry.register(inst)
        # No process in _processes — check_health returns False
        result = process_manager.check_health(inst.id)
        assert result is False

    def test_check_all_returns_dict(self, process_manager, temp_project_dir):
        inst1 = Instance(name="a", project_path=temp_project_dir)
        inst2 = Instance(name="b", project_path=temp_project_dir)
        process_manager.registry.register(inst1)
        process_manager.registry.register(inst2)
        results = HealthChecker(process_manager).check_all()
        assert len(results) == 2

    def test_crash_updates_status(self, process_manager, temp_project_dir):
        inst = Instance(name="t", project_path=temp_project_dir)
        process_manager.registry.register(inst)
        # Inject a mock process that has crashed (poll returns non-zero)
        mock_proc = MagicMock()
        mock_proc.poll.return_value = 1
        process_manager._processes[inst.id] = mock_proc

        assert inst.status == InstanceStatus.IDLE
        process_manager.check_health(inst.id)
        assert inst.status == InstanceStatus.CRASHED
