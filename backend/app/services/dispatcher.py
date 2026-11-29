"""服务层 — NDJSON 消息分发器.

每实例单线程消费 reader 队列中的 ``StreamMessage``, 按协议路由副作用
(所有写入都走 GlobalInstanceState, 保证单一写入口):

    system/init            → 会话信息 (session_id/model) 落实例元数据
                             (CLI 可能因模型 fallback 重发多条 init, 只取第一条)
    system/task_*          → 子 agent 任务事件 → 全局任务视图 (tasks) 增量更新
    assistant / user       → 对话消息事件 (blocks 归一化);
                             user 顶层 tool_use_result → 任务终态兜底
    control_request        → can_use_tool → approval_queue 审批协调;
                             set_permission_mode → 落实例权限模式
    result                 → 轮次结果落账 (含 subagent_stats), 实例回到 idle
    system/thinking_tokens → 忽略 (噪音)
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from ..models.ndjson_messages import StreamMessage
from ..models.states import MessageType
from ..models.compaction import (
    compaction_summary_text,
    is_compact_summary,
    repeats_compact_summary,
    status_view,
)
from ..models.task_events import (
    TASK_SUBTYPES,
    is_terminal,
    task_fields_from_notification,
    task_fields_from_progress,
    task_fields_from_started,
    task_fields_from_tool_result,
    task_fields_from_updated,
)
from ..utils.content_utils import normalize_content_blocks, normalize_usage
from ..utils.time_utils import to_iso, utc_now
from ..core.global_state import GlobalInstanceState

logger = logging.getLogger(__name__)


class MessageDispatcher:
    """把单条 NDJSON 消息映射到全局状态的副作用."""

    # 权限模式的合法取值 (stdout set_permission_mode 协议值, 映射到 states.PermissionMode.value)
    _PERMISSION_MODES = frozenset({"plan", "default", "auto", "acceptEdits", "bypass"})

    # init 载荷里透传给前端/UI 的会话信息字段 (apiKeySource 等敏感字段不投影)
    _INIT_PASSTHROUGH_FIELDS = ("session_id", "model", "permissionMode", "cwd", "tools", "slash_commands", "agents", "skills")

    def __init__(
        self,
        instance_id: str,
        state: GlobalInstanceState,
        approval_queue: Any,
        model_switch: Any = None,
        context_usage: Any = None,
        on_turn_end: Callable[[], None] | None = None,
    ) -> None:
        self._instance_id = instance_id
        self._state = state
        self._approvals = approval_queue
        self._model_switch = model_switch   # 可选: 没有它 control_response 分支只记日志
        self._context_usage = context_usage
        self._on_turn_end = on_turn_end
        self._session_initialized = False

    # ------------------------------------------------------------ 入口

    def handle(self, message: StreamMessage) -> None:
        """处理一条消息 (幂等 + 无阻塞)."""
        kind = message.msg_type
        subtype = message.subtype
        data = message.data

        if kind == MessageType.SYSTEM.value:
            self._handle_system(subtype, data)
        elif kind == MessageType.ASSISTANT.value:
            self._handle_content_message(MessageType.ASSISTANT.value, message.content, data)
        elif kind == MessageType.USER.value:
            self._handle_content_message(MessageType.USER.value, message.content, data)
        elif kind == MessageType.CONTROL_REQUEST.value:
            self._handle_control_request(subtype, data)
        elif kind == MessageType.CONTROL_RESPONSE.value:
            self._handle_control_response(subtype, data)
        elif kind == MessageType.RESULT.value:
            self._handle_result(data)
        else:
            logger.debug("忽略未知消息类型: instance=%s type=%r", self._instance_id, kind)

    # ------------------------------------------------------------ system

    def _handle_system(self, subtype: str | None, data: dict[str, Any]) -> None:
        if subtype == "init":
            self._handle_init(data)
        elif subtype in TASK_SUBTYPES:
            self._handle_task_event(subtype, data)
        elif subtype == "compact_boundary":
            self._handle_compact_boundary(data)
        elif subtype == "status":
            self._handle_status(data)
        else:
            return  # thinking_tokens 等噪音直接忽略

    # ------------------------------------------------------ context compaction

    def _handle_status(self, data: dict[str, Any]) -> None:
        """system/status: compacting 是开始信号 (约 30s 复报), 结束信号带 compact_result.

        requesting 等其它 status 与压缩无关, 忽略; compacting 心跳由 state 幂等去重。
        """
        status = data.get("status")
        result = data.get("compact_result")
        if status == "compacting":
            self._state.begin_compaction(self._instance_id)
            return
        if result not in ("success", "failed"):
            return
        self._state.finish_compaction(
            self._instance_id,
            result=result,
            error=data.get("compact_error"),
            data=status_view(data),
        )

    def _handle_compact_boundary(self, data: dict[str, Any]) -> None:
        """compact_boundary 携带完整压缩元数据 (tokens/耗时/trigger 等)."""
        self._state.apply_compaction_boundary(self._instance_id, data)
        self._append(MessageType.SYSTEM.value, "compact_boundary", data)

    def _handle_init(self, data: dict[str, Any]) -> None:
        session_id = data.get("session_id")
        model = data.get("model")
        # 模型切换佐证: CLI 切换成功后重发的 init 带解析后的具体模型名,
        # 只在 success 裁决后的窄窗口内生效 (见 ModelSwitchCoordinator.confirm_from_init)。
        if self._model_switch is not None:
            self._model_switch.confirm_from_init(model)
        if not self._session_initialized:
            # 第一条 init 有效: 会话信息落实例, 记录事件
            self._session_initialized = True
            if session_id or model:
                self._state.set_session_info(self._instance_id, session_id=session_id, model=model)
            # init 实报的 skill 清单是挂载对照的"事实"一侧。只在载荷里真有 skills 键时落账:
            # 缺键 = 这个 CLI 版本不上报, 落成 [] 会让对照把挂载全判成"没生效" (见
            # RuntimeState.session_skills 的 None/[] 之分)。
            if isinstance(data.get("skills"), list):
                self._state.set_session_skills(self._instance_id, data["skills"])
            self._append(MessageType.SYSTEM.value, "init", self._init_projection(data))
        else:
            # 模型 fallback 重发 init: 只记录事件, 不覆盖会话信息
            self._append(
                MessageType.SYSTEM.value, "init",
                {**self._init_projection(data), "repeated": True},
            )

    # ------------------------------------------------------------ task events

    def _handle_task_event(self, subtype: str, data: dict[str, Any]) -> None:
        """task_* 事件 → 全局任务视图 (tasks dict) 增量 upsert, 并保留原始事件."""
        task_id = data.get("task_id")
        if not task_id:
            logger.warning("task 事件缺少 task_id: instance=%s subtype=%s", self._instance_id, subtype)
            return
        if subtype == "task_started":
            fields: dict[str, Any] = {**task_fields_from_started(data), "started_at": to_iso(utc_now())}
        elif subtype == "task_progress":
            fields = task_fields_from_progress(data)
        elif subtype == "task_updated":
            fields = task_fields_from_updated(data)
        else:  # task_notification
            fields = {**task_fields_from_notification(data), "completed_at": to_iso(utc_now())}
        self._state.upsert_task(self._instance_id, task_id, **fields)
        self._append(MessageType.SYSTEM.value, subtype, data)

    @classmethod
    def _init_projection(cls, data: dict[str, Any]) -> dict[str, Any]:
        """从 init 载荷投影出前端可读的会话信息 (缺省字段不保留)."""
        return {k: data[k] for k in cls._INIT_PASSTHROUGH_FIELDS if k in data}

    # ----------------------------------------------------------- messages

    def _handle_content_message(self, msg_type: str, content: Any, data: dict[str, Any] | None = None) -> None:
        # Agent 工具回执 (user 消息顶层 tool_use_result) → 任务终态兜底更新
        tool_result = (data or {}).get("tool_use_result")
        if isinstance(tool_result, dict):
            self._handle_tool_result_fallback(tool_result, (data.get("message") or {}))
        # assistant 帧携带 token 用量 → 记录最近一次 (供前端用量条渲染)
        if msg_type == MessageType.ASSISTANT.value:
            usage = _extract_usage(data)
            if usage is not None:
                self._state.record_usage(self._instance_id, normalize_usage(usage))
        blocks = normalize_content_blocks(content)
        summary = msg_type == MessageType.USER.value and is_compact_summary(data)
        event_data: dict[str, Any] = {"blocks": blocks}
        if summary:
            # 摘要正文仍是普通 user 消息, 但前端需要区分 (折叠展示, 不切轮次)
            event_data["is_compact_summary"] = True
            if repeats_compact_summary(data):
                event_data["repeats_compact_summary"] = True
        seq = self._append(msg_type, None, event_data)
        if summary:
            self._state.attach_compaction_summary(
                self._instance_id,
                summary=compaction_summary_text(content),
                summary_seq=seq,
                repeats=repeats_compact_summary(data),
                data=data,
            )

    def _handle_tool_result_fallback(self, result: dict[str, Any], message: Any) -> None:
        """local_agent 任务结束后若无 task_notification, 用 tool_use_result 兜底标记终态.

        关联键优先 agentId (即 task_id), 次选 content 块里的 tool_use_id;
        记录已存在则覆盖终态与聚合用量, 不存在则按 agentId 建档.
        """
        agent_id = str(result.get("agentId") or "")
        tool_use_id = ""
        if isinstance(message, dict):
            for block in message.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    tool_use_id = str(block.get("tool_use_id") or "")
                    break
        key = agent_id or tool_use_id
        if not key:
            return
        fields = task_fields_from_tool_result(result)
        self._state.upsert_task(self._instance_id, key, tool_use_id=tool_use_id or None, **fields)
        self._append(MessageType.SYSTEM.value, "task_notification", {"task_id": key, **fields})

    # ------------------------------------------------------ control_request

    def _handle_control_request(self, subtype: str | None, data: dict[str, Any]) -> None:
        if subtype == "can_use_tool":
            self._handle_can_use_tool(data)
        elif subtype == "set_permission_mode":
            self._handle_set_permission_mode(data)
        else:
            logger.warning("未知 control_request.subtype: instance=%s subtype=%r", self._instance_id, subtype)

    def _handle_can_use_tool(self, data: dict[str, Any]) -> None:
        request = data.get("request") or {}
        request_id = data.get("request_id")
        if not request_id:
            logger.error("control_request 缺少 request_id: instance=%s", self._instance_id)
            return
        self._approvals.register(
            request_id=request_id,
            tool_name=request.get("tool_name") or "unknown",
            description=request.get("description") or "",
            input_=request.get("input") or {},
            permission_suggestions=request.get("permission_suggestions") or [],
        )
        self._append(MessageType.CONTROL_REQUEST.value, "can_use_tool", data)

    def _handle_set_permission_mode(self, data: dict[str, Any]) -> None:
        request = data.get("request") or {}
        mode = request.get("mode")
        if mode in self._PERMISSION_MODES:
            self._state.set_permission_mode(self._instance_id, mode)
        self._append(MessageType.CONTROL_REQUEST.value, "set_permission_mode", data)

    # ------------------------------------------------------- control_response

    def _handle_control_response(self, subtype: str | None, data: dict[str, Any]) -> None:
        """CLI 对我们主动 control_request 的裁决 —— set_model / get_context_usage.

        实测帧形状::

            {"type":"control_response","response":{"subtype":"success","request_id":"...",
             "response":{...}}}

        ``request_id`` 在 ``response`` 内层, 而 ``response.subtype`` 已由
        parse_stream_line 提升为 message.subtype (success / error)。set_model 的裁决
        进事件流; get_context_usage 的回执体积大且只服务一次请求, 只回填协调器、
        不写事件流。未命中的裁决 (set_permission_mode 的回执、已超时的迟到者) 只记日志。
        """
        response = data.get("response") or {}
        request_id = response.get("request_id")
        error = response.get("error")
        if isinstance(error, dict):
            error = error.get("message")
        error_message = response.get("message") or (error if isinstance(error, str) else None)

        matched_model = False
        if request_id and self._model_switch is not None:
            matched_model = self._model_switch.resolve(
                request_id,
                subtype,
                error_type=response.get("error_type"),
                message=error_message,
            )
        if matched_model:
            self._append(MessageType.CONTROL_RESPONSE.value, subtype, data)
            return

        matched_context = False
        if request_id and self._context_usage is not None:
            payload = response.get("response")
            matched_context = self._context_usage.resolve(
                request_id,
                subtype,
                payload if isinstance(payload, dict) else None,
                error_type=response.get("error_type"),
                message=error_message,
            )
        if matched_context:
            return

        logger.info(
            "忽略未匹配的 control_response: instance=%s request_id=%r subtype=%r",
            self._instance_id, request_id, subtype,
        )

    # -------------------------------------------------------------- result

    def _handle_result(self, data: dict[str, Any]) -> None:
        self._state.record_result(
            self._instance_id,
            subtype=data.get("subtype") or "success",
            total_cost_usd=data.get("total_cost_usd") or 0.0,
            num_turns=data.get("num_turns") or 0,
            usage=data.get("usage"),
            duration_ms=data.get("duration_ms"),
            duration_api_ms=data.get("duration_api_ms"),
            result=data.get("result"),
        )
        stats = data.get("subagent_stats") or data.get("subagents") or data.get("agent_usage")
        if isinstance(stats, dict):
            self._state.record_subagent_stats(self._instance_id, stats)
        self._append(MessageType.RESULT.value, data.get("subtype"), data)
        # 轮次真正结束后再推进队列 / 唤醒 steer 等待者; 回调自行保证线程安全
        if self._on_turn_end is not None:
            self._on_turn_end()

    # ------------------------------------------------------------ helpers

    def _append(self, msg_type: str, subtype: str | None, data: dict[str, Any]) -> int:
        return self._state.append_event(self._instance_id, msg_type, subtype, data=data)


def _extract_usage(data: dict[str, Any] | None) -> dict[str, Any] | None:
    """从 assistant 帧里取 usage, 宽容兼容两种嵌套位置.

    协议里 usage 通常挂在 ``data["message"]["usage"]``; 少数分片把它直接放在
    顶层 ``data["usage"]``。两者都没有时返回 None (帧不含用量, 不覆盖既有值)。
    """
    if not isinstance(data, dict):
        return None
    message = data.get("message")
    if isinstance(message, dict):
        usage = message.get("usage")
        if isinstance(usage, dict):
            return usage
    usage = data.get("usage")
    return usage if isinstance(usage, dict) else None