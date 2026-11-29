"""Path normalization and validation utilities."""

from __future__ import annotations

import os
import sys


def normalize_path(path: str) -> str:
    """Normalize a filesystem path to use forward slashes."""
    normalized = path.replace("\\", "/")
    # Collapse repeated slashes but preserve leading double-slash for UNC
    if normalized.startswith("//"):
        rest = os.path.normpath(normalized[2:]).replace("\\", "/")
        return "//" + rest
    return os.path.normpath(normalized).replace("\\", "/")


def validate_project_path(path: str) -> bool:
    """Return True if the project directory exists."""
    return os.path.isdir(path)


def ensure_dir(path: str) -> str:
    """Create directory if it doesn't exist, return normalized path."""
    norm = normalize_path(path)
    os.makedirs(norm, exist_ok=True)
    return norm


def join_paths(*parts: str) -> str:
    """Join path parts and normalize."""
    return normalize_path(os.path.join(*parts))


def get_home_dir() -> str:
    """Return the user's home directory, normalized."""
    if sys.platform == "win32":
        return normalize_path(os.environ.get("USERPROFILE", os.path.expanduser("~")))
    return normalize_path(os.path.expanduser("~"))
