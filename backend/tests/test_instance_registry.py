"""Tests for core/instance_registry.py."""

import threading

import pytest

from app.core.instance_registry import InstanceNotFoundError, InstanceRegistry
from app.models.instance import Instance
from app.models.instance_status import InstanceStatus


class TestInstanceRegistry:
    def test_register_and_get(self, registry):
        inst = Instance(name="t", project_path="D:/p")
        registry.register(inst)
        assert registry.get(inst.id) is inst

    def test_get_not_found_raises(self, registry):
        with pytest.raises(InstanceNotFoundError):
            registry.get("nonexistent-id")

    def test_unregister(self, registry):
        inst = Instance(name="t", project_path="D:/p")
        registry.register(inst)
        registry.unregister(inst.id)
        with pytest.raises(InstanceNotFoundError):
            registry.get(inst.id)

    def test_list_all(self, registry):
        for i in range(3):
            registry.register(Instance(name=f"t{i}", project_path="D:/p"))
        assert len(registry.list_all()) == 3

    def test_list_by_status(self, registry):
        inst1 = Instance(name="a", project_path="D:/p", status=InstanceStatus.RUNNING)
        inst2 = Instance(name="b", project_path="D:/p", status=InstanceStatus.RUNNING)
        inst3 = Instance(name="c", project_path="D:/p", status=InstanceStatus.IDLE)
        for i in (inst1, inst2, inst3):
            registry.register(i)
        running = registry.list_by_status(InstanceStatus.RUNNING)
        assert len(running) == 2

    def test_update_status(self, registry):
        inst = Instance(name="t", project_path="D:/p")
        registry.register(inst)
        registry.update_status(inst.id, InstanceStatus.RUNNING)
        assert registry.get(inst.id).status == InstanceStatus.RUNNING

    def test_thread_safety(self, registry):
        instances = [Instance(name=f"t{i}", project_path="D:/p") for i in range(10)]

        def register_batch(items):
            for item in items:
                registry.register(item)

        threads = [threading.Thread(target=register_batch, args=(instances[i::3],)) for i in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(registry.list_all()) == 10
