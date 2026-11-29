"""钉钉机器人通知 — 批次完成 / 单条运行失败提醒.

钉钉自定义机器人: ``POST <webhook_url>&timestamp=..&sign=..`` 发送 markdown.
加签算法: ``base64(HMAC-SHA256(secret, f"{timestamp}\\n{secret}"))`` 再 urlencode,
timestamp 为毫秒时间戳 (钉钉侧要求 1 小时内).

约定: 通知是旁路能力, 发送失败只记日志, 绝不影响测试执行; 设置页的
「发送测试消息」走同步调用, 失败直接回报给用户.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import time
import urllib.parse
from typing import Any, Callable

import httpx

from ..config.notify_settings import NotifySettings
from ..utils.threading_utils import start_daemon

logger = logging.getLogger(__name__)

#: 钉钉 markdown 单条消息长度上限约 20000 字符, 这里留足余量
_MAX_TEXT_LEN = 4000
#: 重试间隔 (秒), 首次立即发送
_RETRY_DELAYS = (0, 1.0, 3.0)

_STATUS_LABELS = {
    "succeeded": "成功",
    "failed": "失败",
    "stopped": "已停止",
    "timeout": "超时",
}

#: 批次 "succeeded" 只代表全部用例跑完, 真实成败看成功率
_BATCH_STATUS_LABELS = {
    "succeeded": "已完成",
    "failed": "失败",
    "stopped": "已停止",
}


class DingTalkError(RuntimeError):
    """钉钉发送失败 (网络 / errcode 非 0). retryable=False 表示配置类错误重试无意义."""

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


def build_http_client() -> httpx.Client:
    """构造发送用客户端: 优先沿用系统代理.

    NO_PROXY 里可能出现裸 IPv6 (如 ``[::1]``), httpx 解析 mounts 时会抛
    InvalidURL; 此时退回不读环境代理的直连客户端, 避免测试接口 500.
    """
    try:
        return httpx.Client(timeout=5.0)
    except (httpx.InvalidURL, ValueError):
        return httpx.Client(timeout=5.0, trust_env=False)


def sign_webhook(webhook_url: str, secret: str) -> str:
    """给 webhook 追加时间戳与加签参数; 未配置密钥时原样返回."""
    if not secret:
        return webhook_url
    timestamp = str(round(time.time() * 1000))
    string_to_sign = f"{timestamp}\n{secret}"
    digest = hmac.new(
        secret.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha256
    ).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(digest))
    sep = "&" if "?" in webhook_url else "?"
    return f"{webhook_url}{sep}timestamp={timestamp}&sign={sign}"


def _fmt_duration(ms: float) -> str:
    if ms <= 0:
        return "-"
    if ms < 1000:
        return f"{ms:.0f}ms"
    if ms < 60_000:
        return f"{ms / 1000:.1f}s"
    minutes, seconds = divmod(round(ms / 1000), 60)
    return f"{minutes}m {seconds}s"


def _iteration_url(base_url: str, iteration_id: str) -> str:
    if not base_url or not iteration_id:
        return ""
    return f"{base_url.rstrip('/')}/skill-tests/iterations/{iteration_id}"


def _run_url(base_url: str, run_id: str) -> str:
    if not base_url or not run_id:
        return ""
    return f"{base_url.rstrip('/')}/skill-tests/{run_id}"


def build_batch_message(
    *,
    iteration_name: str,
    version_number: int,
    test_set_name: str,
    batch: Any,
    runs: list[dict[str, Any]],
    base_url: str = "",
) -> tuple[str, str]:
    """组装批次终态消息 (title, markdown text)."""
    run_count = len(runs)
    succeeded = sum(1 for r in runs if r.get("status") == "succeeded")
    success_rate = (succeeded / run_count) if run_count else 0.0
    scores = [r["score"] for r in runs if r.get("score") is not None]
    avg_score = (sum(scores) / len(scores)) if scores else None
    tokens = sum(
        (r.get("input_tokens") or 0) + (r.get("output_tokens") or 0) for r in runs
    )
    cost = sum(r.get("cost_usd") or 0.0 for r in runs)
    duration = sum(r.get("duration_ms") or 0 for r in runs)
    status_label = _BATCH_STATUS_LABELS.get(batch.status, batch.status)

    title = f"Skill 测试{status_label}: {iteration_name} v{version_number}"
    lines = [
        f"### {title}",
        "",
        f"- 迭代: **{iteration_name}**",
        f"- 版本: v{version_number} · 测试集: {test_set_name}",
        f"- 状态: {status_label} · 进度: {batch.finished_cases}/{batch.total_cases}",
        f"- 成功率: {success_rate:.0%} ({succeeded}/{run_count})",
    ]
    if avg_score is not None:
        lines.append(f"- 平均分: {avg_score:.1f}")
    lines.append(
        f"- Token: {tokens:,} · 费用: ${cost:.4f} · 耗时: {_fmt_duration(duration)}"
    )
    if getattr(batch, "error", None):
        lines.append(f"- 错误: {batch.error}")
    url = _iteration_url(base_url, getattr(batch, "iteration_id", ""))
    if url:
        lines.append(f"\n[查看运行记录]({url})")
    return title, "\n".join(lines)[:_MAX_TEXT_LEN]


def build_run_failed_message(
    *,
    iteration_name: str,
    version_number: int,
    run: Any,
    base_url: str = "",
) -> tuple[str, str]:
    """组装单条运行失败消息 (title, markdown text)."""
    status_label = _STATUS_LABELS.get(run.status, run.status)
    title = f"Skill 测试用例{status_label}: {run.name}"
    lines = [
        f"### {title}",
        "",
        f"- 迭代: **{iteration_name}** v{version_number}",
        f"- 用例: {run.name}",
        f"- 状态: {status_label}",
    ]
    if getattr(run, "error", None):
        lines.append(f"- 错误: {run.error}")
    url = _run_url(base_url, getattr(run, "id", ""))
    if url:
        lines.append(f"\n[查看运行详情]({url})")
    return title, "\n".join(lines)[:_MAX_TEXT_LEN]


class DingTalkNotifier:
    """钉钉机器人客户端 (配置每次发送时现读, 改完设置无需重启)."""

    def __init__(
        self,
        settings: NotifySettings,
        *,
        client_factory: Callable[[], httpx.Client] | None = None,
    ) -> None:
        self._settings = settings
        self._client_factory = client_factory or build_http_client

    # --------------------------------------------------------------- access

    def enabled(self, event: str) -> bool:
        return self._settings.event_enabled(event)

    def base_url(self) -> str:
        return self._settings.get_state()["base_url"]

    def mention_all(self) -> bool:
        return bool(self._settings.get_state()["mention_all"])

    # ---------------------------------------------------------------- send

    def send_markdown(
        self,
        title: str,
        text: str,
        *,
        mention_all: bool = False,
        webhook_url: str | None = None,
        secret: str | None = None,
    ) -> None:
        """同步发送; 失败抛 DingTalkError. 显式地址/密钥用于设置页「发送测试」."""
        state = self._settings.get_state()
        url = (webhook_url or state["webhook_url"]).strip()
        key = state["secret"] if secret is None else secret.strip()
        if not url:
            raise DingTalkError("未配置钉钉 Webhook 地址", retryable=False)
        payload: dict[str, Any] = {
            "msgtype": "markdown",
            "markdown": {"title": title, "text": text[:_MAX_TEXT_LEN]},
        }
        if mention_all:
            payload["at"] = {"isAtAll": True}
        self._post(sign_webhook(url, key), payload)

    def send_async(
        self,
        title: str,
        text: str,
        *,
        mention_all: bool = False,
    ) -> None:
        """后台线程发送 (带重试), 失败只记日志."""
        start_daemon(
            name="dingtalk-notify",
            target=self._send_with_retry,
            args=(title, text, mention_all),
        )

    def _send_with_retry(self, title: str, text: str, mention_all: bool) -> None:
        last_error: Exception | None = None
        for delay in _RETRY_DELAYS:
            if delay:
                time.sleep(delay)
            try:
                self.send_markdown(title, text, mention_all=mention_all)
                return
            except DingTalkError as exc:
                last_error = exc
                if not exc.retryable:
                    break
                logger.warning("dingtalk notify failed (will retry): %s", exc)
        # @所有人常因机器人无群管理权限被整条拒收; 退回普通消息重发, 保证通知不丢
        if mention_all and isinstance(last_error, DingTalkError) and not last_error.retryable:
            try:
                self.send_markdown(title, text, mention_all=False)
                logger.warning(
                    "dingtalk notify: @所有人被拒, 已退回普通消息重发 (%s)", last_error
                )
                return
            except DingTalkError as exc:
                last_error = exc
        logger.error("dingtalk notify gave up: %s", last_error)

    def _post(self, url: str, payload: dict[str, Any]) -> None:
        try:
            with self._client_factory() as client:
                resp = client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except httpx.InvalidURL as exc:
            raise DingTalkError(f"Webhook 地址无效: {exc}", retryable=False) from exc
        except httpx.HTTPError as exc:
            raise DingTalkError(f"钉钉请求失败: {exc}") from exc
        except ValueError as exc:
            raise DingTalkError("钉钉返回了非 JSON 响应") from exc
        errcode = data.get("errcode") if isinstance(data, dict) else None
        if errcode not in (0, None):
            errmsg = data.get("errmsg") or errcode
            raise DingTalkError(f"钉钉返回错误: {errmsg}", retryable=False)
