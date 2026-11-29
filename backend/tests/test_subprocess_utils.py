"""Tests for utils/subprocess_utils.py."""

import subprocess
import sys

import pytest

from app.utils.subprocess_utils import (
    build_claude_command,
    get_popen_kwargs,
    is_process_alive,
    get_windows_claude_path,
)


def _permission_mode_arg(cmd: list[str]) -> str:
    return cmd[cmd.index("--permission-mode") + 1]


class TestSubprocessUtils:
    def test_build_claude_command(self):
        cmd = build_claude_command("C:/claude.cmd", "default")
        assert cmd[0] == "C:/claude.cmd"
        assert "-p" in cmd
        assert "--permission-mode" in cmd

    @pytest.mark.parametrize(
        ("internal_mode", "cli_mode"),
        [
            ("plan", "plan"),
            ("default", "default"),
            ("auto", "auto"),
            ("acceptEdits", "acceptEdits"),
            # 运行期协议叫 bypass, CLI 启动参数只认 bypassPermissions
            ("bypass", "bypassPermissions"),
        ],
    )
    def test_permission_mode_mapped_to_cli_launch_value(self, internal_mode, cli_mode):
        cmd = build_claude_command("C:/claude.cmd", internal_mode)
        assert _permission_mode_arg(cmd) == cli_mode

    def test_invalid_permission_mode_raises(self):
        with pytest.raises(ValueError):
            build_claude_command("C:/claude.cmd", "not-a-mode")

    def test_get_popen_kwargs(self):
        kwargs = get_popen_kwargs()
        assert kwargs["stdin"] == subprocess.PIPE
        assert kwargs["stdout"] == subprocess.PIPE
        assert kwargs["stderr"] == subprocess.PIPE
        assert kwargs["text"] is True
        assert kwargs["bufsize"] == 1

    def test_windows_claude_path(self):
        result = get_windows_claude_path()
        if sys.platform == "win32":
            if result is not None:
                assert result.endswith("claude.exe")
        else:
            assert result is None
