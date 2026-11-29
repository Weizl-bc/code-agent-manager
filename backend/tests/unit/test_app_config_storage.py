"""AppConfig 配置解析 + Store 工厂选型 + 迁移引擎测试.

AppConfig 在模块导入时读取环境变量, 因此测试通过 monkeypatch 环境后
reload 模块再断言, 结束后恢复默认环境。
"""

from __future__ import annotations

import importlib
import pytest


def _clear_storage_env(monkeypatch) -> None:
    """把存储配置还原到"什么都没配"的纯净态。

    两层防线: 清掉进程环境里的存储键; 同时屏蔽 app_config 导入时的
    load_default_dotenv() —— 开发者本地 .env 可能已经把 CAM_DB_TYPE 设成
    pgsql, 光 delenv 挡不住它在 reload 时重新注入 (优先级 env > .env > 默认值,
    .env 只在 env 缺席时生效, 而这里正是缺席态)。
    """

    import app.config.dotenv as dotenv_mod

    monkeypatch.setattr(dotenv_mod, "load_default_dotenv", lambda: None)
    for key in (
        "CAM_DB_TYPE", "CAM_DB_PATH", "CAM_PG_DSN", "CAM_PG_HOST", "CAM_PG_PORT",
        "CAM_PG_DB", "CAM_PG_USER", "CAM_PG_PASSWORD", "CAM_PG_SSLMODE",
    ):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def app_config_module(monkeypatch):
    import app.config.app_config as mod

    _clear_storage_env(monkeypatch)
    importlib.reload(mod)
    yield mod
    # 恢复默认环境变量语义
    importlib.reload(mod)


# ---------------------------------------------------------------- AppConfig

def test_defaults_are_sqlite(app_config_module):
    assert app_config_module.AppConfig.DB_TYPE == "sqlite"


def test_db_type_from_env(monkeypatch, app_config_module):
    monkeypatch.setenv("CAM_DB_TYPE", "pgsql")
    importlib.reload(app_config_module)
    assert app_config_module.AppConfig.DB_TYPE == "pgsql"

    monkeypatch.setenv("CAM_DB_TYPE", "sqlite")
    importlib.reload(app_config_module)
    assert app_config_module.AppConfig.DB_TYPE == "sqlite"


def test_invalid_db_type_raises(monkeypatch):
    import app.config.app_config as mod

    _clear_storage_env(monkeypatch)
    monkeypatch.setenv("CAM_DB_TYPE", "oracle")
    with pytest.raises(ValueError):
        importlib.reload(mod)
    # 清理后 reload 回默认
    _clear_storage_env(monkeypatch)
    importlib.reload(mod)
    assert mod.AppConfig.DB_TYPE == "sqlite"


def test_pg_conninfo_dsn_preferred(monkeypatch, app_config_module):
    monkeypatch.setenv("CAM_PG_DSN", "postgresql://u:p@h/db")
    importlib.reload(app_config_module)
    conn = app_config_module.AppConfig.pg_conninfo()
    assert conn == {"conninfo": "postgresql://u:p@h/db"}


def test_pg_conninfo_composed(monkeypatch, app_config_module):
    monkeypatch.delenv("CAM_PG_DSN", raising=False)
    monkeypatch.setenv("CAM_PG_HOST", "db.internal")
    monkeypatch.setenv("CAM_PG_PORT", "5433")
    monkeypatch.setenv("CAM_PG_DB", "cam_test")
    importlib.reload(app_config_module)
    conn = app_config_module.AppConfig.pg_conninfo()
    assert conn["host"] == "db.internal"
    assert conn["port"] == 5433
    assert conn["dbname"] == "cam_test"


# ---------------------------------------------------------------- factory

def test_create_storage_sqlite(tmp_path):
    from app.storage.base import create_storage

    store = create_storage("sqlite", db_path=str(tmp_path / "f.db"))
    assert store.dialect == "sqlite"
    store.connect()
    assert store.ping()
    store.close()
    assert (tmp_path / "f.db").exists()


def test_create_storage_case_insensitive(tmp_path):
    from app.storage.base import create_storage

    store = create_storage("SQLite", db_path=str(tmp_path / "c.db"))
    assert store.dialect == "sqlite"
    store.close()


def test_create_storage_invalid_type():
    from app.storage.base import create_storage

    with pytest.raises(ValueError):
        create_storage("mysql")


# ---------------------------------------------------------------- migration

def test_initial_migration_applies_once(sqlite_store):
    # fixture 已 execute migrate(); 幂等重复执行返回空
    from app.storage.base import schema_dir_for
    from app.storage.migration import discover_migrations

    applied = sqlite_store.migrate()
    assert applied == []
    versions = sqlite_store.list_applied_versions()
    # 断言"全部已登记"而非具体数字, 后续新增 000N 迁移不必改这里
    expected = {v for v, _, _ in discover_migrations(schema_dir_for("sqlite"))}
    assert versions == expected
    tables = {
        r[0]
        for r in sqlite_store._execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    assert "schema_migrations" in tables


def test_migration_is_idempotent_fresh(tmp_path):
    from app.storage.base import create_storage, schema_dir_for
    from app.storage.migration import discover_migrations

    schema_dir = schema_dir_for("sqlite")
    store = create_storage("sqlite", db_path=str(tmp_path / "m.db"))
    store.connect()
    tables = {r[0] for r in store._execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()}
    assert "schema_migrations" not in tables
    applied = store.migrate(schema_dir)
    assert applied == [v for v, _, _ in discover_migrations(schema_dir)]
    applied_again = store.migrate(schema_dir)
    assert applied_again == []
    store.close()


def test_discover_skips_non_sql(tmp_path):
    from app.storage.migration import discover_migrations

    (tmp_path / "0001_init.sql").write_text("--", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("skip me", encoding="utf-8")
    (tmp_path / "0002_second.sql").write_text("--", encoding="utf-8")
    migrations = discover_migrations(str(tmp_path))
    assert [v for v, _, _ in migrations] == [1, 2]


def test_main_builds_sqlite_store(monkeypatch, tmp_path, app_config_module):
    """main._create_store 按配置构造并初始化 sqlite store."""
    import app.main as main
    from app.storage.sqlite_store import SQLiteStore

    monkeypatch.setenv("CAM_DB_PATH", str(tmp_path / "cam.db"))
    reloaded = importlib.reload(app_config_module)
    monkeypatch.setattr(main, "AppConfig", reloaded.AppConfig)

    store = main._create_store()
    assert isinstance(store, SQLiteStore)
    assert store.dialect == "sqlite"
    store.close()
    assert (tmp_path / "cam.db").exists()