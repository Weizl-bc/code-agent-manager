"""系统设置 — 钉钉通知配置单例.

存储: 扁平 JSON 文件 (默认 ``<CAM_CONFIG_DIR>/notify.json``), 与
providers.json 同构. 对外接口:

    · get_state()    → 配置副本 (含 secret, 供设置页回填)
    · update(...)    → 整单更新 (校验失败抛中文 ValueError)
    · event_enabled(event) → 开关 + 事件级开关同时命中才推送

未配置 (文件缺失/损坏) 时回落到「关闭」状态, 与引入本功能之前的行为一致.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

#: URL / 密钥长度上限
_MAX_URL_LEN = 500
_MAX_SECRET_LEN = 500

#: 支持的事件开关
EVENT_KEYS: tuple[str, ...] = ("batch_finished", "run_failed")

_DEFAULT_EVENTS: dict[str, bool] = {"batch_finished": True, "run_failed": True}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class NotifySettings:
    """钉钉通知配置 (进程内单例, JSON 持久化)."""

    def __init__(self, file_path: str | None = None) -> None:
        self._file_path = file_path or os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            "config",
            "notify.json",
        )
        self._data: dict[str, Any] = {
            "enabled": False,
            "webhook_url": "",
            "secret": "",
            "mention_all": False,
            "base_url": "",
            "events": dict(_DEFAULT_EVENTS),
            "updated_at": "",
        }
        self._load()

    # ------------------------------------------------------------ persistence

    def _load(self) -> None:
        """从磁盘加载; 缺失/损坏时保持默认 (关闭)."""
        try:
            with open(self._file_path, encoding="utf-8") as f:
                raw = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return
        if not isinstance(raw, dict):
            return
        for key in ("webhook_url", "secret", "base_url"):
            if isinstance(raw.get(key), str):
                self._data[key] = raw[key]
        for key in ("enabled", "mention_all"):
            if isinstance(raw.get(key), bool):
                self._data[key] = raw[key]
        events = raw.get("events")
        if isinstance(events, dict):
            for key in EVENT_KEYS:
                if isinstance(events.get(key), bool):
                    self._data["events"][key] = events[key]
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
                "persist notify settings to %s failed", self._file_path
            )

    # --------------------------------------------------------------- access

    @property
    def file_path(self) -> str:
        return self._file_path

    def get_state(self) -> dict[str, Any]:
        """返回配置副本 (含 events, 调用方可自由修改)."""
        return {
            "enabled": self._data["enabled"],
            "webhook_url": self._data["webhook_url"],
            "secret": self._data["secret"],
            "mention_all": self._data["mention_all"],
            "base_url": self._data["base_url"],
            "events": dict(self._data["events"]),
            "updated_at": self._data["updated_at"],
        }

    def event_enabled(self, event: str) -> bool:
        """全局开关 + 事件开关同时打开才算启用."""
        if not self._data["enabled"] or not self._data["webhook_url"]:
            return False
        return bool(self._data["events"].get(event, False))

    # ------------------------------------------------------------- mutations

    def update(self, fields: dict[str, Any]) -> dict[str, Any]:
        """整单更新; 校验失败抛中文 ValueError."""
        webhook_url = str(fields.get("webhook_url") or "").strip()
        secret = str(fields.get("secret") or "").strip()
        base_url = str(fields.get("base_url") or "").strip().rstrip("/")
        enabled = bool(fields.get("enabled", False))
        mention_all = bool(fields.get("mention_all", False))

        if len(webhook_url) > _MAX_URL_LEN:
            raise ValueError(f"Webhook 地址过长 (最多 {_MAX_URL_LEN} 字符)")
        if webhook_url and not webhook_url.startswith(("http://", "https://")):
            raise ValueError("Webhook 地址必须以 http:// 或 https:// 开头")
        if len(secret) > _MAX_SECRET_LEN:
            raise ValueError(f"加签密钥过长 (最多 {_MAX_SECRET_LEN} 字符)")
        if len(base_url) > _MAX_URL_LEN:
            raise ValueError(f"访问地址过长 (最多 {_MAX_URL_LEN} 字符)")
        if base_url and not base_url.startswith(("http://", "https://")):
            raise ValueError("访问地址必须以 http:// 或 https:// 开头")
        if enabled and not webhook_url:
            raise ValueError("启用通知前请先填写 Webhook 地址")

        raw_events = fields.get("events")
        events = dict(_DEFAULT_EVENTS)
        if isinstance(raw_events, dict):
            for key in EVENT_KEYS:
                events[key] = bool(raw_events.get(key, events[key]))

        self._data = {
            "enabled": enabled,
            "webhook_url": webhook_url,
            "secret": secret,
            "mention_all": mention_all,
            "base_url": base_url,
            "events": events,
            "updated_at": _now_iso(),
        }
        self._save()
        return self.get_state()


# ------------------------------------------------------------------ singleton

_module_singleton: NotifySettings | None = None


def get_instance(file_path: str | None = None) -> NotifySettings:
    """返回进程内单例; 未指定路径时持久化到 CAM_CONFIG_DIR (默认 config/)."""
    global _module_singleton
    if _module_singleton is None:
        if file_path is None:
            from .app_config import AppConfig

            file_path = os.path.join(AppConfig.CONFIG_DIR, "notify.json")
        _module_singleton = NotifySettings(file_path)
    return _module_singleton


def get_notify_settings() -> NotifySettings:
    """取值唯一入口: 返回当前单例 (未装配时按 CONFIG_DIR 惰性创建)."""
    return get_instance()


def set_notify_settings(ns: NotifySettings) -> None:
    """应用启动时注入持久化路径已装配好的单例 (见 app/main.py)."""
    global _module_singleton
    _module_singleton = ns


def reset() -> None:
    """清空单例 (供测试重建)."""
    global _module_singleton
    _module_singleton = None
