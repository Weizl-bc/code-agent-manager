"""实例插件渲染 — 把库里的 skill 落成某个实例的 `--plugin-dir` 目录.

产物结构 (实测可被 CLI 加载, PoC v2/v3/v6):

    <base>/<instance_id>/
        .claude-plugin/plugin.json      插件名 = cam-managed → 令牌 cam-managed:<slug>
        .cam-managed.json               本系统生成的标记 (擦除保护 + 可读的来源证据)
        commands/<slug>.md              kind=command 的落点
        skills/<slug>/SKILL.md          kind=skill   的落点

三条硬约束, 都有实测/设计依据:

1. **返回的必须是规范化绝对路径**。未规范化路径 (含 `..`) 下插件能加载、清单里也有,
   但斜杠令牌会静默失效 —— 而 CONFIG_DIR 字面量正是 `app\\..\\config` 形态,
   所以 normpath 不是顺手, 是功能命门 (PoC v5 vs v6)。
2. **文件内容与库内 SKILL.md 逐字相同**, 一律由 skill_library.render_skill_markdown
   产出。渲染器不追加任何东西: `$ARGUMENTS` 占位符不替换, 而 CLI 自己会把参数以
   `ARGUMENTS: <原文>` 追加在注入正文末尾 —— 再追加一段只会让模型看到两处参数。
3. **先校验后擦除**。全部 slug 都解析成功才动目标目录, 否则一次拼错的挂载会先把
   实例的插件目录清空 —— 那是把用户的环境弄坏, 而不是报个错。

覆盖与清理: 目标是本系统生成的目录 (有标记) 才允许整目录重建, 借此清掉上次遗留的
幽灵 skill; 没有标记的非空目录一律拒绝覆盖。实例删除 (purge) 与启动时的孤儿清理走
本模块的 remove_plugin_dir, 同一判据: 只删"确属本系统生成"的目录。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
from datetime import datetime
from typing import Any, Iterable

from app.config.skill_library import (
    SkillLibrary,
    SkillNotFound,
    atomic_write,
    render_skill_markdown,
)

logger = logging.getLogger(__name__)

#: 插件名 —— 决定调用令牌前缀 (cam-managed:<slug>)
PLUGIN_NAME = "cam-managed"
PLUGIN_VERSION = "1.0.0"
PLUGIN_DESCRIPTION = "由 code-agent-manager 渲染的托管技能插件（自动生成，请勿手改）"

#: 生成标记文件名; 同时是擦除保护的凭据
MARKER_FILE = ".cam-managed.json"
_MANIFEST_DIR = ".claude-plugin"
_MANIFEST_FILE = "plugin.json"

#: kind → 落点。命令是平铺的 <slug>.md, 技能是 <slug>/SKILL.md (两者都能斜杠调用)
_KIND_DIRS: dict[str, str] = {"command": "commands", "skill": "skills"}

#: instance_id 来自数据库 (UUID), 但它会拼进 rmtree 的路径 —— 仍然结构化校验
_INSTANCE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class PluginRenderError(ValueError):
    """渲染失败 (slug 缺失 / kind 不支持 / 目录不可覆盖 / instance_id 非法)."""


def _validate_instance_id(instance_id: Any) -> str:
    if not isinstance(instance_id, str) or not _INSTANCE_ID_RE.match(instance_id):
        raise PluginRenderError(f"instance_id 非法: {instance_id!r}")
    return instance_id


def _plugin_root(base_dir: str, instance_id: str) -> str:
    """实例插件目录 —— 始终返回规范化绝对路径 (见模块 docstring 约束 1)."""
    return os.path.normpath(os.path.abspath(os.path.join(base_dir, instance_id)))


def plugin_dir(base_dir: str, instance_id: str) -> str:
    """对外可用的纯路径计算: 挂载 API 与 init 实报对照用同一个函数, 避免两处各算一遍."""
    return _plugin_root(base_dir, _validate_instance_id(instance_id))


# ---------------------------------------------------------------- 调用令牌

#: 调用令牌前缀 —— CLI 的 /help 清单与 init 实报里的形态都是 cam-managed:<slug>
TOKEN_PREFIX = f"{PLUGIN_NAME}:"


def skill_token(slug: str) -> str:
    """库内 slug → 该 skill 在 CLI 侧的调用令牌 (挂载意图的对外形态)."""
    return f"{TOKEN_PREFIX}{slug}"


def slug_of_token(token: str) -> str | None:
    """调用令牌 → 库内 slug; 不属于本插件命名空间的令牌返回 None.

    非本命名空间的令牌一律不认: 挂载集只管本系统渲染出的那些 skill, 别人的插件
    (内置 skill、用户自己的 --plugin-dir) 出现在清单里不是本功能的异常。
    """
    return token[len(TOKEN_PREFIX):] if isinstance(token, str) and token.startswith(TOKEN_PREFIX) else None


def compare_mounts(
    mounted: Iterable[str], reported_tokens: Iterable[str] | None
) -> dict[str, Any] | None:
    """挂载意图 (库里的 slug) 与 init 实报令牌 (会话事实) 的对照.

    返回 ``{ok, missing, extra}``:

    · missing —— 挂了却没出现在实报清单里: 本次会话**没生效** (最该被用户看见的坏);
    · extra   —— 没挂却出现了: 通常是上次运行的残留目录被 CLI 读到。

    ``reported_tokens`` 为 None 表示事实还不知道 (进程没跑 / init 尚未到达), 此时整体
    返回 None —— 宁可页面显示"还不知道", 也不把"还没 init"误报成"挂载未生效"。顺序分
    别沿用两侧各自的出现顺序, 便于前端原样展示。
    """
    if reported_tokens is None:
        return None
    mounted_list = list(mounted or [])
    mounted_set = set(mounted_list)
    # 实报侧先过命名空间: 别人的令牌不参与对照, 也不该被算成 extra
    reported = [slug_of_token(t) for t in reported_tokens]
    reported_slugs = [s for s in reported if s is not None]
    reported_set = set(reported_slugs)
    missing = [s for s in mounted_list if s not in reported_set]
    extra = [s for s in reported_slugs if s not in mounted_set]
    return {"ok": not missing and not extra, "missing": missing, "extra": extra}


def _dedupe(slugs: Iterable[str]) -> list[str]:
    """按首次出现去重保序 (挂载列表里重复出现同一个 slug 不该落两个文件)."""
    seen: set[str] = set()
    out: list[str] = []
    for slug in slugs:
        if slug not in seen:
            seen.add(slug)
            out.append(slug)
    return out


def _resolve(library: SkillLibrary, slugs: Iterable[str]) -> list[dict[str, Any]]:
    """把 slug 列表解析成库内详情; 任一缺失即硬失败并指名道姓 (约束 3 的前半)."""
    resolved: list[dict[str, Any]] = []
    for slug in _dedupe(slugs):
        try:
            skill = library.get_skill(slug)  # 不存在 → SkillNotFound
        except SkillNotFound as exc:
            # 库层错误在渲染边界翻译成渲染错误: 调用方 (ProcessManager / 路由) 只需认
            # PluginRenderError 一种失败。否则挂载了库里没有的 slug 会漏过 422 的
            # except 变成 500 —— 用户拼错一个 slug, 报的却是"服务器内部错误"。
            raise PluginRenderError(f"挂载的 skill 不在库中: {slug}") from exc
        kind = skill["kind"]
        if kind not in _KIND_DIRS:
            # 库里将来新增 kind 而渲染器还不认识时, 宁可报错也不静默少落一个文件
            raise PluginRenderError(f"skill {slug} 的 kind 不受渲染器支持: {kind}")
        resolved.append(skill)
    return resolved


def _entry_relpath(kind: str, slug: str) -> str:
    if kind == "command":
        return os.path.join(_KIND_DIRS[kind], f"{slug}.md")
    return os.path.join(_KIND_DIRS[kind], slug, "SKILL.md")


def _assert_removable(root: str) -> None:
    """擦除/删除前的唯一安全判据: 空目录, 或带生成标记的目录 (本轮系统自产产物)."""
    if not os.path.isdir(root):
        raise PluginRenderError(f"目标是文件而非目录, 拒绝覆盖: {root}")
    entries = os.listdir(root)
    if entries and not os.path.exists(os.path.join(root, MARKER_FILE)):
        raise PluginRenderError(
            f"目标已存在且缺少生成标记 {MARKER_FILE}, 拒绝覆盖: {root}"
        )


def _wipe(root: str) -> None:
    """重建前清掉旧产物; 只允许清"确属本系统生成"的目录."""
    if not os.path.exists(root):
        return
    _assert_removable(root)
    shutil.rmtree(root)


def remove_plugin_dir(base_dir: str, instance_id: str) -> bool:
    """删掉某实例的插件目录 (purge / 孤儿清理), 返回是否真的删了.

    幂等: 目录本来就不在 → False。与 _wipe 共用同一判据 —— 没有生成标记的非空目录
    宁可报错也不动它, 免得把用户手放的东西删了。
    """
    root = _plugin_root(base_dir, _validate_instance_id(instance_id))
    if not os.path.exists(root):
        return False
    _assert_removable(root)
    shutil.rmtree(root)
    logger.info("清理插件目录: %s", root)
    return True


def render_plugin(
    instance_id: str,
    slugs: Iterable[str],
    library: SkillLibrary,
    base_dir: str,
) -> str:
    """把 `slugs` 渲染成该实例的插件目录, 返回**规范化绝对路径** (供 --plugin-dir).

    `slugs` 为空时也会产出合法 (但无内容) 的插件目录: 是否传 `--plugin-dir` 由调用方
    (ProcessManager) 决定 —— 空挂载不传, 免得 init 清单里多一个没用的插件。

    失败抛 PluginRenderError (库里没有的 slug 也在渲染边界翻译成它); 抛出前
    **不会**改动已有目录 (约束 3).
    """
    root = _plugin_root(base_dir, _validate_instance_id(instance_id))
    resolved = _resolve(library, slugs)  # 先校验, 全部通过才进擦除

    _wipe(root)
    os.makedirs(os.path.join(root, _MANIFEST_DIR), exist_ok=True)
    atomic_write(
        os.path.join(root, _MANIFEST_DIR, _MANIFEST_FILE),
        json.dumps(
            {
                "name": PLUGIN_NAME,
                "version": PLUGIN_VERSION,
                "description": PLUGIN_DESCRIPTION,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
    )

    for skill in resolved:
        path = os.path.join(root, _entry_relpath(skill["kind"], skill["slug"]))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # 与库内 SKILL.md 逐字相同: 同一个渲染函数, 不追加任何东西
        atomic_write(
            path,
            render_skill_markdown(skill["slug"], skill["description"], skill["body"]),
        )

    atomic_write(
        os.path.join(root, MARKER_FILE),
        json.dumps(
            {
                "instance_id": instance_id,
                "plugin_name": PLUGIN_NAME,
                "rendered_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "skills": [
                    {"slug": s["slug"], "kind": s["kind"], "path": _entry_relpath(s["kind"], s["slug"])}
                    for s in resolved
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
    )
    logger.info("渲染插件完成: %s (%d 个 skill)", root, len(resolved))
    return root  # 已规范化


class PluginDirRenderer:
    """把"根目录 + skill 库"闭包成一个可注入对象 (ProcessManager 的渲染器).

    纯函数 render_plugin 的入参是 (library, base_dir), 而 ProcessManager 只该关心
    "给我 instance_id + slugs, 还我一个能塞进 --plugin-dir 的绝对路径", 于是把两者
    绑在这里, 免得 ProcessManager 也懂库和根目录。base_dir 构造时规范化一次 ——
    render / remove / list_rendered_ids 三处算路径, 只算一遍最不容易漏 (约束 1)。
    """

    def __init__(self, base_dir: str, library: SkillLibrary) -> None:
        self.base_dir = os.path.normpath(os.path.abspath(base_dir))
        self._library = library

    def render(self, instance_id: str, slugs: Iterable[str]) -> str:
        """渲染并返回规范化绝对路径; 失败一律抛 PluginRenderError."""
        return render_plugin(instance_id, slugs, self._library, self.base_dir)

    def remove(self, instance_id: str) -> bool:
        """删掉该实例的插件目录 (幂等)."""
        return remove_plugin_dir(self.base_dir, instance_id)

    def list_rendered_ids(self) -> list[str]:
        """根目录下已有的实例目录名 —— 供启动时孤儿清理比对."""
        if not os.path.isdir(self.base_dir):
            return []
        return sorted(
            name
            for name in os.listdir(self.base_dir)
            if os.path.isdir(os.path.join(self.base_dir, name))
        )