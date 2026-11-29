"""零依赖 .env 加载器.

加载优先级: 真实环境变量 (os.environ) > .env 文件值 > 代码默认值。
本模块只做"补缺"——用 setdefault 写入, 进程原有环境变量不被覆写。
"""

from __future__ import annotations

import os


def load_dotenv(path: str) -> None:
    """把 path 指向的 .env 文件中尚未设置的键写入 os.environ."""
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            key, _, value = s.partition("=")
            key = key.strip()
            value = value.strip().strip("'\"").strip()
            if key:
                os.environ.setdefault(key, value)


def _default_dotenv_candidates() -> list[str]:
    """候选 .env 路径: backend/.env → 仓库根/.env → cwd/.env."""
    backend_dir = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))  # backend/
    repo_root = os.path.dirname(backend_dir)
    return [
        os.path.join(backend_dir, ".env"),
        os.path.join(repo_root, ".env"),
        os.path.join(os.getcwd(), ".env"),
    ]


def load_default_dotenv() -> None:
    """依次加载候选 .env (去重), 已存在的键保持不变."""
    seen: set[str] = set()
    for path in _default_dotenv_candidates():
        if path in seen:
            continue
        seen.add(path)
        load_dotenv(path)