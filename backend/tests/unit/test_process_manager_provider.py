"""ProcessManager × Provider: 启动环境变量注入的单元测试.

覆盖四条契约:
1. create 缺省绑定活动 Provider, 并把 ANTHROPIC_* 合并进子进程 env (父环境保留);
2. 显式传入不存在的 Provider → ValueError, 且在 Popen 之前失败;
3. restart 按实例**固化的** provider_id 注入, 全局活动项后来再切也不影响;
4. set_provider 切换绑定: 在跑就重启生效, 没跑只改记录, 未知 id 不动正在跑的进程。
"""

from __future__ import annotations

import os

import pytest

from app.config.claude_config import ClaudeConfig
from app.config.provider_settings import ProviderSettings
from app.core.instance_registry import InstanceRegistry
from app.core.process_manager import ProcessManager
from app.models.instance_status import InstanceStatus

from test_process_manager_lifecycle import FakeProc


@pytest.fixture
def providers(tmp_path) -> ProviderSettings:
    return ProviderSettings(str(tmp_path / "providers.json"))


def _profile(providers: ProviderSettings, name: str, **over) -> dict:
    fields = {
        "name": name,
        "base_url": f"https://{name}.example.com",
        "auth_token": f"token-{name}",
    }
    fields.update(over)
    return providers.create(fields)


class Harness:
    def __init__(self, providers: ProviderSettings) -> None:
        self.providers = providers
        self.registry = InstanceRegistry()
        self.calls: list[dict] = []
        self.manager = ProcessManager(
            registry=self.registry,
            claude_config=ClaudeConfig(cli_path="claude"),
            provider_settings=providers,
        )
        self.manager._popen = self._popen

    def _popen(self, command, **kwargs):
        self.calls.append(kwargs)
        return FakeProc(pid=1000 + len(self.calls))

    def last_env(self) -> dict[str, str] | None:
        return self.calls[-1].get("env")


@pytest.fixture
def harness(providers) -> Harness:
    return Harness(providers)


class TestCreate:
    def test_binds_active_provider_and_injects_env(self, harness, providers):
        active = _profile(providers, "alpha")
        instance = harness.manager.create("demo", r"D:\work")

        assert instance.provider_id == active["id"]
        env = harness.last_env()
        assert env["ANTHROPIC_BASE_URL"] == "https://alpha.example.com"
        assert env["ANTHROPIC_AUTH_TOKEN"] == "token-alpha"
        # 合并而非替换: 父进程变量必须保留, 否则 CLI 连 PATH 都没有
        assert env["PATH"] == os.environ["PATH"]

    def test_explicit_provider_overrides_active(self, harness, providers):
        _profile(providers, "alpha")
        beta = _profile(providers, "beta")

        instance = harness.manager.create("demo", r"D:\work", provider_id=beta["id"])
        assert instance.provider_id == beta["id"]
        assert harness.last_env()["ANTHROPIC_BASE_URL"] == "https://beta.example.com"

    def test_without_providers_inherits_process_env(self, harness):
        instance = harness.manager.create("demo", r"D:\work")
        assert instance.provider_id is None
        assert "env" not in harness.calls[-1]

    def test_unknown_provider_rejected_before_popen(self, harness):
        with pytest.raises(ValueError, match="不存在"):
            harness.manager.create("demo", r"D:\work", provider_id="missing")
        assert harness.calls == []
        assert harness.registry.count() == 0


class TestRestart:
    def test_restart_keeps_pinned_provider_after_active_switch(self, harness, providers):
        alpha = _profile(providers, "alpha")
        beta = _profile(providers, "beta")
        instance = harness.manager.create("demo", r"D:\work", provider_id=alpha["id"])

        providers.set_active(beta["id"])
        harness.manager.restart(instance.id)

        assert harness.last_env()["ANTHROPIC_AUTH_TOKEN"] == "token-alpha"
        assert harness.registry.get(instance.id).provider_id == alpha["id"]


class TestSetProvider:
    def test_switch_restarts_with_new_env(self, harness, providers):
        _profile(providers, "alpha")
        beta = _profile(providers, "beta")
        instance = harness.manager.create("demo", r"D:\work")

        switched = harness.manager.set_provider(instance.id, beta["id"])

        assert switched.provider_id == beta["id"]
        assert switched.status is InstanceStatus.IDLE
        assert harness.last_env()["ANTHROPIC_BASE_URL"] == "https://beta.example.com"

    def test_unbind_falls_back_to_process_env(self, harness, providers):
        _profile(providers, "alpha")
        instance = harness.manager.create("demo", r"D:\work")

        switched = harness.manager.set_provider(instance.id, None)

        assert switched.provider_id is None
        assert "env" not in harness.calls[-1]

    def test_unknown_provider_keeps_running_process(self, harness, providers):
        _profile(providers, "alpha")
        instance = harness.manager.create("demo", r"D:\work")
        before = len(harness.calls)

        with pytest.raises(ValueError, match="不存在"):
            harness.manager.set_provider(instance.id, "missing")

        assert len(harness.calls) == before
        assert harness.manager.is_alive(instance.id)
        assert harness.registry.get(instance.id).provider_id is not None

    def test_stopped_instance_only_updates_record(self, harness, providers):
        _profile(providers, "alpha")
        beta = _profile(providers, "beta")
        instance = harness.manager.create("demo", r"D:\work")
        harness.manager.terminate(instance.id)
        before = len(harness.calls)

        switched = harness.manager.set_provider(instance.id, beta["id"])

        assert len(harness.calls) == before  # 没起进程
        assert switched.provider_id == beta["id"]
        assert switched.status is InstanceStatus.STOPPED
