"""测试 config/provider_settings.py — Provider 配置单例与持久化."""

import json

import pytest

from app.config.provider_settings import (
    ProviderNotFound,
    ProviderSettings,
    provider_env,
    reset,
)


@pytest.fixture(autouse=True)
def _clean_singleton():
    """每个用例前后清空模块级单例, 避免污染."""
    reset()
    yield
    reset()


@pytest.fixture
def ps(tmp_path) -> ProviderSettings:
    return ProviderSettings(str(tmp_path / "providers.json"))


def _create(ps: ProviderSettings, name: str = "gateway", **over):
    fields = {
        "name": name,
        "base_url": "https://api.example.com",
        "auth_token": "tok-123",
        "api_key": "",
        "model": "gateway-model",
        "opus_model": "",
        "sonnet_model": "",
        "haiku_model": "",
        "fable_model": "",
    }
    fields.update(over)
    return ps.create(fields)


class TestDefaults:
    def test_initial_state_empty(self, ps):
        assert ps.get_state() == {"active_id": None, "providers": [], "updated_at": ""}

    def test_initial_file_not_written(self, tmp_path):
        ProviderSettings(str(tmp_path / "providers.json"))
        assert not (tmp_path / "providers.json").exists()

    def test_resolve_without_config_returns_none(self, ps):
        assert ps.resolve(None) is None


class TestCreate:
    def test_first_provider_becomes_active(self, ps):
        profile = _create(ps)
        assert ps.get_state()["active_id"] == profile["id"]
        assert ps.resolve(None)["id"] == profile["id"]

    def test_fields_and_timestamps(self, ps):
        profile = _create(ps)
        assert profile["name"] == "gateway"
        assert profile["base_url"] == "https://api.example.com"
        assert profile["auth_token"] == "tok-123"
        assert profile["created_at"] and profile["updated_at"]
        assert len(profile["id"]) == 12

    def test_second_provider_keeps_first_active(self, ps):
        first = _create(ps, "one")
        _create(ps, "two")
        assert ps.get_state()["active_id"] == first["id"]
        assert len(ps.list()) == 2

    def test_blank_name_rejected(self, ps):
        with pytest.raises(ValueError, match="名称不能为空"):
            _create(ps, name="   ")

    def test_invalid_base_url_rejected(self, ps):
        with pytest.raises(ValueError, match="http"):
            _create(ps, base_url="api.example.com")

    def test_duplicate_name_case_insensitive(self, ps):
        _create(ps, name="Gateway")
        with pytest.raises(ValueError, match="名称已存在"):
            _create(ps, name="gateway")

    def test_fields_are_trimmed(self, ps):
        profile = _create(ps, base_url="  https://x.example.com  ", auth_token="  t  ")
        assert profile["base_url"] == "https://x.example.com"
        assert profile["auth_token"] == "t"

    def test_persists_and_reloads(self, tmp_path):
        path = str(tmp_path / "providers.json")
        profile = _create(ProviderSettings(path))

        reloaded = ProviderSettings(path)
        assert reloaded.get_state()["active_id"] == profile["id"]
        assert reloaded.get(profile["id"])["name"] == "gateway"
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        assert raw["providers"][0]["base_url"] == "https://api.example.com"


class TestUpdateDelete:
    def test_update_keeps_id_and_created_at(self, ps):
        created = _create(ps)
        updated = ps.update(
            created["id"], {"name": "renamed", "base_url": "https://new.example.com"}
        )
        assert updated["id"] == created["id"]
        assert updated["created_at"] == created["created_at"]
        assert updated["name"] == "renamed"
        assert updated["base_url"] == "https://new.example.com"
        assert ps.get(created["id"])["name"] == "renamed"

    def test_update_can_rename_to_own_name(self, ps):
        created = _create(ps)
        updated = ps.update(created["id"], {"name": "gateway"})
        assert updated["name"] == "gateway"

    def test_update_duplicate_name_rejected(self, ps):
        _create(ps, "one")
        second = _create(ps, "two")
        with pytest.raises(ValueError, match="名称已存在"):
            ps.update(second["id"], {"name": "one"})

    def test_update_unknown_raises(self, ps):
        with pytest.raises(ProviderNotFound):
            ps.update("missing", {"name": "x"})

    def test_delete_active_switches_to_first_remaining(self, ps):
        first = _create(ps, "one")
        second = _create(ps, "two")
        ps.set_active(second["id"])

        ps.delete(second["id"])
        assert ps.get_state()["active_id"] == first["id"]
        assert [p["id"] for p in ps.list()] == [first["id"]]

    def test_delete_last_clears_active(self, ps):
        created = _create(ps)
        ps.delete(created["id"])
        assert ps.get_state()["active_id"] is None
        assert ps.list() == []

    def test_delete_unknown_raises(self, ps):
        with pytest.raises(ProviderNotFound):
            ps.delete("missing")

    def test_set_active_unknown_raises(self, ps):
        with pytest.raises(ProviderNotFound):
            ps.set_active("missing")

    def test_resolve_explicit_unknown_raises(self, ps):
        with pytest.raises(ValueError, match="不存在"):
            ps.resolve("missing")

    def test_resolve_explicit_ignores_active(self, ps):
        first = _create(ps, "one")
        second = _create(ps, "two")
        ps.set_active(first["id"])
        assert ps.resolve(second["id"])["id"] == second["id"]


class TestProviderEnv:
    def test_maps_only_non_empty_fields(self):
        profile = {
            "base_url": "https://x.example.com",
            "auth_token": "t",
            "api_key": "",
            "model": "m",
            "opus_model": "o",
            "sonnet_model": "",
            "haiku_model": "h",
            "fable_model": "  ",
        }
        assert provider_env(profile) == {
            "ANTHROPIC_BASE_URL": "https://x.example.com",
            "ANTHROPIC_AUTH_TOKEN": "t",
            "ANTHROPIC_MODEL": "m",
            "ANTHROPIC_DEFAULT_OPUS_MODEL": "o",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": "h",
        }

    def test_none_profile_is_empty(self):
        assert provider_env(None) == {}
