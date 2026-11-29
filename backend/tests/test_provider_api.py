"""API 测试 — /api/settings/providers 与实例的 Provider 绑定.

装配方式与真实进程一致: 临时 ProviderSettings 单例 + 独立 ProcessManager
(Popen 用可记录 kwargs 的假实现替换), 实例列表注入给设置路由做删除拦截。
"""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

PROVIDERS = "/api/settings/providers"
INSTANCES = "/api/instances"


@contextmanager
def _record_popen():
    """替换 subprocess.Popen, 记录每次启动的 kwargs, 返回存活假进程."""
    calls: list[dict] = []
    with patch("app.core.process_manager.subprocess.Popen") as popen:

        def spawn(*_args, **kwargs):
            calls.append(kwargs)
            proc = MagicMock()
            proc.pid = 2000 + len(calls)
            proc.poll.return_value = None
            proc.stdin = proc.stdout = proc.stderr = None
            return proc

        popen.side_effect = spawn
        yield calls


@pytest.fixture
def env(tmp_path):
    from app.api import instances as instances_api
    from app.api import settings as settings_api
    from app.api.instances import set_process_manager
    from app.config import provider_settings as ps_mod
    from app.config.claude_config import ClaudeConfig
    from app.config.provider_settings import ProviderSettings, set_provider_settings
    from app.core.instance_registry import InstanceRegistry
    from app.core.process_manager import ProcessManager

    # 先确保 app 装配完成, 再替换单例/管理器 (settings 路由按请求取单例)
    from app.main import app

    original_lister = settings_api._instance_lister
    original_pm = instances_api._process_manager

    ps_mod.reset()
    provider_settings = ProviderSettings(str(tmp_path / "providers.json"))
    set_provider_settings(provider_settings)

    registry = InstanceRegistry()
    pm = ProcessManager(
        registry=registry,
        claude_config=ClaudeConfig(cli_path="claude"),
        provider_settings=provider_settings,
    )
    set_process_manager(pm)
    settings_api.set_instance_lister(pm.list_instances)

    def set_instances(*instances):
        settings_api.set_instance_lister(lambda: list(instances))

    ctx = SimpleNamespace(
        client=TestClient(app),
        providers=provider_settings,
        pm=pm,
        registry=registry,
        set_instances=set_instances,
    )
    yield ctx

    settings_api.set_instance_lister(original_lister or (lambda: []))
    ps_mod.reset()
    if original_pm is not None:
        set_process_manager(original_pm)


def _payload(name: str = "gateway", **over) -> dict:
    fields = {
        "name": name,
        "base_url": f"https://{name}.example.com",
        "auth_token": f"token-{name}",
        "api_key": "",
        "model": "",
        "opus_model": "",
        "sonnet_model": "",
        "haiku_model": "",
        "fable_model": "",
    }
    fields.update(over)
    return fields


def _create_provider(client, name="gateway", **over) -> dict:
    response = client.post(PROVIDERS, json=_payload(name, **over))
    assert response.status_code == 201, response.text
    return response.json()


class TestProviderCRUD:
    def test_list_empty(self, env):
        response = env.client.get(PROVIDERS)
        assert response.status_code == 200
        assert response.json() == {"active_id": None, "providers": [], "updated_at": ""}

    def test_create_first_is_active(self, env):
        profile = _create_provider(env.client)
        assert profile["name"] == "gateway"
        assert profile["base_url"] == "https://gateway.example.com"
        assert profile["created_at"] and profile["updated_at"]

        listed = env.client.get(PROVIDERS).json()
        assert listed["active_id"] == profile["id"]
        assert listed["providers"][0]["id"] == profile["id"]

    def test_update(self, env):
        profile = _create_provider(env.client)
        response = env.client.put(
            f"{PROVIDERS}/{profile['id']}",
            json=_payload("renamed", base_url="https://new.example.com"),
        )
        assert response.status_code == 200
        data = response.json()
        assert data["id"] == profile["id"]
        assert data["name"] == "renamed"
        assert data["base_url"] == "https://new.example.com"

    def test_set_active(self, env):
        first = _create_provider(env.client, "one")
        second = _create_provider(env.client, "two")

        response = env.client.put(
            f"{PROVIDERS}/active", json={"provider_id": second["id"]}
        )
        assert response.status_code == 200
        assert response.json()["active_id"] == second["id"]
        assert {p["id"] for p in response.json()["providers"]} == {
            first["id"], second["id"],
        }

    def test_delete(self, env):
        profile = _create_provider(env.client)
        assert env.client.delete(f"{PROVIDERS}/{profile['id']}").status_code == 204
        assert env.client.get(PROVIDERS).json()["providers"] == []

    def test_delete_active_switches(self, env):
        first = _create_provider(env.client, "one")
        second = _create_provider(env.client, "two")
        env.client.put(f"{PROVIDERS}/active", json={"provider_id": second["id"]})

        env.client.delete(f"{PROVIDERS}/{second['id']}")
        assert env.client.get(PROVIDERS).json()["active_id"] == first["id"]

    def test_invalid_base_url_422(self, env):
        response = env.client.post(PROVIDERS, json=_payload(base_url="gateway.example.com"))
        assert response.status_code == 422
        assert "http" in response.json()["detail"]

    def test_duplicate_name_422(self, env):
        _create_provider(env.client)
        response = env.client.post(PROVIDERS, json=_payload())
        assert response.status_code == 422
        assert "名称已存在" in response.json()["detail"]

    def test_unknown_id_404(self, env):
        assert env.client.put(
            f"{PROVIDERS}/missing", json=_payload()
        ).status_code == 404
        assert env.client.delete(f"{PROVIDERS}/missing").status_code == 404
        assert env.client.put(
            f"{PROVIDERS}/active", json={"provider_id": "missing"}
        ).status_code == 404

    def test_delete_bound_provider_409(self, env):
        profile = _create_provider(env.client)
        env.set_instances(
            SimpleNamespace(name="inst-a", id="i1", provider_id=profile["id"])
        )

        response = env.client.delete(f"{PROVIDERS}/{profile['id']}")
        assert response.status_code == 409
        assert "inst-a" in response.json()["detail"]

        env.set_instances()
        assert env.client.delete(f"{PROVIDERS}/{profile['id']}").status_code == 204

    def test_saved_to_disk(self, env, tmp_path):
        _create_provider(env.client)
        saved = (tmp_path / "providers.json").read_text(encoding="utf-8")
        assert "https://gateway.example.com" in saved


class TestInstanceProvider:
    def test_create_binds_active_provider_and_injects_env(self, env, temp_project_dir):
        profile = _create_provider(env.client)

        with _record_popen() as calls:
            response = env.client.post(
                INSTANCES,
                json={"name": "inst", "project_path": temp_project_dir},
            )

        assert response.status_code == 201, response.text
        data = response.json()
        assert data["provider_id"] == profile["id"]
        assert data["provider_name"] == "gateway"
        assert calls[-1]["env"]["ANTHROPIC_BASE_URL"] == "https://gateway.example.com"
        assert calls[-1]["env"]["ANTHROPIC_AUTH_TOKEN"] == "token-gateway"

    def test_create_with_explicit_provider(self, env, temp_project_dir):
        _create_provider(env.client, "one")
        second = _create_provider(env.client, "two")

        with _record_popen() as calls:
            response = env.client.post(
                INSTANCES,
                json={
                    "name": "inst",
                    "project_path": temp_project_dir,
                    "provider_id": second["id"],
                },
            )

        assert response.status_code == 201
        assert response.json()["provider_name"] == "two"
        assert calls[-1]["env"]["ANTHROPIC_BASE_URL"] == "https://two.example.com"

    def test_create_with_unknown_provider_422(self, env, temp_project_dir):
        with _record_popen() as calls:
            response = env.client.post(
                INSTANCES,
                json={
                    "name": "inst",
                    "project_path": temp_project_dir,
                    "provider_id": "missing",
                },
            )

        assert response.status_code == 422
        assert "Provider 不存在" in response.json()["detail"]
        assert calls == []

    def test_patch_switch_provider_restarts_with_new_env(self, env, temp_project_dir):
        _create_provider(env.client, "one")
        second = _create_provider(env.client, "two")

        with _record_popen() as calls:
            created = env.client.post(
                INSTANCES, json={"name": "inst", "project_path": temp_project_dir}
            ).json()
            response = env.client.patch(
                f"{INSTANCES}/{created['id']}/provider",
                json={"provider_id": second["id"]},
            )

        assert response.status_code == 200
        assert response.json()["provider_name"] == "two"
        assert calls[-1]["env"]["ANTHROPIC_BASE_URL"] == "https://two.example.com"

    def test_patch_null_unbinds(self, env, temp_project_dir):
        _create_provider(env.client)

        with _record_popen() as calls:
            created = env.client.post(
                INSTANCES, json={"name": "inst", "project_path": temp_project_dir}
            ).json()
            response = env.client.patch(
                f"{INSTANCES}/{created['id']}/provider", json={"provider_id": None}
            )

        assert response.status_code == 200
        assert response.json()["provider_id"] is None
        assert response.json()["provider_name"] is None
        assert "env" not in calls[-1]

    def test_patch_unknown_provider_422_keeps_running(self, env, temp_project_dir):
        _create_provider(env.client)

        with _record_popen() as calls:
            created = env.client.post(
                INSTANCES, json={"name": "inst", "project_path": temp_project_dir}
            ).json()
            before = len(calls)
            response = env.client.patch(
                f"{INSTANCES}/{created['id']}/provider",
                json={"provider_id": "missing"},
            )

        assert response.status_code == 422
        assert len(calls) == before
        assert env.pm.is_alive(created["id"])

    def test_delete_provider_used_by_instance_409(self, env, temp_project_dir):
        profile = _create_provider(env.client)

        with _record_popen():
            created = env.client.post(
                INSTANCES,
                json={
                    "name": "inst",
                    "project_path": temp_project_dir,
                    "provider_id": profile["id"],
                },
            ).json()

        response = env.client.delete(f"{PROVIDERS}/{profile['id']}")
        assert response.status_code == 409
        assert "inst" in response.json()["detail"]

        with _record_popen():
            env.client.patch(
                f"{INSTANCES}/{created['id']}/provider", json={"provider_id": None}
            )
        assert env.client.delete(f"{PROVIDERS}/{profile['id']}").status_code == 204
