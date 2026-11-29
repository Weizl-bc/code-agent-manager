"""建表 SQL 迁移引擎.

约定:
    · 建表 SQL 以 .sql 文件存放在 schema/<dialect>/ 目录;
    · 文件名 = "<版本号>_<描述>.sql", 版本号为前导数字, 按版本升序应用;
    · 版本表 schema_migrations 由引擎 (而非 SQL 文件) 负责创建:
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version    INTEGER PRIMARY KEY,
            name       TEXT NOT NULL,
            applied_at TEXT NOT NULL
        );
    · 已记录的版本跳过 (幂等); 应用失败抛 MigrationError → 启动失败。
"""

from __future__ import annotations

import logging
import os
import re

from ..utils.time_utils import to_iso, utc_now

logger = logging.getLogger(__name__)

# 匹配 "0001_initial_schema.sql" → 版本号 1
_VERSION_RE = re.compile(r"^(\d+)_")


class MigrationError(Exception):
    """迁移执行失败 (触发应用启动失败)."""


def discover_migrations(schema_dir: str) -> list[tuple[int, str, str]]:
    """发现并排序 (version, name, abs_path), 非 NNNN_*.sql 文件跳过."""
    entries: list[tuple[int, str, str]] = []
    if not os.path.isdir(schema_dir):
        raise MigrationError(f"建表 SQL 目录不存在: {schema_dir}")
    for fname in sorted(os.listdir(schema_dir)):
        m = _VERSION_RE.match(fname)
        if not m or not fname.endswith(".sql"):
            continue
        entries.append((int(m.group(1)), fname, os.path.join(schema_dir, fname)))
    entries.sort(key=lambda e: e[0])
    return entries


def migrate(store, schema_dir: str) -> list[int]:
    """应用 schema_dir 下所有未执行迁移, 返回本次应用的版本号列表."""
    versions = discover_migrations(schema_dir)
    store.ensure_migrations_table()
    applied = store.list_applied_versions()

    result: list[int] = []
    for version, name, path in versions:
        if version in applied:
            continue
        with open(path, "r", encoding="utf-8") as f:
            sql = f.read()
        try:
            store.execute_script(sql)
            store.record_migration(version, name)
        except Exception as exc:  # noqa: BLE001 - 迁移失败需终止启动
            logger.exception("迁移失败: version=%s name=%s", version, name)
            raise MigrationError(
                f"迁移版本 {version} ({name}) 应用失败: {exc}"
            ) from exc
        logger.info("迁移: 应用 %s (v%04d)", name, version)
        result.append(version)

    if result:
        logger.info("迁移: 本次应用 %d 个版本", len(result))
    else:
        logger.info("迁移: 无需应用, 共 %d 个版本已就绪", len(versions))
    return result


def ensure_migrations_table_sql() -> str:
    """版本表 DDL 供各方言实现使用."""
    return (
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " version INTEGER PRIMARY KEY,"
        " name TEXT NOT NULL,"
        " applied_at TEXT NOT NULL"
        ")"
    )


def current_iso() -> str:
    """当前 ISO 时间 (UTC), 迁移记录用."""
    return to_iso(utc_now())