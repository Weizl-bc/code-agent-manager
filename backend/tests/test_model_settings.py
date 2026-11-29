"""测试 config/model_settings.py — 模型配置单例与持久化."""

import json

import pytest

from app.config.model_settings import (
    DEFAULT_MODEL,
    DEFAULT_MODELS,
    ModelSettings,
    reset,
)


@pytest.fixture(autouse=True)
def _clean_singleton():
    """每个用例前清空模块级单例, 避免污染."""
    reset()
    yield
    reset()


@pytest.fixture
def ms(tmp_path) -> ModelSettings:
    """指向临时 config 文件的独立实例."""
    return ModelSettings(str(tmp_path / "models.json"))


class TestDefaults:
    def test_builtin_defaults_present(self):
        assert DEFAULT_MODEL in DEFAULT_MODELS

    def test_initial_state_matches_defaults(self, ms):
        state = ms.get_state()
        assert state["available_models"] == DEFAULT_MODELS
        assert state["default_model"] == DEFAULT_MODEL

    def test_initial_file_not_written(self, tmp_path):
        ModelSettings(str(tmp_path / "models.json"))
        assert not (tmp_path / "models.json").exists()


class TestUpdateAndPersist:
    def test_update_mutates_kept_in_sync(self, ms):
        ms.update(["sonnet", "haiku"], "haiku")
        assert ms.get_state()["available_models"] == ["sonnet", "haiku"]
        assert ms.get_state()["default_model"] == "haiku"

    def test_update_persists_to_disk(self, ms):
        ms.update(["sonnet"], "sonnet")
        with open(ms.file_path, encoding="utf-8") as f:
            raw = json.load(f)
        assert raw["available_models"] == ["sonnet"]
        assert raw["default_model"] == "sonnet"
        assert raw["updated_at"]

    def test_load_from_disk(self, tmp_path):
        path = tmp_path / "models.json"
        path.write_text(
            json.dumps(
                {"available_models": ["opus"], "default_model": "opus"},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        loaded = ModelSettings(str(path))
        assert loaded.get_state()["available_models"] == ["opus"]
        assert loaded.get_state()["default_model"] == "opus"

    def test_corrupt_file_falls_back_to_defaults(self, tmp_path):
        path = tmp_path / "models.json"
        path.write_text("{ not json", encoding="utf-8")
        loaded = ModelSettings(str(path))
        assert loaded.get_state()["available_models"] == DEFAULT_MODELS

    def test_strips_model_names(self, ms):
        ms.update(["  sonnet  ", " haiku "], " haiku ")
        assert ms.get_state()["available_models"] == ["sonnet", "haiku"]
        assert ms.get_state()["default_model"] == "haiku"


class TestValidation:
    def test_reject_empty_list(self, ms):
        with pytest.raises(ValueError, match="可用模型不能为空"):
            ms.update([], "sonnet")

    def test_reject_non_string_model(self, ms):
        with pytest.raises(ValueError, match="必须为字符串"):
            ms.update(["sonnet", 42], "sonnet")

    def test_reject_duplicate_models(self, ms):
        with pytest.raises(ValueError, match="重复"):
            ms.update(["sonnet", "sonnet"], "sonnet")

    def test_reject_default_not_in_list(self, ms):
        with pytest.raises(ValueError, match="默认模型不在可用模型中"):
            ms.update(["sonnet"], "haiku")

    def test_reject_empty_default(self, ms):
        with pytest.raises(ValueError, match="默认模型不能为空"):
            ms.update(["sonnet"], "  ")

    def test_failed_validate_does_not_mutate_state(self, ms):
        with pytest.raises(ValueError):
            ms.update([" sonnet "], "haiku")
        state = ms.get_state()
        assert state["available_models"] == DEFAULT_MODELS
        assert state["default_model"] == DEFAULT_MODEL


class TestResolve:
    def test_none_returns_default(self, ms):
        ms.update(["sonnet"], "sonnet")
        assert ms.resolve_request_model(None) == "sonnet"

    def test_unlisted_model_raises(self, ms):
        with pytest.raises(ValueError, match="不在可用清单内"):
            ms.resolve_request_model("gpt-4o")

    def test_empty_string_raises(self, ms):
        with pytest.raises(ValueError, match="不在可用清单内"):
            ms.resolve_request_model("  ")


class TestSingleton:
    def test_set_and_get(self, tmp_path):
        from app.config.model_settings import get_model_settings, set_model_settings

        ms = ModelSettings(str(tmp_path / "models.json"))
        set_model_settings(ms)
        assert get_model_settings() is ms

    def test_get_without_set_produces_default_path(self, tmp_path, monkeypatch):
        from app.config import app_config as ac_mod
        from app.config.model_settings import get_model_settings

        monkeypatch.setattr(ac_mod.AppConfig, "CONFIG_DIR", str(tmp_path / "cfg"))
        ms = get_model_settings()
        assert ms.file_path == str(tmp_path / "cfg" / "models.json")


class TestPricing:
    def test_update_with_pricing_persists(self, ms):
        ms.update(["sonnet", "haiku"], "haiku", {"sonnet": {"input": 2, "output": 8}})
        assert ms.get_state()["model_pricing"] == {"sonnet": {"input": 2.0, "output": 8.0}}
        with open(ms.file_path, encoding="utf-8") as f:
            raw = json.load(f)
        assert raw["model_pricing"]["sonnet"] == {"input": 2.0, "output": 8.0}

    def test_load_pricing_from_disk(self, tmp_path):
        path = tmp_path / "models.json"
        path.write_text(
            json.dumps(
                {
                    "available_models": ["opus"],
                    "default_model": "opus",
                    "model_pricing": {"opus": {"input": 1.5, "output": 3}},
                }
            ),
            encoding="utf-8",
        )
        loaded = ModelSettings(str(path))
        assert loaded.get_state()["model_pricing"] == {"opus": {"input": 1.5, "output": 3}}

    def test_negative_price_rejected(self, ms):
        with pytest.raises(ValueError, match="不能为负"):
            ms.update(["sonnet"], "sonnet", {"sonnet": {"input": -1}})

    def test_non_numeric_price_rejected(self, ms):
        with pytest.raises(ValueError, match="必须为数字"):
            ms.update(["sonnet"], "sonnet", {"sonnet": {"input": "cheap"}})

    def test_bool_price_rejected(self, ms):
        with pytest.raises(ValueError, match="必须为数字"):
            ms.update(["sonnet"], "sonnet", {"sonnet": {"input": True}})

    def test_unknown_model_price_dropped(self, ms):
        ms.update(["sonnet"], "sonnet", {"gpt": {"input": 1, "output": 2}})
        assert ms.get_state()["model_pricing"] == {}

    def test_partial_price_kept(self, ms):
        ms.update(["sonnet"], "sonnet", {"sonnet": {"input": 2}})
        assert ms.get_state()["model_pricing"] == {"sonnet": {"input": 2.0}}

    def test_empty_entry_dropped(self, ms):
        ms.update(["sonnet"], "sonnet", {"sonnet": {}})
        assert ms.get_state()["model_pricing"] == {}

    def test_none_pricing_preserves_and_filters(self, ms):
        ms.update(
            ["sonnet", "haiku"],
            "haiku",
            {"sonnet": {"input": 2}, "haiku": {"output": 4}},
        )
        # 移除 sonnet 且未提供 pricing → 保留 haiku, 剔除已不在清单的 sonnet
        ms.update(["haiku"], "haiku")
        assert ms.get_state()["model_pricing"] == {"haiku": {"output": 4.0}}

    def test_explicit_empty_pricing_clears(self, ms):
        ms.update(["sonnet"], "sonnet", {"sonnet": {"input": 2}})
        ms.update(["sonnet"], "sonnet", {})
        assert ms.get_state()["model_pricing"] == {}

    def test_get_state_pricing_is_copy(self, ms):
        ms.update(["sonnet"], "sonnet", {"sonnet": {"input": 2}})
        state = ms.get_state()
        state["model_pricing"]["sonnet"]["input"] = 999
        assert ms.get_state()["model_pricing"]["sonnet"]["input"] == 2.0