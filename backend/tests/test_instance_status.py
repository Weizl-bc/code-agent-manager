"""Tests for models/instance_status.py."""

import pytest

from app.models.instance_status import InstanceStatus


class TestInstanceStatusEnum:
    def test_all_status_values(self):
        assert InstanceStatus.IDLE.value == "idle"
        assert InstanceStatus.RUNNING.value == "running"
        assert InstanceStatus.WAITING_APPROVAL.value == "waiting_approval"
        assert InstanceStatus.CRASHED.value == "crashed"
        assert InstanceStatus.STOPPED.value == "stopped"

    def test_from_string_valid(self):
        result = InstanceStatus.from_string("running")
        assert result == InstanceStatus.RUNNING

    def test_from_string_invalid_raises(self):
        with pytest.raises(ValueError):
            InstanceStatus.from_string("invalid")
