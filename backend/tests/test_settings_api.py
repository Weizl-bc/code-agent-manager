"""API 测试 — GET/PUT /api/settings/models."""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path):
    """注入指向临时文件的 ModelSettings 单例, 返回 TestClient."""
    from app.config import model_settings as ms_mod
    from app.config.model_settings import ModelSettings, reset, set_model_settings

    reset()
    set_model_settings(ModelSettings(str(tmp_path / "models.json")))

    from app.main import app

    yield TestClient(app)
    reset()


class TestSettingsAPI:
    def test_get_returns_builtin_defaults(self, client):
        from app.config.model_settings import DEFAULT_MODEL, DEFAULT_MODELS

        response = client.get("/api/settings/models")
        assert response.status_code == 200
        data = response.json()
        assert data["available_models"] == DEFAULT_MODELS
        assert data["default_model"] == DEFAULT_MODEL
        assert "updated_at" in data

    def test_put_updates_and_persists(self, client, tmp_path):
        response = client.put(
            "/api/settings/models",
            json={"available_models": ["sonnet", "haiku"], "default_model": "haiku"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["available_models"] == ["sonnet", "haiku"]
        assert data["default_model"] == "haiku"
        assert data["updated_at"]

        # 落盘验证
        saved = (tmp_path / "models.json").read_text(encoding="utf-8")
        assert '"haiku"' in saved

        # 再次 GET 返回新配置
        assert client.get("/api/settings/models").json()["default_model"] == "haiku"

    def test_put_rejects_unlisted_default(self, client):
        response = client.put(
            "/api/settings/models",
            json={"available_models": ["sonnet"], "default_model": "opus"},
        )
        assert response.status_code == 422
        assert "默认模型不在可用模型中" in response.json()["detail"]

    def test_put_rejects_empty_list(self, client):
        response = client.put(
            "/api/settings/models",
            json={"available_models": [], "default_model": "sonnet"},
        )
        assert response.status_code == 422

    def test_put_missing_field_422(self, client):
        response = client.put("/api/settings/models", json={"available_models": []})
        assert response.status_code == 422

    def test_get_includes_empty_pricing_by_default(self, client):
        data = client.get("/api/settings/models").json()
        assert data["model_pricing"] == {}

    def test_put_with_pricing_roundtrips(self, client):
        response = client.put(
            "/api/settings/models",
            json={
                "available_models": ["sonnet", "haiku"],
                "default_model": "haiku",
                "model_pricing": {"sonnet": {"input": 2, "output": 8}},
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["model_pricing"] == {"sonnet": {"input": 2.0, "output": 8.0}}
        again = client.get("/api/settings/models").json()
        assert again["model_pricing"]["sonnet"]["input"] == 2.0

    def test_put_rejects_negative_price(self, client):
        response = client.put(
            "/api/settings/models",
            json={
                "available_models": ["sonnet"],
                "default_model": "sonnet",
                "model_pricing": {"sonnet": {"input": -1}},
            },
        )
        assert response.status_code == 422