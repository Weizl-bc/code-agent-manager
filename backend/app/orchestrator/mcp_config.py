"""编排实例的 MCP capability token 与配置文件.

安全约定:
    · 明文 token 只出现在 data/mcp-configs/<instance_id>.json (0600);
    · 库里只存 SHA-256;
    · 每次 (重) 启动轮换 token, 旧 token 立即失效。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets

logger = logging.getLogger(__name__)

MCP_SERVER_NAME = "cam"


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def config_path(config_dir: str, instance_id: str) -> str:
    return os.path.join(config_dir, f"{instance_id}.json")


def write_config(
    config_dir: str,
    instance_id: str,
    *,
    url: str,
    token: str,
) -> str:
    """写入 MCP config JSON, 返回绝对路径."""
    os.makedirs(config_dir, exist_ok=True)
    path = os.path.abspath(config_path(config_dir, instance_id))
    payload = {
        "mcpServers": {
            MCP_SERVER_NAME: {
                "type": "http",
                "url": url,
                "headers": {"Authorization": f"Bearer {token}"},
            }
        }
    }
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    _harden_permissions(path)
    return path


def remove_config(config_dir: str, instance_id: str) -> None:
    path = config_path(config_dir, instance_id)
    try:
        os.remove(path)
    except FileNotFoundError:
        return
    except OSError:
        logger.warning("failed to remove MCP config: %s", path, exc_info=True)


def _harden_permissions(path: str) -> None:
    """尽力收紧权限; Windows ACL 不做强保证 (本地部署)."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        logger.debug("chmod MCP config failed: %s", path, exc_info=True)


def client_tool_names() -> list[str]:
    """放行给编排实例的 MCP 工具全名 (--allowedTools)."""
    return [
        f"mcp__{MCP_SERVER_NAME}__{name}"
        for name in (
            "get_requirement",
            "list_children",
            "send_task",
            "watch_children",
            "get_child_output",
            "update_child_task",
            "update_plan",
            "finish_requirement",
        )
    ]
