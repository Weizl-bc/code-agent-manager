"""Git clone utility — 从仓库 URL 克隆到本机稳定工作区.

约定:
    · 目标目录落 ``AppConfig.REPOS_DIR`` 下, 重启不丢 (实例整生命周期 cwd 指向它);
    · 命令一律以列表传参 (不 shell=True), URL/分支无法注入;
    · 浅克隆 ``--depth 1`` 取分支 tip, 开发态够用且快;
    · 失败一律抛 ``ValueError(中文)``, 路由统一转 422。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from uuid import uuid4

from ..config.app_config import AppConfig

#: git 分支名 (refname) 校验 —— 禁前导 ``-``/``.`` (会被当 flag 或 refs 奇怪), 禁 ``..``
#: 其余字符按 git refname 常见取值放行; 不做完整 refname 规范, 只挡注入与明显非法
_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9./_\-]*$")

#: 克隆超时 (秒) —— 大仓库也得有个上限, 卡死前端请求没意义
_CLONE_TIMEOUT = 120


def repo_dir_name(git_url: str) -> str:
    """从 URL/本地路径推一个仓库短名 (去 ``.git`` 后缀), 非 ASCII 字符剔除."""
    normalized = git_url.replace("\\", "/").rstrip("/")
    tail = normalized.split("/")[-1] or "repo"
    if tail.endswith(".git"):
        tail = tail[:-4]
    tail = re.sub(r"[^A-Za-z0-9._-]", "", tail) or "repo"
    # 前导 ``.``/``-`` 在 shell/路径里易出问题, 兜底去掉; 限长防 Windows 路径超限
    tail = tail.lstrip(".-") or "repo"
    return tail[:48]


def clone_repo(
    git_url: str, branch: str | None = None, *, dest: str | None = None
) -> str:
    """克隆 ``git_url`` 的 ``branch`` (缺省走仓库默认分支).

    返回克隆目标**绝对路径**。失败抛 ``ValueError`` (中文, 路由转 422)。
    ``dest`` 缺省时落到 REPOS_DIR 下唯一子目录; 指定时用于需求工作区的多仓库布局
    (调用方负责保证目标不存在)。

    参数列表传参 + ``--`` 分隔, 故 URL/分支字符串无法被解释成 git 选项
    (即不存在命令注入)。分支额外做 refname 校验是双保险, 也挡掉 ``-foo`` 这种
    会被 ``--branch`` 误吞的形态。
    """
    if not git_url or not git_url.strip():
        raise ValueError("git_url 不能为空")
    branch = (branch or "").strip() or None
    if branch is not None and not _BRANCH_RE.match(branch):
        raise ValueError(f"分支名非法: {branch!r}")

    if shutil.which("git") is None:
        raise ValueError("未找到 git 可执行文件, 请在服务端机器安装 git 并加入 PATH")

    repos_dir = os.path.abspath(AppConfig.REPOS_DIR)
    os.makedirs(repos_dir, exist_ok=True)
    if dest is None:
        # 同一仓库可能克隆多次 (不同实例), 拼 shortid 避免目录冲撞
        dest = os.path.join(repos_dir, f"{repo_dir_name(git_url)}-{uuid4().hex[:8]}")
    else:
        dest = os.path.abspath(dest)
        if os.path.exists(dest):
            raise ValueError(f"克隆目标已存在: {dest}")
        os.makedirs(os.path.dirname(dest), exist_ok=True)

    cmd: list[str] = ["git", "clone", "--depth", "1"]
    if branch is not None:
        cmd += ["--branch", branch]
    cmd += ["--", git_url, dest]

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=_CLONE_TIMEOUT,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"克隆超时 (>{_CLONE_TIMEOUT}s): {git_url}") from exc

    if proc.returncode != 0 or not os.path.isdir(dest):
        # stderr 末段通常就是人话原因 (仓库不存在 / 分支不存在 / 无权限)
        err = (proc.stderr or "").strip().splitlines()
        reason = err[-1] if err else f"退出码 {proc.returncode}"
        raise ValueError(f"克隆失败: {reason}")

    return dest
