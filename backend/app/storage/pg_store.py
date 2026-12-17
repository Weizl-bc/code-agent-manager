"""PostgreSQL 存储实现 — psycopg 3, autocommit + 单连接 RLock.

约定:
    · 时间/JSON 一律 TEXT (ISO-8601 / json.dumps), 与 sqlite 方言一致;
    · 使用参数化 %s 占位, 放置 SQL 注入;
    · 迁移脚本因 PG 不支持多语句单次执行, 在事务内按分号切分逐句执行。
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from .base import Store, json_dumps, json_loads
from .compaction_store import CompactionStoreMixin
from .migration import current_iso, ensure_migrations_table_sql

logger = logging.getLogger(__name__)


class PgStore(CompactionStoreMixin, Store):
    """基于 psycopg3 的持久化实现 (依赖可选 extra: storage-pgsql)."""

    dialect = "pgsql"
    _ph = "%s"

    def __init__(self, conninfo: dict[str, Any]) -> None:
        self._conninfo = dict(conninfo)
        self._conn: Any = None
        self._lock = threading.RLock()

    # ------------------------------------------------------------ lifecycle

    def connect(self) -> None:
        with self._lock:
            if self._conn is not None:
                return
            try:
                import psycopg
                from psycopg.rows import dict_row
            except ImportError as exc:  # pragma: no cover - 缺依赖时给出明确指引
                raise RuntimeError(
                    "DB_TYPE=pgsql 需要安装可选依赖: pip install -e '.[storage-pgsql]'"
                ) from exc
            opts = {
                "autocommit": True,
                # 连接阶段限时: PG 不可达时快速失败, 不拖死启动/重连
                "connect_timeout": 5,
                # TCP keepalive: Docker 休眠/网络切换后连接常变半开 (无 FIN/RST),
                # 没有探测时 execute 会在死 socket 上无限阻塞, 进而卡死整个服务
                "keepalives": 1,
                "keepalives_idle": 10,
                "keepalives_interval": 5,
                "keepalives_count": 3,
            }
            opts.update(self._conninfo)
            conn = psycopg.connect(**opts)
            conn.row_factory = dict_row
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
            except Exception:  # noqa: BLE001
                return False

    # ------------------------------------------------------------ helpers

    def _reconnect(self) -> None:
        """丢弃已断开的连接并重建 (调用方持有 _lock, RLock 可重入).

        PG 侧重启 / Docker 休眠 / 网络切换后, 旧连接可能已关闭或处于半开状态
        (无 FIN/RST, execute 会无限阻塞)。这里先 close 再 connect, 由 connect
        的 connect_timeout 保证重建不会无限等待。
        """
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:  # noqa: BLE001 - 死连接 close 也可能抛, 忽略
                pass
            self._conn = None
        self.connect()

    def _is_connection_lost(self, exc: Exception) -> bool:
        """判断异常是否源于连接断开 (而非普通 SQL 错误), 决定是否重连重试."""
        import psycopg

        if not isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError)):
            return False
        conn = self._conn
        # closed: 连接已被关闭; broken: 服务端意外断开。两者都说明连接不可用,
        # 普通 SQL 错误 (如唯一冲突/语法错误) 不会置位, 不会误触发重连。
        return conn is None or conn.closed or conn.broken

    def _execute(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        assert self._conn is not None, "PgStore 未连接 (先调用 connect())"
        try:
            return self._conn.execute(sql, params)
        except Exception as exc:  # noqa: BLE001
            if not self._is_connection_lost(exc):
                raise
            logger.warning("PG 连接断开 (%s), 重连后重试一次", exc)
            self._reconnect()
            return self._conn.execute(sql, params)

    # ------------------------------------------------------------ migrations

    def execute_script(self, sql: str) -> None:
        with self._lock:
            assert self._conn is not None
            with self._conn.transaction():
                # PG 单次 execute 不能执行多语句, 按分号切分逐句执行
                for statement in sql.split(";"):
                    if statement.strip():
                        self._conn.execute(statement)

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
                "INSERT INTO schema_migrations (version, name, applied_at)"
                " VALUES (%s, %s, %s)"
                " ON CONFLICT (version) DO UPDATE SET"
                " name = EXCLUDED.name, applied_at = EXCLUDED.applied_at",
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
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
                " %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (id) DO UPDATE SET"
                " name = EXCLUDED.name, project_path = EXCLUDED.project_path,"
                " permission_mode = EXCLUDED.permission_mode, status = EXCLUDED.status,"
                " pid = EXCLUDED.pid, session_id = EXCLUDED.session_id, model = EXCLUDED.model,"
                " total_cost_usd = EXCLUDED.total_cost_usd,"
                " session_cost_usd = EXCLUDED.session_cost_usd, num_turns = EXCLUDED.num_turns,"
                " created_at = EXCLUDED.created_at, last_active_at = EXCLUDED.last_active_at,"
                " skills = EXCLUDED.skills, git_url = EXCLUDED.git_url,"
                " git_branch = EXCLUDED.git_branch, provider_id = EXCLUDED.provider_id,"
                " requirement_id = EXCLUDED.requirement_id,"
                " parent_instance_id = EXCLUDED.parent_instance_id,"
                " instance_role = EXCLUDED.instance_role, worker_role = EXCLUDED.worker_role,"
                " task_status = EXCLUDED.task_status, task_brief = EXCLUDED.task_brief,"
                " start_error = EXCLUDED.start_error",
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
                "SELECT * FROM instances WHERE id = %s", (instance_id,)
            ).fetchone()
            return self._load_instance(row) if row else None

    def list_instances(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._execute(
                "SELECT * FROM instances ORDER BY created_at"
            ).fetchall()
            return [self._load_instance(r) for r in rows]

    @staticmethod
    def _load_instance(row: dict[str, Any]) -> dict[str, Any]:
        """行 → 与 Instance.to_dict() 同构的 dict (skills 由 JSON 文本还原)."""
        record = dict(row)
        record["skills"] = json_loads(record.get("skills"), [])
        return record

    def delete_instance(self, instance_id: str) -> None:
        with self._lock:
            self._execute("DELETE FROM instances WHERE id = %s", (instance_id,))

    def delete_instance_history(self, instance_id: str) -> None:
        # 顺序无关: 三张子表都按 instance_id 直查, 无外键级联
        with self._lock:
            self._execute("DELETE FROM events WHERE instance_id = %s", (instance_id,))
            self._execute("DELETE FROM tasks WHERE instance_id = %s", (instance_id,))
            self._execute("DELETE FROM approvals WHERE instance_id = %s", (instance_id,))
            self._execute("DELETE FROM compactions WHERE instance_id = %s", (instance_id,))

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
        placeholders = ", ".join("%s" for _ in columns)
        updates = ", ".join(
            f"{col} = EXCLUDED.{col}" for col in columns if col != "id"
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
                f" ON CONFLICT (id) DO UPDATE SET {updates}",
                values,
            )

    @staticmethod
    def _load_requirement(row: dict[str, Any]) -> dict[str, Any]:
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
                "SELECT * FROM requirements WHERE id = %s", (requirement_id,)
            ).fetchone()
            return self._load_requirement(row) if row else None

    def get_requirement_by_token_hash(self, token_hash: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._execute(
                "SELECT * FROM requirements WHERE orchestrator_token_hash = %s",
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
            self._execute("DELETE FROM requirements WHERE id = %s", (requirement_id,))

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
        placeholders = ", ".join("%s" for _ in columns)
        updates = ", ".join(f"{col} = EXCLUDED.{col}" for col in columns if col != "id")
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
                f" ON CONFLICT (id) DO UPDATE SET {updates}",
                values,
            )

    @staticmethod
    def _load_skill_test(row: dict[str, Any]) -> dict[str, Any]:
        record = dict(row)
        record["params"] = json_loads(record.get("params"), {})
        record["warnings"] = json_loads(record.get("warnings"), [])
        record["evidence"] = json_loads(record.get("evidence"), {})
        return record

    def get_skill_test(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._execute(
                "SELECT * FROM skill_tests WHERE id = %s", (run_id,)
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
            self._execute("DELETE FROM skill_tests WHERE id = %s", (run_id,))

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
        placeholders = ", ".join("%s" for _ in cols)
        updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c != "id")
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
                f" ON CONFLICT (id) DO UPDATE SET {updates}",
                values,
            )

    def _iter_load(self, table: str, row: dict[str, Any]) -> dict[str, Any]:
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
                f"SELECT * FROM {table} WHERE id = %s", (row_id,)
            ).fetchone()
            return self._iter_load(table, row) if row else None

    def _iter_list(
        self, table: str, parent_col: str | None = None, parent_val: str | None = None
    ) -> list[dict[str, Any]]:
        spec = self._ITER_SPECS[table]
        with self._lock:
            if parent_col:
                rows = self._execute(
                    f"SELECT * FROM {table} WHERE {parent_col} = %s ORDER BY {spec['order']}",
                    (parent_val,),
                ).fetchall()
            else:
                rows = self._execute(
                    f"SELECT * FROM {table} ORDER BY {spec['order']}"
                ).fetchall()
            return [self._iter_load(table, r) for r in rows]

    def _iter_delete(self, table: str, row_id: str) -> None:
        with self._lock:
            self._execute(f"DELETE FROM {table} WHERE id = %s", (row_id,))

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
                "DELETE FROM skill_version_files WHERE version_id = %s", (version_id,)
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
                " WHERE requirement_id = %s",
                (requirement_id,),
            ).fetchone()
            seq = int(row["s"])
            self._execute(
                "INSERT INTO requirement_events"
                " (requirement_id, seq, event_type, data, created_at)"
                " VALUES (%s, %s, %s, %s, %s)",
                (requirement_id, seq, event_type, json_dumps(data or {}), created_at),
            )
            return seq

    def query_requirement_events(
        self, requirement_id: str, after: int = 0, limit: int | None = None
    ) -> list[dict[str, Any]]:
        sql = (
            'SELECT seq, event_type AS "type", created_at, data FROM requirement_events'
            " WHERE requirement_id = %s AND seq > %s ORDER BY seq"
        )
        params: tuple[Any, ...] = (requirement_id, after)
        if limit is not None:
            sql += " LIMIT %s"
            params += (limit,)
        with self._lock:
            rows = self._execute(sql, params).fetchall()
        return [self._flatten_requirement_event(row) for row in rows]

    def max_requirement_event_seq(self, requirement_id: str) -> int:
        with self._lock:
            row = self._execute(
                "SELECT COALESCE(MAX(seq), 0) AS m FROM requirement_events"
                " WHERE requirement_id = %s",
                (requirement_id,),
            ).fetchone()
            return int(row["m"])

    def delete_requirement_events(self, requirement_id: str) -> None:
        with self._lock:
            self._execute(
                "DELETE FROM requirement_events WHERE requirement_id = %s",
                (requirement_id,),
            )

    @staticmethod
    def _flatten_requirement_event(row: dict[str, Any]) -> dict[str, Any]:
        data = json_loads(row.get("data"), {})
        return {
            "seq": int(row["seq"]),
            "type": row["type"],
            "created_at": row["created_at"],
            **data,
        }

    # ---------------------------------------------------------------- events

    def append_event(self, instance_id: str, event: dict[str, Any]) -> None:
        # ON CONFLICT DO NOTHING 保证按 seq 重放幂等 (restore/重启续接场景不重复写库)
        with self._lock:
            self._execute(
                "INSERT INTO events (instance_id, seq, msg_type, subtype, created_at, data)"
                " VALUES (%s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (instance_id, seq) DO NOTHING",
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
            'SELECT seq, msg_type AS "type", subtype, created_at, data'
            ' FROM events WHERE instance_id = %s AND seq > %s ORDER BY seq'
        )
        params: tuple[Any, ...] = (instance_id, after)
        if limit is not None:
            sql += " LIMIT %s"
            params += (limit,)
        with self._lock:
            rows = self._execute(sql, params).fetchall()
        return [self._flatten_event(r) for r in rows]

    def max_event_seq(self, instance_id: str) -> int:
        with self._lock:
            row = self._execute(
                "SELECT COALESCE(MAX(seq), 0) AS m FROM events WHERE instance_id = %s",
                (instance_id,),
            ).fetchone()
            return int(row["m"])

    def count_message_events(self, instance_id: str) -> int:
        with self._lock:
            row = self._execute(
                'SELECT COUNT(*) AS c FROM events'
                " WHERE instance_id = %s AND msg_type IN ('assistant', 'user')",
                (instance_id,),
            ).fetchone()
            return int(row["c"])

    def last_events(self, instance_id: str, limit: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._execute(
                'SELECT seq, msg_type AS "type", subtype, created_at, data'
                " FROM events WHERE instance_id = %s ORDER BY seq DESC LIMIT %s",
                (instance_id, limit),
            ).fetchall()
        return [self._flatten_event(r) for r in reversed(rows)]

    def last_message_events(self, instance_id: str, limit: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._execute(
                'SELECT seq, msg_type AS "type", subtype, created_at, data'
                " FROM events WHERE instance_id = %s AND msg_type IN ('assistant', 'user')"
                " ORDER BY seq DESC LIMIT %s",
                (instance_id, limit),
            ).fetchall()
        return [self._flatten_event(r) for r in reversed(rows)]

    @staticmethod
    def _flatten_event(row: dict[str, Any]) -> dict[str, Any]:
        data = json_loads(row.get("data"), {})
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
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (instance_id, task_id) DO UPDATE SET"
                " tool_use_id = EXCLUDED.tool_use_id, status = EXCLUDED.status,"
                " started_at = EXCLUDED.started_at, updated_at = EXCLUDED.updated_at,"
                " completed_at = EXCLUDED.completed_at, payload = EXCLUDED.payload",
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
                " WHERE instance_id = %s ORDER BY id",
                (instance_id,),
            ).fetchall()
        return [self._load_task(r) for r in rows]

    @staticmethod
    def _load_task(row: dict[str, Any]) -> dict[str, Any]:
        # payload 为任务记录全量 JSON; 仅补充 DB 冗余列 instance_id
        rec = json_loads(row.get("payload"), {})
        rec["instance_id"] = row["instance_id"]
        return rec

    # ------------------------------------------------------------- approvals

    def upsert_approval(self, record: dict[str, Any]) -> None:
        with self._lock:
            self._execute(
                "INSERT INTO approvals (instance_id, request_id, tool_name, description,"
                " input, permission_suggestions, received_at, status, resolved_at, message)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (instance_id, request_id) DO UPDATE SET"
                " tool_name = EXCLUDED.tool_name, description = EXCLUDED.description,"
                " input = EXCLUDED.input, permission_suggestions = EXCLUDED.permission_suggestions,"
                " received_at = EXCLUDED.received_at, status = EXCLUDED.status,"
                " resolved_at = EXCLUDED.resolved_at, message = EXCLUDED.message",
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
                " FROM approvals WHERE instance_id = %s AND " + where
                + " ORDER BY received_at",
                (instance_id,),
            ).fetchall()
        return [self._load_approval(r) for r in rows]

    @staticmethod
    def _load_approval(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "request_id": row["request_id"],
            "tool_name": row["tool_name"],
            "description": row["description"],
            "input": json_loads(row.get("input"), {}),
            "permission_suggestions": json_loads(row.get("permission_suggestions"), []),
            "received_at": row["received_at"],
            "status": row["status"],
            "resolved_at": row["resolved_at"],
            "message": row["message"],
        }