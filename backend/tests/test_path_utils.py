"""Tests for utils/path_utils.py."""

import os

from app.utils.path_utils import normalize_path, validate_project_path, join_paths


class TestPathUtils:
    def test_normalize_windows_path(self):
        result = normalize_path("D:\\\\project\\\\src")
        assert "\\" not in result or result.count("\\") == 0
        assert "/" in result

    def test_normalize_unix_path(self):
        result = normalize_path("/home/user/project/src")
        assert "\\" not in result

    def test_validate_existing_path(self):
        assert validate_project_path(os.getcwd()) is True

    def test_validate_nonexistent_path(self):
        assert validate_project_path("D:/nonexistent/path/xyz") is False
