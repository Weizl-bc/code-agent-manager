"""全局状态定义 — 所有 Claude CLI 实例的状态词汇表 (单一事实来源).

本模块定义全部 4+1 个状态维度对应的枚举:
    ① 生命周期   InstanceStatus        (进程级, 从 instance_status 再导出)
    ② 对话轮次   TurnActivity          (turn 级, 由 stdout NDJSON 推导)
    ③ 权限模式   PermissionMode        (启动固定 + 运行中可切)
    ④ 轮次结果   ResultSubtype         (result 消息 subtype)
    + 协议消息   MessageType / ControlRequestSubtype / ControlResponseSubtype

任何模块新增/消费状态值时, 只准引用这里, 不得各自硬编码字符串。
"""

from __future__ import annotations

from enum import Enum

from .instance_status import InstanceStatus


class TurnActivity(str, Enum):
    """Turn-level activity of a conversation round."""

    IDLE = "idle"
    THINKING = "thinking"
    EXECUTING = "executing"
    WAITING_APPROVAL = "waiting_approval"


class PermissionMode(str, Enum):
    """Permission mode of a Claude CLI session."""

    PLAN = "plan"
    DEFAULT = "default"
    AUTO = "auto"
    ACCEPT_EDITS = "acceptEdits"
    BYPASS = "bypass"


class ResultSubtype(str, Enum):
    """Result message subtype — how a conversation turn ended."""

    SUCCESS = "success"
    ERROR = "error"
    ERROR_MAX_TURNS = "error_max_turns"
    ERROR_DURING_EXECUTION = "error_during_execution"


class MessageType(str, Enum):
    """NDJSON message types on the stdout stream (and stdin requests)."""

    SYSTEM = "system"
    ASSISTANT = "assistant"
    USER = "user"
    CONTROL_REQUEST = "control_request"
    CONTROL_RESPONSE = "control_response"
    RESULT = "result"
    STREAM_EVENT = "stream_event"


class ControlRequestSubtype(str, Enum):
    """Subtypes of control_request messages."""

    CAN_USE_TOOL = "can_use_tool"
    SET_PERMISSION_MODE = "set_permission_mode"
    SET_MODEL = "set_model"
    GET_CONTEXT_USAGE = "get_context_usage"
    INTERRUPT = "interrupt"


class ControlResponseSubtype(str, Enum):
    """Subtypes of control_response 的 response 体 — CLI 对控制请求的裁决.

    与 ResultSubtype 取值巧合同名但语义无关: 这里描述"控制请求被接受还是被拒绝",
    而非一轮对话的结束方式. 形状 (实测 v2.1.278):
        接受 → {"type":"control_response","response":{"subtype":"success",
                "request_id":...,"response":{"subtype":"set_model"}}}
        拒绝 → {"type":"control_response","response":{"subtype":"error",
                "request_id":...,"error_type":"invalid_request","message":...}}
    """

    SUCCESS = "success"
    ERROR = "error"


class ModelSwitchStatus(str, Enum):
    """会话内模型切换请求的落账结果 (PATCH /api/instances/{id}/model 响应).

    APPLIED — CLI 已确认, Instance.model 已写入;
    PENDING — 超时未见裁决, 未落账, 但登记保留 (迟到的裁决仍会生效).
    """

    APPLIED = "applied"
    PENDING = "pending"


__all__ = [
    "InstanceStatus",
    "TurnActivity",
    "PermissionMode",
    "ResultSubtype",
    "MessageType",
    "ControlRequestSubtype",
    "ControlResponseSubtype",
    "ModelSwitchStatus",
]