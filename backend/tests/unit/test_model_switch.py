"""ModelSwitchCoordinator 单元测试 — set_model 运行时切换的裁决→落账逻辑.

刻意覆盖两条不变量:
1. 只有 CLI 的 success 裁决 (或裁决后佐证 init) 才允许改 Instance.model —— 没有乐观落账;
2. 超时不等于失败: 在途账本保留, 迟到的裁决照样落账。
"""

from __future__ import annotations

import threading

import pytest

from app.core.global_state import GlobalInstanceState
from app.core.instance_registry import InstanceRegistry
from app.models.instance import Instance
from app.services.model_switch import (
    ModelSwitchPendingError,
    ModelSwitchRejectedError,
    ModelSwitchStatus,
)
import app.services.model_switch as model_switch_module

INSTANCE_ID = "inst-model-switch"


@pytest.fixture
def registry() -> InstanceRegistry:
    reg = InstanceRegistry()
    reg.register(Instance(name="t", project_path="/tmp/t", id=INSTANCE_ID, model="sonnet"))
    return reg


@pytest.fixture
def state(registry) -> GlobalInstanceState:
    return GlobalInstanceState(registry=registry)


@pytest.fixture
def coordinator(state) -> "ModelSwitchCoordinator":
    from app.services.model_switch import ModelSwitchCoordinator

    return ModelSwitchCoordinator(INSTANCE_ID, state)


def current_model(registry: InstanceRegistry) -> str | None:
    return registry.get(INSTANCE_ID).model


class TestResolveSuccess:
    def test_success_persists_to_registry_and_applied(self, coordinator, registry):
        coordinator.begin("req-1", "opus[1m]")
        assert current_model(registry) == "sonnet", "begin 不得提前落账"

        assert coordinator.resolve("req-1", "success") is True
        assert current_model(registry) == "opus[1m]"
        assert coordinator.await_verdict("req-1", timeout=0.1) is ModelSwitchStatus.APPLIED
        assert coordinator.current_model() == "opus[1m]"

    def test_non_matching_request_id_is_noop(self, coordinator, registry):
        coordinator.begin("req-real", "opus[1m]")
        assert coordinator.resolve("req-other", "success") is False
        assert current_model(registry) == "sonnet"
        assert coordinator.pending_model() == "opus[1m]"

    def test_init_outside_corroboration_window_never_touches_model(
        self, coordinator, registry, monkeypatch
    ):
        """佐证 init 只在 success 裁决后的窄窗口内生效; 窗口外的 init 一律不碰。"""
        # 没有裁决过 → 任何 init 都不许改档位 (保留"重复 init 不覆盖"策略)
        coordinator.confirm_from_init("claude-haiku-4-5")
        assert current_model(registry) == "sonnet"

        coordinator.begin("req-2", "opus[1m]")
        coordinator.resolve("req-2", "success")
        monkeypatch.setattr(model_switch_module, "_INIT_CORROBORATION_SECONDS", -1.0)
        coordinator.confirm_from_init("claude-haiku-4-5")
        assert current_model(registry) == "opus[1m]", "窗口外不得改写"

    def test_init_inside_window_refines_to_cli_reported_model(self, coordinator, registry):
        coordinator.begin("req-3", "opus[1m]")
        coordinator.resolve("req-3", "success")
        coordinator.confirm_from_init("claude-opus-5")
        assert current_model(registry) == "claude-opus-5", "应精修成 CLI 实报的具体模型名"


class TestResolveError:
    def test_error_keeps_model_and_raises_rejected(self, coordinator, registry):
        coordinator.begin("req-4", "opus[1m]")
        assert coordinator.resolve("req-4", "error", error_type="invalid_model", message="bad") is True
        assert current_model(registry) == "sonnet", "拒绝不得落账"
        with pytest.raises(ModelSwitchRejectedError) as exc_info:
            coordinator.await_verdict("req-4", timeout=0.1)
        assert exc_info.value.error_type == "invalid_model"
        assert exc_info.value.model == "opus[1m]"

    def test_duplicate_verdict_does_not_double_apply(self, coordinator, registry):
        coordinator.begin("req-5", "opus[1m]")
        assert coordinator.resolve("req-5", "success") is True
        registry.update(INSTANCE_ID, lambda i: setattr(i, "model", "manual-marker"))
        assert coordinator.resolve("req-5", "success") is True, "重复裁决应命中但被忽略"
        assert current_model(registry) == "manual-marker", "不得二次覆盖"


class TestConcurrencyGate:
    def test_second_begin_while_pending_raises(self, coordinator):
        coordinator.begin("req-a", "opus[1m]")
        with pytest.raises(ModelSwitchPendingError) as exc_info:
            coordinator.begin("req-b", "haiku")
        assert exc_info.value.request_id == "req-a"
        assert exc_info.value.model == "opus[1m]"

    def test_settled_request_frees_slot_for_next_switch(self, coordinator):
        coordinator.begin("req-a", "opus[1m]")
        coordinator.resolve("req-a", "success")
        coordinator.begin("req-b", "haiku")  # 已裁决 → 槽位释放
        assert coordinator.pending_model() == "haiku"

    def test_stale_inflight_is_dropped_by_next_begin(self, coordinator, monkeypatch):
        monkeypatch.setattr(model_switch_module, "_STALE_SECONDS", -1.0)
        coordinator.begin("req-old", "opus[1m]")
        coordinator.begin("req-new", "haiku")  # 不应抛
        assert coordinator.pending_model() == "haiku"

    def test_discard_frees_slot(self, coordinator):
        coordinator.begin("req-x", "opus[1m]")
        coordinator.discard("req-x")
        coordinator.begin("req-y", "haiku")
        assert coordinator.pending_model() == "haiku"

    def test_discard_other_request_id_is_noop(self, coordinator):
        coordinator.begin("req-x", "opus[1m]")
        coordinator.discard("req-zzz")
        assert coordinator.pending_model() == "opus[1m]"


class TestPendingTimeoutKeepsLedger:
    """超时 = 未落账但账本保留 (504 语义的来源)。"""

    def test_timeout_returns_pending_then_late_success_applies(self, coordinator, registry):
        coordinator.begin("req-6", "opus[1m]")
        assert coordinator.await_verdict("req-6", timeout=0.05) is ModelSwitchStatus.PENDING
        assert current_model(registry) == "sonnet", "超时未落账"
        assert coordinator.pending_model() == "opus[1m]", "超时后在途账本必须保留 (发消息门禁依赖它)"

        coordinator.resolve("req-6", "success")
        assert current_model(registry) == "opus[1m]", "迟到裁决照样落账"

    def test_await_unknown_request_is_pending(self, coordinator):
        assert coordinator.await_verdict("never-registered", timeout=0.01) is ModelSwitchStatus.PENDING

    def test_await_verdict_blocks_until_other_thread_resolves(self, coordinator):
        coordinator.begin("req-7", "opus[1m]")
        threading.Timer(0.1, lambda: coordinator.resolve("req-7", "success")).start()
        assert coordinator.await_verdict("req-7", timeout=5.0) is ModelSwitchStatus.APPLIED
