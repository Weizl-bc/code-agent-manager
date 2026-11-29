"""Subprocess creation and pipe management utilities."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Any, Sequence

from ..models.states import PermissionMode

#: 内部权限模式 → CLI 启动参数 `--permission-mode` 的取值.
#: 运行期协议里的 bypass 在 CLI 启动参数中叫 bypassPermissions —— 直接把
#: "bypass" 传给 CLI 会因 invalid choice 直接启动失败.
_CLI_LAUNCH_MODES: dict[str, str] = {
    PermissionMode.PLAN.value: "plan",
    PermissionMode.DEFAULT.value: "default",
    PermissionMode.AUTO.value: "auto",
    PermissionMode.ACCEPT_EDITS.value: "acceptEdits",
    PermissionMode.BYPASS.value: "bypassPermissions",
}


def build_claude_command(
    cli_path: str,
    permission_mode: str = "default",
    model: str | None = None,
    plugin_dirs: Sequence[str] | None = None,
    *,
    mcp_config: str | None = None,
    strict_mcp_config: bool = False,
    append_system_prompt: str | None = None,
    allowed_tools: Sequence[str] | None = None,
) -> list[str]:
    """Build the full command list to launch Claude CLI in NDJSON mode.

    model 缺省时不附加 --model (由 CLI 自行决定), 显式传入即锁定启动模型
    (需先经 ModelSettings 校验在可用清单内)。

    permission_mode 接受全部 5 个内部模式 (含运行期切换用的 acceptEdits/bypass),
    启动参数取值由 _CLI_LAUNCH_MODES 统一映射.

    plugin_dirs 逐个追加 `--plugin-dir <路径>` (该标志可重复, 本会话生效) ——
    这是实例挂载 skill 库的唯一机制。路径一律规范化成**绝对路径**: 实测
    (PoC v5/v6) 含 `..` 的路径插件能加载, 但斜杠命令会静默失效。

    mcp_config / strict_mcp_config / append_system_prompt / allowed_tools 只为
    编排实例使用: 挂载 CAM 控制面, 并精确放行 8 个 mcp__cam__* 工具。
    """
    if not cli_path:
        raise ValueError("cli_path must not be empty")
    args = [cli_path] + get_ndjson_args(permission_mode)
    if model:
        args += ["--model", model]
    for raw in plugin_dirs or ():
        path = (raw or "").strip()
        if not path:
            # 空路径会渲染出一个读不出插件的 --plugin-dir; 宁可硬失败
            raise ValueError("plugin_dirs 不能包含空路径")
        args += ["--plugin-dir", os.path.normpath(os.path.abspath(path))]
    if mcp_config:
        args += ["--mcp-config", os.path.normpath(os.path.abspath(mcp_config))]
    if strict_mcp_config:
        args += ["--strict-mcp-config"]
    if append_system_prompt:
        args += ["--append-system-prompt", append_system_prompt]
    tools = [str(tool).strip() for tool in allowed_tools or () if str(tool).strip()]
    if tools:
        # 单个逗号分隔参数: CLI 同时接受空格/逗号分隔, 单个参数在 Windows 上更稳
        args += ["--allowedTools", ",".join(tools)]
    return args


def get_ndjson_args(permission_mode: str = "default") -> list[str]:
    """Return the NDJSON protocol flags.

    单一来源: build_claude_command 与 ClaudeConfig 的命令构造器都从这里取基础标志.
    入参是内部权限模式, 写进命令前统一映射为 CLI 取值 (bypass → bypassPermissions).
    """
    cli_mode = _CLI_LAUNCH_MODES.get(permission_mode)
    if cli_mode is None:
        raise ValueError(f"Invalid permission_mode '{permission_mode}'")
    return [
        "-p",
        "--output-format", "stream-json",
        "--input-format", "stream-json",
        "--verbose",
        "--permission-prompt-tool", "stdio",
        "--permission-mode", cli_mode,
    ]


def get_popen_kwargs() -> dict[str, Any]:
    """Return kwargs for subprocess.Popen to manage stdin/stdout pipes."""
    return {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "bufsize": 1,  # line-buffered
        # 协议与 Claude CLI 均为 UTF-8; 中文 Windows 下 locale 默认 cp936,
        # 若省略会以 GBK 编码写入 stdin, 并按 GBK 严格解码 stdout ——
        # 中文消息会乱码且 stdout 出现非法序列时 reader 线程直接崩溃。
        "encoding": "utf-8",
        "errors": "replace",
    }


def get_windows_claude_path() -> str | None:
    """Return the default claude.exe path on Windows, or None."""
    if sys.platform != "win32":
        return None
    appdata = __import__("os").environ.get("APPDATA", "")
    if not appdata:
        return None
    path = __import__("os").path.join(
        appdata, "npm", "node_modules", "@anthropic-ai", "claude-code", "bin", "claude.exe"
    )
    return path if __import__("os").path.isfile(path) else None


def is_process_alive(proc: subprocess.Popen | None) -> bool:
    """Return True if the subprocess is still running."""
    if proc is None:
        return False
    return proc.poll() is None
