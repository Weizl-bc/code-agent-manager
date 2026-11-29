"""Global application configuration."""

from __future__ import annotations

import os

from .dotenv import load_default_dotenv

# 优先加载 .env (env > .env > 默认值), 使下方常量始终反映配置文件
load_default_dotenv()


class AppConfig:
    """Application-wide configuration constants."""

    # API server
    HOST = os.environ.get("CAM_HOST", "0.0.0.0")
    PORT = int(os.environ.get("CAM_PORT", "8000"))

    # Database
    # 数据源类型: sqlite | pgsql (自动从 .env 或环境变量 CAM_DB_TYPE 读取)
    DB_TYPE = os.environ.get("CAM_DB_TYPE", "sqlite").strip().lower()
    if DB_TYPE not in ("sqlite", "pgsql"):
        raise ValueError(
            f"CAM_DB_TYPE 必须为 'sqlite' 或 'pgsql', 当前: {DB_TYPE!r}"
        )

    # 运行时产物目录 (DB / 渲染出的实例插件目录), 默认落在项目根 data/
    DATA_DIR = os.environ.get(
        "CAM_DATA_DIR",
        os.path.join(os.path.dirname(os.path.dirname(__file__)), "..", "data"),
    )

    DB_PATH = os.environ.get(
        "CAM_DB_PATH",
        os.path.join(DATA_DIR, "cam.db"),
    )

    # PostgreSQL 连接 (DB_TYPE == "pgsql" 时生效; CAM_PG_DSN 优先于各单项)
    PG_DSN = os.environ.get("CAM_PG_DSN", "").strip()
    PG_HOST = os.environ.get("CAM_PG_HOST", "127.0.0.1").strip()
    PG_PORT = int(os.environ.get("CAM_PG_PORT", "5432"))
    PG_DB = os.environ.get("CAM_PG_DB", "code_agent_manager").strip()
    PG_USER = os.environ.get("CAM_PG_USER", "postgres").strip()
    PG_PASSWORD = os.environ.get("CAM_PG_PASSWORD", "")

    @classmethod
    def pg_conninfo(cls) -> dict[str, object]:
        """组装 psycopg.connect 用连接参数 (PG_DSN 存在时直接返回 dsn)."""
        if cls.PG_DSN:
            return {"conninfo": cls.PG_DSN}
        return {
            "host": cls.PG_HOST,
            "port": cls.PG_PORT,
            "dbname": cls.PG_DB,
            "user": cls.PG_USER,
            "password": cls.PG_PASSWORD,
        }

    # Instance defaults
    DEFAULT_PERMISSION_MODE = os.environ.get("CAM_DEFAULT_PERMISSION_MODE", "default")
    HEALTH_CHECK_INTERVAL = int(os.environ.get("CAM_HEALTH_CHECK_INTERVAL", "30"))

    # Approval
    APPROVAL_TIMEOUT_SECONDS = int(os.environ.get("CAM_APPROVAL_TIMEOUT", "60"))

    # Logging
    LOG_DIR = os.environ.get(
        "CAM_LOG_DIR",
        os.path.join(os.path.dirname(os.path.dirname(__file__)), "..", "logs"),
    )
    LOG_LEVEL = os.environ.get("CAM_LOG_LEVEL", "INFO")

    # 服务端状态配置 (模型清单等), 默认落在项目根 config/ 目录
    CONFIG_DIR = os.environ.get(
        "CAM_CONFIG_DIR",
        os.path.join(os.path.dirname(os.path.dirname(__file__)), "..", "config"),
    )

    # 实例插件目录的根 (渲染 skill 挂载的产物)
    # 注意: 这里的字面量含 "..", 渲染器构造时会自行规范化 (斜杠令牌要求规范化路径)
    PLUGIN_DIR = os.environ.get(
        "CAM_PLUGIN_DIR",
        os.path.join(DATA_DIR, "plugin-dirs"),
    )

    # git 克隆工作区根 (从 git URL 创建实例时, 代码克隆到 <REPOS_DIR>/<repo>-<shortid>)
    # 与 plugin-dirs 同落 data/, 重启不丢, 实例整生命周期 cwd 都指向它
    REPOS_DIR = os.environ.get(
        "CAM_REPOS_DIR",
        os.path.join(DATA_DIR, "repos"),
    )

    # 编排实例的 MCP capability 配置文件目录 (每个编排实例一个 JSON, 含明文 token)
    MCP_CONFIG_DIR = os.environ.get(
        "CAM_MCP_CONFIG_DIR",
        os.path.join(DATA_DIR, "mcp-configs"),
    )

    # 编排控制面的完整 URL (写进 MCP config; 子进程在本机, 固定回环地址)
    ORCHESTRATOR_MCP_URL = os.environ.get(
        "CAM_ORCHESTRATOR_MCP_URL",
        f"http://127.0.0.1:{PORT}/mcp/orchestrator",
    )