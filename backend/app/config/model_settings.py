"""系统设置 — Claude 可用模型配置单例.

存储: 扁平 JSON 文件 (默认落在项目 config/ 目录, 可用 CAM_CONFIG_DIR
覆盖), 无外部依赖、无需迁移; 对外只暴露三个方法 + 进程内单例:

    · get_state()                 → 完整配置 (含 updated_at)
    · update(...)                 → 整单更新并落盘
    · resolve_request_model(raw)  → 请求侧模型解析: raw 缺省返回默认模型,
                                    否则要求出现在清单内

取值唯一入口是 ``get_model_settings()``; 首次访问时若配置不存在则回落到
内置默认清单 (不落盘, 避免只读场景副作用)。语义校验 (非空/去重/默认模型
在清单内/清单上限) 统一抛中文 ValueError, 由上层路由转 HTTP 422。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

#: 官方档位别名 — 发现不到网关真实模型时的兜底 (与 Claude Code 档位对齐)
_TIER_MODELS: list[str] = ["fable", "sonnet", "opus", "haiku"]

#: 默认可用清单 = 从 Claude Code / cc-switch 环境发现的**真实网关模型**
#: (下拉展示与 set_model 发送的都是网关名, 不再是档位别名);
#: 发现不到时回退官方档位别名。用户在设置页的改动会持久化, 优先级更高。
from .gateway_models import discover_gateway_models as _discover_gateway_models

_discovered, _discovered_default = _discover_gateway_models()
DEFAULT_MODELS: list[str] = _discovered or list(_TIER_MODELS)
DEFAULT_MODEL: str = _discovered_default or "fable"

#: 单条模型标识上限 (防误粘贴长文本撑爆命令行参数)
_MAX_MODEL_LEN = 64
#: 可用模型数量上限
_MAX_MODEL_COUNT = 20


class ModelSettings:
    """Claude 可用模型配置 (进程内单例, JSON 持久化)."""

    def __init__(self, file_path: str | None = None) -> None:
        #: 配置持久化路径; 缺省为 config/models.json (由 get_instance 装配)
        self._file_path = file_path or os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            "config",
            "models.json",
        )
        self._data: dict[str, Any] = {
            "available_models": list(DEFAULT_MODELS),
            "default_model": DEFAULT_MODEL,
            "model_pricing": {},
            "updated_at": "",
        }
        self._load()

    # ------------------------------------------------------------ persistence

    def _load(self) -> None:
        """从磁盘加载配置; 缺失/损坏时保持内置默认."""
        try:
            with open(self._file_path, encoding="utf-8") as f:
                raw = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return
        if not isinstance(raw, dict):
            return
        if isinstance(raw.get("available_models"), list):
            self._data["available_models"] = list(raw["available_models"])
            if isinstance(raw.get("default_model"), str):
                self._data["default_model"] = raw["default_model"]
            if isinstance(raw.get("updated_at"), str):
                self._data["updated_at"] = raw["updated_at"]
        if isinstance(raw.get("model_pricing"), dict):
            self._data["model_pricing"] = {
                k: v
                for k, v in raw["model_pricing"].items()
                if isinstance(k, str) and isinstance(v, dict)
            }

    def _save(self) -> None:
        """落盘; 确保父目录存在 (创建失败仅告警, 不阻断运行)."""
        try:
            os.makedirs(os.path.dirname(self._file_path), exist_ok=True)
            tmp = self._file_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._file_path)
        except OSError:
            import logging

            logging.getLogger(__name__).exception(
                "persist model settings to %s failed", self._file_path
            )

    # --------------------------------------------------------------- access

    @property
    def file_path(self) -> str:
        return self._file_path

    def get_state(self) -> dict[str, Any]:
        """返回完整配置副本 (含 model_pricing / updated_at)."""
        state = dict(self._data)
        state["available_models"] = list(self._data["available_models"])
        state["model_pricing"] = {
            k: dict(v) for k, v in self._data.get("model_pricing", {}).items()
        }
        return state

    # ------------------------------------------------------------- update

    def update(
        self,
        available_models: list[str],
        default_model: str,
        model_pricing: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """整单更新模型配置并落盘; 校验失败抛中文 ValueError.

        model_pricing 为 None (调用方未提供) → 保留现有价格, 但剔除已不在清单内
        的模型; 显式传入 (含空 dict) → 整体替换为清洗后的价格映射。
        """
        cleaned_models, cleaned_default = self._validate(available_models, default_model)
        if model_pricing is None:
            allowed = set(cleaned_models)
            pricing = {
                k: dict(v)
                for k, v in self._data.get("model_pricing", {}).items()
                if k in allowed
            }
        else:
            pricing = self._clean_pricing(model_pricing, cleaned_models)
        self._data["available_models"] = cleaned_models
        self._data["default_model"] = cleaned_default
        self._data["model_pricing"] = pricing
        self._data["updated_at"] = _now_iso()
        self._save()
        return self.get_state()

    def _validate(
        self, available_models: list[str], default_model: str
    ) -> tuple[list[str], str]:
        """语义校验失败抛 ValueError; 返回清洗后的 (模型清单, 默认模型) (纯函数)."""
        if not isinstance(available_models, (list, tuple)) or not available_models:
            raise ValueError("可用模型不能为空")
        if len(available_models) > _MAX_MODEL_COUNT:
            raise ValueError(f"可用模型过多 (最多 {_MAX_MODEL_COUNT} 个)")
        cleaned: list[str] = []
        for m in available_models:
            if not isinstance(m, str):
                raise ValueError("模型标识必须为字符串")
            m = m.strip()
            if not m:
                raise ValueError("可用模型存在空白项")
            if len(m) > _MAX_MODEL_LEN:
                raise ValueError(f"模型标识过长: {m[:20]}...")
            cleaned.append(m)
        if len(set(cleaned)) != len(cleaned):
            raise ValueError("可用模型存在重复项")
        if not isinstance(default_model, str) or not default_model.strip():
            raise ValueError("默认模型不能为空")
        default_model = default_model.strip()
        if len(default_model) > _MAX_MODEL_LEN:
            raise ValueError(f"模型标识过长: {default_model[:20]}...")
        if default_model not in cleaned:
            raise ValueError("默认模型不在可用模型中")
        return cleaned, default_model

    def _clean_pricing(
        self, model_pricing: dict[str, Any], available_models: list[str]
    ) -> dict[str, dict[str, float]]:
        """清洗价格映射: 仅保留清单内模型, 校验非负数字; 缺省字段丢弃.

        单位统一为 元/百万 Token。input/output 均可选 (缺省表示未知);
        两者都缺省的条目整体丢弃。校验失败抛中文 ValueError。
        """
        if not isinstance(model_pricing, dict):
            raise ValueError("模型价格格式不正确")
        allowed = set(available_models)
        cleaned: dict[str, dict[str, float]] = {}
        for key, val in model_pricing.items():
            if key not in allowed:
                continue
            if not isinstance(val, dict):
                raise ValueError(f"模型价格格式不正确: {key}")
            entry: dict[str, float] = {}
            for field, label in (("input", "输入"), ("output", "输出")):
                price = self._clean_price(val.get(field), key, label)
                if price is not None:
                    entry[field] = price
            if entry:
                cleaned[key] = entry
        return cleaned

    @staticmethod
    def _clean_price(value: Any, model: str, label: str) -> float | None:
        """单个价格清洗: None 透传; 否则要求非负数字 (拒绝 bool)."""
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"模型{label}价格必须为数字: {model}")
        if value < 0:
            raise ValueError(f"模型{label}价格不能为负: {model}")
        return float(value)

    # ------------------------------------------------------------ resolve

    def resolve_request_model(self, raw: str | None) -> str:
        """请求侧模型解析.

        · raw 为 None (调用方未指定) → 返回当前默认模型;
        · raw 非空 → 必须在可用清单内, 否则抛中文 ValueError。
        """
        if raw is None:
            return self._data["default_model"]
        m = raw.strip()
        if m not in self._data["available_models"]:
            raise ValueError(f"模型不在可用清单内: {m}")
        return m


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ------------------------------------------------------------------ singleton

_module_singleton: ModelSettings | None = None


def get_instance(file_path: str | None = None) -> ModelSettings:
    """返回进程内单例; 未指定路径时持久化到 CAM_CONFIG_DIR (默认 config/).

    测试可用 file_path 指向临时目录隔离, 用 reset() 重建。
    """
    global _module_singleton
    if _module_singleton is None:
        if file_path is None:
            from .app_config import AppConfig

            file_path = os.path.join(AppConfig.CONFIG_DIR, "models.json")
        _module_singleton = ModelSettings(file_path)
    return _module_singleton


def get_model_settings() -> ModelSettings:
    """取值唯一入口: 返回当前单例 (未装配时按 CONFIG_DIR 惰性创建)."""
    return get_instance()


def set_model_settings(ms: ModelSettings) -> None:
    """应用启动时注入持久化路径已装配好的单例 (见 app/main.py)."""
    global _module_singleton
    _module_singleton = ms


def reset() -> None:
    """清空单例 (供测试重建)."""
    global _module_singleton
    _module_singleton = None