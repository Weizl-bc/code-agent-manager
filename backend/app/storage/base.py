"""数据源管理层 — Store 抽象接口与工厂.

设计原则:
    · `store` 是可选注入: 不注入 (None) 时整个系统维持现有纯内存行为;
    · 时间统一 TEXT 存 ISO-8601, JSON 统一 TEXT 存 json.dumps(ensure_ascii=False);
    · 迁移: 建表 SQL 以本地 .sql 文件存放, 由 migration.migrate() 按版本升序应用。

create_storage 不 import AppConfig, 由装配方 (main.py) 传入已解析的配置值,
保持本模块无配置副作用、便于测试。
"""

from __future__ import annotations

import json
import os
from typing import Any


def json_dumps(value: Any) -> str:
    """JSON 序列化 (保留非 ASCII, 与内存对象序列化一致)."""
    return json.dumps(value, ensure_ascii=False)


def json_loads(text: str | None, default: Any) -> Any:
    """JSON 反序列化, 空串/非法值回退到 default."""
    if not text:
        return default
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return default


def _schema_root() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(__file__)), "schema")


def schema_dir_for(dialect: str) -> str:
    """返回某方言 (sqlite|pgsql) 的建表 SQL 目录."""
    return os.path.join(_schema_root(), dialect)


class Store:
    """数据源抽象: 简单持久化的最小表面.

    所有写方法接收与内存对象同构的 dict (见各方法 docstring),
    让调用方 (InstanceRegistry / GlobalInstanceState) 改动最小。
    """

    #: 方言标识: "sqlite" | "pgsql" (决定 schema 目录与迁移方言)
    dialect: str = ""

    # ------------------------------------------------------------ lifecycle

    def connect(self) -> None:
        """建立连接 (sqlite 会创建父目录与库文件)."""
        raise NotImplementedError

    def close(self) -> None:
        """关闭连接."""
        raise NotImplementedError

    def ping(self) -> bool:
        """连接是否可用."""
        raise NotImplementedError

    def migrate(self, schema_dir: str | None = None) -> list[int]:
        """按schema_dir 下的 .sql 应用未执行的迁移, 返回本次应用的版本号列表."""
        from .migration import migrate

        return migrate(self, schema_dir or schema_dir_for(self.dialect))

    # ------------------------------------------------------------ migrations

    def execute_script(self, sql: str) -> None:
        """执行一段多语句 SQL (sqlite: executescript; pgsql: 事务内逐句)."""
        raise NotImplementedError

    def ensure_migrations_table(self) -> None:
        """创建版本表 schema_migrations(version PRIMARY KEY, name, applied_at)."""
        raise NotImplementedError

    def list_applied_versions(self) -> set[int]:
        """返回已应用的全部版本号."""
        raise NotImplementedError

    def record_migration(self, version: int, name: str) -> None:
        """记录一个版本已应用."""
        raise NotImplementedError

    # -------------------------------------------------------------- instances

    def upsert_instance(self, data: dict[str, Any]) -> None:
        """写入/覆盖一条实例记录 (键形状 = Instance.to_dict())."""
        raise NotImplementedError

    def get_instance(self, instance_id: str) -> dict[str, Any] | None:
        """按 id 取实例记录, 不存在返回 None."""
        raise NotImplementedError

    def list_instances(self) -> list[dict[str, Any]]:
        """返回全部实例记录 (升序)."""
        raise NotImplementedError

    def delete_instance(self, instance_id: str) -> None:
        """删除实例记录 (保留关联事件/任务/审批历史)."""
        raise NotImplementedError

    def delete_instance_history(self, instance_id: str) -> None:
        """级联删除实例的事件/任务/审批历史 (与 delete_instance 配合彻底清账)."""
        raise NotImplementedError

    # ------------------------------------------------------------ requirements

    def upsert_requirement(self, data: dict[str, Any]) -> None:
        """写入/覆盖一条需求记录 (键形状 = Requirement.to_dict())."""
        raise NotImplementedError

    def get_requirement(self, requirement_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def get_requirement_by_token_hash(self, token_hash: str) -> dict[str, Any] | None:
        """按编排实例 capability token 的 SHA-256 查需求."""
        raise NotImplementedError

    def list_requirements(self) -> list[dict[str, Any]]:
        """返回全部需求记录 (按 created_at 升序)."""
        raise NotImplementedError

    def delete_requirement(self, requirement_id: str) -> None:
        """删除需求主记录 (事件用 delete_requirement_events 单独清)."""
        raise NotImplementedError

    def append_requirement_event(
        self,
        requirement_id: str,
        event_type: str,
        data: dict[str, Any] | None,
        created_at: str,
    ) -> int:
        """追加需求事件并返回递增 seq (同一需求内唯一)."""
        raise NotImplementedError

    def query_requirement_events(
        self, requirement_id: str, after: int = 0, limit: int | None = None
    ) -> list[dict[str, Any]]:
        """返回 seq>after 的需求事件 (data 展开到顶层, 升序)."""
        raise NotImplementedError

    def max_requirement_event_seq(self, requirement_id: str) -> int:
        raise NotImplementedError

    def delete_requirement_events(self, requirement_id: str) -> None:
        raise NotImplementedError

    # ------------------------------------------------------------ skill tests

    def upsert_skill_test(self, data: dict[str, Any]) -> None:
        """写入/覆盖一条 skill 测试记录 (键形状 = SkillTestRun.to_dict())."""
        raise NotImplementedError

    def get_skill_test(self, run_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def list_skill_tests(self) -> list[dict[str, Any]]:
        """返回全部 skill 测试记录 (按 created_at 升序)."""
        raise NotImplementedError

    def delete_skill_test(self, run_id: str) -> None:
        raise NotImplementedError

    # ------------------------------------------------------- skill iterations

    def upsert_skill_iteration(self, data: dict[str, Any]) -> None:
        """写入/覆盖一条迭代任务 (键形状 = SkillIteration.to_dict())."""
        raise NotImplementedError

    def get_skill_iteration(self, iteration_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def list_skill_iterations(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    def delete_skill_iteration(self, iteration_id: str) -> None:
        raise NotImplementedError

    def upsert_skill_version(self, data: dict[str, Any]) -> None:
        raise NotImplementedError

    def get_skill_version(self, version_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def list_skill_versions(self, iteration_id: str) -> list[dict[str, Any]]:
        """按 version 升序返回某迭代的版本."""
        raise NotImplementedError

    def delete_skill_version(self, version_id: str) -> None:
        raise NotImplementedError

    def upsert_skill_test_set(self, data: dict[str, Any]) -> None:
        raise NotImplementedError

    def get_skill_test_set(self, set_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def list_skill_test_sets(self, iteration_id: str) -> list[dict[str, Any]]:
        raise NotImplementedError

    def delete_skill_test_set(self, set_id: str) -> None:
        raise NotImplementedError

    def upsert_skill_test_case(self, data: dict[str, Any]) -> None:
        raise NotImplementedError

    def get_skill_test_case(self, case_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def list_skill_test_cases(self, test_set_id: str) -> list[dict[str, Any]]:
        """按 sort_order 升序返回某测试集的用例."""
        raise NotImplementedError

    def delete_skill_test_case(self, case_id: str) -> None:
        raise NotImplementedError

    def upsert_skill_test_batch(self, data: dict[str, Any]) -> None:
        raise NotImplementedError

    def get_skill_test_batch(self, batch_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def list_skill_test_batches(self, iteration_id: str) -> list[dict[str, Any]]:
        raise NotImplementedError

    def delete_skill_test_batch(self, batch_id: str) -> None:
        raise NotImplementedError

    def upsert_skill_version_file(self, data: dict[str, Any]) -> None:
        """写入/覆盖一条版本文件清单 (键形状 = SkillVersionFile.to_dict())."""
        raise NotImplementedError

    def get_skill_version_file(self, file_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def list_skill_version_files(self, version_id: str) -> list[dict[str, Any]]:
        """按 path 升序返回某版本的附加文件清单."""
        raise NotImplementedError

    def delete_skill_version_file(self, file_id: str) -> None:
        raise NotImplementedError

    def delete_skill_version_files(self, version_id: str) -> None:
        """级联删除某版本的全部文件清单."""
        raise NotImplementedError

    # ---------------------------------------------------------------- events

    def append_event(self, instance_id: str, event: dict[str, Any]) -> None:
        """追加一条事件记录 (键: seq/type/subtype/created_at/data)."""
        raise NotImplementedError

    def query_events(
        self, instance_id: str, after: int = 0, limit: int | None = None
    ) -> list[dict[str, Any]]:
        """返回 seq>after 的事件 (扁平 dict, data 展开到顶层), 升序."""
        raise NotImplementedError

    def max_event_seq(self, instance_id: str) -> int:
        """实例当前最大事件 seq (无事件返回 0)."""
        raise NotImplementedError

    def count_message_events(self, instance_id: str) -> int:
        """实例的消息类事件 (msg_type IN assistant/user) 计数."""
        raise NotImplementedError

    def last_events(self, instance_id: str, limit: int) -> list[dict[str, Any]]:
        """返回最近 limit 条事件 (升序), 键: seq/type/subtype/created_at/data."""
        raise NotImplementedError

    def last_message_events(self, instance_id: str, limit: int) -> list[dict[str, Any]]:
        """返回最近 limit 条对话消息事件 (升序, 扁平 dict).

        实例已停止时前端仍要读对话历史, 内存运行态已不在册, 只能走库。
        """
        raise NotImplementedError

    # ----------------------------------------------------------------- tasks

    def upsert_task(self, record: dict[str, Any]) -> None:
        """覆盖写入一条任务记录 (唯一键 instance_id+task_id).

        record 键: instance_id/task_id/tool_use_id/status/started_at/updated_at/
        completed_at + 其余自定义字段 (整体存入 payload).
        """
        raise NotImplementedError

    def list_tasks(self, instance_id: str) -> list[dict[str, Any]]:
        """返回该实例的全部任务记录 (payload 还原为完整 dict)."""
        raise NotImplementedError

    # ------------------------------------------------------------- approvals

    def upsert_approval(self, record: dict[str, Any]) -> None:
        """覆盖写入一条审批记录 (唯一键 instance_id+request_id).

        record 键: instance_id/request_id/tool_name/description/input/
        permission_suggestions/received_at/status/resolved_at/message.
        """
        raise NotImplementedError

    def list_pending_approvals(self, instance_id: str) -> list[dict[str, Any]]:
        """返回该实例挂起的审批 ('pending'), 按 received_at 升序."""
        raise NotImplementedError

    def list_approvals(self, instance_id: str) -> list[dict[str, Any]]:
        """返回该实例全部审批历史, 按 received_at 升序."""
        raise NotImplementedError

    # ------------------------------------------------------------ compactions

    def start_compaction(
        self, instance_id: str, *, started_at: str, trigger: str | None = None
    ) -> int:
        """开启一次压缩尝试 (同实例残留的 running 行先收为 interrupted)."""
        raise NotImplementedError

    def record_compaction_status(
        self,
        compaction_id: int,
        *,
        status: str,
        completed_at: str,
        error: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """写入结束 status 帧 (成功/失败)."""
        raise NotImplementedError

    def apply_compaction_boundary(
        self,
        instance_id: str,
        *,
        completed_at: str,
        data: dict[str, Any],
        compaction_id: int | None = None,
        started_at: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """落地 compact_boundary, 返回 (记录, 是否首次应用)."""
        raise NotImplementedError

    def attach_compaction_summary(
        self,
        instance_id: str,
        *,
        summary: str,
        summary_seq: int,
        repeats: bool,
        received_at: str,
        compaction_id: int | None = None,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """把压缩摘要正文与原始帧挂到记录上."""
        raise NotImplementedError

    def get_compaction(self, compaction_id: int) -> dict[str, Any] | None:
        raise NotImplementedError

    def list_compactions(
        self, instance_id: str, *, limit: int = 100
    ) -> list[dict[str, Any]]:
        """返回该实例的压缩记录 (新的在前)."""
        raise NotImplementedError

    def latest_compaction(self, instance_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def count_compactions(self, instance_id: str) -> int:
        raise NotImplementedError

    def finalize_stale_compactions(
        self, instance_id: str, *, completed_at: str, status: str = "interrupted"
    ) -> int:
        """把残留 running 记录收为终态, 返回受影响行数."""
        raise NotImplementedError


def create_storage(
    db_type: str,
    *,
    db_path: str | None = None,
    pg_conninfo: dict[str, Any] | None = None,
) -> Store:
    """按类型构造存储实现.

    db_type: "sqlite" | "pgsql"。sqlite 用 db_path; pgsql 用 pg_conninfo
    (psycopg.connect 参数, 含可选 conninfo)。
    """
    db_type = (db_type or "sqlite").strip().lower()
    if db_type == "sqlite":
        from .sqlite_store import SQLiteStore

        return SQLiteStore(db_path or "cam.db")
    if db_type in ("pgsql", "postgresql"):
        from .pg_store import PgStore

        return PgStore(pg_conninfo or {})
    raise ValueError(f"不支持的数据库类型: {db_type!r} (可用: sqlite, pgsql)")