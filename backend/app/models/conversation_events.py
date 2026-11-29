"""归一化对话事件 — 写入 EventLog 的可序列化载体.

每个实例有一个全局递增 seq; 事件记录原始消息投影 (data), 供 /events 增量拉取
与 /messages (消息类事件视图) 复用。data 的结构由写入方 (dispatcher/communicator)
约定, 本模块只负责承载与序列化。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# 视作"对话消息"的事件类型: /messages 只返回这些
MESSAGE_EVENT_TYPES = frozenset({"assistant", "user"})


@dataclass(frozen=True)
class ConversationEvent:
    """一条已分配 seq 的对话事件记录."""

    seq: int
    type: str
    subtype: str | None
    created_at: str
    data: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        """序列化为扁平 dict (data 展开到顶层, 便于 /events 透传)."""
        return {
            "seq": self.seq,
            "type": self.type,
            "subtype": self.subtype,
            "created_at": self.created_at,
            **self.data,
        }


def is_message_event(event_type: str) -> bool:
    """该事件类型是否属于可对话内容消息."""
    return event_type in MESSAGE_EVENT_TYPES