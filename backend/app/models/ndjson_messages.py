"""NDJSON 消息模型 — stdout 消息的轻量投影 + stdin 载荷构建.

协议细节见 docs/ndjson-protocol.md。本模块只做两件事:
    1. parse_stream_line: 把 stdout 一行解析成 StreamMessage (原始字典投影);
    2. build_*: 按协议要求生成发往 stdin 的载荷 (user / control_response / control_request)。

返回值统一为 dict / dataclass, 上层 (reader/writer/dispatcher) 组装逻辑。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..utils.json_utils import loads_line
from .states import ControlRequestSubtype

# control_response 的行为值
BEHAVIOR_ALLOW = "allow"
BEHAVIOR_DENY = "deny"


@dataclass
class StreamMessage:
    """一条解析后的 stdout NDJSON 消息 (原始字段投影, 不深解析)."""

    msg_type: str
    subtype: str | None
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def content(self) -> Any:
        """message.content — assistant / user(tool_result) 的正文."""
        return (self.data.get("message") or {}).get("content")

    def to_dict(self) -> dict[str, Any]:
        return dict(self.data)


def parse_stream_line(line: str) -> StreamMessage | None:
    """解析一行 stdout 文本; 非法/非对象行返回 None."""
    raw = loads_line(line)
    if not isinstance(raw, dict):
        return None
    msg_type = str(raw.get("type", ""))
    subtype = raw.get("subtype")
    if subtype is None and msg_type == "control_request":
        # control_request 的 subtype 嵌在 request 内 (协议见 ndjson-protocol.md)
        request = raw.get("request")
        subtype = (request or {}).get("subtype")
    if subtype is None and msg_type == "control_response":
        # CLI 的裁决嵌在 response 内层: response.subtype 是 success / error
        # (request_id 同层, 由调用方从 data 中取)。不提升则上层无法按 subtype 分支。
        response = raw.get("response")
        subtype = (response or {}).get("subtype")
    return StreamMessage(
        msg_type=msg_type,
        subtype=subtype,
        data=raw,
    )


def build_user_message(
    content: str,
    *,
    images: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """构建发往 stdin 的 user 消息 (一轮对话的起始).

    images 每项含 ``data`` (纯 base64, 不带 data: 前缀) 与 ``media_type`` (如 image/png).
    """

    content_blocks: list[dict[str, Any]] = []
    if content.strip():
        content_blocks.append({"type": "text", "text": content})
    for img in images or ():
        content_blocks.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": img["media_type"],
                    "data": img["data"],
                },
            }
        )
    if not content_blocks:
        content_blocks.append({"type": "text", "text": ""})
    return {
        "type": "user",
        "message": {"role": "user", "content": content_blocks},
    }


def build_control_response(
    request_id: str,
    *,
    behavior: str,
    updated_input: dict[str, Any] | None = None,
    message: str | None = None,
) -> dict[str, Any]:
    """构建审批回复载荷.

    allow 必须带 updated_input (回显或修改后的工具入参), deny 必须带 message,
    这是协议的硬约束 (见 ndjson-protocol.md 常见陷阱 3/4)。
    """
    if behavior == BEHAVIOR_ALLOW:
        response: dict[str, Any] = {"behavior": BEHAVIOR_ALLOW, "updatedInput": updated_input or {}}
    elif behavior == BEHAVIOR_DENY:
        response = {"behavior": BEHAVIOR_DENY, "message": message or ""}
    else:
        raise ValueError(f"非法审批行为: {behavior}")
    return {
        "type": "control_response",
        "response": {"subtype": "success", "request_id": request_id, "response": response},
    }


def build_control_request(
    request_id: str, subtype: str, mode: str | None = None, *, model: str | None = None
) -> dict[str, Any]:
    """构建主动 control_request (如 set_permission_mode / set_model).

    mode 与 model 只写入实际提供的那个: set_model 的实测载荷是
    ``{"subtype": "set_model", "model": ...}``, 不带 mode。
    """
    payload: dict[str, Any] = {"subtype": subtype}
    if mode is not None:
        payload["mode"] = mode
    if model is not None:
        payload["model"] = model
    return {
        "type": "control_request",
        "request_id": request_id,
        "request": payload,
    }


def build_set_model_request(request_id: str, model: str) -> dict[str, Any]:
    """构建 set_model 控制请求 —— 唯一硬编码该信封的地方.

    信封形状已在 CLI v2.1.278 上实测确认 (control_request + request.subtype=set_model
    + request.model, 见 docs 中的 PoC 记录), 协议若变动只需改本函数。
    """
    if not isinstance(model, str) or not model.strip():
        raise ValueError("set_model 要求非空字符串模型名")
    return build_control_request(
        request_id, ControlRequestSubtype.SET_MODEL.value, model=model
    )


CONTEXT_DETAIL_LEVELS = ("summary", "full")


def build_interrupt_request(request_id: str) -> dict[str, Any]:
    """构建 interrupt 控制请求 —— 中止当前对话轮次 (实测 CLI v2.1.303).

    回执形如 ``{"response":{"subtype":"success","request_id":...,"response":
    {"still_queued":[]}}}``, 随后 CLI 以 ``result/error_during_execution`` 结束该轮。
    不影响会话本身, 后续 user 消息仍可正常开启新一轮。
    """
    return build_control_request(
        request_id, ControlRequestSubtype.INTERRUPT.value
    )


def build_get_context_usage_request(
    request_id: str, detail: str = "summary"
) -> dict[str, Any]:
    """构建 get_context_usage 控制请求 (实测 CLI v2.1.303).

    回执是 ``control_response.response.response`` 里的用量对象; ``detail=full``
    会额外带上 memoryFiles / skills / messageBreakdown 等明细。
    """
    if detail not in CONTEXT_DETAIL_LEVELS:
        raise ValueError(f"detail 只能是 {'/'.join(CONTEXT_DETAIL_LEVELS)}: {detail!r}")
    return {
        "type": "control_request",
        "request_id": request_id,
        "request": {
            "subtype": ControlRequestSubtype.GET_CONTEXT_USAGE.value,
            "detail": detail,
        },
    }


def user_text_blocks(
    content: str,
    *,
    images: list[dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """本地侧发送的 user 消息对应的事件 blocks (含图片)."""
    blocks: list[dict[str, Any]] = []
    if content.strip():
        blocks.append({"type": "text", "text": content})
    for img in images or ():
        blocks.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": img["media_type"],
                    "data": img["data"],
                },
            }
        )
    if not blocks:
        blocks.append({"type": "text", "text": ""})
    return blocks