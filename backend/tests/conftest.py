"""Shared test fixtures."""

from __future__ import annotations

import os
import sys
import tempfile

import pytest

# Ensure backend is importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.config.claude_config import ClaudeConfig
from app.core.instance_registry import InstanceRegistry
from app.core.process_manager import ProcessManager
from app.core.health_checker import HealthChecker
from app.storage.base import create_storage


@pytest.fixture
def claude_config() -> ClaudeConfig:
    """Return a ClaudeConfig for the current machine."""
    return ClaudeConfig()


@pytest.fixture
def temp_project_dir(tmp_path):
    """Return a temporary directory path to use as project_path."""
    return str(tmp_path)


@pytest.fixture
def registry() -> InstanceRegistry:
    """Return a fresh InstanceRegistry."""
    return InstanceRegistry()


@pytest.fixture
def process_manager(registry, claude_config, tmp_path) -> ProcessManager:
    """Return a ProcessManager with mock-friendly config.

    Provider 配置指向临时文件: 不受开发机 config/providers.json 影响。
    """
    from app.config.provider_settings import ProviderSettings

    return ProcessManager(
        registry=registry,
        claude_config=claude_config,
        provider_settings=ProviderSettings(str(tmp_path / "providers.json")),
    )


@pytest.fixture
def health_checker(process_manager) -> HealthChecker:
    """Return a HealthChecker bound to the process_manager."""
    return HealthChecker(process_manager, interval=1)


@pytest.fixture
def cleanup_files():
    """Track and remove files created during tests."""
    paths = []

    def track(path):
        paths.append(path)
        return path

    yield track

    for p in paths:
        try:
            os.remove(p)
        except FileNotFoundError:
            pass


@pytest.fixture
def sqlite_store(tmp_path):
    """Return a connected, migrated SQLiteStore inside a temp dir."""
    store = create_storage("sqlite", db_path=str(tmp_path / "cam.db"))
    store.connect()
    store.migrate()
    yield store
    store.close()


@pytest.fixture
def sqlite_registry(sqlite_store) -> InstanceRegistry:
    """An InstanceRegistry wired to a real SQLiteStore."""
    return InstanceRegistry(store=sqlite_store)
