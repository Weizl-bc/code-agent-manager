"""线程工具 — 统一创建 daemon 线程与停止标记.

服务层每实例 reader/dispatcher 线程都从这里创建, 保证线程命名与 daemon 行为一致。
"""

from __future__ import annotations

import threading
from typing import Any, Callable


def start_daemon(
    name: str,
    target: Callable,
    args: tuple = (),
    kwargs: dict[str, Any] | None = None,
) -> threading.Thread:
    """创建并启动一个 daemon 线程.

    Args:
        name: 线程名 (建议带实例 id, 便于日志定位).
        target: 线程入口函数.
        args: 传给 target 的位置参数.
        kwargs: 传给 target 的关键字参数.
    """
    thread = threading.Thread(
        target=target, args=args, kwargs=kwargs or {}, name=name, daemon=True
    )
    thread.start()
    return thread


def make_stop_event() -> threading.Event:
    """创建线程停止标记."""
    return threading.Event()


def is_daemon_alive(thread: threading.Thread | None) -> bool:
    """判断线程是否仍在运行."""
    return thread is not None and thread.is_alive()