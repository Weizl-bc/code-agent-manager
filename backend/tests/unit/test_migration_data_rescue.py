"""迁移引擎与数据救援测试: 增量升级保留既有数据, 失败迁移不误记版本.

覆盖 migration.migrate / discover_migrations 在 sqlite 库上的真实行为,
重点验证「建表只建一次, 数据跨版本保留」的救援语义。
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app.storage.base import create_storage, schema_dir_for
from app.storage.migration import MigrationError, discover_migrations


@pytest.fixture
def store(tmp_path):
    s = create_storage("sqlite", db_path=str(tmp_path / "cam.db"))
    s.connect()
    yield s
    s.close()


def _write_sql(dirpath, name: str, sql: str) -> None:
    (dirpath / name).write_text(sql, encoding="utf-8")


def test_discover_sorts_versions_and_skips_non_sql(tmp_path):
    _write_sql(tmp_path, "0003_b.sql", "SELECT 1;")
    _write_sql(tmp_path, "0001_a.sql", "SELECT 1;")
    _write_sql(tmp_path, "0002_c.sql", "SELECT 1;")
    _write_sql(tmp_path, "notes.txt", "普通文本, 应被忽略")
    _write_sql(tmp_path, "README.sql", "无前导数字, 应被忽略")
    _write_sql(tmp_path, "0009.py", "非 .sql, 应被忽略")

    versions = discover_migrations(str(tmp_path))
    assert [v for v, _, _ in versions] == [1, 2, 3]


def test_migrate_missing_dir_raises(store, tmp_path):
    missing = tmp_path / "nope"
    with pytest.raises(MigrationError):
        store.migrate(str(missing))


def test_incremental_migration_preserves_data(store, tmp_path):
    # 第一阶段: 只发布 0001, 建表 + 写入既有数据
    stage1 = tmp_path / "schema_v1"
    stage1.mkdir()
    _write_sql(stage1, "0001_meta.sql",
               "CREATE TABLE IF NOT EXISTS t (id INTEGER PRIMARY KEY, name TEXT);")
    assert store.migrate(str(stage1)) == [1]
    store._execute("INSERT INTO t (id, name) VALUES (?, ?)", (1, "keep-me"))

    # 第二阶段: 发布 0002 (加列), 增量应用, 既有数据必须保留
    stage2 = tmp_path / "schema_v2"
    stage2.mkdir()
    _write_sql(stage2, "0001_meta.sql",
               "CREATE TABLE IF NOT EXISTS t (id INTEGER PRIMARY KEY, name TEXT);")
    _write_sql(stage2, "0002_add_extra.sql",
               "ALTER TABLE t ADD COLUMN extra INTEGER NOT NULL DEFAULT 0;")

    assert store.migrate(str(stage2)) == [2]  # 只应用新版本
    rows = store._execute("SELECT id, name, extra FROM t").fetchall()
    assert [tuple(r) for r in rows] == [(1, "keep-me", 0)]  # 数据跨版本救援保留
    assert store.list_applied_versions() == {1, 2}


def test_failed_migration_is_not_recorded(store, tmp_path):
    _write_sql(tmp_path, "0001_ok.sql", "CREATE TABLE IF NOT EXISTS ok (x TEXT);")
    _write_sql(tmp_path, "0002_bad.sql", "THIS IS NOT VALID SQL;")

    with pytest.raises(MigrationError):
        store.migrate(str(tmp_path))

    # 0001 已应用; 0002 失败且不应被记录为已迁移
    assert store.list_applied_versions() == {1}


def test_real_schema_v0002_adds_skills_to_existing_instances(store, tmp_path):
    """真库升级路径: v1 建的实例行, 应用 0002 后必须多出 skills 且为 '[]'.

    用真实的 0001 (而非测试用表) 复现「线上已有 cam.db → 起新版本」,
    因为 0002 是 ALTER TABLE, 只有拿真实列集建过表才能暴露列顺序/默认值问题。
    """
    real_dir = Path(schema_dir_for("sqlite"))
    stage1 = tmp_path / "v1"
    stage1.mkdir()
    shutil.copy(real_dir / "0001_initial_schema.sql", stage1 / "0001_initial_schema.sql")
    assert store.migrate(str(stage1)) == [1]

    # v1 时代的写入 (0001 的表里没有 skills 列)
    store._execute(
        "INSERT INTO instances (id, name, project_path, permission_mode, status, "
        "created_at, last_active_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("legacy", "n", "/p", "default", "idle", "t1", "t1"),
    )

    # 应用 v1 之后的全部真实迁移 (逐个硬编码版本号会随每次新增迁移失效)
    expected = [v for v, _name, _path in discover_migrations(str(real_dir)) if v != 1]
    assert store.migrate(str(real_dir)) == expected
    row = store.get_instance("legacy")
    assert row is not None and row["name"] == "n"  # 老数据仍在
    assert row["skills"] == []  # 0002 默认 '[]' 被还原成空 list
    assert row["git_url"] is None and row["git_branch"] is None  # 0003 默认 NULL
    assert row["provider_id"] is None  # 0005 默认 NULL = 沿用进程环境
    # 0006: 旧实例自动获得独立实例默认值
    assert row["requirement_id"] is None and row["parent_instance_id"] is None
    assert row["instance_role"] == "standalone"
    assert row["task_status"] == "none"
    assert row["worker_role"] is None and row["task_brief"] is None
    assert row["start_error"] is None
    # 0010: 老行拿到 0 基准, 后续落账才会把整段会话费用当增量算
    assert row["session_cost_usd"] == 0.0
    # 0004 的压缩表随升级建好
    assert store.count_compactions("legacy") == 0
    # 升级后新写入可带挂载集
    store.upsert_instance({"id": "legacy", "name": "n", "project_path": "/p",
                           "permission_mode": "default", "status": "idle",
                           "created_at": "t1", "skills": ["code-review"]})
    assert store.get_instance("legacy")["skills"] == ["code-review"]