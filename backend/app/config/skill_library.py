"""系统设置 — Skill 库单例 (托管式 skill / command 的唯一真源).

存储: 一个 skill 一个目录, 落在 CAM_CONFIG_DIR/skills/<slug>/

    <slug>/SKILL.md   frontmatter(name/description) + 正文 —— 内容真源
    <slug>/meta.json  created_at / updated_at / kind —— 库内元数据

用目录而不是单文件, 是为将来的 scripts/、references/ 留口子: 渲染时整目录
拷贝即可, 无需数据迁移。

kind 只影响**意图与渲染落点**: command 落 commands/<slug>.md (以斜杠显式触发
为主), skill 落 skills/<slug>/SKILL.md (以模型自主挑选为主)。二者都可被斜杠
调用、也都能被模型自主挑到 —— 实测见下。

对外只暴露五个方法 + 进程内单例:

    · list_skills()                    → 列表视图 (不含正文)
    · get_skill(slug)                  → 详情 (含正文)
    · create(slug, ...)                → 新建
    · update(slug, description/body/kind) → 改内容 (slug 即目录名, 不提供改名)
    · delete(slug)                     → 删除 (是否仍被实例挂载由路由判 409)

取值唯一入口 get_skill_library(); slug 唯一性由文件系统结构性保证。语义校验
失败统一抛中文 ValueError, 由路由转 422; slug 不存在抛 SkillNotFound, 由路由
转 404。

实测结论 (PoC 探针, 2026-09, 本机 Claude Code; 详见 plan §6):
    · --plugin-dir 认"插件根"(含 .claude-plugin/), 可重复传; **必须传规范化路径** ——
      未规范化路径 (含 ..) 插件虽仍会加载、清单里也仍有, 但斜杠令牌会**静默失效**;
    · 插件里的 skill 与 command 在 init 清单里都写成 "插件名:slug" (限定名), 两者都经
      Skill 工具暴露, 裸名也能调用。一条消息里只展开**首个**令牌, 其余整体成为它的
      参数原文; 参数由 CLI 以 `ARGUMENTS: <原文>` 追加在注入正文末尾 (无参则不追加);
    · **$ARGUMENTS 占位符不会被替换** (正文里变空串), 因此模板正文一律不依赖
      $ARGUMENTS, 而是用自然语言描述"本次调用携带的参数"。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

#: 库内固定文件名
_SKILL_FILE = "SKILL.md"
_META_FILE = "meta.json"

#: slug = 目录名 = 调用令牌的一部分; 只允许小写 kebab (字母开头), 上限 64
_SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")

#: Windows 保留设备名 —— 不能用作目录名 (本项目主战场是 win32)
_RESERVED_SLUGS: frozenset[str] = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)

#: 两类挂载意图
SKILL_KINDS: tuple[str, ...] = ("command", "skill")
DEFAULT_KIND = "skill"

#: description 上限 (字符, 非字节); CLI 的 skill 描述建议保持一行
_MAX_DESCRIPTION = 1024
#: 正文上限 (字符) —— 防误粘贴长文本把每次会话的上下文撑爆
_MAX_BODY = 100_000


class SkillNotFound(ValueError):
    """slug 在库内不存在 (路由映射为 404)."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ------------------------------------------------------------------ frontmatter

#: 匹配开头的 frontmatter 块, 并吃掉紧随其后的一个空行
_FM_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*\r?\n(?:[ \t]*\r?\n)?", re.S)


def _unquote(value: str) -> str:
    """去掉 YAML 标量两侧引号 (双引号串按 JSON 解码, 兼容转义)."""
    v = value.strip()
    if len(v) >= 2 and v[0] == v[-1] == '"':
        try:
            return str(json.loads(v))
        except json.JSONDecodeError:
            return v[1:-1]
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1].replace("''", "'")
    return v


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """拆出 (frontmatter 标量, 正文); 无 frontmatter 时返回 ({}, 原文).

    只认"键: 值"这种单行标量 (本项目自己写的格式), 不做完整 YAML 解析。
    """
    m = _FM_RE.match(text)
    if not m:
        return {}, text
    meta: dict[str, str] = {}
    for line in m.group(1).splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, value = line.split(":", 1)
        meta[key.strip()] = _unquote(value)
    return meta, text[m.end() :]


def render_skill_markdown(name: str, description: str, body: str) -> str:
    """拼出 SKILL.md 全文; description 用 JSON 双引号串 —— 同时是合法 YAML 标量.

    库内文件与渲染产物共用这一个函数: 落到实例插件目录的内容与库里的字节逐字相同,
    "改库 + 重启即生效" 才是可断言的事实 (见 plugin_renderer 的不变量测试).
    """
    return (
        "---\n"
        f"name: {name}\n"
        f"description: {json.dumps(description, ensure_ascii=False)}\n"
        "---\n\n"
        f"{body.rstrip()}\n"
    )


def atomic_write(path: str, content: str) -> None:
    """先写临时文件再替换, 避免写到一半留下坏文件."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    os.replace(tmp, path)


# ------------------------------------------------------------------ validators


def _validate_slug(slug: Any) -> str:
    if not isinstance(slug, str) or not slug.strip():
        raise ValueError("slug 不能为空")
    s = slug.strip()
    if not _SLUG_RE.match(s):
        raise ValueError("slug 只允许小写字母、数字与连字符, 且以字母开头, 长度不超过 64")
    if s in _RESERVED_SLUGS:
        raise ValueError(f"slug 与系统保留名冲突: {s}")
    return s


def _validate_description(description: Any) -> str:
    if not isinstance(description, str):
        raise ValueError("description 必须为字符串")
    # 折成单行: frontmatter 里就一个标量, 多行 description 只会带来解析歧义
    d = " ".join(description.split())
    if not d:
        raise ValueError("description 不能为空")
    if len(d) > _MAX_DESCRIPTION:
        raise ValueError(f"description 过长 (最多 {_MAX_DESCRIPTION} 字符)")
    return d


def _validate_body(body: Any) -> str:
    if not isinstance(body, str):
        raise ValueError("正文必须为字符串")
    b = body.rstrip()
    if not b.strip():
        raise ValueError("正文不能为空")
    if len(b) > _MAX_BODY:
        raise ValueError(f"正文过长 (最多 {_MAX_BODY} 字符)")
    return b


def _validate_kind(kind: Any) -> str:
    if kind not in SKILL_KINDS:
        raise ValueError(f"kind 必须是 {' 或 '.join(SKILL_KINDS)}")
    return str(kind)


# ------------------------------------------------------------------ library


class SkillLibrary:
    """托管 skill 库 (进程内单例, 一 skill 一目录)."""

    def __init__(self, library_dir: str | None = None) -> None:
        #: 库根目录; 缺省为 config/skills (由 get_instance 装配)
        self._dir = library_dir or os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            "config",
            "skills",
        )
        # 不在 __init__ 建目录: 只读场景 (列表/详情) 不应有副作用

    # ------------------------------------------------------------ persistence

    @property
    def library_dir(self) -> str:
        return self._dir

    def _path(self, slug: str) -> str:
        return os.path.join(self._dir, slug)

    def _read(self, slug: str) -> dict[str, Any] | None:
        """读一个 skill; 目录不存在或缺 SKILL.md 时返回 None (并告警)."""
        target = self._path(slug)
        try:
            with open(os.path.join(target, _SKILL_FILE), encoding="utf-8") as f:
                text = f.read()
        except FileNotFoundError:
            return None
        except OSError as exc:  # 权限/编码等: 不吞, 报出来
            logger.warning("read skill %s failed: %s", target, exc)
            return None
        meta = self._load_meta(target)
        kind = meta.get("kind")
        front, body = _parse_frontmatter(text)
        return {
            "slug": slug,
            "description": front.get("description", ""),
            "body": body.strip("\n"),
            "kind": kind if kind in SKILL_KINDS else DEFAULT_KIND,
            "created_at": str(meta.get("created_at", "")),
            "updated_at": str(meta.get("updated_at", "")),
        }

    @staticmethod
    def _load_meta(target: str) -> dict[str, Any]:
        """读 meta.json; 缺失/损坏时返回空 dict (视为历史遗留目录, 按默认值兜底)."""
        try:
            with open(os.path.join(target, _META_FILE), encoding="utf-8") as f:
                raw = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def _write_dir(
        self,
        slug: str,
        description: str,
        body: str,
        kind: str,
        created_at: str,
        updated_at: str,
    ) -> None:
        """整目录写出 (原子替换 SKILL.md 与 meta.json)."""
        target = self._path(slug)
        try:
            os.makedirs(target, exist_ok=True)
            atomic_write(
                os.path.join(target, _SKILL_FILE),
                render_skill_markdown(slug, description, body),
            )
            atomic_write(
                os.path.join(target, _META_FILE),
                json.dumps(
                    {"created_at": created_at, "updated_at": updated_at, "kind": kind},
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
            )
        except OSError as exc:
            raise ValueError(f"skill 写入失败: {slug} ({exc})") from exc

    # --------------------------------------------------------------- access

    def list_skills(self) -> list[dict[str, Any]]:
        """列出库内全部 skill (摘要视图, 不含正文), 按 slug 升序.

        库根不存在时返回空表; 无法识别的目录跳过并告警 (不因一个坏目录炸掉列表)。
        """
        try:
            entries = sorted(os.scandir(self._dir), key=lambda e: e.name)
        except FileNotFoundError:
            return []
        except OSError as exc:
            logger.warning("scan skill library %s failed: %s", self._dir, exc)
            return []
        out: list[dict[str, Any]] = []
        for entry in entries:
            if not entry.is_dir():
                continue
            item = self._read(entry.name)
            if item is None:
                logger.warning("跳过无法识别的 skill 目录: %s", entry.path)
                continue
            out.append({k: v for k, v in item.items() if k != "body"})
        return out

    def get_skill(self, slug: str) -> dict[str, Any]:
        """读单个 skill 详情 (含正文); 不存在抛 SkillNotFound."""
        s = _validate_slug(slug)
        item = self._read(s)
        if item is None:
            raise SkillNotFound(f"skill 不存在: {s}")
        return item

    # ------------------------------------------------------------- mutation

    def create(
        self,
        slug: str,
        description: str,
        body: str,
        kind: str = DEFAULT_KIND,
    ) -> dict[str, Any]:
        """新建 skill; 同名已存在抛 ValueError."""
        s = _validate_slug(slug)
        d = _validate_description(description)
        b = _validate_body(body)
        k = _validate_kind(kind)
        if os.path.exists(self._path(s)):
            raise ValueError(f"同名 skill 已存在: {s}")
        now = _now_iso()
        self._write_dir(s, d, b, k, created_at=now, updated_at=now)
        return self.get_skill(s)

    def update(
        self,
        slug: str,
        description: str | None = None,
        body: str | None = None,
        kind: str | None = None,
    ) -> dict[str, Any]:
        """改 description/正文/kind (None = 不改); slug 即目录名, 不提供改名."""
        s = _validate_slug(slug)
        current = self._read(s)
        if current is None:
            raise SkillNotFound(f"skill 不存在: {s}")
        d = _validate_description(description) if description is not None else current["description"]
        b = _validate_body(body) if body is not None else current["body"]
        k = _validate_kind(kind) if kind is not None else current["kind"]
        now = _now_iso()
        self._write_dir(
            s, d, b, k, created_at=current["created_at"] or now, updated_at=now
        )
        return self.get_skill(s)

    def delete(self, slug: str) -> None:
        """删除 skill; 不存在抛 SkillNotFound.

        "是否仍被实例挂载"属于库外知识 (落在 instances 表), 由路由查库后判 409。
        """
        s = _validate_slug(slug)
        if self._read(s) is None:
            raise SkillNotFound(f"skill 不存在: {s}")
        try:
            shutil.rmtree(self._path(s))
        except OSError as exc:
            raise ValueError(f"skill 删除失败: {s} ({exc})") from exc


# ------------------------------------------------------------------ singleton

_module_singleton: SkillLibrary | None = None


def get_instance(library_dir: str | None = None) -> SkillLibrary:
    """返回进程内单例; 未指定目录时落到 CAM_CONFIG_DIR/skills.

    测试可用 library_dir 指向临时目录隔离, 用 reset() 重建。
    """
    global _module_singleton
    if _module_singleton is None:
        if library_dir is None:
            from .app_config import AppConfig

            library_dir = os.path.join(AppConfig.CONFIG_DIR, "skills")
        _module_singleton = SkillLibrary(library_dir)
    return _module_singleton


def get_skill_library() -> SkillLibrary:
    """取值唯一入口: 返回当前单例 (未装配时按 CONFIG_DIR 惰性创建)."""
    return get_instance()


def set_skill_library(lib: SkillLibrary) -> None:
    """应用启动时注入已装配好的单例 (见 app/main.py)."""
    global _module_singleton
    _module_singleton = lib


def reset() -> None:
    """清空单例 (供测试重建)."""
    global _module_singleton
    _module_singleton = None