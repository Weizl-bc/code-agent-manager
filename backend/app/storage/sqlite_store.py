"""SQLite 存储实现 — 标准库 sqlite3, 单连接 + store 级 RLock.

约定:
    · 时间/JSON 一律 TEXT (ISO-8601 / json.dumps), 无方言转换;
    · check_same_thread=False + RLock 串行化所有访问;
    · 迁移脚本用 executescript (sqlite 特有, 支持多语句)。
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
from typing import Any

from .base import Store, json_dumps, json_loads
from .compaction_store import CompactionStoreMixin
from .migration import current_iso, ensure_migrations_table_sql

logger = logging.getLogger(__name__)


class SQLiteStore(CompactionStoreMixin, Store):
    """基于 sqlite3 的持久化实现."""

    dialect = "sqlite"

    def __init__(self, db_path: str) -> None:
        self._path = str(db_path)
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.RLock()

    # ------------------------------------------------------------ lifecycle

    def connect(self) -> None:
        with self._lock:
            if self._conn is not None:
                return
            parent = os.path.dirname(self._path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            conn = sqlite3.connect(self._path, check_same_thread=False)
            conn.isolation_level = None  # 自动提交, 每句 DML 独立事务
            conn.row_factory = sqlite3.Row
            self._conn = conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def ping(self) -> bool:
        with self._lock:
            if self._conn is None:
                return False
            try:
                self._conn.execute("SELECT 1")
                return True
            except sqlite3.Error:
                return False

    # ------------------------------------------------------------ helpers

    def _execute(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        assert self._conn is not None, "SQLiteStore 未连接 (先调用 connect())"
        return self._conn.execute(sql, params)

    # ------------------------------------------------------------ migrations

    def execute_script(self, sql: str) -> None:
        with self._lock:
            assert self._conn is not None
            self._conn.executescript(sql)

    def ensure_migrations_table(self) -> None:
        with self._lock:
            self._execute(ensure_migrations_table_sql())

    def list_applied_versions(self) -> set[int]:
        with self._lock:
            rows = self._execute(
                "SELECT version FROM schema_migrations"
            ).fetchall()
            return {int(r["version"]) for r in rows}

    def record_migration(self, version: int, name: str) -> None:
        with self._lock:
            self._execute(
                "INSERT OR REPLACE INTO schema_migrations (version, name, applied_at)"
                " VALUES (?, ?, ?)",
                (version, name, current_iso()),
            )

    # -------------------------------------------------------------- instances

    def upsert_instance(self, data: dict[str, Any]) -> None:
        with self._lock:
            self._execute(
                "INSERT INTO instances (id, name, project_path, permission_mode,"
                " status, pid, session_id, model, total_cost_usd, session_cost_usd, num_turns,"
                " created_at, last_active_at, skills, git_url, git_branch, provider_id,"
                " requirement_id, parent_instance_id, instance_role, worker_role,"
                " task_status, task_brief, start_error)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(id) DO UPDATE SET"
                " name=excluded.name, project_path=excluded.project_path,"
                " permission_mode=excluded.permission_mode, status=excluded.status,"
                " pid=excluded.pid, session_id=excluded.session_id, model=excluded.model,"
                " total_cost_usd=excluded.total_cost_usd,"
                " session_cost_usd=excluded.session_cost_usd, num_turns=excluded.num_turns,"
                " created_at=excluded.created_at, last_active_at=excluded.last_active_at,"
                " skills=excluded.skills, git_url=excluded.git_url,"
                " git_branch=excluded.git_branch, provider_id=excluded.provider_id,"
                " requirement_id=excluded.requirement_id,"
                " parent_instance_id=excluded.parent_instance_id,"
                " instance_role=excluded.instance_role, worker_role=excluded.worker_role,"
                " task_status=excluded.task_status, task_brief=excluded.task_brief,"
                " start_error=excluded.start_error",
                (
                    data["id"],
                    data["name"],
                    data["project_path"],
                    data.get("permission_mode", "default"),
                    data.get("status", "idle"),
                    data.get("pid"),
                    data.get("session_id"),
                    data.get("model"),
                    data.get("total_cost_usd", 0.0),
                    data.get("session_cost_usd", 0.0),
                    data.get("num_turns", 0),
                    data.get("created_at", ""),
                    data.get("last_active_at", ""),
                    json_dumps(data.get("skills") or []),
                    data.get("git_url"),
                    data.get("git_branch"),
                    data.get("provider_id"),
                    data.get("requirement_id"),
                    data.get("parent_instance_id"),
                    data.get("instance_role") or "standalone",
                    data.get("worker_role"),
                    data.get("task_status") or "none",
                    data.get("task_brief"),
                    data.get("start_error"),
                ),
            )

    def get_instance(self, instance_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._execute(
                "SELECT * FROM instances WHERE id = ?", (instance_id,)
            ).fetchone()
            return self._load_instance(row) if row else None

    def list_instances(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._execute(
                "SELECT * FROM instances ORDER BY created_at"
            ).fetchall()
            return [self._load_instance(r) for r in rows]

    @staticmethod
    def _load_instance(row: sqlite3.Row) -> dict[str, Any]:
        """行 → 与 Instance.to_dict() 同构的 dict (skills 由 JSON 文本还原)."""
        record = dict(row)
        record["skills"] = json_loads(record.get("skills"), [])
        return record

    def delete_instance(self, instance_id: str) -> None:
        with self._lock:
            self._execute("DELETE FROM instances WHERE id = ?", (instance_id,))

    def delete_instance_history(self, instance_id: str) -> None:
        # 顺序无关: 三张子表都按 instance_id 直查, 无外键级联
        with self._lock:
            self._execute("DELETE FROM events WHERE instance_id = ?", (instance_id,))
            self._execute("DELETE FROM tasks WHERE instance_id = ?", (instance_id,))
            self._execute("DELETE FROM approvals WHERE instance_id = ?", (instance_id,))
            self._execute("DELETE FROM compactions WHERE instance_id = ?", (instance_id,))

    # ------------------------------------------------------------ requirements

    _REQUIREMENT_COLUMNS = (
        "id", "title", "description", "status", "workspace_path", "git_url",
        "git_branch", "git_repos", "orchestrator_instance_id", "plan", "summary",
        "default_provider_id", "default_model", "default_permission_mode",
        "default_skills", "allow_orchestrator_create_children", "max_children",
        "orchestrator_token_hash", "provisioning", "provision_error",
        "brief_sent_at", "created_at", "updated_at", "completed_at",
    )

    def upsert_requirement(self, data: dict[str, Any]) -> None:
        columns = self._REQUIREMENT_COLUMNS
        placeholders = ", ".join("?" for _ in columns)
        updates = ", ".join(
            f"{col}=excluded.{col}" for col in columns if col != "id"
        )
        values = tuple(
            json_dumps(data.get("default_skills") or [])
            if col == "default_skills"
            else json_dumps(data.get("git_repos") or [])
            if col == "git_repos"
            else (1 if data.get("allow_orchestrator_create_children") else 0)
            if col == "allow_orchestrator_create_children"
            else (1 if data.get("provisioning") else 0)
            if col == "provisioning"
            else data.get(col)
            for col in columns
        )
        with self._lock:
            self._execute(
                f"INSERT INTO requirements ({', '.join(columns)})"
                f" VALUES ({placeholders})"
                f" ON CONFLICT(id) DO UPDATE SET {updates}",
                values,
            )

    @staticmethod
    def _load_requirement(row: sqlite3.Row) -> dict[str, Any]:
        record = dict(row)
        record["default_skills"] = json_loads(record.get("default_skills"), [])
        record["git_repos"] = json_loads(record.get("git_repos"), [])
        record["allow_orchestrator_create_children"] = bool(
            record.get("allow_orchestrator_create_children")
        )
        record["provisioning"] = bool(record.get("provisioning"))
        return record

    def get_requirement(self, requirement_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._execute(
                "SELECT * FROM requirements WHERE id = ?", (requirement_id,)
            ).fetchone()
            return self._load_requirement(row) if row else None

    def get_requirement_by_token_hash(self, token_hash: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._execute(
                "SELECT * FROM requirements WHERE orchestrator_token_hash = ?",
                (token_hash,),
            ).fetchone()
            return self._load_requirement(row) if row else None

    def list_requirements(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._execute(
                "SELECT * FROM requirements ORDER BY created_at"
            ).fetchall()
            return [self._load_requirement(row) for row in rows]

    def delete_requirement(self, requirement_id: str) -> None:
        with self._lock:
            self._execute("DELETE FROM requirements WHERE id = ?", (requirement_id,))

    # ------------------------------------------------------------ skill tests

    _SKILL_TEST_COLUMNS = (
        "id", "name", "skill_slug", "skill_name", "skill_description",
        "skill_source", "skill_text", "params", "template", "rendered_prompt",
        "instance_id", "workspace_path", "status", "error", "warnings",
        "evidence", "verdict", "verdict_note", "cost_usd", "num_turns",
        "provider_id", "model", "context_window", "created_at", "started_at", "finished_at",
        "iteration_id", "version_id", "test_set_id", "case_id", "batch_id",
        "input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens",
        "duration_ms", "final_output", "score", "score_reason", "scored_by",
        "judge_error", "judged_at",
    )
    _SKILL_TEST_JSON = ("params", "warnings", "evidence")

    def upsert_skill_test(self, data: dict[str, Any]) -> None:
        columns = self._SKILL_TEST_COLUMNS
        placeholders = ", ".join("?" for _ in columns)
        updates = ", ".join(f"{col}=excluded.{col}" for col in columns if col != "id")
        values = tuple(
            json_dumps(data.get(col) or ({} if col != "warnings" else []))
            if col in self._SKILL_TEST_JSON
            else data.get(col)
            for col in columns
        )
        with self._lock:
            self._execute(
                f"INSERT INTO skill_tests ({', '.join(columns)})"
                f" VALUES ({placeholders})"
                f" ON CONFLICT(id) DO UPDATE SET {updates}",
                values,
            )

    @staticmethod
    def _load_skill_test(row: sqlite3.Row) -> dict[str, Any]:
        record = dict(row)
        record["params"] = json_loads(record.get("params"), {})
        record["warnings"] = json_loads(record.get("warnings"), [])
        record["evidence"] = json_loads(record.get("evidence"), {})
        return record

    def get_skill_test(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._execute(
                "SELECT * FROM skill_tests WHERE id = ?", (run_id,)
            ).fetchone()
            return self._load_skill_test(row) if row else None

    def list_skill_tests(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._execute(
                "SELECT * FROM skill_tests ORDER BY created_at"
            ).fetchall()
            return [self._load_skill_test(row) for row in rows]

    def delete_skill_test(self, run_id: str) -> None:
        with self._lock:
            self._execute("DELETE FROM skill_tests WHERE id = ?", (run_id,))

    # ------------------------------------------------------- skill iterations

    _ITER_SPECS = {
        "skill_iterations": {
            "columns": (
                "id", "name", "slug", "description", "param_keys", "template",
                "skill_source", "default_provider_id", "default_model",
                "timeout_seconds", "context_window", "judge_enabled", "judge_provider_id",
                "judge_model", "judge_rubric", "created_at", "updated_at",
            ),
            "json": {"param_keys": []},
            "bool": ("judge_enabled",),
            "parent": None,
            "order": "created_at",
        },
        "skill_versions": {
            "columns": (
                "id", "iteration_id", "version", "skill_text", "skill_name",
                "skill_slug", "change_note", "created_at",
            ),
            "json": {},
            "bool": (),
            "parent": "iteration_id",
            "order": "version",
        },
        "skill_test_sets": {
            "columns": ("id", "iteration_id", "name", "description", "created_at"),
            "json": {},
            "bool": (),
            "parent": "iteration_id",
            "order": "created_at",
        },
        "skill_test_cases": {
            "columns": (
                "id", "test_set_id", "name", "params", "expected",
                "sort_order", "created_at",
            ),
            "json": {"params": {}},
            "bool": (),
            "parent": "test_set_id",
            "order": "sort_order, created_at",
        },
        "skill_test_batches": {
            "columns": (
                "id", "iteration_id", "version_id", "test_set_id", "case_ids",
                "case_snapshots",
                "status", "total_cases", "finished_cases", "provider_id", "model",
                "context_window", "timeout_seconds", "error", "created_at", "started_at", "finished_at",
            ),
            "json": {"case_ids": [], "case_snapshots": []},
            "bool": (),
            "parent": "iteration_id",
            "order": "created_at",
        },
        "skill_version_files": {
            "columns": ("id", "version_id", "path", "size", "encoding", "created_at"),
            "json": {},
            "bool": (),
            "parent": "version_id",
            "order": "path",
        },
    }

    def _iter_upsert(self, table: str, data: dict[str, Any]) -> None:
        spec = self._ITER_SPECS[table]
        cols = spec["columns"]
        placeholders = ", ".join("?" for _ in cols)
        updates = ", ".join(f"{c}=excluded.{c}" for c in cols if c != "id")
        values = tuple(
            json_dumps(data.get(c) if data.get(c) is not None else spec["json"][c])
            if c in spec["json"]
            else int(bool(data.get(c))) if c in spec["bool"]
            else data.get(c)
            for c in cols
        )
        with self._lock:
            self._execute(
                f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders})"
                f" ON CONFLICT(id) DO UPDATE SET {updates}",
                values,
            )

    def _iter_load(self, table: str, row: sqlite3.Row) -> dict[str, Any]:
        spec = self._ITER_SPECS[table]
        record = dict(row)
        for col, default in spec["json"].items():
            record[col] = json_loads(record.get(col), default)
        for col in spec["bool"]:
            record[col] = bool(record.get(col))
        return record

    def _iter_get(self, table: str, row_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._execute(
                f"SELECT * FROM {table} WHERE id = ?", (row_id,)
            ).fetchone()
            return self._iter_load(table, row) if row else None

    def _iter_list(
        self, table: str, parent_col: str | None = None, parent_val: str | None = None
    ) -> list[dict[str, Any]]:
        spec = self._ITER_SPECS[table]
        with self._lock:
            if parent_col:
                rows = self._execute(
                    f"SELECT * FROM {table} WHERE {parent_col} = ? ORDER BY {spec['order']}",
                    (parent_val,),
                ).fetchall()
            else:
                rows = self._execute(
                    f"SELECT * FROM {table} ORDER BY {spec['order']}"
                ).fetchall()
            return [self._iter_load(table, r) for r in rows]

    def _iter_delete(self, table: str, row_id: str) -> None:
        with self._lock:
            self._execute(f"DELETE FROM {table} WHERE id = ?", (row_id,))

    def upsert_skill_iteration(self, data: dict[str, Any]) -> None:
        self._iter_upsert("skill_iterations", data)

    def get_skill_iteration(self, iteration_id: str) -> dict[str, Any] | None:
        return self._iter_get("skill_iterations", iteration_id)

    def list_skill_iterations(self) -> list[dict[str, Any]]:
        return self._iter_list("skill_iterations")

    def delete_skill_iteration(self, iteration_id: str) -> None:
        self._iter_delete("skill_iterations", iteration_id)

    def upsert_skill_version(self, data: dict[str, Any]) -> None:
        self._iter_upsert("skill_versions", data)

    def get_skill_version(self, version_id: str) -> dict[str, Any] | None:
        return self._iter_get("skill_versions", version_id)

    def list_skill_versions(self, iteration_id: str) -> list[dict[str, Any]]:
        return self._iter_list("skill_versions", "iteration_id", iteration_id)

    def delete_skill_version(self, version_id: str) -> None:
        self._iter_delete("skill_versions", version_id)

    def upsert_skill_test_set(self, data: dict[str, Any]) -> None:
        self._iter_upsert("skill_test_sets", data)

    def get_skill_test_set(self, set_id: str) -> dict[str, Any] | None:
        return self._iter_get("skill_test_sets", set_id)

    def list_skill_test_sets(self, iteration_id: str) -> list[dict[str, Any]]:
        return self._iter_list("skill_test_sets", "iteration_id", iteration_id)

    def delete_skill_test_set(self, set_id: str) -> None:
        self._iter_delete("skill_test_sets", set_id)

    def upsert_skill_test_case(self, data: dict[str, Any]) -> None:
        self._iter_upsert("skill_test_cases", data)

    def get_skill_test_case(self, case_id: str) -> dict[str, Any] | None:
        return self._iter_get("skill_test_cases", case_id)

    def list_skill_test_cases(self, test_set_id: str) -> list[dict[str, Any]]:
        return self._iter_list("skill_test_cases", "test_set_id", test_set_id)

    def delete_skill_test_case(self, case_id: str) -> None:
        self._iter_delete("skill_test_cases", case_id)

    def upsert_skill_test_batch(self, data: dict[str, Any]) -> None:
        self._iter_upsert("skill_test_batches", data)

    def get_skill_test_batch(self, batch_id: str) -> dict[str, Any] | None:
        return self._iter_get("skill_test_batches", batch_id)

    def list_skill_test_batches(self, iteration_id: str) -> list[dict[str, Any]]:
        return self._iter_list("skill_test_batches", "iteration_id", iteration_id)

    def delete_skill_test_batch(self, batch_id: str) -> None:
        self._iter_delete("skill_test_batches", batch_id)

    def upsert_skill_version_file(self, data: dict[str, Any]) -> None:
        self._iter_upsert("skill_version_files", data)

    def get_skill_version_file(self, file_id: str) -> dict[str, Any] | None:
        return self._iter_get("skill_version_files", file_id)

    def list_skill_version_files(self, version_id: str) -> list[dict[str, Any]]:
        return self._iter_list("skill_version_files", "version_id", version_id)

    def delete_skill_version_file(self, file_id: str) -> None:
        self._iter_delete("skill_version_files", file_id)

    def delete_skill_version_files(self, version_id: str) -> None:
        with self._lock:
            self._execute(
                "DELETE FROM skill_version_files WHERE version_id = ?", (version_id,)
            )

    def append_requirement_event(
        self,
        requirement_id: str,
        event_type: str,
        data: dict[str, Any] | None,
        created_at: str,
    ) -> int:
        with self._lock:
            row = self._execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 AS s FROM requirement_events"
                " WHERE requirement_id = ?",
                (requirement_id,),
            ).fetchone()
            seq = int(row["s"])
            self._execute(
                "INSERT INTO requirement_events"
                " (requirement_id, seq, event_type, data, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (requirement_id, seq, event_type, json_dumps(data or {}), created_at),
            )
            return seq

    def query_requirement_events(
        self, requirement_id: str, after: int = 0, limit: int | None = None
    ) -> list[dict[str, Any]]:
        sql = (
            "SELECT seq, event_type AS type, created_at, data FROM requirement_events"
            " WHERE requirement_id = ? AND seq > ? ORDER BY seq"
        )
        params: tuple[Any, ...] = (requirement_id, after)
        if limit is not None:
            sql += " LIMIT ?"
            params += (limit,)
        with self._lock:
            rows = self._execute(sql, params).fetchall()
        return [self._flatten_requirement_event(row) for row in rows]

    def max_requirement_event_seq(self, requirement_id: str) -> int:
        with self._lock:
            row = self._execute(
                "SELECT COALESCE(MAX(seq), 0) AS m FROM requirement_events"
                " WHERE requirement_id = ?",
                (requirement_id,),
            ).fetchone()
            return int(row["m"])

    def delete_requirement_events(self, requirement_id: str) -> None:
        with self._lock:
            self._execute(
                "DELETE FROM requirement_events WHERE requirement_id = ?",
                (requirement_id,),
            )

    @staticmethod
    def _flatten_requirement_event(row: sqlite3.Row) -> dict[str, Any]:
        data = json_loads(row["data"], {})
        return {
            "seq": int(row["seq"]),
            "type": row["type"],
            "created_at": row["created_at"],
            **data,
        }

    # ---------------------------------------------------------------- events

    def append_event(self, instance_id: str, event: dict[str, Any]) -> None:
        # OR IGNORE 保证按 seq 重放幂等 (restore/重启续接场景不重复写库)
        with self._lock:
            self._execute(
                "INSERT OR IGNORE INTO events (instance_id, seq, msg_type, subtype, created_at, data)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    instance_id,
                    event["seq"],
                    event["type"],
                    event.get("subtype"),
                    event.get("created_at", ""),
                    json_dumps(event.get("data") or {}),
                ),
            )

    def query_events(
        self, instance_id: str, after: int = 0, limit: int | None = None
    ) -> list[dict[str, Any]]:
        sql = (
            "SELECT seq, msg_type AS type, subtype, created_at, data"
            " FROM events WHERE instance_id = ? AND seq > ? ORDER BY seq"
        )
        params: tuple[Any, ...] = (instance_id, after)
        if limit is not None:
            sql += " LIMIT ?"
            params += (limit,)
        with self._lock:
            rows = self._execute(sql, params).fetchall()
        return [self._flatten_event(r) for r in rows]

    def max_event_seq(self, instance_id: str) -> int:
        with self._lock:
            row = self._execute(
                "SELECT COALESCE(MAX(seq), 0) AS m FROM events WHERE instance_id = ?",
                (instance_id,),
            ).fetchone()
            return int(row["m"])

    def count_message_events(self, instance_id: str) -> int:
        with self._lock:
            row = self._execute(
                "SELECT COUNT(*) AS c FROM events"
                " WHERE instance_id = ? AND msg_type IN ('assistant', 'user')",
                (instance_id,),
            ).fetchone()
            return int(row["c"])

    def last_events(self, instance_id: str, limit: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._execute(
                "SELECT seq, msg_type AS type, subtype, created_at, data"
                " FROM events WHERE instance_id = ? ORDER BY seq DESC LIMIT ?",
                (instance_id, limit),
            ).fetchall()
        # DESC 取回后反转, 保证升序 (与内存 EventLog.query 语义一致)
        return [self._flatten_event(r) for r in reversed(rows)]

    def last_message_events(self, instance_id: str, limit: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._execute(
                "SELECT seq, msg_type AS type, subtype, created_at, data"
                " FROM events WHERE instance_id = ? AND msg_type IN ('assistant', 'user')"
                " ORDER BY seq DESC LIMIT ?",
                (instance_id, limit),
            ).fetchall()
        return [self._flatten_event(r) for r in reversed(rows)]

    @staticmethod
    def _flatten_event(row: sqlite3.Row) -> dict[str, Any]:
        """扁平化事件行: seq/type/subtype/created_at 作为顶层键 + data 展开."""
        data = json_loads(row["data"], {})
        return {
            "seq": int(row["seq"]),
            "type": row["type"],
            "subtype": row["subtype"],
            "created_at": row["created_at"],
            **data,
        }

    # ----------------------------------------------------------------- tasks

    def upsert_task(self, record: dict[str, Any]) -> None:
        with self._lock:
            self._execute(
                "INSERT INTO tasks (instance_id, task_id, tool_use_id, status,"
                " started_at, updated_at, completed_at, payload)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(instance_id, task_id) DO UPDATE SET"
                " tool_use_id=excluded.tool_use_id, status=excluded.status,"
                " started_at=excluded.started_at, updated_at=excluded.updated_at,"
                " completed_at=excluded.completed_at, payload=excluded.payload",
                (
                    record["instance_id"],
                    record["task_id"],
                    record.get("tool_use_id"),
                    record.get("status", "running"),
                    record.get("started_at"),
                    record.get("updated_at"),
                    record.get("completed_at"),
                    json_dumps(record),
                ),
            )

    def list_tasks(self, instance_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._execute(
                "SELECT instance_id, task_id, payload FROM tasks"
                " WHERE instance_id = ? ORDER BY id",
                (instance_id,),
            ).fetchall()
        return [self._load_task(r) for r in rows]

    @staticmethod
    def _load_task(row: sqlite3.Row) -> dict[str, Any]:
        # payload 为任务记录全量 JSON; 仅补充 DB 冗余列 instance_id
        rec = json_loads(row["payload"], {})
        rec["instance_id"] = row["instance_id"]
        return rec

    # ------------------------------------------------------------- approvals

    def upsert_approval(self, record: dict[str, Any]) -> None:
        with self._lock:
            self._execute(
                "INSERT INTO approvals (instance_id, request_id, tool_name, description,"
                " input, permission_suggestions, received_at, status, resolved_at, message)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(instance_id, request_id) DO UPDATE SET"
                " tool_name=excluded.tool_name, description=excluded.description,"
                " input=excluded.input, permission_suggestions=excluded.permission_suggestions,"
                " received_at=excluded.received_at, status=excluded.status,"
                " resolved_at=excluded.resolved_at, message=excluded.message",
                (
                    record["instance_id"],
                    record["request_id"],
                    record.get("tool_name", ""),
                    record.get("description"),
                    json_dumps(record.get("input") or {}),
                    json_dumps(record.get("permission_suggestions") or []),
                    record.get("received_at", ""),
                    record.get("status", "pending"),
                    record.get("resolved_at"),
                    record.get("message"),
                ),
            )

    def list_pending_approvals(self, instance_id: str) -> list[dict[str, Any]]:
        return self._list_approvals_where(instance_id, "status = 'pending'")

    def list_approvals(self, instance_id: str) -> list[dict[str, Any]]:
        return self._list_approvals_where(instance_id, "1 = 1")

    def _list_approvals_where(self, instance_id: str, where: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._execute(
                "SELECT request_id, tool_name, description, input,"
                " permission_suggestions, received_at, status, resolved_at, message"
                " FROM approvals WHERE instance_id = ? AND " + where
                + " ORDER BY received_at",
                (instance_id,),
            ).fetchall()
        return [self._load_approval(r) for r in rows]

    @staticmethod
    def _load_approval(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "request_id": row["request_id"],
            "tool_name": row["tool_name"],
            "description": row["description"],
            "input": json_loads(row["input"], {}),
            "permission_suggestions": json_loads(row["permission_suggestions"], []),
            "received_at": row["received_at"],
            "status": row["status"],
            "resolved_at": row["resolved_at"],
            "message": row["message"],
        }