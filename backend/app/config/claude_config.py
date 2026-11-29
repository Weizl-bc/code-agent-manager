"""Configuration for Claude CLI path and launch arguments."""

from __future__ import annotations

import os
import shutil
import sys

from ..utils.subprocess_utils import build_claude_command, get_ndjson_args


class ClaudeConfig:
    """Manages Claude CLI binary path and default launch arguments."""

    _DEFAULT_WINDOWS_PATH = os.path.join(
        os.environ.get("APPDATA", ""),
        "npm",
        "node_modules",
        "@anthropic-ai",
        "claude-code",
        "bin",
        "claude.exe",
    )

    def __init__(self, cli_path: str | None = None) -> None:
        if cli_path:
            self.cli_path = cli_path
        elif sys.platform == "win32":
            self.cli_path = self._DEFAULT_WINDOWS_PATH
        else:
            found = shutil.which("claude")
            self.cli_path = found or "claude"

    def validate_cli_path(self) -> bool:
        """Return True if the CLI binary exists."""
        if sys.platform == "win32":
            return os.path.isfile(self.cli_path)
        return shutil.which(self.cli_path) is not None

    def get_default_args(self) -> list[str]:
        """Return the base argument list required for NDJSON mode."""
        return get_ndjson_args()

    def get_args(
        self,
        permission_mode: str = "default",
        model: str | None = None,
        plugin_dirs: list[str] | None = None,
        **extra: object,
    ) -> list[str]:
        """Return full argument list including permission mode and optional model.

        与 build_claude_command 共用同一构造 (只去掉首个 cli_path 元素), 避免标志
        清单与追加顺序在多个构造器里各写一遍而漂移。
        """
        return build_claude_command(
            self.cli_path, permission_mode, model=model, plugin_dirs=plugin_dirs, **extra
        )[1:]

    def get_full_command(
        self,
        permission_mode: str = "default",
        model: str | None = None,
        plugin_dirs: list[str] | None = None,
        **extra: object,
    ) -> list[str]:
        """Return the complete command list: [cli_path, *args]."""
        return build_claude_command(
            self.cli_path, permission_mode, model=model, plugin_dirs=plugin_dirs, **extra
        )
