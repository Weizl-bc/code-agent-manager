"""AI 评委 — 运行结束后对结果质量打 0-100 分.

直连 Provider 的 Anthropic 兼容端点 POST {base_url}/v1/messages (stdlib urllib,
零新依赖)。评委失败只记录 judge_error, 绝不影响运行本身的状态。仅 succeeded 运行参评。
"""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)

_DEFAULT_RUBRIC = (
    "请从以下维度综合评估结果质量: 是否正确完成任务、是否完整覆盖要求、"
    "是否遵循 skill 指引、产物/结论是否可用。"
)
_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)
_MAX_OUTPUT = 12000
_MAX_TASK = 8000
_MAX_SKILL = 12000


def _truncate(text: str, limit: int) -> str:
    text = text or ""
    return text if len(text) <= limit else text[:limit] + "\n…(已截断)"


def _build_prompt(run: Any, iteration: Any, expected: str) -> str:
    rubric = (iteration.judge_rubric or "").strip() or _DEFAULT_RUBRIC
    parts = [
        "你是一个严格的 skill 测试评委。请对下面这次 skill 运行的最终结果打分。",
        f"评判标准:\n{rubric}",
    ]
    skill_text = getattr(run, "skill_text", "") or ""
    if skill_text.strip():
        parts.append(f"待遵循的 Skill 指引 (SKILL.md):\n{_truncate(skill_text, _MAX_SKILL)}")
    parts.append(f"测试任务:\n{_truncate(run.rendered_prompt, _MAX_TASK)}")
    if expected:
        parts.append(f"期望输出/验收要点:\n{_truncate(expected, _MAX_TASK)}")
    parts.append(f"实际最终输出:\n{_truncate(run.final_output, _MAX_OUTPUT)}")
    parts.append(
        '请只输出一个 JSON 对象, 不要任何额外文字: {"score": <0到100的整数或小数>, '
        '"reason": "<简短中文评语, 说明扣分/加分点>"}。'
    )
    return "\n\n".join(parts)


def _parse_score(text: str) -> tuple[float, str]:
    raw = (text or "").strip()
    m = _FENCE_RE.search(raw)
    if m:
        raw = m.group(1).strip()
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        raise ValueError("评委输出不是 JSON 对象")
    score = float(obj.get("score"))
    if not (0.0 <= score <= 100.0):
        raise ValueError(f"评分越界: {score}")
    reason = str(obj.get("reason") or "")[:2000]
    return score, reason


def _extract_text(payload: dict[str, Any]) -> str:
    content = payload.get("content")
    if isinstance(content, list):
        texts = [
            str(b.get("text") or "")
            for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        ]
        return "\n".join(texts)
    if isinstance(content, str):
        return content
    return ""


def judge_run(
    *,
    run: Any,
    iteration: Any,
    provider_settings: Any,
    expected: str = "",
    default_model: str | None = None,
    timeout: int = 90,
) -> dict[str, Any]:
    """对一次运行打分; 返回 {score, reason, scored_by, judge_error} (永不抛错)."""
    result: dict[str, Any] = {
        "score": None,
        "reason": "",
        "scored_by": "ai",
        "judge_error": None,
    }
    try:
        provider_id = iteration.judge_provider_id or run.provider_id
        profile = provider_settings.resolve(provider_id)
        if not profile:
            result["judge_error"] = "未配置可用 Provider, 无法 AI 评判"
            return result
        base_url = (profile.get("base_url") or "").rstrip("/")
        if not base_url:
            result["judge_error"] = "Provider 缺少 base_url, 无法 AI 评判"
            return result
        model = iteration.judge_model or run.model or default_model
        if not model:
            result["judge_error"] = "未指定评判模型"
            return result

        headers = {
            "content-type": "application/json",
            "anthropic-version": "2023-06-01",
        }
        api_key = profile.get("api_key") or ""
        auth_token = profile.get("auth_token") or ""
        if api_key:
            headers["x-api-key"] = api_key
        if auth_token:
            headers["authorization"] = f"Bearer {auth_token}"

        body = json.dumps(
            {
                "model": model,
                "max_tokens": 1024,
                "messages": [
                    {"role": "user", "content": _build_prompt(run, iteration, expected)}
                ],
            },
            ensure_ascii=False,
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{base_url}/v1/messages", data=body, headers=headers, method="POST"
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        score, reason = _parse_score(_extract_text(payload))
        result["score"] = score
        result["reason"] = reason
        return result
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:500]
        except Exception:
            pass
        result["judge_error"] = f"评委 HTTP {exc.code}: {detail or exc.reason}"
    except Exception as exc:
        result["judge_error"] = f"评委调用失败: {exc}"
    logger.warning("skill judge failed: run=%s err=%s", getattr(run, "id", "?"), result["judge_error"])
    return result