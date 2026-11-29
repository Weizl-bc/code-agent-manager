"""网关模型发现: 读取 Claude Code / cc-switch 写入的环境变量, 解析真实网关模型清单.

背景: 用户经 cc-switch 切换服务商时, 会把网关真实模型名写进
``~/.claude/settings.json`` 的 ``env`` 块 (``ANTHROPIC_DEFAULT_{TIER}_MODEL[_NAME]``);
CLI 子进程按该映射工作, 实例上报的当前模型也已是解析后的网关名 (如
``dashscope/kimi-k3``)。模型配置页的默认可用清单据此生成 — 下拉里展示的
就是实际网关模型而不是档位别名。读不到时回退官方档位别名, 一切行为不变。

只读用户自己的配置文件, 失败一律静默回退, 绝不抛错拖垮设置加载。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

#: 档位顺序即下拉展示顺序 (与 Claude Code 的 4 档对齐)
_TIERS: tuple[str, ...] = ("FABLE", "OPUS", "SONNET", "HAIKU")


def _claude_settings_env() -> dict[str, str]:
    """合并用户级与项目级 Claude settings.json 的 env 块 (项目级覆盖用户级)。

    项目根用 CAM_PROJECT_ROOT (缺省 cwd) — 与实例启动时 CLI 的读取优先级一致。
    """
    merged: dict[str, str] = {}
    candidates = [
        Path.home() / ".claude" / "settings.json",
        Path(os.environ.get("CAM_PROJECT_ROOT") or os.getcwd()) / ".claude" / "settings.json",
    ]
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        env = data.get("env") if isinstance(data, dict) else None
        if isinstance(env, dict):
            merged.update({k: str(v) for k, v in env.items() if isinstance(v, str)})
    return merged


def discover_gateway_models() -> tuple[list[str], str | None]:
    """返回 (真实网关模型清单, 默认模型)。发现不到时清单为空、默认模型为 None。

    取值优先 ``..._MODEL_NAME`` (CLI 实际展示/上报的裸名, 无 ``[1M]`` 之类的
    cc-switch 内部上下文后缀), 退化 ``..._MODEL``; 再退化进程环境变量。
    """
    env = _claude_settings_env()
    models: list[str] = []
    default: str | None = None
    for tier in _TIERS:
        name = (
            env.get(f"ANTHROPIC_DEFAULT_{tier}_MODEL_NAME")
            or env.get(f"ANTHROPIC_DEFAULT_{tier}_MODEL")
            or os.environ.get(f"ANTHROPIC_DEFAULT_{tier}_MODEL_NAME")
            or os.environ.get(f"ANTHROPIC_DEFAULT_{tier}_MODEL")
        )
        if not name:
            continue
        if name not in models:
            models.append(name)
        # 默认模型跟随 cc-switch 的默认档位 (settings.model 为空时取 fable 映射)
        if default is None and tier == "FABLE":
            default = name
    if default is None and models:
        default = models[0]
    return models, default
