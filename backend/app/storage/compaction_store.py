"""上下文压缩记录 — PG / SQLite 共用的存储实现.

压缩协议没有独立的 compaction id: 开始信号是 ``system/status compacting``,
结束信号是 ``system/compact_boundary`` (完整元数据) 与 ``system/status``
(compact_result/error)。本模块用一行记录聚合一次压缩尝试, 并保证:

    · 重复的 compacting 心跳 (CLI 约 30s 重发一次) 不会产生新行;
    · boundary 与结束 status 谁先到都能落到同一行 (boundary_seen 幂等);
    · 摘要消息 (user.isCompactSummary) 到达时挂到最近一条尚无摘要的记录,
      连摘要帧原文一起留在 payload.

两个方言的占位符不同, mixin 通过 ``_ph`` 适配; ``_execute`` / ``_lock``
由各自的 Store 实现提供。
"""

from __future__ import annotations

from typing import Any

from .base import json_dumps, json_loads

_SELECT_COLUMNS = (
    "id, instance_id, status, trigger_type, started_at, completed_at,"
    " pre_tokens, post_tokens, dropped_tokens, duration_ms,"
    " messages_summarized, precomputed, boundary_seen, summary,"
    " summary_seq, summary_repeats, error, payload"
)


def _row_value(row: Any, key: str, default: Any = None) -> Any:
    """兼容 sqlite3.Row / psycopg dict_row / 测试替身的值读取."""
    if row is None:
        return default
    try:
        value = row[key]
    except (KeyError, IndexError, TypeError):
        return default
    return default if value is None else value


def _load_compaction(row: Any) -> dict[str, Any]:
    """行 → API/运行态消费的完整压缩记录."""
    precomputed = _row_value(row, "precomputed")
    return {
        "id": int(_row_value(row, "id", 0)),
        "instance_id": _row_value(row, "instance_id", ""),
        "status": _row_value(row, "status", "running"),
        "trigger": _row_value(row, "trigger_type"),
        "started_at": _row_value(row, "started_at", ""),
        "completed_at": _row_value(row, "completed_at"),
        "pre_tokens": _row_value(row, "pre_tokens"),
        "post_tokens": _row_value(row, "post_tokens"),
        "dropped_tokens": _row_value(row, "dropped_tokens"),
        "duration_ms": _row_value(row, "duration_ms"),
        "messages_summarized": _row_value(row, "messages_summarized"),
        "precomputed": None if precomputed is None else bool(precomputed),
        "summary": _row_value(row, "summary"),
        "summary_seq": _row_value(row, "summary_seq"),
        "summary_repeats": bool(_row_value(row, "summary_repeats", 0)),
        "error": _row_value(row, "error"),
        "metadata": json_loads(_row_value(row, "payload"), {}),
    }


class CompactionStoreMixin:
    """压缩表的读写实现 (依赖宿主的 ``_lock`` / ``_execute`` / ``_ph``)."""

    _ph = "?"  # PgStore 覆写为 "%s"

    # ------------------------------------------------------------ 生命周期

    def start_compaction(
        self, instance_id: str, *, started_at: str, trigger: str | None = None
    ) -> int:
        """开启一次压缩尝试, 返回记录 id.

        上一个仍为 running 的记录会在同一把锁里收为 interrupted —— 进程崩溃 /
        强杀时不会留下永远"压缩中"的脏行。
        """
        p = self._ph
        with self._lock:
            self._execute(
                f"UPDATE compactions SET status = {p}, completed_at = {p}"
                f" WHERE instance_id = {p} AND status = 'running'",
                ("interrupted", started_at, instance_id),
            )
            cur = self._execute(
                "INSERT INTO compactions (instance_id, status, trigger_type, started_at)"
                f" VALUES ({p}, {p}, {p}, {p}) RETURNING id",
                (instance_id, "running", trigger, started_at),
            )
            row = cur.fetchone()
        if row is None:
            raise RuntimeError("start_compaction 未返回记录 id")
        return int(_row_value(row, "id", 0))

    def record_compaction_status(
        self,
        compaction_id: int,
        *,
        status: str,
        completed_at: str,
        error: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """写入结束 status (success/failed); boundary 元数据不在这里落."""
        p = self._ph
        with self._lock:
            row = self._execute(
                f"SELECT payload FROM compactions WHERE id = {p}", (compaction_id,)
            ).fetchone()
            payload = json_loads(_row_value(row, "payload"), {}) if row else {}
            if data is not None:
                payload["status"] = data
            self._execute(
                f"UPDATE compactions SET status = {p},"
                f" completed_at = COALESCE(completed_at, {p}), error = {p},"
                f" payload = {p} WHERE id = {p}",
                (status, completed_at, error, json_dumps(payload), compaction_id),
            )
        return self.get_compaction(compaction_id)

    def apply_compaction_boundary(
        self,
        instance_id: str,
        *,
        completed_at: str,
        data: dict[str, Any],
        compaction_id: int | None = None,
        started_at: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """把 compact_boundary 落到记录上; 返回 (记录, 是否首次应用).

        boundary 与结束 status 的顺序不固定: 先按内存里的 active id 命中,
        缺失时退化为"最近一条尚未见 boundary 的记录"; 都没有才新建终态行。
        """
        meta = data.get("compact_metadata") or data.get("compactMetadata") or {}
        if not isinstance(meta, dict):
            meta = {}
        p = self._ph
        with self._lock:
            row = self._select_boundary_target(instance_id, compaction_id)
            if row is not None and int(_row_value(row, "boundary_seen", 0) or 0) == 1:
                return _load_compaction(row), False
            payload = json_loads(_row_value(row, "payload"), {}) if row else {}
            payload["boundary"] = data
            if row is not None:
                record_id = int(_row_value(row, "id", 0))
                self._execute(
                    "UPDATE compactions SET status = 'success',"
                    f" trigger_type = COALESCE({p}, trigger_type),"
                    f" completed_at = COALESCE(completed_at, {p}),"
                    f" pre_tokens = COALESCE({p}, pre_tokens),"
                    f" post_tokens = COALESCE({p}, post_tokens),"
                    f" dropped_tokens = COALESCE({p}, dropped_tokens),"
                    f" duration_ms = COALESCE({p}, duration_ms),"
                    f" messages_summarized = COALESCE({p}, messages_summarized),"
                    f" precomputed = COALESCE({p}, precomputed),"
                    f" boundary_seen = 1, error = NULL, payload = {p}"
                    f" WHERE id = {p}",
                    (
                        meta.get("trigger"),
                        completed_at,
                        meta.get("pre_tokens"),
                        meta.get("post_tokens"),
                        meta.get("cumulative_dropped_tokens"),
                        meta.get("duration_ms"),
                        meta.get("messages_summarized"),
                        _as_bit(meta.get("precomputed")),
                        json_dumps(payload),
                        record_id,
                    ),
                )
            else:
                cur = self._execute(
                    "INSERT INTO compactions (instance_id, status, trigger_type,"
                    " started_at, completed_at, pre_tokens, post_tokens, dropped_tokens,"
                    " duration_ms, messages_summarized, precomputed, boundary_seen,"
                    " payload) VALUES"
                    f" ({p}, 'success', {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, 1, {p})"
                    " RETURNING id",
                    (
                        instance_id,
                        meta.get("trigger"),
                        started_at or completed_at,
                        completed_at,
                        meta.get("pre_tokens"),
                        meta.get("post_tokens"),
                        meta.get("cumulative_dropped_tokens"),
                        meta.get("duration_ms"),
                        meta.get("messages_summarized"),
                        _as_bit(meta.get("precomputed")),
                        json_dumps(payload),
                    ),
                )
                inserted = cur.fetchone()
                record_id = int(_row_value(inserted, "id", 0))
            record = self.get_compaction(record_id)
        return record or {}, True

    def _select_boundary_target(
        self, instance_id: str, compaction_id: int | None
    ) -> Any:
        """boundary 目标行: 优先 active id, 否则最近一条未见 boundary 的记录."""
        p = self._ph
        if compaction_id is not None:
            return self._execute(
                f"SELECT {_SELECT_COLUMNS} FROM compactions WHERE id = {p}",
                (compaction_id,),
            ).fetchone()
        return self._execute(
            f"SELECT {_SELECT_COLUMNS} FROM compactions"
            f" WHERE instance_id = {p} AND boundary_seen = 0"
            " ORDER BY id DESC LIMIT 1",
            (instance_id,),
        ).fetchone()

    # ---------------------------------------------------------------- 摘要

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
        """把 isCompactSummary 的正文挂到最近一条尚无摘要的记录上.

        repeats=True 且该正文已有记录 (CLI 重放同一份摘要) 时只标记重复并保留
        重复帧原文, 不再新建行 —— 否则压缩次数会被重放帧越报越多。
        """
        p = self._ph
        with self._lock:
            if compaction_id is not None:
                row = self._select_summary_target(instance_id, compaction_id)
            elif repeats:
                row = self._select_repeated_summary_target(instance_id, summary)
            else:
                row = None
            if row is None:
                row = self._select_summary_target(instance_id, None)
            if row is not None and repeats and _row_value(row, "summary") is not None:
                record_id = int(_row_value(row, "id", 0))
                payload = json_loads(_row_value(row, "payload"), {})
                if data is not None:
                    payload.setdefault("summary_repeats", []).append(data)
                self._execute(
                    f"UPDATE compactions SET summary_repeats = 1, payload = {p}"
                    f" WHERE id = {p}",
                    (json_dumps(payload), record_id),
                )
            else:
                if row is None:
                    cur = self._execute(
                        "INSERT INTO compactions (instance_id, status, started_at,"
                        " completed_at, summary, summary_repeats)"
                        f" VALUES ({p}, 'success', {p}, {p}, {p}, {p}) RETURNING id",
                        (instance_id, received_at, received_at, summary, _as_bit(repeats)),
                    )
                    inserted = cur.fetchone()
                    record_id = int(_row_value(inserted, "id", 0))
                    payload: dict[str, Any] = {}
                else:
                    record_id = int(_row_value(row, "id", 0))
                    payload = json_loads(_row_value(row, "payload"), {})
                if data is not None:
                    payload["summary_message"] = data
                self._execute(
                    f"UPDATE compactions SET summary = {p}, summary_seq = {p},"
                    f" summary_repeats = {p}, payload = {p} WHERE id = {p}",
                    (summary, summary_seq, _as_bit(repeats), json_dumps(payload), record_id),
                )
            record = self.get_compaction(record_id)
        return record or {}

    def _select_repeated_summary_target(
        self, instance_id: str, summary: str
    ) -> Any:
        """已带同一正文的最近记录 (重复摘要的挂接目标)."""
        p = self._ph
        return self._execute(
            f"SELECT {_SELECT_COLUMNS} FROM compactions"
            f" WHERE instance_id = {p} AND summary = {p}"
            " ORDER BY id DESC LIMIT 1",
            (instance_id, summary),
        ).fetchone()

    def _select_summary_target(
        self, instance_id: str, compaction_id: int | None
    ) -> Any:
        p = self._ph
        if compaction_id is not None:
            return self._execute(
                f"SELECT {_SELECT_COLUMNS} FROM compactions WHERE id = {p}",
                (compaction_id,),
            ).fetchone()
        return self._execute(
            f"SELECT {_SELECT_COLUMNS} FROM compactions"
            f" WHERE instance_id = {p} AND summary IS NULL"
            " ORDER BY id DESC LIMIT 1",
            (instance_id,),
        ).fetchone()

    # ---------------------------------------------------------------- 读取

    def get_compaction(self, compaction_id: int) -> dict[str, Any] | None:
        p = self._ph
        with self._lock:
            row = self._execute(
                f"SELECT {_SELECT_COLUMNS} FROM compactions WHERE id = {p}",
                (compaction_id,),
            ).fetchone()
        return _load_compaction(row) if row else None

    def list_compactions(
        self, instance_id: str, *, limit: int = 100
    ) -> list[dict[str, Any]]:
        p = self._ph
        with self._lock:
            rows = self._execute(
                f"SELECT {_SELECT_COLUMNS} FROM compactions"
                f" WHERE instance_id = {p} ORDER BY id DESC LIMIT {p}",
                (instance_id, max(1, int(limit))),
            ).fetchall()
        return [_load_compaction(r) for r in rows]

    def latest_compaction(self, instance_id: str) -> dict[str, Any] | None:
        rows = self.list_compactions(instance_id, limit=1)
        return rows[0] if rows else None

    def count_compactions(self, instance_id: str) -> int:
        p = self._ph
        with self._lock:
            row = self._execute(
                f"SELECT COUNT(*) AS c FROM compactions WHERE instance_id = {p}",
                (instance_id,),
            ).fetchone()
        return int(_row_value(row, "c", 0))

    def finalize_stale_compactions(
        self, instance_id: str, *, completed_at: str, status: str = "interrupted"
    ) -> int:
        """把实例残留的 running 记录收为终态 (进程退出 / 重启时调用)."""
        p = self._ph
        with self._lock:
            cur = self._execute(
                f"UPDATE compactions SET status = {p}, completed_at = {p}"
                f" WHERE instance_id = {p} AND status = 'running'",
                (status, completed_at, instance_id),
            )
            return max(0, int(getattr(cur, "rowcount", 0) or 0))


def _as_bit(value: Any) -> int | None:
    """bool → 0/1; None 保持 NULL (COALESCE 才能区分"未上报")."""
    if value is None:
        return None
    return 1 if value else 0
