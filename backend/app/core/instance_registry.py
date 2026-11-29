"""In-memory instance registry with thread-safe operations.

可选注入持久化 store: 注册/更新实例元数据时同步写库 (写路径保持与内存
一致的单写语义); unregister 只清理内存, 记录保留在库中 (生命周期收尾
由 mark_stopped 完成); 显式 purge 才会连同 DB 一起删除。
"""

from __future__ import annotations

import threading
from typing import Any, Callable

from ..models.instance import Instance
from ..models.instance_status import InstanceStatus


class InstanceNotFoundError(Exception):
    """Raised when an instance ID is not found in the registry."""

    def __init__(self, instance_id: str) -> None:
        super().__init__(f"Instance not found: {instance_id}")
        self.instance_id = instance_id


class InstanceRegistry:
    """Thread-safe registry of active Claude CLI instances."""

    def __init__(self, store: Any | None = None) -> None:
        self._instances: dict[str, Instance] = {}
        self._lock = threading.RLock()
        self._store = store

    @property
    def store(self) -> Any | None:
        """只读暴露注入的持久化 store (供装配/审计环节判断)."""
        return self._store

    def register(self, instance: Instance) -> None:
        """Add an instance to the registry (and persist its metadata)."""
        with self._lock:
            self._instances[instance.id] = instance
            if self._store is not None:
                self._store.upsert_instance(instance.to_dict())

    def unregister(self, instance_id: str) -> None:
        """Remove an instance from the registry (keeps the DB record)."""
        with self._lock:
            if instance_id not in self._instances:
                raise InstanceNotFoundError(instance_id)
            del self._instances[instance_id]

    def purge(self, instance_id: str) -> None:
        """Remove the instance from the registry and delete its DB record + history."""
        with self._lock:
            if instance_id not in self._instances:
                raise InstanceNotFoundError(instance_id)
            del self._instances[instance_id]
            if self._store is not None:
                self._store.delete_instance_history(instance_id)
                self._store.delete_instance(instance_id)

    def get(self, instance_id: str) -> Instance:
        """Return the instance with the given ID."""
        with self._lock:
            if instance_id not in self._instances:
                raise InstanceNotFoundError(instance_id)
            return self._instances[instance_id]

    def list_all(self) -> list[Instance]:
        """Return all registered instances."""
        with self._lock:
            return list(self._instances.values())

    def list_by_status(self, status: InstanceStatus) -> list[Instance]:
        """Return instances filtered by status."""
        with self._lock:
            return [i for i in self._instances.values() if i.status == status]

    def update_status(self, instance_id: str, status: InstanceStatus) -> Instance:
        """Update an instance's status and return the updated instance."""
        with self._lock:
            instance = self.get(instance_id)
            instance.status = status
            instance.touch()
            if self._store is not None:
                self._store.upsert_instance(instance.to_dict())
            return instance

    def update(self, instance_id: str, fn: Callable[[Instance], None]) -> Instance:
        """Apply a mutation function to an instance under lock."""
        with self._lock:
            instance = self.get(instance_id)
            fn(instance)
            instance.touch()
            if self._store is not None:
                self._store.upsert_instance(instance.to_dict())
            return instance

    def count(self) -> int:
        """Return the total number of registered instances."""
        with self._lock:
            return len(self._instances)

    def load_persisted(self) -> int:
        """从持久化 store 回载所有实例到内存, 返回载入条数.

        服务重启后内存清空, 但 DB 里的实例记录仍在 —— 这里把它们重建回内存, 使列表/
        详情/重启等接口对历史实例可用。重启时进程都已不在, 故:

        * 一律清空 ``pid`` (无活进程, 旧 pid 是死值);
        * 非终态 (STARTING/IDLE/RUNNING/WAITING_APPROVAL) 一律改记 ``STOPPED`` ——
          进程已死, 保留"运行中"之类状态会误导列表与重启逻辑。

        未注入 store 时直接返回 0。只回载元数据; 每实例的运行期状态 (事件/任务/审批)
        仍按需在实例实际 spawn 时由 ``restore_from_db`` 回灌, 避免给 idle 实例翻出过期
        的待批审批。
        """
        if self._store is None:
            return 0
        non_terminal = {
            InstanceStatus.STARTING,
            InstanceStatus.IDLE,
            InstanceStatus.RUNNING,
            InstanceStatus.WAITING_APPROVAL,
        }
        loaded = 0
        with self._lock:
            for record in self._store.list_instances():
                instance = Instance.from_dict(record)
                changed = False
                if instance.pid is not None:
                    instance.pid = None
                    changed = True
                if instance.status in non_terminal:
                    instance.status = InstanceStatus.STOPPED
                    changed = True
                if changed:
                    self._store.upsert_instance(instance.to_dict())
                self._instances[instance.id] = instance
                loaded += 1
        return loaded
