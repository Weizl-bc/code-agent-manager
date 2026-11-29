"""服务层 — stdout NDJSON 读取器.

每个实例一个 ``StreamReader`` daemon 线程: 从 ``proc.stdout`` 逐行读取,
经 ``parse_stream_line`` 解析后放入有界队列, 供 dispatcher 按序消费。
EOF / 进程崩溃 / 显式 stop 时置停止标记, 不做任何状态副作用
(状态统一由 dispatcher 写 GlobalInstanceState)。
"""

from __future__ import annotations

import logging
import queue
import threading
from typing import Any

from ..models.ndjson_messages import StreamMessage, parse_stream_line
from ..utils.threading_utils import is_daemon_alive, make_stop_event, start_daemon

logger = logging.getLogger(__name__)


class ReaderStopped(Exception):
    """Reader thread 已停止 (EOF / 崩溃 / 显式 stop), 无更多消息可取."""


class StreamReader:
    """读取单个 Claude CLI 进程 stdout 的有界消息队列."""

    def __init__(
        self,
        instance_id: str,
        proc: Any,
        *,
        maxsize: int = 1000,
    ) -> None:
        self._instance_id = instance_id
        self._proc = proc
        self._messages: queue.Queue[StreamMessage] = queue.Queue(maxsize=maxsize)
        self._stop_event = make_stop_event()
        self._thread: threading.Thread | None = None
        self._eof_seen = False

    # ------------------------------------------------------------ 控制

    def start(self) -> "StreamReader":
        """启动读取线程 (幂等)."""
        if not is_daemon_alive(self._thread):
            self._thread = start_daemon(
                name=f"cam-reader-{self._instance_id[:8]}",
                target=self._run,
            )
        return self

    def stop(self) -> None:
        """请求停止: 置标记; 若 stdout 未关闭则把它关掉以解除阻塞读."""
        self._stop_event.set()
        stdout = getattr(self._proc, "stdout", None)
        if stdout is not None:
            try:
                stdout.close()
            except Exception:
                logger.debug("close stdout failed", exc_info=True)

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    @property
    def is_alive(self) -> bool:
        return is_daemon_alive(self._thread)

    @property
    def stopped(self) -> bool:
        return self._stop_event.is_set()

    # ------------------------------------------------------------ 消费侧

    def get(self, timeout: float | None = None) -> StreamMessage:
        """取下一条消息; 超时抛 queue.Empty; 停止且队列空时抛 ReaderStopped."""
        try:
            message = self._messages.get(timeout=timeout)
        except queue.Empty:
            if self._stop_event.is_set():
                raise ReaderStopped(f"reader stopped for instance {self._instance_id}")
            raise
        if message is None:
            raise ReaderStopped(f"reader stopped for instance {self._instance_id}")
        return message

    def peek_stopped(self) -> bool:
        """停止且队列已清空 (dispatcher 退出循环的判断)."""
        return self._stop_event.is_set() and self._messages.empty()

    # ------------------------------------------------------------ 线程主循环

    def _run(self) -> None:
        stdout = getattr(self._proc, "stdout", None)
        if stdout is None:
            self._eof_seen = True
            self._stop_event.set()
            return
        try:
            for raw_line in stdout:
                if self._stop_event.is_set():
                    break
                line = raw_line.rstrip("\n")
                if not line.strip():
                    continue
                message = parse_stream_line(line)
                if message is None:
                    logger.warning("无法解析 stdout 行, 已跳过: instance=%s line=%r", self._instance_id, line)
                    continue
                # put 阻塞等待队列腾出空间; stop 后不再投递后续消息
                self._messages.put(message)
        except (ValueError, OSError):
            # stdout 被关闭 (terminate / stop) — 正常结束, 不记错误
            pass
        except Exception:
            logger.exception("reader thread error: instance=%s", self._instance_id)
        finally:
            self._eof_seen = True
            self._stop_event.set()