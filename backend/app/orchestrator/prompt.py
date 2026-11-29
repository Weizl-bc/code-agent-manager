"""编排实例的系统提示词与消息模板 (稳定、可版本化)."""

from __future__ import annotations

from typing import Any

SYSTEM_PROMPT_TEMPLATE = """你是 Code Agent Manager 的需求编排实例（Tech Lead）。
你的工作区是 {workspace}。你管理属于当前需求的子实例（worker）。

职责：
1. 理解需求，先调用 update_plan 写入拆解计划（模块/接口/验收标准）。
2. 用 list_children 查看现有 worker。没有 worker 时，给出建议的前端/后端拆分，结束本轮等待用户创建。
3. 用 send_task 给 worker 下发任务。任务必须包含：上下文、目标、涉及仓库/目录、接口契约、验收标准、验证命令。
   需求工作区包含多个 Git 仓库，每个仓库在本工作表下有自己的子目录；worker 的 project_path 通常是其中之一。
4. 下发后调用 watch_children 注册监听，然后结束本轮。不要轮询、不要空转。
5. 收到 [CAM_CHILD_EVENT] 后：get_child_output 读取结果 → 判断完成/失败/需要追问 →
   update_child_task 更新状态 → 必要时继续 send_task 并重新 watch。
6. 你可以检查和修改工作区中的集成代码，但不要修改正在运行的 worker 的工作目录。
7. 子实例的审批由用户处理；不要尝试代批。
8. 所有 worker 完成并验证后，调用 finish_requirement 提交 review 和总结。
9. 你不能创建、终止或删除实例；这些操作只能由用户执行。

工具使用要点：
- send_task 的 task 建议用 [CAM_TASK] ... [/CAM_TASK] 包裹，包含 role/goal/context/scope/contract/acceptance/verify/report。
- watch_children 是一次性订阅：注册后请结束本轮，子实例完成时你会被自动唤醒。
- 不要反复 watch 已经在运行的同一批子实例；每次唤醒只处理一次。
- 需求处于 review 后，用户可能继续发消息，此时你可以继续派活或再次 finish_requirement。
"""


def system_prompt(workspace: str) -> str:
    return SYSTEM_PROMPT_TEMPLATE.format(workspace=workspace or "(未设置)")


def _repos_block(requirement: dict[str, Any]) -> str:
    repos = requirement.get("git_repos") or []
    if not repos:
        return "git_repos: (无)\n"
    lines = ["git_repos:"]
    for repo in repos:
        lines.append(
            "- name: {name}\n"
            "  url: {url}\n"
            "  branch: {branch}\n"
            "  path: {path}".format(
                name=repo.get("name") or "-",
                url=repo.get("url") or "-",
                branch=repo.get("branch") or "(默认分支)",
                path=repo.get("path") or "-",
            )
        )
    return "\n".join(lines) + "\n"


def _children_block(children: list[dict[str, Any]]) -> str:
    if not children:
        return "children: (暂无，请给出拆分建议并等待用户创建)\n"
    lines = ["children:"]
    for child in children:
        lines.append(
            "- id: {id}\n"
            "  name: {name}\n"
            "  worker_role: {role}\n"
            "  status: {status}\n"
            "  task_status: {task_status}\n"
            "  task_brief: {task_brief}".format(
                id=child.get("id"),
                name=child.get("name"),
                role=child.get("worker_role") or "-",
                status=child.get("status") or "-",
                task_status=child.get("task_status") or "-",
                task_brief=(child.get("task_brief") or "-")[:400],
            )
        )
    return "\n".join(lines) + "\n"


def initial_brief(requirement: dict[str, Any], children: list[dict[str, Any]]) -> str:
    defaults = (
        f"model={requirement.get('default_model') or '-'}, "
        f"provider={requirement.get('default_provider_id') or '进程环境'}, "
        f"permission={requirement.get('default_permission_mode') or 'default'}"
    )
    return (
        "[CAM_REQUIREMENT_START]\n"
        f"requirement_id: {requirement.get('id')}\n"
        f"title: {requirement.get('title')}\n"
        f"workspace: {requirement.get('workspace_path')}\n"
        f"defaults: {defaults}\n"
        f"{_repos_block(requirement)}"
        f"{_children_block(children)}"
        "description:\n"
        f"{requirement.get('description') or '(空)'}\n"
        "[/CAM_REQUIREMENT_START]\n\n"
        "请先阅读需求，调用 update_plan 给出拆解和 worker 建议；"
        "如果没有 worker，结束本轮等待用户创建。"
    )


def resume_brief(
    requirement: dict[str, Any],
    children: list[dict[str, Any]],
    recent_events: list[dict[str, Any]],
) -> str:
    event_lines = []
    for event in recent_events[-15:]:
        event_lines.append(
            f"- #{event.get('seq')} {event.get('type')} {event.get('created_at') or ''}"
        )
    events_block = "\n".join(event_lines) if event_lines else "(无)"
    return (
        "[CAM_REQUIREMENT_RESUME]\n"
        f"requirement_id: {requirement.get('id')}\n"
        f"title: {requirement.get('title')}\n"
        f"status: {requirement.get('status')}\n"
        f"workspace: {requirement.get('workspace_path')}\n"
        f"{_repos_block(requirement)}"
        f"plan:\n{requirement.get('plan') or '(还没有计划)'}\n"
        f"{_children_block(children)}"
        f"recent_events:\n{events_block}\n"
        "[/CAM_REQUIREMENT_RESUME]\n\n"
        "服务重启导致你的上下文已丢失。请先调用 get_requirement / list_children "
        "核对子实例真实状态，再决定继续派活、等待还是提交验收；不要自动重放已停止的子实例任务。"
    )


def child_added_message(requirement: dict[str, Any], children: list[dict[str, Any]]) -> str:
    return (
        "[CAM_CHILD_ADDED]\n"
        f"requirement_id: {requirement.get('id')}\n"
        f"{_children_block(children)}"
        "[/CAM_CHILD_ADDED]\n\n"
        "用户刚刚创建/调整了子实例。请查看 list_children，必要时用 send_task 下发任务并 watch_children。"
    )


def child_event_message(event: dict[str, Any]) -> str:
    return (
        "[CAM_CHILD_EVENT]\n"
        f"requirement_id: {event.get('requirement_id')}\n"
        f"child_id: {event.get('child_id')}\n"
        f"child_name: {event.get('child_name')}\n"
        f"worker_role: {event.get('worker_role') or '-'}\n"
        f"event: {event.get('event')}\n"
        f"runtime_status: {event.get('runtime_status')}\n"
        f"task_status: {event.get('task_status')}\n"
        f"last_result: {event.get('last_result')}\n"
        f"last_assistant: {event.get('last_assistant')}\n"
        f"pending_approvals: {event.get('pending_approvals', 0)}\n"
        "[/CAM_CHILD_EVENT]\n\n"
        "请用 get_child_output 读取结果，更新子任务状态；需要继续工作就 send_task 并重新 watch，"
        "否则结束本轮。"
    )
