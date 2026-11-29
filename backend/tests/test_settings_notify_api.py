"""设置 — 钉钉通知配置 API (注入临时 config 单例, 不触碰真实 notify.json)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import settings as settings_api
from app.config import notify_settings as notify_config
from app.config.notify_settings import NotifySettings


@pytest.fixture()
def client(tmp_path):
    notify_config.set_notify_settings(NotifySettings(str(tmp_path / "notify.json")))
    app = FastAPI()
    app.include_router(settings_api.router)
    with TestClient(app) as c:
        yield c
    notify_config.reset()


def test_notify_settings_roundtrip(client):
    resp = client.get("/api/settings/notify")
    assert resp.status_code == 200
    assert resp.json()["enabled"] is False
    assert resp.json()["events"] == {"batch_finished": True, "run_failed": True}

    put = client.put("/api/settings/notify", json={
        "enabled": True,
        "webhook_url": "https://oapi.dingtalk.com/robot/send?access_token=abc",
        "secret": "SECx",
        "mention_all": True,
        "base_url": "http://example.com:8010/",
        "events": {"batch_finished": True, "run_failed": False},
    })
    assert put.status_code == 200
    body = put.json()
    assert body["enabled"] is True
    assert body["base_url"] == "http://example.com:8010"
    assert body["events"]["run_failed"] is False
    assert body["updated_at"]

    saved = client.get("/api/settings/notify").json()
    assert saved["webhook_url"].endswith("access_token=abc")


def test_notify_settings_validation(client):
    assert client.put("/api/settings/notify", json={"enabled": True}).status_code == 422
    assert client.put("/api/settings/notify", json={"webhook_url": "ftp://x"}).status_code == 422


def test_test_message_without_config_returns_502(client):
    resp = client.post("/api/settings/notify/test", json={})
    assert resp.status_code == 502
    assert "Webhook" in resp.json()["detail"]