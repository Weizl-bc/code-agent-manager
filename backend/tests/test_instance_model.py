"""Tests for models/instance.py."""

import uuid
from datetime import datetime, timezone

from app.models.instance import Instance
from app.models.instance_status import InstanceStatus


class TestInstanceModel:
    def test_create_default_values(self):
        inst = Instance(name="前端", project_path="D:/project")
        assert uuid.UUID(inst.id)  # valid UUID
        assert inst.status == InstanceStatus.IDLE
        assert inst.permission_mode == "default"
        assert isinstance(inst.created_at, datetime)
        assert inst.total_cost_usd == 0.0
        assert inst.num_turns == 0

    def test_create_custom_params(self):
        inst = Instance(name="后端", project_path="D:/backend", permission_mode="plan")
        assert inst.permission_mode == "plan"

    def test_status_transition(self):
        inst = Instance(name="t", project_path="D:/p")
        inst.status = InstanceStatus.RUNNING
        inst.status = InstanceStatus.WAITING_APPROVAL
        assert inst.status == InstanceStatus.WAITING_APPROVAL

    def test_to_dict(self):
        inst = Instance(name="t", project_path="D:/p", permission_mode="plan")
        d = inst.to_dict()
        assert d["id"] == inst.id
        assert d["status"] == "idle"
        assert d["permission_mode"] == "plan"
        assert d["name"] == "t"

    def test_from_dict_roundtrip(self):
        inst = Instance(name="t", project_path="D:/p", permission_mode="default")
        d = inst.to_dict()
        restored = Instance.from_dict(d)
        assert restored.id == inst.id
        assert restored.name == inst.name
        assert restored.permission_mode == inst.permission_mode
        assert restored.status == inst.status


class TestApplyTurnResult:
    """result 帧落账: 费用是会话内累计 (取增量), 轮次是每轮的 (直接加)."""

    def _instance(self) -> Instance:
        return Instance(name="t", project_path="D:/p")

    def test_session_cumulative_takes_delta(self):
        inst = self._instance()
        inst.apply_turn_result(total_cost_usd=0.1, num_turns=1)
        inst.apply_turn_result(total_cost_usd=0.35, num_turns=2)
        inst.apply_turn_result(total_cost_usd=0.6, num_turns=3)
        assert inst.total_cost_usd == 0.6
        assert inst.session_cost_usd == 0.6
        assert inst.num_turns == 6

    def test_session_reset_counts_full_amount(self):
        inst = self._instance()
        inst.apply_turn_result(total_cost_usd=20.0, num_turns=10)
        # 新会话: CLI 从 0 重新累计, 报出值变小 —— 全额计入而非当作负增量
        inst.apply_turn_result(total_cost_usd=1.5, num_turns=2)
        inst.apply_turn_result(total_cost_usd=2.0, num_turns=1)
        assert inst.total_cost_usd == 22.0
        assert inst.session_cost_usd == 2.0
        assert inst.num_turns == 13

    def test_zero_cost_frame_keeps_baseline(self):
        inst = self._instance()
        inst.apply_turn_result(total_cost_usd=10.0, num_turns=4)
        # 这帧没带费用: 基准不能被清零, 否则下一帧会把整段 10.x 再计一遍
        inst.apply_turn_result(total_cost_usd=0.0, num_turns=1)
        assert inst.session_cost_usd == 10.0
        inst.apply_turn_result(total_cost_usd=10.5, num_turns=1)
        assert inst.total_cost_usd == 10.5
        assert inst.num_turns == 6

    def test_missing_and_negative_values_are_tolerated(self):
        inst = self._instance()
        inst.apply_turn_result(total_cost_usd=None, num_turns=None)
        inst.apply_turn_result(total_cost_usd="0.25", num_turns="2")
        inst.apply_turn_result(total_cost_usd=0.5, num_turns=-3)
        assert inst.total_cost_usd == 0.5
        assert inst.num_turns == 2

    def test_roundtrip_preserves_baseline(self):
        inst = self._instance()
        inst.apply_turn_result(total_cost_usd=3.0, num_turns=2)
        restored = Instance.from_dict(inst.to_dict())
        assert restored.session_cost_usd == 3.0
        # 回载后继续同会话: 只加增量, 不重复计费
        restored.apply_turn_result(total_cost_usd=3.4, num_turns=1)
        assert restored.total_cost_usd == 3.4
