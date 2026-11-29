"""系统设置 — Claude CLI Provider (服务商) 配置单例.

模仿 cc-switch 的核心能力: 维护多套连接配置 (base URL / 令牌 / 模型别名映射),
但**不写用户的 ~/.claude/settings.json** —— 配置只在启动实例子进程时以环境变量
注入 (见 ``provider_env``), 因此不同实例可以同时跑在不同网关之上.

存储: 扁平 JSON 文件 (默认 ``<CAM_CONFIG_DIR>/providers.json``), 与 models.json
同构的无外部依赖方案. 对外接口:

    · get_state()                 → { active_id, providers, updated_at }
    · create(...) / update(...)   → 新增 / 整条更新 (校验失败抛中文 ValueError)
    · delete(provider_id)         → 删除; 活动 Provider 被删时自动切换
    · set_active(provider_id)     → 一键切换默认 Provider
    · resolve(provider_id)        → 请求侧解析: 显式给定须存在; 缺省取 active
    · provider_env(profile)       → 生成注入子进程的 ANTHROPIC_* 环境变量

首次访问时若文件不存在则回落到空清单 (不落盘); 空清单 = 全部实例沿用当前
进程环境, 与引入本功能之前的行为完全一致.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any

#: Provider 数量上限
_MAX_PROVIDERS = 50
#: 名称长度上限
_MAX_NAME_LEN = 100
#: URL / 令牌长度上限
_MAX_URL_LEN = 500
_MAX_SECRET_LEN = 500
#: 模型标识长度上限 (与 model_settings 对齐)
_MAX_MODEL_LEN = 64

#: 可编辑字段 → 注入环境变量名 (空值跳过, 不覆盖父进程环境)
_ENV_FIELDS: dict[str, str] = {
    "base_url": "ANTHROPIC_BASE_URL",
    "auth_token": "ANTHROPIC_AUTH_TOKEN",
    "api_key": "ANTHROPIC_API_KEY",
    "model": "ANTHROPIC_MODEL",
    "opus_model": "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "sonnet_model": "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "haiku_model": "ANTHROPIC_DEFAULT_HAIKU_MODEL",
    "fable_model": "ANTHROPIC_DEFAULT_FABLE_MODEL",
}

#: 公开的文本字段 (create/update 的入参白名单)
_TEXT_FIELDS: tuple[str, ...] = tuple(_ENV_FIELDS.keys())


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ProviderNotFound(KeyError):
    """provider_id 不存在."""


class ProviderSettings:
    """Claude CLI Provider 配置 (进程内单例, JSON 持久化)."""

    def __init__(self, file_path: str | None = None) -> None:
        self._file_path = file_path or os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            "config",
            "providers.json",
        )
        self._data: dict[str, Any] = {
            "active_id": None,
            "providers": [],
            "updated_at": "",
        }
        self._load()

    # ------------------------------------------------------------ persistence

    def _load(self) -> None:
        """从磁盘加载; 缺失/损坏时保持空清单."""
        try:
            with open(self._file_path, encoding="utf-8") as f:
                raw = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return
        if not isinstance(raw, dict):
            return
        providers = raw.get("providers")
        if isinstance(providers, list):
            self._data["providers"] = [p for p in providers if isinstance(p, dict)]
        active = raw.get("active_id")
        self._data["active_id"] = active if isinstance(active, str) else None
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
                "persist provider settings to %s failed", self._file_path
            )

    # --------------------------------------------------------------- access

    @property
    def file_path(self) -> str:
        return self._file_path

    def get_state(self) -> dict[str, Any]:
        """返回完整配置副本 (含 updated_at)."""
        return {
            "active_id": self._data["active_id"],
            "providers": [dict(p) for p in self._data["providers"]],
            "updated_at": self._data["updated_at"],
        }

    def get(self, provider_id: str) -> dict[str, Any] | None:
        for p in self._data["providers"]:
            if p.get("id") == provider_id:
                return dict(p)
        return None

    def list(self) -> list[dict[str, Any]]:
        return [dict(p) for p in self._data["providers"]]

    # ------------------------------------------------------------- mutations

    def create(self, fields: dict[str, Any]) -> dict[str, Any]:
        """新增 Provider; 第一条自动设为活动 Provider."""
        if len(self._data["providers"]) >= _MAX_PROVIDERS:
            raise ValueError(f"Provider 数量过多 (最多 {_MAX_PROVIDERS} 个)")
        cleaned = self._validate_fields(fields)
        self._ensure_unique_name(cleaned["name"], exclude_id=None)
        now = _now_iso()
        profile = {
            "id": uuid.uuid4().hex[:12],
            **cleaned,
            "created_at": now,
            "updated_at": now,
        }
        self._data["providers"].append(profile)
        if not self._data["active_id"]:
            self._data["active_id"] = profile["id"]
        self._data["updated_at"] = now
        self._save()
        return dict(profile)

    def update(self, provider_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        """整条更新 Provider (id / created_at 不变)."""
        index = self._index_of(provider_id)
        cleaned = self._validate_fields(fields)
        self._ensure_unique_name(cleaned["name"], exclude_id=provider_id)
        now = _now_iso()
        profile = {
            **self._data["providers"][index],
            **cleaned,
            "id": provider_id,
            "updated_at": now,
        }
        self._data["providers"][index] = profile
        self._data["updated_at"] = now
        self._save()
        return dict(profile)

    def delete(self, provider_id: str) -> None:
        """删除 Provider; 若删的是活动项, 自动切到剩余第一条 (可能为空)."""
        index = self._index_of(provider_id)
        del self._data["providers"][index]
        if self._data["active_id"] == provider_id:
            remaining = self._data["providers"]
            self._data["active_id"] = remaining[0]["id"] if remaining else None
        self._data["updated_at"] = _now_iso()
        self._save()

    def set_active(self, provider_id: str) -> str:
        """设置默认 Provider; 返回新的 active_id."""
        self._index_of(provider_id)  # 不存在则抛 ProviderNotFound
        self._data["active_id"] = provider_id
        self._data["updated_at"] = _now_iso()
        self._save()
        return provider_id

    # ------------------------------------------------------------ resolve

    def resolve(self, provider_id: str | None) -> dict[str, Any] | None:
        """请求侧解析: 显式给定须存在; 缺省取活动 Provider (没配置时 None)."""
        if provider_id is not None:
            profile = self.get(provider_id)
            if profile is None:
                raise ValueError(f"Provider 不存在: {provider_id}")
            return profile
        active_id = self._data["active_id"]
        return self.get(active_id) if active_id else None

    # ------------------------------------------------------------ helpers

    def _index_of(self, provider_id: str) -> int:
        for i, p in enumerate(self._data["providers"]):
            if p.get("id") == provider_id:
                return i
        raise ProviderNotFound(provider_id)

    def _ensure_unique_name(self, name: str, exclude_id: str | None) -> None:
        lowered = name.lower()
        for p in self._data["providers"]:
            if p.get("id") == exclude_id:
                continue
            if str(p.get("name", "")).strip().lower() == lowered:
                raise ValueError(f"Provider 名称已存在: {name}")

    @staticmethod
    def _validate_fields(fields: dict[str, Any]) -> dict[str, str]:
        """校验并清洗字段; 失败抛中文 ValueError."""
        name = str(fields.get("name") or "").strip()
        if not name:
            raise ValueError("Provider 名称不能为空")
        if len(name) > _MAX_NAME_LEN:
            raise ValueError(f"Provider 名称过长 (最多 {_MAX_NAME_LEN} 字符)")

        cleaned: dict[str, str] = {}
        for key in _TEXT_FIELDS:
            value = str(fields.get(key) or "").strip()
            if key == "base_url":
                if len(value) > _MAX_URL_LEN:
                    raise ValueError(f"Base URL 过长 (最多 {_MAX_URL_LEN} 字符)")
                if value and not value.startswith(("http://", "https://")):
                    raise ValueError("Base URL 必须以 http:// 或 https:// 开头")
            elif key in ("auth_token", "api_key"):
                if len(value) > _MAX_SECRET_LEN:
                    raise ValueError(f"令牌过长 (最多 {_MAX_SECRET_LEN} 字符)")
            elif len(value) > _MAX_MODEL_LEN:
                raise ValueError(f"模型标识过长: {value[:20]}...")
            cleaned[key] = value
        return {"name": name, **cleaned}


def provider_env(profile: dict[str, Any] | None) -> dict[str, str]:
    """把 Provider 配置投影成子进程环境变量 (空值跳过, 父环境其余变量保留)."""
    if not profile:
        return {}
    env: dict[str, str] = {}
    for field, var in _ENV_FIELDS.items():
        value = str(profile.get(field) or "").strip()
        if value:
            env[var] = value
    return env


# ------------------------------------------------------------------ singleton

_module_singleton: ProviderSettings | None = None


def get_instance(file_path: str | None = None) -> ProviderSettings:
    """返回进程内单例; 未指定路径时持久化到 CAM_CONFIG_DIR (默认 config/).

    测试可用 file_path 指向临时目录隔离, 用 reset() 重建。
    """
    global _module_singleton
    if _module_singleton is None:
        if file_path is None:
            from .app_config import AppConfig

            file_path = os.path.join(AppConfig.CONFIG_DIR, "providers.json")
        _module_singleton = ProviderSettings(file_path)
    return _module_singleton


def get_provider_settings() -> ProviderSettings:
    """取值唯一入口: 返回当前单例 (未装配时按 CONFIG_DIR 惰性创建)."""
    return get_instance()


def set_provider_settings(ps: ProviderSettings) -> None:
    """应用启动时注入持久化路径已装配好的单例 (见 app/main.py)."""
    global _module_singleton
    _module_singleton = ps


def reset() -> None:
    """清空单例 (供测试重建)."""
    global _module_singleton
    _module_singleton = None
