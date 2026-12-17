"""钉钉通知 — 签名/消息组装/发送/批次与失败钩子 (全 tmp_path 隔离)."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import httpx
import pytest

from app.config.notify_settings import NotifySettings
from app.models.skill_iteration import SkillTestBatch
from app.services.notifier import (
    DingTalkError,
    DingTalkNotifier,
    build_batch_message,
    build_http_client,
    build_run_failed_message,
    sign_webhook,
)
from tests.unit.test_skill_iteration import (
    SKILL_TEXT,
    build,
    drive_batch,
    finalize_run,
    wait_batch,
)


def _settings(tmp_path, **overrides) -> NotifySettings:
    s = NotifySettings(str(tmp_path / "notify.json"))
    fields = {
        "enabled": True,
        "webhook_url": "https://oapi.dingtalk.com/robot/send?access_token=t",
        "secret": "SEC123",
        "mention_all": False,
        "base_url": "http://cam.local",
        "events": {"batch_finished": True, "run_failed": True},
    }
    fields.update(overrides)
    s.update(fields)
    return s


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


# ------------------------------------------------------------------ 签名 / 消息


def test_sign_webhook_appends_timestamp_and_sign(monkeypatch):
    monkeypatch.setattr("app.services.notifier.time.time", lambda: 1_700_000_000.0)
    url = sign_webhook("https://x.test/send?access_token=a", "SEC123")
    assert "timestamp=1700000000000" in url
    assert "sign=" in url
    assert url.startswith("https://x.test/send?access_token=a&")


def test_sign_webhook_without_secret_is_noop():
    assert sign_webhook("https://x.test/send?access_token=a", "") == (
        "https://x.test/send?access_token=a"
    )


def test_http_client_tolerates_bare_ipv6_no_proxy(monkeypatch):
    """NO_PROXY 含裸 IPv6 ([::1]) 时 httpx 默认客户端初始化会抛 InvalidURL."""
    monkeypatch.setenv("NO_PROXY", "localhost,[::1],::1")
    client = build_http_client()
    client.close()


def test_build_batch_message_contains_metrics_and_link():
    batch = SkillTestBatch(
        "it1", "v1", "s1", case_ids=["c1", "c2"],
        status="succeeded", total_cases=2, finished_cases=2,
    )
    runs = [
        {"status": "succeeded", "score": 90, "input_tokens": 100,
         "output_tokens": 50, "cost_usd": 0.2, "duration_ms": 1000},
        {"status": "failed", "score": None, "input_tokens": 10,
         "output_tokens": 5, "cost_usd": 0.1, "duration_ms": 2000},
    ]
    title, text = build_batch_message(
        iteration_name="演示迭代", version_number=3, test_set_name="主测试集",
        batch=batch, runs=runs, base_url="http://cam.local/",
    )
    assert title.startswith("Skill 测试已完成")
    assert "演示迭代" in text and "v3" in text
    assert "1/2" in text  # 成功数
    assert "90.0" in text  # 平均分
    assert "165" in text  # 100+50+10+5
    assert "http://cam.local/skill-tests/iterations/it1" in text


def test_build_run_failed_message_contains_error_and_link():
    run = SimpleNamespace(id="run1", name="用例A", status="failed", error="boom")
    title, text = build_run_failed_message(
        iteration_name="迭代A", version_number=2, run=run, base_url="http://cam.local",
    )
    assert "失败" in title
    assert "boom" in text
    assert "http://cam.local/skill-tests/run1" in text


# ------------------------------------------------------------------ 配置开关


def test_event_gating(tmp_path):
    s = NotifySettings(str(tmp_path / "notify.json"))
    assert not s.event_enabled("batch_finished")
    s.update({
        "enabled": True,
        "webhook_url": "https://x.test/send",
        "events": {"batch_finished": False, "run_failed": True},
    })
    assert not s.event_enabled("batch_finished")
    assert s.event_enabled("run_failed")
    s.update({"enabled": False, "webhook_url": "https://x.test/send"})
    assert not s.event_enabled("run_failed")


def test_update_validates(tmp_path):
    s = NotifySettings(str(tmp_path / "notify.json"))
    with pytest.raises(ValueError):
        s.update({"enabled": True})  # 启用但无 webhook
    with pytest.raises(ValueError):
        s.update({"webhook_url": "ftp://x"})  # 非法前缀
    state = s.update({"webhook_url": "https://x.test/send"})
    assert state["webhook_url"] == "https://x.test/send"


# ------------------------------------------------------------------ 发送


def test_send_markdown_posts_signed_payload(tmp_path):
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json={"errcode": 0})

    notifier = DingTalkNotifier(_settings(tmp_path), client_factory=lambda: _mock_client(handler))
    notifier.send_markdown("标题", "正文", mention_all=True)
    assert "timestamp=" in captured["url"] and "sign=" in captured["url"]
    assert captured["payload"]["msgtype"] == "markdown"
    assert captured["payload"]["markdown"]["title"] == "标题"
    assert captured["payload"]["at"] == {"isAtAll": True}


def test_send_markdown_raises_on_errcode_and_missing_url(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"errcode": 310000, "errmsg": "sign not match"})

    notifier = DingTalkNotifier(_settings(tmp_path), client_factory=lambda: _mock_client(handler))
    with pytest.raises(DingTalkError, match="sign not match"):
        notifier.send_markdown("t", "x")

    empty = NotifySettings(str(tmp_path / "empty.json"))
    with pytest.raises(DingTalkError):
        DingTalkNotifier(empty).send_markdown("t", "x")


def test_non_retryable_mention_all_falls_back_without_at(tmp_path):
    """@所有人被钉钉拒收时退回普通消息重发, 保证通知不丢."""
    notifier = DingTalkNotifier(_settings(tmp_path))
    calls: list[bool] = []

    def fake_send(title, text, *, mention_all=False, **_):
        calls.append(mention_all)
        if mention_all:
            raise DingTalkError("钉钉返回错误: 只允许群主/管理员@全体成员", retryable=False)

    notifier.send_markdown = fake_send  # type: ignore[method-assign]
    notifier._send_with_retry("t", "x", True)
    assert calls == [True, False]


def test_retryable_error_retried(tmp_path, monkeypatch):
    import app.services.notifier as notifier_mod

    monkeypatch.setattr(notifier_mod, "_RETRY_DELAYS", (0, 0.01, 0.01))
    notifier = DingTalkNotifier(_settings(tmp_path))
    calls: list[int] = []

    def fake_send(title, text, *, mention_all=False, **_):
        calls.append(1)
        raise DingTalkError("钉钉请求失败: 网络抖动")

    notifier.send_markdown = fake_send  # type: ignore[method-assign]
    notifier._send_with_retry("t", "x", False)
    assert len(calls) == 3


def test_non_retryable_error_without_at_not_retried(tmp_path, monkeypatch):
    import app.services.notifier as notifier_mod

    monkeypatch.setattr(notifier_mod, "_RETRY_DELAYS", (0, 0.01, 0.01))
    notifier = DingTalkNotifier(_settings(tmp_path))
    calls: list[int] = []

    def fake_send(title, text, *, mention_all=False, **_):
        calls.append(1)
        raise DingTalkError("钉钉返回错误: token is not exist", retryable=False)

    notifier.send_markdown = fake_send  # type: ignore[method-assign]
    notifier._send_with_retry("t", "x", False)
    assert len(calls) == 1


# ------------------------------------------------------------------ 服务钩子


class FakeNotifier:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.events = {"batch_finished": True, "run_failed": True}

    def enabled(self, event: str) -> bool:
        return self.events.get(event, False)

    def base_url(self) -> str:
        return "http://cam.local"

    def mention_all(self) -> bool:
        return False

    def send_async(self, title: str, text: str, *, mention_all: bool = False) -> None:
        self.sent.append((title, text))


def _wait_until(predicate, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.03)
    return False


def test_batch_finished_triggers_notification(tmp_path):
    store, _pm, runs, it = build(tmp_path)
    fake = FakeNotifier()
    it._notifier = fake
    iteration = it.create_iteration(
        name="通知", skill_text=SKILL_TEXT, param_keys=["a"], judge_enabled=False,
    )
    test_set = it.list_sets(iteration.id)[0]
    version = it.list_versions(iteration.id)[0]
    batch = it.start_batch(iteration.id, version_id=version["id"], test_set_id=test_set["id"])
    assert drive_batch(runs, store, 1)
    assert wait_batch(it, batch.id)
    assert _wait_until(lambda: bool(fake.sent))
    title, text = fake.sent[0]
    assert "完成" in title
    assert f"http://cam.local/skill-tests/iterations/{iteration.id}" in text


def test_run_failed_alerts_once_per_batch(tmp_path):
    store, _pm, runs, it = build(tmp_path)
    fake = FakeNotifier()
    it._notifier = fake
    iteration = it.create_iteration(
        name="失败通知", skill_text=SKILL_TEXT, param_keys=["a"], judge_enabled=False,
    )
    test_set = it.list_sets(iteration.id)[0]
    it.add_case(test_set["id"], name="补充用例", params={"a": "2"})
    version = it.list_versions(iteration.id)[0]
    batch = it.start_batch(iteration.id, version_id=version["id"], test_set_id=test_set["id"])

    failed_ids: set[str] = set()
    deadline = time.time() + 10
    while time.time() < deadline and len(failed_ids) < 2:
        for r in store.list_skill_tests():
            if r.get("batch_id") != batch.id or r["id"] in failed_ids:
                continue
            if r.get("instance_id") and r["status"] == "running":
                finalize_run(runs, store, r["id"], subtype="error")
                failed_ids.add(r["id"])
        time.sleep(0.03)
    assert len(failed_ids) == 2
    assert wait_batch(it, batch.id)
    assert _wait_until(lambda: bool(fake.sent))
    failed_alerts = [t for t, _ in fake.sent if "用例失败" in t]
    assert len(failed_alerts) == 1  # 同批次只推首条
    # 全部用例失败 → 批次终态为失败, 汇总仍推送
    assert any("Skill 测试失败" in t for t, _ in fake.sent)


def test_disabled_event_skips_notification(tmp_path):
    store, _pm, runs, it = build(tmp_path)
    fake = FakeNotifier()
    fake.events = {"batch_finished": False, "run_failed": False}
    it._notifier = fake
    iteration = it.create_iteration(
        name="静默", skill_text=SKILL_TEXT, param_keys=["a"], judge_enabled=False,
    )
    test_set = it.list_sets(iteration.id)[0]
    version = it.list_versions(iteration.id)[0]
    batch = it.start_batch(iteration.id, version_id=version["id"], test_set_id=test_set["id"])
    assert drive_batch(runs, store, 1)
    assert wait_batch(it, batch.id)
    time.sleep(0.2)
    assert fake.sent == []