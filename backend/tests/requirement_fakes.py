"""需求测试共用的轻量 ProcessManager / Messaging 替身."""

from __future__ import annotations

import uuid

from app.core.instance_registry import InstanceNotFoundError
from app.models.instance import Instance
from app.models.instance_status import InstanceStatus


class FakeRegistry:
    def __init__(self, pm: "FakePM") -> None:
        self._pm = pm
        self.store = pm.store

    def update(self, instance_id, fn):
        instance = self._pm.instances[instance_id]
        fn(instance)
        instance.touch()
        self.store.upsert_instance(instance.to_dict())
        return instance


class FakePM:
    def __init__(self, store):
        self.instances: dict[str, Instance] = {}
        self.store = store
        self.created: list[dict] = []
        self.terminated: list[str] = []
        self.purged: list[str] = []
        self.registry = FakeRegistry(self)
        self.launch_resolver = None

    def create(self, **kwargs):
        instance = Instance(
            id=kwargs.get("instance_id") or str(uuid.uuid4()),
            name=kwargs["name"],
            project_path=kwargs["project_path"],
            permission_mode=kwargs.get("permission_mode", "default"),
            status=InstanceStatus.IDLE,
            model=kwargs.get("model"),
            skills=kwargs.get("skills"),
            git_url=kwargs.get("git_url"),
            git_branch=kwargs.get("git_branch"),
            provider_id=kwargs.get("provider_id"),
            requirement_id=kwargs.get("requirement_id"),
            parent_instance_id=kwargs.get("parent_instance_id"),
            instance_role=kwargs.get("instance_role") or "standalone",
            worker_role=kwargs.get("worker_role"),
            task_status=kwargs.get("task_status") or "none",
            task_brief=kwargs.get("task_brief"),
        )
        self.instances[instance.id] = instance
        self.store.upsert_instance(instance.to_dict())
        self.created.append(kwargs)
        return instance

    def add_instance(self, instance: Instance) -> Instance:
        self.instances[instance.id] = instance
        self.store.upsert_instance(instance.to_dict())
        return instance

    def get_instance(self, instance_id):
        if instance_id not in self.instances:
            raise InstanceNotFoundError(instance_id)
        return self.instances[instance_id]

    def list_instances(self):
        return list(self.instances.values())

    def is_alive(self, instance_id):
        instance = self.instances.get(instance_id)
        return bool(
            instance
            and instance.status not in (InstanceStatus.STOPPED, InstanceStatus.CRASHED)
        )

    def restart(self, instance_id):
        instance = self.get_instance(instance_id)
        if instance.instance_role == "orchestrator" and self.launch_resolver:
            self.launch_resolver(instance)
        instance.status = InstanceStatus.IDLE
        self.store.upsert_instance(instance.to_dict())
        return instance

    def terminate(self, instance_id):
        instance = self.get_instance(instance_id)
        instance.status = InstanceStatus.STOPPED
        self.store.upsert_instance(instance.to_dict())
        self.terminated.append(instance_id)
        return instance

    def purge(self, instance_id):
        self.instances.pop(instance_id, None)
        self.store.delete_instance_history(instance_id)
        self.store.delete_instance(instance_id)
        self.purged.append(instance_id)

    def set_launch_options_resolver(self, resolver):
        self.launch_resolver = resolver

    # coordinator listener surface
    def add_exit_listener(self, listener):
        self.exit_listener = listener

    def remove_exit_listener(self, listener):
        self.exit_listener = None


class FakeMessaging:
    def __init__(self):
        self.sent: list[dict] = []
        self.fail = False

    def send(self, instance_id, text, *, mode="queue", images=None):
        if self.fail:
            raise RuntimeError("parent stopped")
        self.sent.append({"instance_id": instance_id, "text": text, "mode": mode})
        return {
            "conversation_active": False,
            "turn_activity": "idle",
            "pending_approvals": [],
            "current_request_ids": [],
            "queued_messages": [],
            "last_event_seq": 0,
            "last_result": None,
            "last_usage": None,
            "message_count": 0,
            "compacting": False,
            "compaction_started_at": None,
            "compaction_count": 0,
            "last_compaction": None,
            "last_active_at": "2026-01-01T00:00:00+00:00",
        }

    def pending_approvals(self, instance_id):
        return []

    def last_result(self, instance_id):
        return {"subtype": "success", "total_cost_usd": 0.1, "num_turns": 2}

    def last_assistant_text(self, instance_id, max_chars=6000):
        return "已完成后端接口"

    def read_messages(self, instance_id, **kwargs):
        return []
