"""Mock tests for core/process_manager.py — no real claude.cmd required."""

from unittest.mock import MagicMock, patch

import pytest

from app.core.instance_registry import InstanceNotFoundError, InstanceRegistry
from app.core.process_manager import ProcessManager
from app.models.instance_status import InstanceStatus


class TestProcessManagerMock:
    @patch("app.core.process_manager.subprocess.Popen")
    def test_create_instance(self, mock_popen, process_manager, temp_project_dir):
        mock_proc = MagicMock()
        mock_proc.pid = 12345
        mock_proc.poll.return_value = None
        mock_popen.return_value = mock_proc

        instance = process_manager.create(name="test", project_path=temp_project_dir)
        assert instance.id is not None
        assert instance.pid == 12345
        assert instance.status == InstanceStatus.IDLE
        assert mock_popen.called

    @patch("app.core.process_manager.subprocess.Popen")
    def test_terminate_instance(self, mock_popen, process_manager, temp_project_dir):
        mock_proc = MagicMock()
        mock_proc.pid = 12345
        mock_proc.poll.return_value = None
        mock_popen.return_value = mock_proc

        instance = process_manager.create(name="test", project_path=temp_project_dir)
        process_manager.terminate(instance.id)
        mock_proc.terminate.assert_called_once()
        mock_proc.wait.assert_called()
        assert instance.status == InstanceStatus.STOPPED

    def test_terminate_nonexistent_raises(self, process_manager):
        with pytest.raises(InstanceNotFoundError):
            process_manager.terminate("nonexistent-id")

    @patch("app.core.process_manager.subprocess.Popen")
    def test_get_instance(self, mock_popen, process_manager, temp_project_dir):
        mock_proc = MagicMock()
        mock_proc.pid = 12345
        mock_proc.poll.return_value = None
        mock_popen.return_value = mock_proc

        instance = process_manager.create(name="test", project_path=temp_project_dir)
        result = process_manager.get_instance(instance.id)
        assert result.id == instance.id

    def test_get_nonexistent_raises(self, process_manager):
        with pytest.raises(InstanceNotFoundError):
            process_manager.get_instance("nonexistent-id")

    @patch("app.core.process_manager.subprocess.Popen")
    def test_list_instances(self, mock_popen, process_manager, temp_project_dir):
        mock_proc = MagicMock()
        mock_proc.pid = 12345
        mock_proc.poll.return_value = None
        mock_popen.return_value = mock_proc

        process_manager.create(name="a", project_path=temp_project_dir)
        process_manager.create(name="b", project_path=temp_project_dir)
        assert len(process_manager.list_instances()) >= 2

    @patch("app.core.process_manager.subprocess.Popen")
    def test_detect_crash(self, mock_popen, process_manager, temp_project_dir):
        mock_proc = MagicMock()
        mock_proc.pid = 12345
        mock_proc.poll.return_value = None
        mock_popen.return_value = mock_proc

        instance = process_manager.create(name="test", project_path=temp_project_dir)
        # Simulate crash
        mock_proc.poll.return_value = 1
        process_manager.check_health(instance.id)
        assert instance.status == InstanceStatus.CRASHED

    @patch("app.core.process_manager.subprocess.Popen")
    def test_duplicate_names_different_ids(self, mock_popen, process_manager, temp_project_dir):
        mock_proc = MagicMock()
        mock_proc.pid = 12345
        mock_proc.poll.return_value = None
        mock_popen.return_value = mock_proc

        inst1 = process_manager.create(name="test", project_path=temp_project_dir)
        inst2 = process_manager.create(name="test", project_path=temp_project_dir)
        assert inst1.id != inst2.id

    @patch("app.core.process_manager.subprocess.Popen")
    def test_is_alive(self, mock_popen, process_manager, temp_project_dir):
        mock_proc = MagicMock()
        mock_proc.pid = 12345
        mock_proc.poll.return_value = None
        mock_popen.return_value = mock_proc

        instance = process_manager.create(name="test", project_path=temp_project_dir)
        assert process_manager.is_alive(instance.id) is True
        mock_proc.poll.return_value = 1
        assert process_manager.is_alive(instance.id) is False

    @patch("app.core.process_manager.subprocess.Popen")
    def test_get_process(self, mock_popen, process_manager, temp_project_dir):
        mock_proc = MagicMock()
        mock_proc.pid = 12345
        mock_proc.poll.return_value = None
        mock_popen.return_value = mock_proc

        instance = process_manager.create(name="test", project_path=temp_project_dir)
        proc = process_manager.get_process(instance.id)
        assert proc is mock_proc

    @patch("app.core.process_manager.subprocess.Popen")
    def test_terminate_all(self, mock_popen, process_manager, temp_project_dir):
        mock_proc = MagicMock()
        mock_proc.pid = 12345
        mock_proc.poll.return_value = None
        mock_popen.return_value = mock_proc

        process_manager.create(name="a", project_path=temp_project_dir)
        process_manager.create(name="b", project_path=temp_project_dir)
        process_manager.terminate_all()
        assert mock_proc.terminate.call_count >= 2

    @patch("app.core.process_manager.subprocess.Popen")
    def test_restart_bypass_instance_spawns_with_cli_launch_mode(
        self, mock_popen, process_manager, temp_project_dir
    ):
        """运行期切过 bypass 的实例: 重启必须映射成 bypassPermissions 而不是抛 500."""
        mock_proc = MagicMock()
        mock_proc.pid = 12345
        mock_proc.poll.return_value = None
        mock_popen.return_value = mock_proc

        instance = process_manager.create(name="test", project_path=temp_project_dir)
        process_manager.registry.update(
            instance.id, lambda inst: setattr(inst, "permission_mode", "bypass")
        )

        restarted = process_manager.restart(instance.id)

        assert restarted.status == InstanceStatus.IDLE
        cmd = mock_popen.call_args_list[-1].args[0]
        assert cmd[cmd.index("--permission-mode") + 1] == "bypassPermissions"

    @patch("app.core.process_manager.subprocess.Popen")
    def test_restart_build_failure_keeps_running_process(
        self, mock_popen, process_manager, temp_project_dir
    ):
        """命令构建失败发生在 terminate 之前: 会话不能被停掉."""
        mock_proc = MagicMock()
        mock_proc.pid = 12345
        mock_proc.poll.return_value = None
        mock_popen.return_value = mock_proc

        instance = process_manager.create(name="test", project_path=temp_project_dir)

        with patch(
            "app.core.process_manager.build_claude_command",
            side_effect=ValueError("bad config"),
        ):
            with pytest.raises(ValueError):
                process_manager.restart(instance.id)

        assert instance.status == InstanceStatus.IDLE
        mock_proc.terminate.assert_not_called()

    @patch("app.core.process_manager.subprocess.Popen")
    def test_terminate_closes_pipes(self, mock_popen, process_manager, temp_project_dir):
        mock_proc = MagicMock()
        mock_proc.pid = 12345
        mock_proc.poll.return_value = None
        mock_popen.return_value = mock_proc

        instance = process_manager.create(name="test", project_path=temp_project_dir)
        process_manager.terminate(instance.id)
        mock_proc.stdin.close.assert_called()
        mock_proc.stdout.close.assert_called()
        mock_proc.stderr.close.assert_called()
