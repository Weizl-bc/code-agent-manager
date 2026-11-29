"""Tests for config/claude_config.py."""

import sys

import pytest

from app.config.claude_config import ClaudeConfig


class TestClaudeConfig:
    def test_default_cli_path_non_empty(self, claude_config):
        assert claude_config.cli_path is not None
        assert len(claude_config.cli_path) > 0

    def test_default_args_contains_required_flags(self, claude_config):
        args = claude_config.get_default_args()
        assert "-p" in args
        assert "--output-format" in args
        assert "stream-json" in args
        assert "--input-format" in args
        assert "--verbose" in args
        assert "--permission-prompt-tool" in args
        assert "stdio" in args

    def test_custom_permission_mode_args(self, claude_config):
        args_plan = claude_config.get_args("plan")
        assert "--permission-mode" in args_plan
        idx = args_plan.index("--permission-mode")
        assert args_plan[idx + 1] == "plan"

        args_default = claude_config.get_args("default")
        idx2 = args_default.index("--permission-mode")
        assert args_default[idx2 + 1] == "default"

    def test_invalid_permission_mode_raises(self, claude_config):
        with pytest.raises(ValueError):
            claude_config.get_args("invalid")
