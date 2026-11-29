"""项目配置 — 常用 Git 仓库清单 (中文名 + 地址 + 可选分支).

存储: 扁平 JSON 文件 (默认 ``<CAM_CONFIG_DIR>/projects.json``)，与 providers.json /
models.json 同构。创建实例/需求时前端从这里取值，后端只把它们当普通 git_url 使用，
因此删除配置不会影响已创建的实例/需求。

对外接口:
    · get_state()             → { projects, updated_at }
    · list() / get(id)        → 列表 / 单条
    · create(fields)          → 新增 (名称唯一, 校验失败抛中文 ValueError)
    · update(id, fields)      → 整条更新
    · delete(id)              → 删除
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any

_MAX_PROJECTS = 100
_MAX_NAME_LEN = 100
_MAX_URL_LEN = 1000
_MAX_BRANCH_LEN = 200


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ProjectNotFound(KeyError):
    """project_id 不存在."""


class ProjectSettings:
    """常用项目 (Git 仓库) 配置 (进程内单例, JSON 持久化)."""

    def __init__(self, file_path: str | None = None) -> None:
        self._file_path = file_path or os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            "config",
            "projects.json",
        )
        self._data: dict[str, Any] = {"projects": [], "updated_at": ""}
        self._load()

    # ------------------------------------------------------------ persistence

    def _load(self) -> None:
        try:
            with open(self._file_path, encoding="utf-8") as f:
                raw = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return
        if not isinstance(raw, dict):
            return
        projects = raw.get("projects")
        if isinstance(projects, list):
            self._data["projects"] = [p for p in projects if isinstance(p, dict)]
        if isinstance(raw.get("updated_at"), str):
            self._data["updated_at"] = raw["updated_at"]

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self._file_path), exist_ok=True)
            tmp = self._file_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._file_path)
        except OSError:
            import logging

            logging.getLogger(__name__).exception(
                "persist project settings to %s failed", self._file_path
            )

    # --------------------------------------------------------------- access

    @property
    def file_path(self) -> str:
        return self._file_path

    def get_state(self) -> dict[str, Any]:
        return {
            "projects": [dict(p) for p in self._data["projects"]],
            "updated_at": self._data["updated_at"],
        }

    def list(self) -> list[dict[str, Any]]:
        return [dict(p) for p in self._data["projects"]]

    def get(self, project_id: str) -> dict[str, Any] | None:
        for project in self._data["projects"]:
            if project.get("id") == project_id:
                return dict(project)
        return None

    # ------------------------------------------------------------- mutations

    def create(self, fields: dict[str, Any]) -> dict[str, Any]:
        if len(self._data["projects"]) >= _MAX_PROJECTS:
            raise ValueError(f"项目配置数量过多 (最多 {_MAX_PROJECTS} 个)")
        cleaned = self._validate_fields(fields)
        self._ensure_unique_name(cleaned["name"], exclude_id=None)
        now = _now_iso()
        project = {
            "id": uuid.uuid4().hex[:12],
            **cleaned,
            "created_at": now,
            "updated_at": now,
        }
        self._data["projects"].append(project)
        self._data["updated_at"] = now
        self._save()
        return dict(project)

    def update(self, project_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        index = self._index_of(project_id)
        cleaned = self._validate_fields(fields)
        self._ensure_unique_name(cleaned["name"], exclude_id=project_id)
        now = _now_iso()
        project = {
            **self._data["projects"][index],
            **cleaned,
            "id": project_id,
            "updated_at": now,
        }
        self._data["projects"][index] = project
        self._data["updated_at"] = now
        self._save()
        return dict(project)

    def delete(self, project_id: str) -> None:
        index = self._index_of(project_id)
        del self._data["projects"][index]
        self._data["updated_at"] = _now_iso()
        self._save()

    # ------------------------------------------------------------ helpers

    def _index_of(self, project_id: str) -> int:
        for i, project in enumerate(self._data["projects"]):
            if project.get("id") == project_id:
                return i
        raise ProjectNotFound(project_id)

    def _ensure_unique_name(self, name: str, exclude_id: str | None) -> None:
        lowered = name.casefold()
        for project in self._data["projects"]:
            if project.get("id") == exclude_id:
                continue
            if str(project.get("name", "")).strip().casefold() == lowered:
                raise ValueError(f"项目名称已存在: {name}")

    @staticmethod
    def _validate_fields(fields: dict[str, Any]) -> dict[str, str]:
        name = str(fields.get("name") or "").strip()
        if not name:
            raise ValueError("项目名称不能为空")
        if len(name) > _MAX_NAME_LEN:
            raise ValueError(f"项目名称过长 (最多 {_MAX_NAME_LEN} 字符)")

        git_url = str(fields.get("git_url") or "").strip()
        if not git_url:
            raise ValueError("Git 地址不能为空")
        if len(git_url) > _MAX_URL_LEN:
            raise ValueError(f"Git 地址过长 (最多 {_MAX_URL_LEN} 字符)")

        branch = str(fields.get("git_branch") or "").strip()
        if len(branch) > _MAX_BRANCH_LEN:
            raise ValueError(f"分支名过长 (最多 {_MAX_BRANCH_LEN} 字符)")
        return {"name": name, "git_url": git_url, "git_branch": branch}


# ------------------------------------------------------------------ singleton

_module_singleton: ProjectSettings | None = None


def get_instance(file_path: str | None = None) -> ProjectSettings:
    global _module_singleton
    if _module_singleton is None:
        if file_path is None:
            from .app_config import AppConfig

            file_path = os.path.join(AppConfig.CONFIG_DIR, "projects.json")
        _module_singleton = ProjectSettings(file_path)
    return _module_singleton


def get_project_settings() -> ProjectSettings:
    return get_instance()


def set_project_settings(settings: ProjectSettings) -> None:
    global _module_singleton
    _module_singleton = settings


def reset() -> None:
    global _module_singleton
    _module_singleton = None
