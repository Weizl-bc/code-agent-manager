"""Unit tests for the global state vocabulary (models/states.py)."""

from __future__ import annotations

import pytest

from app.models.instance_status import InstanceStatus
from app.models.states import (
    ControlRequestSubtype,
    MessageType,
    PermissionMode,
    ResultSubtype,
    TurnActivity,
)


def test_instance_status_values():
    assert InstanceStatus.STARTING.value == "starting"
    assert InstanceStatus.IDLE.value == "idle"
    assert InstanceStatus.RUNNING.value == "running"
    assert InstanceStatus.WAITING_APPROVAL.value == "waiting_approval"
    assert InstanceStatus.CRASHED.value == "crashed"
    assert InstanceStatus.STOPPED.value == "stopped"


def test_instance_status_from_string_valid():
    assert InstanceStatus.from_string("running") is InstanceStatus.RUNNING


def test_instance_status_from_string_invalid_raises():
    with pytest.raises(ValueError):
        InstanceStatus.from_string("unknown-x")


def test_turn_activity_values():
    assert [m.value for m in TurnActivity] == ["idle", "thinking", "executing", "waiting_approval"]


def test_permission_mode_values():
    assert PermissionMode.PLAN.value == "plan"
    assert PermissionMode.DEFAULT.value == "default"
    assert PermissionMode.AUTO.value == "auto"
    assert PermissionMode.ACCEPT_EDITS.value == "acceptEdits"
    assert PermissionMode.BYPASS.value == "bypass"


def test_result_subtype_values():
    assert ResultSubtype.SUCCESS.value == "success"
    assert ResultSubtype.ERROR.value == "error"
    assert ResultSubtype.ERROR_MAX_TURNS.value == "error_max_turns"
    assert ResultSubtype.ERROR_DURING_EXECUTION.value == "error_during_execution"


def test_message_type_values():
    assert MessageType.SYSTEM.value == "system"
    assert MessageType.ASSISTANT.value == "assistant"
    assert MessageType.USER.value == "user"
    assert MessageType.CONTROL_REQUEST.value == "control_request"
    assert MessageType.CONTROL_RESPONSE.value == "control_response"
    assert MessageType.RESULT.value == "result"
    assert MessageType.STREAM_EVENT.value == "stream_event"


def test_control_request_subtype_values():
    assert ControlRequestSubtype.CAN_USE_TOOL.value == "can_use_tool"
    assert ControlRequestSubtype.SET_PERMISSION_MODE.value == "set_permission_mode"


def test_states_module_exports_all():
    import app.models.states as states

    for name in (
        "InstanceStatus",
        "TurnActivity",
        "PermissionMode",
        "ResultSubtype",
        "MessageType",
        "ControlRequestSubtype",
    ):
        assert hasattr(states, name)