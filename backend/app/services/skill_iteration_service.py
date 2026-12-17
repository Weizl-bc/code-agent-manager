"""Skill 迭代服务 — 版本/测试集/用例管理、批量运行编排、AI 评委与版本对比.

复用 SkillTestService 运行引擎: 每个用例运行仍是一个 SkillTestRun (独立实例/工作区),
本服务负责把"版本×测试集"展开成串行批次, 推进进度, 触发评委, 并做跨版本指标聚合。
"""

from __future__ import annotations

import base64
import io
import logging
import os
import re
import shutil
import threading
import time
import zipfile
from datetime import datetime, timezone
from typing import Any

from ..config.app_config import AppConfig
from ..config.skill_library import (
    SkillLibrary,
    SkillNotFound,
    _parse_frontmatter,
    render_skill_markdown,
)
from ..models.skill_iteration import (
    SkillIteration,
    SkillTestBatch,
    SkillTestCase,
    SkillTestSet,
    SkillVersion,
    SkillVersionFile,
)
from ..models.skill_test import TERMINAL_SKILL_TEST_STATUSES, SkillTestRun
from ..storage.base import Store
from ..utils.threading_utils import start_daemon
from .notifier import build_batch_message, build_run_failed_message
from .skill_judge import judge_run
from .skill_test_service import (
    DEFAULT_TEMPLATE,
    SkillTestService,
    _derive_slug,
)

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT = 600
_POLL_INTERVAL = 1.5


class SkillIterationNotFoundError(Exception):
    """迭代/版本/测试集/用例/批次不存在."""


class SkillIterationValidationError(Exception):
    """校验失败 (入参 schema/键集合/空测试集等)."""


class SkillIterationConflictError(Exception):
    """状态冲突 (删除被引用实体/最后一个版本等)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clamp_timeout(value: Any) -> int:
    try:
        return max(30, int(value or _DEFAULT_TIMEOUT))
    except (TypeError, ValueError):
        return _DEFAULT_TIMEOUT


def _normalize_window(value: Any) -> int | None:
    """上下文窗口: 空/0 表示不设置; 否则须在 100000-1000000 tokens."""
    if value in (None, "", 0):
        return None
    try:
        n = int(value)
    except (TypeError, ValueError) as exc:
        raise SkillIterationValidationError("上下文窗口需为整数 token 数") from exc
    if n < 100_000 or n > 1_000_000:
        raise SkillIterationValidationError("上下文窗口需在 100000-1000000 tokens 之间")
    return n


_FRONTMATTER_RE = re.compile(r"^---\r?\n([\s\S]*?)\r?\n---")
_NAME_LINE_RE = re.compile(r"(?m)^name\s*:\s*.*$")


def _pin_skill_name(text: str, slug: str) -> tuple[str, bool]:
    """把 SKILL.md frontmatter 的 name 统一为迭代 slug (缺失则补上); 返回是否改写过.

    版本必须保持同一 skill 身份: 目录挂载名与调用名都依赖迭代 slug, 名称漂移会让
    跨版本对比与 skill 触发统计失真, 因此这里自动对齐而不是拒绝.
    """
    m = _FRONTMATTER_RE.match(text)
    if not m:
        raise SkillIterationValidationError("SKILL.md 需以 frontmatter (--- ... ---) 开头")
    block = m.group(1)
    match = _NAME_LINE_RE.search(block)
    if match is None:
        return text[: m.start(1)] + f"name: {slug}\n" + text[m.start(1):], True
    raw = match.group(0).split(":", 1)[1].strip().strip("'\"")
    if _derive_slug(raw) == slug:
        return text, False
    start = m.start(1) + match.start()
    end = m.start(1) + match.end()
    return text[:start] + f"name: {slug}" + text[end:], True


class SkillIterationService:
    def __init__(
        self,
        *,
        store: Store,
        skill_test_service: SkillTestService,
        provider_settings: Any,
        skill_library: SkillLibrary,
        model_settings: Any = None,
        data_dir: str | None = None,
        notifier: Any = None,
    ) -> None:
        self._store = store
        self._runs = skill_test_service
        self._providers = provider_settings
        self._library = skill_library
        self._models = model_settings
        self._notifier = notifier
        self._pkg_root = os.path.join(data_dir or AppConfig.DATA_DIR, "skill-packages")
        self._lock = threading.RLock()
        self._batch_stop: dict[str, threading.Event] = {}
        self._batch_current: dict[str, str] = {}
        # 同一批次只推一条失败告警 (钉钉机器人限 20 条/分钟, 全挂时不能逐条轰炸)
        self._failed_notified: set[str] = set()
        self._closed = False

    # ------------------------------------------------------------ lifecycle

    def shutdown(self) -> None:
        self._closed = True
        with self._lock:
            for ev in self._batch_stop.values():
                ev.set()

    def recover_interrupted(self) -> int:
        count = 0
        for it in self._store.list_skill_iterations():
            for data in self._store.list_skill_test_batches(it["id"]):
                if data.get("status") in ("preparing", "running"):
                    batch = SkillTestBatch.from_dict(data)
                    batch.status = "stopped"
                    batch.error = "服务重启, 批次中断"
                    batch.finished_at = _now()
                    self._store.upsert_skill_test_batch(batch.to_dict())
                    count += 1
        return count

    def _default_model(self) -> str | None:
        if self._models is None:
            return None
        try:
            return self._models.get_state().get("default_model")
        except Exception:
            return None

    # ----------------------------------------------------------- iterations

    def _resolve_skill(
        self, source: str, slug: str | None, text: str | None
    ) -> tuple[str, str, str, str]:
        if source == "library":
            if not slug:
                raise SkillIterationValidationError("从技能库创建时必须指定 slug")
            try:
                item = self._library.get_skill(slug)
            except SkillNotFound as exc:
                raise SkillIterationValidationError(str(exc)) from exc
            full = render_skill_markdown(item["slug"], item["description"], item["body"])
            return item["slug"], item["slug"], item["description"], full
        text = (text or "").strip()
        if not text:
            raise SkillIterationValidationError("skill 内容不能为空")
        meta, _body = _parse_frontmatter(text)
        name = (meta.get("name") or "").strip()
        description = (meta.get("description") or "").strip()
        if not name:
            raise SkillIterationValidationError("SKILL.md frontmatter 缺少 name")
        if not description:
            raise SkillIterationValidationError("SKILL.md frontmatter 缺少 description")
        return _derive_slug(name), name, description, text

    def create_iteration(
        self,
        *,
        name: str,
        skill_source: str = "inline",
        skill_slug: str | None = None,
        skill_text: str | None = None,
        param_keys: list[str] | None = None,
        template: str | None = None,
        description: str = "",
        default_provider_id: str | None = None,
        default_model: str | None = None,
        timeout_seconds: int = _DEFAULT_TIMEOUT,
        context_window: int | None = None,
        judge_enabled: bool = True,
        judge_provider_id: str | None = None,
        judge_model: str | None = None,
        judge_rubric: str = "",
        initial_params: dict[str, str] | None = None,
        files: list[dict[str, Any]] | None = None,
    ) -> SkillIteration:
        name = (name or "").strip()
        if not name:
            raise SkillIterationValidationError("迭代名称不能为空")
        keys: list[str] = []
        for k in param_keys or []:
            k = str(k).strip()
            if k and k not in keys:
                keys.append(k)
        slug, skill_name, _desc, text = self._resolve_skill(skill_source, skill_slug, skill_text)
        iteration = SkillIteration(
            name,
            slug=slug,
            description=description,
            param_keys=keys,
            template=(template or DEFAULT_TEMPLATE).strip() or DEFAULT_TEMPLATE,
            skill_source=skill_source,
            default_provider_id=default_provider_id,
            default_model=default_model,
            timeout_seconds=_clamp_timeout(timeout_seconds),
            context_window=_normalize_window(context_window),
            judge_enabled=judge_enabled,
            judge_provider_id=judge_provider_id,
            judge_model=judge_model,
            judge_rubric=judge_rubric,
        )
        self._store.upsert_skill_iteration(iteration.to_dict())
        v1 = SkillVersion(iteration.id, 1, text, skill_name=skill_name, skill_slug=slug)
        self._store.upsert_skill_version(v1.to_dict())
        self._write_version_files(v1.id, files or [])
        # 默认测试集 + 首个用例, 让用户创建后即可发起运行
        default_set = SkillTestSet(iteration.id, "默认测试集")
        self._store.upsert_skill_test_set(default_set.to_dict())
        init = {k: str((initial_params or {}).get(k, "")) for k in keys}
        self._store.upsert_skill_test_case(
            SkillTestCase(default_set.id, name="用例 1", params=init, sort_order=0).to_dict()
        )
        return iteration

    def get_iteration(self, iteration_id: str) -> SkillIteration:
        data = self._store.get_skill_iteration(iteration_id)
        if data is None:
            raise SkillIterationNotFoundError(f"迭代任务不存在: {iteration_id}")
        return SkillIteration.from_dict(data)

    def list_iterations(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        all_runs = self._store.list_skill_tests()
        for it in self._store.list_skill_iterations():
            iid = it["id"]
            vs = self._store.list_skill_versions(iid)
            sets = self._store.list_skill_test_sets(iid)
            runs = [r for r in all_runs if r.get("iteration_id") == iid]
            latest = vs[-1]["version"] if vs else 0
            last_status = runs[-1].get("status") if runs else None
            out.append(
                {
                    **it,
                    "version_count": len(vs),
                    "latest_version": latest,
                    "set_count": len(sets),
                    "run_count": len(runs),
                    "last_run_status": last_status,
                }
            )
        return out

    def update_iteration(self, iteration_id: str, fields: dict[str, Any]) -> SkillIteration:
        it = self.get_iteration(iteration_id)
        mutable = {
            "name", "description", "template", "default_provider_id", "default_model",
            "timeout_seconds", "context_window", "judge_enabled", "judge_provider_id",
            "judge_model", "judge_rubric",
        }
        for key, value in fields.items():
            if key == "context_window":
                it.context_window = _normalize_window(value)
                continue
            if key not in mutable or value is None:
                continue
            if key == "timeout_seconds":
                value = _clamp_timeout(value)
            if key == "judge_enabled":
                value = bool(value)
            setattr(it, key, value)
        it.updated_at = _now()
        self._store.upsert_skill_iteration(it.to_dict())
        return it

    #: 模板内置变量, 不能作为入参键 (否则渲染时会被内置值覆盖)
    _RESERVED_PARAM_KEYS = frozenset({"skill_name", "skill_slug", "params_json"})

    def add_param_keys(self, iteration_id: str, keys: list[str]) -> SkillIteration:
        """追加入参键: 仅限尚未产生运行记录的迭代, 已有用例自动补空值."""
        it = self.get_iteration(iteration_id)
        if any(r.get("iteration_id") == iteration_id for r in self._store.list_skill_tests()):
            raise SkillIterationConflictError("该迭代已有运行记录, 入参键不可再改")
        added: list[str] = []
        for raw in keys or []:
            k = str(raw).strip()
            if not k or k in it.param_keys or k in added:
                continue
            if k in self._RESERVED_PARAM_KEYS:
                raise SkillIterationValidationError(f"{k} 为模板内置变量, 不能作为入参键")
            added.append(k)
        if not added:
            raise SkillIterationValidationError("请输入新的入参键")
        it.param_keys = list(it.param_keys) + added
        for s in self._store.list_skill_test_sets(iteration_id):
            for c in self._store.list_skill_test_cases(s["id"]):
                params = dict(c.get("params") or {})
                missing = [k for k in added if k not in params]
                if not missing:
                    continue
                for k in missing:
                    params[k] = ""
                case = SkillTestCase.from_dict({**c, "params": params})
                self._store.upsert_skill_test_case(case.to_dict())
        it.updated_at = _now()
        self._store.upsert_skill_iteration(it.to_dict())
        return it

    def delete_iteration(self, iteration_id: str) -> None:
        self.get_iteration(iteration_id)
        if any(
            b.get("status") in ("preparing", "running")
            for b in self._store.list_skill_test_batches(iteration_id)
        ):
            raise SkillIterationConflictError("有批次正在运行, 请先停止或等待结束后再删除")
        runs = [r for r in self._store.list_skill_tests() if r.get("iteration_id") == iteration_id]
        for r in runs:
            try:
                self._runs.delete(r["id"])
            except Exception:
                logger.exception("delete run failed: %s", r["id"])
        for s in self._store.list_skill_test_sets(iteration_id):
            for c in self._store.list_skill_test_cases(s["id"]):
                self._store.delete_skill_test_case(c["id"])
            self._store.delete_skill_test_set(s["id"])
        for v in self._store.list_skill_versions(iteration_id):
            self._clear_version_files(v["id"])
            self._store.delete_skill_version(v["id"])
        for b in self._store.list_skill_test_batches(iteration_id):
            self._store.delete_skill_test_batch(b["id"])
        self._store.delete_skill_iteration(iteration_id)

    def get_detail(self, iteration_id: str) -> dict[str, Any]:
        it = self.get_iteration(iteration_id)
        versions = self._store.list_skill_versions(iteration_id)
        sets = []
        for s in self._store.list_skill_test_sets(iteration_id):
            cases = self._store.list_skill_test_cases(s["id"])
            sets.append({**s, "case_count": len(cases)})
        batches = self._store.list_skill_test_batches(iteration_id)
        has_runs = any(
            r.get("iteration_id") == iteration_id
            for r in self._store.list_skill_tests()
        )
        return {
            "iteration": it.to_dict(),
            "versions": versions,
            "test_sets": sets,
            "batches": list(reversed(batches))[:50],
            "has_runs": has_runs,
        }

    # ------------------------------------------------------------- versions

    def list_versions(self, iteration_id: str) -> list[dict[str, Any]]:
        self.get_iteration(iteration_id)
        return self._store.list_skill_versions(iteration_id)

    def add_version(
        self, iteration_id: str, *, skill_text: str, change_note: str = "",
        files: list[dict[str, Any]] | None = None, copy_from_version_id: str | None = None,
    ) -> SkillVersion:
        it = self.get_iteration(iteration_id)
        text = (skill_text or "").strip()
        if not text:
            raise SkillIterationValidationError("skill 内容不能为空")
        text, normalized = _pin_skill_name(text, it.slug)
        meta, _body = _parse_frontmatter(text)
        name = (meta.get("name") or "").strip() or it.slug
        if copy_from_version_id:
            src_version = self.get_version(copy_from_version_id)
            if src_version.iteration_id != iteration_id:
                raise SkillIterationValidationError("复制的源版本不属于该迭代")
        with self._lock:
            existing = self._store.list_skill_versions(iteration_id)
            next_version = (existing[-1]["version"] if existing else 0) + 1
            version = SkillVersion(
                iteration_id, next_version, text,
                skill_name=name, skill_slug=it.slug, change_note=change_note,
            )
            version.name_normalized = normalized
            self._store.upsert_skill_version(version.to_dict())
        if files is None:
            src = copy_from_version_id or (existing[-1]["id"] if existing else None)
            files = self._read_version_files(src) if src else []
        self._write_version_files(version.id, files)
        return version

    def get_version(self, version_id: str) -> SkillVersion:
        data = self._store.get_skill_version(version_id)
        if data is None:
            raise SkillIterationNotFoundError(f"版本不存在: {version_id}")
        return SkillVersion.from_dict(data)

    def delete_version(self, version_id: str) -> None:
        v = self.get_version(version_id)
        versions = self._store.list_skill_versions(v.iteration_id)
        if len(versions) <= 1:
            raise SkillIterationConflictError("不能删除最后一个版本")
        if self._is_version_frozen(version_id):
            raise SkillIterationConflictError("该版本已有运行或批次记录, 不能删除")
        self._clear_version_files(version_id)
        self._store.delete_skill_version(version_id)

    def _is_version_frozen(self, version_id: str) -> bool:
        """版本被任意运行或批次引用后即冻结, 技能包不可再修改 (保证可复现)."""
        if any(r.get("version_id") == version_id for r in self._store.list_skill_tests()):
            return True
        v = self.get_version(version_id)
        return any(
            b.get("version_id") == version_id
            for b in self._store.list_skill_test_batches(v.iteration_id)
        )

    # ------------------------------------------------------ skill package files

    _MAX_FILE_SIZE = 5 * 1024 * 1024
    _MAX_PACKAGE_SIZE = 50 * 1024 * 1024
    _MAX_FILE_COUNT = 300

    @staticmethod
    def _safe_rel(path: str) -> str:
        rel = (path or "").replace("\\", "/").strip()
        if not rel or rel.startswith("/") or ".." in rel.split("/"):
            raise SkillIterationValidationError(f"非法文件路径: {path}")
        return rel

    def _pkg_dir(self, version_id: str) -> str:
        return os.path.join(self._pkg_root, version_id)

    def _write_version_files(self, version_id: str, files: list[dict[str, Any]]) -> None:
        if not files:
            return
        if len(files) > self._MAX_FILE_COUNT:
            raise SkillIterationValidationError(f"文件数超过上限 {self._MAX_FILE_COUNT}")
        pkg = self._pkg_dir(version_id)
        total = 0
        for f in files:
            rel = self._safe_rel(f.get("path", ""))
            if rel == "SKILL.md":
                continue
            encoding = f.get("encoding") or "text"
            content = f.get("content") or ""
            if encoding == "base64":
                try:
                    data = base64.b64decode(content)
                except Exception as exc:
                    raise SkillIterationValidationError(f"base64 解码失败: {rel}") from exc
            else:
                data = str(content).encode("utf-8")
            if len(data) > self._MAX_FILE_SIZE:
                raise SkillIterationValidationError(f"文件过大: {rel}")
            total += len(data)
            if total > self._MAX_PACKAGE_SIZE:
                raise SkillIterationValidationError("技能包总大小超过上限")
            full = os.path.join(pkg, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as fh:
                fh.write(data)
            self._store.upsert_skill_version_file(
                SkillVersionFile(version_id, rel, size=len(data), encoding=encoding).to_dict()
            )

    def _read_version_files(self, version_id: str) -> list[dict[str, Any]]:
        pkg = self._pkg_dir(version_id)
        out: list[dict[str, Any]] = []
        for row in self._store.list_skill_version_files(version_id):
            rel = row["path"]
            full = os.path.join(pkg, rel)
            if not os.path.isfile(full):
                continue
            with open(full, "rb") as fh:
                data = fh.read()
            encoding = row.get("encoding") or "text"
            content = (
                base64.b64encode(data).decode("ascii")
                if encoding == "base64"
                else data.decode("utf-8", "replace")
            )
            out.append({"path": rel, "content": content, "encoding": encoding, "size": len(data)})
        return out

    def list_version_files(self, version_id: str) -> list[dict[str, Any]]:
        self.get_version(version_id)
        return self._read_version_files(version_id)

    def add_version_file(
        self, version_id: str, *, path: str, content: str, encoding: str = "text"
    ) -> dict[str, Any]:
        self.get_version(version_id)
        if self._is_version_frozen(version_id):
            raise SkillIterationConflictError("该版本已被运行或批次引用, 技能包不可再修改")
        self._write_version_files(version_id, [{"path": path, "content": content, "encoding": encoding}])
        return {"path": self._safe_rel(path), "encoding": encoding}

    def delete_version_file(self, version_id: str, path: str) -> None:
        self.get_version(version_id)
        if self._is_version_frozen(version_id):
            raise SkillIterationConflictError("该版本已被运行或批次引用, 技能包不可再修改")
        rel = self._safe_rel(path)
        for row in self._store.list_skill_version_files(version_id):
            if row["path"] == rel:
                self._store.delete_skill_version_file(row["id"])
        full = os.path.join(self._pkg_dir(version_id), rel)
        if os.path.isfile(full):
            os.remove(full)

    def _clear_version_files(self, version_id: str) -> None:
        self._store.delete_skill_version_files(version_id)
        pkg = self._pkg_dir(version_id)
        if os.path.isdir(pkg):
            shutil.rmtree(pkg, ignore_errors=True)

    def build_version_zip(self, iteration_id: str, version_id: str) -> tuple[bytes, str]:
        """把整个版本技能包 (SKILL.md + 附加文件) 打成 zip, 返回 (内容, 建议文件名)."""
        v = self.get_version(version_id)
        if v.iteration_id != iteration_id:
            raise SkillIterationNotFoundError("版本不存在")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("SKILL.md", v.skill_text or "")
            pkg = self._pkg_dir(version_id)
            for row in self._store.list_skill_version_files(version_id):
                rel = row["path"]
                if rel == "SKILL.md":
                    continue
                full = os.path.join(pkg, rel)
                if os.path.isfile(full):
                    z.write(full, rel)
        slug = _derive_slug(v.skill_slug or v.skill_name)
        return buf.getvalue(), f"{slug}-v{v.version}.zip"

    def extract_zip(self, data: bytes) -> dict[str, Any]:
        if len(data) > self._MAX_PACKAGE_SIZE:
            raise SkillIterationValidationError("zip 超过大小上限")
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
        except Exception as exc:
            raise SkillIterationValidationError("无法解析 zip") from exc
        names = [n for n in zf.namelist() if not n.endswith("/")]
        if len(names) > self._MAX_FILE_COUNT:
            raise SkillIterationValidationError("zip 文件数超过上限")
        norm_names = [n.replace("\\", "/") for n in names]
        prefix = os.path.commonprefix(norm_names)
        prefix = prefix[: prefix.rfind("/") + 1] if "/" in prefix else ""
        files: list[dict[str, Any]] = []
        skill_text = ""
        total = 0
        for n, norm in zip(names, norm_names):
            rel = self._safe_rel(norm[len(prefix):] if prefix and norm.startswith(prefix) else norm)
            raw = zf.read(n)
            if len(raw) > self._MAX_FILE_SIZE:
                raise SkillIterationValidationError(f"文件过大: {rel}")
            total += len(raw)
            if total > self._MAX_PACKAGE_SIZE:
                raise SkillIterationValidationError("技能包总大小超过上限")
            if rel == "SKILL.md":
                skill_text = raw.decode("utf-8", "replace")
                continue
            try:
                content = raw.decode("utf-8")
                encoding = "base64" if "\x00" in content[:8000] else "text"
            except UnicodeDecodeError:
                encoding = "base64"
            if encoding == "base64":
                content = base64.b64encode(raw).decode("ascii")
            files.append({"path": rel, "content": content, "encoding": encoding})
        if not skill_text.strip():
            raise SkillIterationValidationError("zip 内未找到 SKILL.md")
        meta, _body = _parse_frontmatter(skill_text)
        name = (meta.get("name") or "").strip()
        if not name:
            raise SkillIterationValidationError("SKILL.md frontmatter 缺少 name")
        return {
            "skill_text": skill_text, "skill_name": name,
            "skill_slug": _derive_slug(name), "files": files,
        }

    # ------------------------------------------------------------ test sets

    def list_sets(self, iteration_id: str) -> list[dict[str, Any]]:
        self.get_iteration(iteration_id)
        out = []
        for s in self._store.list_skill_test_sets(iteration_id):
            out.append({**s, "case_count": len(self._store.list_skill_test_cases(s["id"]))})
        return out

    def add_set(self, iteration_id: str, *, name: str, description: str = "") -> SkillTestSet:
        self.get_iteration(iteration_id)
        name = (name or "").strip()
        if not name:
            raise SkillIterationValidationError("测试集名称不能为空")
        s = SkillTestSet(iteration_id, name, description=description)
        self._store.upsert_skill_test_set(s.to_dict())
        return s

    def get_set(self, set_id: str) -> SkillTestSet:
        data = self._store.get_skill_test_set(set_id)
        if data is None:
            raise SkillIterationNotFoundError(f"测试集不存在: {set_id}")
        return SkillTestSet.from_dict(data)

    def update_set(self, set_id: str, *, name: str | None = None, description: str | None = None) -> SkillTestSet:
        s = self.get_set(set_id)
        if name is not None:
            name = name.strip()
            if not name:
                raise SkillIterationValidationError("测试集名称不能为空")
            s.name = name
        if description is not None:
            s.description = description
        self._store.upsert_skill_test_set(s.to_dict())
        return s

    def delete_set(self, set_id: str) -> None:
        self.get_set(set_id)
        referenced = [r for r in self._store.list_skill_tests() if r.get("test_set_id") == set_id]
        if referenced:
            raise SkillIterationConflictError("该测试集已有运行记录, 不能删除")
        for c in self._store.list_skill_test_cases(set_id):
            self._store.delete_skill_test_case(c["id"])
        self._store.delete_skill_test_set(set_id)

    # ---------------------------------------------------------------- cases

    def _validate_case_params(self, iteration_id: str, params: dict[str, str]) -> dict[str, str]:
        it = self.get_iteration(iteration_id)
        params = {str(k): str(v) for k, v in (params or {}).items()}
        expected = set(it.param_keys)
        got = set(params.keys())
        if got != expected:
            missing = sorted(expected - got)
            extra = sorted(got - expected)
            raise SkillIterationValidationError(
                f"用例入参键须与迭代一致; 缺少: {missing or '无'}; 多余: {extra or '无'}"
            )
        return params

    def list_cases(self, set_id: str) -> list[dict[str, Any]]:
        self.get_set(set_id)
        return self._store.list_skill_test_cases(set_id)

    def add_case(
        self, set_id: str, *, name: str = "", params: dict[str, str] | None = None, expected: str = ""
    ) -> SkillTestCase:
        s = self.get_set(set_id)
        params = self._validate_case_params(s.iteration_id, params or {})
        existing = self._store.list_skill_test_cases(set_id)
        order = (existing[-1]["sort_order"] if existing else -1) + 1
        case = SkillTestCase(set_id, name=name, params=params, expected=expected, sort_order=order)
        self._store.upsert_skill_test_case(case.to_dict())
        return case

    def get_case(self, case_id: str) -> SkillTestCase:
        data = self._store.get_skill_test_case(case_id)
        if data is None:
            raise SkillIterationNotFoundError(f"用例不存在: {case_id}")
        return SkillTestCase.from_dict(data)

    def update_case(
        self, case_id: str, *, name: str | None = None,
        params: dict[str, str] | None = None, expected: str | None = None,
    ) -> SkillTestCase:
        case = self.get_case(case_id)
        s = self.get_set(case.test_set_id)
        if name is not None:
            case.name = name
        if params is not None:
            case.params = self._validate_case_params(s.iteration_id, params)
        if expected is not None:
            case.expected = expected
        self._store.upsert_skill_test_case(case.to_dict())
        return case

    def delete_case(self, case_id: str) -> None:
        self.get_case(case_id)
        self._store.delete_skill_test_case(case_id)

    # ---------------------------------------------------------------- batch

    def start_batch(
        self,
        iteration_id: str,
        *,
        version_id: str,
        test_set_id: str,
        provider_id: str | None = None,
        model: str | None = None,
        context_window: int | None = None,
        timeout_seconds: int | None = None,
    ) -> SkillTestBatch:
        it = self.get_iteration(iteration_id)
        v = self.get_version(version_id)
        s = self.get_set(test_set_id)
        if v.iteration_id != iteration_id or s.iteration_id != iteration_id:
            raise SkillIterationValidationError("版本/测试集不属于该迭代")
        cases = self._store.list_skill_test_cases(test_set_id)
        if not cases:
            raise SkillIterationValidationError("测试集为空, 请先添加用例")
        snapshots = [
            snap for snap in (self._case_snapshot(c) for c in cases) if snap
        ]
        batch = SkillTestBatch(
            iteration_id, version_id, test_set_id,
            case_ids=[s["case_id"] for s in snapshots],
            case_snapshots=snapshots,
            status="preparing",
            total_cases=len(snapshots),
            provider_id=provider_id or it.default_provider_id,
            model=model or it.default_model or self._default_model(),
            context_window=(
                _normalize_window(context_window)
                if context_window is not None
                else it.context_window
            ),
            timeout_seconds=_clamp_timeout(timeout_seconds or it.timeout_seconds),
        )
        with self._lock:
            active = [
                b for b in self._store.list_skill_test_batches(iteration_id)
                if b.get("version_id") == version_id
                and b.get("test_set_id") == test_set_id
                and b.get("status") in ("preparing", "running")
            ]
            if active:
                raise SkillIterationConflictError("该版本与测试集已有批次在运行, 请等待结束或先停止")
            self._store.upsert_skill_test_batch(batch.to_dict())
            self._batch_stop[batch.id] = threading.Event()
        start_daemon(name=f"skill-batch-{batch.id[:8]}", target=self._run_batch, args=(batch.id,))
        return batch

    @staticmethod
    def _case_snapshot(case_data: dict[str, Any] | None) -> dict[str, Any] | None:
        if not case_data:
            return None
        return {
            "case_id": case_data["id"],
            "name": case_data.get("name") or "",
            "params": dict(case_data.get("params") or {}),
            "expected": case_data.get("expected") or "",
        }

    def _run_batch(self, batch_id: str) -> None:
        stop = self._batch_stop.get(batch_id) or threading.Event()
        try:
            batch = self._get_batch(batch_id)
            it = self.get_iteration(batch.iteration_id)
            v = self.get_version(batch.version_id)
            batch.status = "running"
            batch.started_at = _now()
            self._store.upsert_skill_test_batch(batch.to_dict())
            snapshots = batch.case_snapshots or [
                snap
                for snap in (
                    self._case_snapshot(self._store.get_skill_test_case(case_id))
                    for case_id in batch.case_ids
                )
                if snap
            ]
            for snap in snapshots:
                if stop.is_set() or self._closed:
                    break
                if self._store.get_skill_test_batch(batch_id) is None:
                    return
                case_id = snap["case_id"]
                run = self._runs.create(
                    name=f"{it.name} v{v.version} · {snap.get('name') or case_id[:8]}",
                    skill_source="inline",
                    skill_text=v.skill_text,
                    params=snap["params"],
                    template=it.template,
                    provider_id=batch.provider_id,
                    model=batch.model,
                    context_window=batch.context_window,
                    timeout_seconds=batch.timeout_seconds,
                    iteration_id=it.id,
                    version_id=v.id,
                    test_set_id=batch.test_set_id,
                    case_id=case_id,
                    batch_id=batch.id,
                )
                with self._lock:
                    self._batch_current[batch_id] = run.id
                    stopped_early = stop.is_set()
                if stopped_early:
                    try:
                        self._runs.stop(run.id)
                    except Exception:
                        logger.exception("stop run after batch stop failed: %s", run.id)
                self._wait_terminal(run.id, batch.timeout_seconds, stop)
                with self._lock:
                    self._batch_current.pop(batch_id, None)
            if self._store.get_skill_test_batch(batch_id) is None:
                return
            batch = self._get_batch(batch_id)
            if stop.is_set():
                batch.status = "stopped"
            else:
                runs = [
                    r for r in self._store.list_skill_tests()
                    if r.get("batch_id") == batch_id
                ]
                ok = sum(1 for r in runs if r.get("status") == "succeeded")
                failed = len(runs) - ok
                if batch.total_cases > 0 and ok == 0:
                    batch.status = "failed"
                    batch.error = "全部用例未成功"
                else:
                    batch.status = "succeeded"
                    if failed > 0:
                        batch.error = f"{failed}/{batch.total_cases} 个用例未成功"
            batch.finished_at = _now()
            self._store.upsert_skill_test_batch(batch.to_dict())
            self._notify_batch(batch)
        except Exception as exc:
            logger.exception("batch run failed: %s", batch_id)
            try:
                if self._store.get_skill_test_batch(batch_id) is None:
                    return
                batch = self._get_batch(batch_id)
                batch.status = "failed"
                batch.error = str(exc)
                batch.finished_at = _now()
                self._store.upsert_skill_test_batch(batch.to_dict())
                self._notify_batch(batch)
            except Exception:
                logger.exception("record batch failure failed: %s", batch_id)
        finally:
            with self._lock:
                self._batch_stop.pop(batch_id, None)
                self._batch_current.pop(batch_id, None)
                self._failed_notified.discard(batch_id)

    def _notify_batch(self, batch: SkillTestBatch) -> None:
        """批次终态推送 (停批是用户主动操作, 不推)."""
        notifier = self._notifier
        if notifier is None or batch.status not in ("succeeded", "failed"):
            return
        try:
            if not notifier.enabled("batch_finished"):
                return
            it = self.get_iteration(batch.iteration_id)
            v = self.get_version(batch.version_id)
            test_set = self.get_set(batch.test_set_id)
            runs = [
                r for r in self._store.list_skill_tests()
                if r.get("batch_id") == batch.id
            ]
            title, text = build_batch_message(
                iteration_name=it.name,
                version_number=v.version,
                test_set_name=test_set.name,
                batch=batch,
                runs=runs,
                base_url=notifier.base_url(),
            )
            notifier.send_async(title, text, mention_all=notifier.mention_all())
        except Exception:
            logger.exception("send batch notification failed: %s", batch.id)

    def _notify_run_failed(self, run: SkillTestRun, it: SkillIteration) -> None:
        """单条运行失败/超时推送; 同一批次只推首条, 避免刷屏与触发机器人限流."""
        notifier = self._notifier
        if notifier is None or run.status not in ("failed", "timeout"):
            return
        try:
            if not notifier.enabled("run_failed"):
                return
            key = run.batch_id or run.id
            with self._lock:
                if key in self._failed_notified:
                    return
                self._failed_notified.add(key)
            version_number = 0
            if run.version_id:
                try:
                    version_number = self.get_version(run.version_id).version
                except SkillIterationNotFoundError:
                    pass
            title, text = build_run_failed_message(
                iteration_name=it.name,
                version_number=version_number,
                run=run,
                base_url=notifier.base_url(),
            )
            notifier.send_async(title, text, mention_all=notifier.mention_all())
        except Exception:
            logger.exception("send run failure notification failed: %s", run.id)

    def _wait_terminal(self, run_id: str, timeout: int, stop: threading.Event) -> None:
        deadline = time.monotonic() + timeout + 120
        while not stop.is_set() and not self._closed:
            data = self._store.get_skill_test(run_id)
            if data and data.get("status") in TERMINAL_SKILL_TEST_STATUSES:
                return
            if time.monotonic() > deadline:
                try:
                    self._runs.stop(run_id)
                except Exception:
                    pass
                return
            time.sleep(_POLL_INTERVAL)

    def _get_batch(self, batch_id: str) -> SkillTestBatch:
        data = self._store.get_skill_test_batch(batch_id)
        if data is None:
            raise SkillIterationNotFoundError(f"批次不存在: {batch_id}")
        return SkillTestBatch.from_dict(data)

    def list_batches(self, iteration_id: str) -> list[dict[str, Any]]:
        self.get_iteration(iteration_id)
        return list(reversed(self._store.list_skill_test_batches(iteration_id)))

    def list_runs(
        self,
        iteration_id: str,
        *,
        version_id: str | None = None,
        test_set_id: str | None = None,
        batch_id: str | None = None,
    ) -> list[SkillTestRun]:
        self.get_iteration(iteration_id)
        return self._runs.list(
            iteration_id=iteration_id,
            version_id=version_id,
            test_set_id=test_set_id,
            batch_id=batch_id,
        )

    def stop_batch(self, batch_id: str) -> SkillTestBatch:
        batch = self._get_batch(batch_id)
        if batch.terminal:
            raise SkillIterationConflictError("批次已结束, 无需停止")
        with self._lock:
            ev = self._batch_stop.get(batch_id)
            current = self._batch_current.get(batch_id)
        if ev:
            ev.set()
        if current:
            try:
                self._runs.stop(current)
            except Exception:
                logger.exception("stop current run failed: %s", current)
        return self._get_batch(batch_id)

    # ----------------------------------------------------- finalize / judge

    def on_run_finalized(self, run: SkillTestRun) -> None:
        if run.batch_id:
            try:
                batch = self._get_batch(run.batch_id)
                if not batch.terminal:
                    batch.finished_cases = min(batch.finished_cases + 1, batch.total_cases)
                    self._store.upsert_skill_test_batch(batch.to_dict())
            except Exception:
                logger.exception("update batch progress failed: run=%s", run.id)
        if not run.iteration_id:
            return
        try:
            it = self.get_iteration(run.iteration_id)
        except SkillIterationNotFoundError:
            return
        if it.judge_enabled and run.status == "succeeded" and run.scored_by != "manual":
            start_daemon(name=f"skill-judge-{run.id[:8]}", target=self._judge_run, args=(run.id, False))
        self._notify_run_failed(run, it)

    def _judge_run(self, run_id: str, force: bool) -> None:
        try:
            run = self._runs.get(run_id)
            if not force and run.scored_by == "manual":
                return
            if not run.iteration_id:
                return
            it = self.get_iteration(run.iteration_id)
            expected = self._expected_for_run(run)
            verdict = judge_run(
                run=run, iteration=it, provider_settings=self._providers,
                expected=expected, default_model=self._default_model(),
            )
            fresh = self._runs.get(run_id)
            if not force and fresh.scored_by == "manual":
                return
            self._runs.set_score(
                run_id, verdict["score"], verdict["reason"],
                scored_by="ai", judge_error=verdict["judge_error"],
            )
        except Exception:
            logger.exception("judge run failed: %s", run_id)

    def _expected_for_run(self, run: SkillTestRun) -> str:
        """优先取批次快照里的期望输出 (运行/评判口径一致), 存量批次回退用例表."""
        if run.batch_id and run.case_id:
            try:
                batch = self._get_batch(run.batch_id)
            except SkillIterationNotFoundError:
                batch = None
            if batch is not None:
                for snap in batch.case_snapshots:
                    if snap.get("case_id") == run.case_id:
                        return snap.get("expected") or ""
        if run.case_id:
            case_data = self._store.get_skill_test_case(run.case_id)
            if case_data:
                return case_data.get("expected") or ""
        return ""

    def request_judge(self, run_id: str) -> None:
        run = self._runs.get(run_id)
        if not run.iteration_id:
            raise SkillIterationValidationError("该运行不属于迭代, 无法 AI 评判")
        start_daemon(name=f"skill-judge-{run_id[:8]}", target=self._judge_run, args=(run_id, True))

    # ----------------------------------------------------------- comparison

    def _effective_batch(
        self, iteration_id: str, version_id: str, test_set_id: str
    ) -> dict[str, Any] | None:
        """取该版本×测试集最近一个已成功完成的批次; 运行中/停止/失败批次不参与对比."""
        batches = [
            b for b in self._store.list_skill_test_batches(iteration_id)
            if b.get("version_id") == version_id
            and b.get("test_set_id") == test_set_id
            and b.get("status") == "succeeded"
        ]
        return batches[-1] if batches else None

    def _batch_runs(self, batch_id: str) -> list[dict[str, Any]]:
        return [
            r for r in self._store.list_skill_tests()
            if r.get("batch_id") == batch_id
        ]

    def _version_iteration(self, version_id: str) -> str:
        v = self.get_version(version_id)
        return v.iteration_id

    @staticmethod
    def _aggregate(version_id: str, batch_id: str, runs: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(runs)
        succeeded = sum(1 for r in runs if r.get("status") == "succeeded")
        scores = [r["score"] for r in runs if r.get("score") is not None]
        durations = [r.get("duration_ms") or 0 for r in runs]
        tokens = sum((r.get("input_tokens") or 0) + (r.get("output_tokens") or 0) for r in runs)
        costs = [r.get("cost_usd") or 0.0 for r in runs]
        return {
            "version_id": version_id,
            "batch_id": batch_id,
            "run_count": n,
            "succeeded_count": succeeded,
            "success_rate": (succeeded / n) if n else None,
            "avg_score": (sum(scores) / len(scores)) if scores else None,
            "scored_count": len(scores),
            "avg_duration_ms": (sum(durations) / n) if n else None,
            "total_tokens": tokens,
            "avg_cost_usd": (sum(costs) / n) if n else None,
        }

    def comparison(
        self,
        iteration_id: str,
        *,
        test_set_id: str,
        base_version_id: str | None = None,
        target_version_id: str | None = None,
    ) -> dict[str, Any]:
        self.get_iteration(iteration_id)
        versions = self._store.list_skill_versions(iteration_id)
        effective: dict[str, dict[str, Any] | None] = {}
        runs_by_version: dict[str, list[dict[str, Any]]] = {}
        case_sets: dict[str, set[str]] = {}
        for v in versions:
            batch = self._effective_batch(iteration_id, v["id"], test_set_id)
            effective[v["id"]] = batch
            if batch is None:
                runs_by_version[v["id"]] = []
                case_sets[v["id"]] = set()
                continue
            runs = self._batch_runs(batch["id"])
            runs_by_version[v["id"]] = runs
            case_sets[v["id"]] = {
                r.get("case_id") for r in runs if r.get("case_id")
            }
        active = [v["id"] for v in versions if effective[v["id"]] is not None]
        common_cases: set[str] = (
            set.intersection(*(case_sets[vid] for vid in active)) if active else set()
        )
        coverage_mismatch = len({frozenset(case_sets[vid]) for vid in active}) > 1
        metrics: list[dict[str, Any]] = []
        by_version: dict[str, dict[str, Any]] = {}
        for v in versions:
            batch = effective[v["id"]]
            if batch is None:
                m = {
                    "version_id": v["id"], "batch_id": None, "run_count": 0,
                    "succeeded_count": 0, "success_rate": None, "avg_score": None,
                    "scored_count": 0, "avg_duration_ms": None, "total_tokens": 0,
                    "avg_cost_usd": None,
                }
            else:
                runs = runs_by_version[v["id"]]
                if common_cases:
                    runs = [r for r in runs if r.get("case_id") in common_cases]
                m = self._aggregate(v["id"], batch["id"], runs)
            m["version"] = v["version"]
            by_version[v["id"]] = m
            metrics.append(m)
        base = base_version_id or (versions[0]["id"] if versions else None)
        base_m = by_version.get(base) if base else None
        # 公共用例为空且覆盖不一致时指标不可比, 不给出差值
        comparable = bool(common_cases) or not coverage_mismatch
        for m in metrics:
            m["is_base"] = m["version_id"] == base
            m["deltas"] = (
                self._deltas(base_m, m)
                if base_m and m["batch_id"] and comparable
                else None
            )
        cases = self._case_comparison(base, target_version_id, test_set_id)
        return {
            "test_set_id": test_set_id,
            "base_version_id": base,
            "target_version_id": target_version_id,
            "aligned_case_count": len(common_cases),
            "coverage_mismatch": coverage_mismatch,
            "versions": metrics,
            "cases": cases,
            "runs": self._test_set_runs(iteration_id, test_set_id, versions),
        }

    def _test_set_runs(
        self, iteration_id: str, test_set_id: str, versions: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """该测试集下每一次运行的分数明细 (含版本/用例/判决), 供对比页逐次查看."""
        version_numbers = {v["id"]: v["version"] for v in versions}
        case_names = {
            c["id"]: (c.get("name") or c["id"][:8])
            for c in self._store.list_skill_test_cases(test_set_id)
        }
        batch_status = {
            b["id"]: b.get("status")
            for b in self._store.list_skill_test_batches(iteration_id)
        }
        items: list[dict[str, Any]] = []
        for r in self._store.list_skill_tests():
            if r.get("iteration_id") != iteration_id or r.get("test_set_id") != test_set_id:
                continue
            case_id = r.get("case_id") or ""
            items.append({
                "run_id": r["id"],
                "name": r.get("name") or "",
                "batch_id": r.get("batch_id") or "",
                "batch_status": batch_status.get(r.get("batch_id") or ""),
                "version_id": r.get("version_id") or "",
                "version": version_numbers.get(r.get("version_id") or ""),
                "case_id": case_id,
                "case_name": case_names.get(case_id, ""),
                "status": r.get("status") or "",
                "verdict": r.get("verdict") or "pending",
                "score": r.get("score"),
                "scored_by": r.get("scored_by"),
                "duration_ms": r.get("duration_ms") or 0,
                "created_at": r.get("created_at") or "",
            })
        items.sort(key=lambda x: x["created_at"], reverse=True)
        return items

    @staticmethod
    def _deltas(base: dict[str, Any] | None, cur: dict[str, Any]) -> dict[str, Any] | None:
        if not base:
            return None

        def diff(key: str) -> float | None:
            a, b = base.get(key), cur.get(key)
            if a is None or b is None:
                return None
            return b - a

        return {
            "score": diff("avg_score"),
            "duration_ms": diff("avg_duration_ms"),
            "tokens": (cur["total_tokens"] - base["total_tokens"])
            if base.get("total_tokens") is not None else None,
            "cost_usd": diff("avg_cost_usd"),
            "success_rate": diff("success_rate"),
        }

    def _effective_runs_by_case(
        self, version_id: str, test_set_id: str
    ) -> dict[str, dict[str, Any]]:
        batch = self._effective_batch(
            self._version_iteration(version_id), version_id, test_set_id
        )
        if batch is None:
            return {}
        return {
            r.get("case_id"): r
            for r in self._batch_runs(batch["id"])
            if r.get("case_id")
        }

    def _case_comparison(
        self, base_version_id: str | None, target_version_id: str | None, test_set_id: str
    ) -> list[dict[str, Any]]:
        if not base_version_id or not target_version_id:
            return []
        base_runs = self._effective_runs_by_case(base_version_id, test_set_id)
        target_runs = self._effective_runs_by_case(target_version_id, test_set_id)
        cases = self._store.list_skill_test_cases(test_set_id)
        rows = []
        for c in cases:
            b = base_runs.get(c["id"])
            t = target_runs.get(c["id"])
            if not b and not t:
                continue
            score_delta = None
            if b and t and b.get("score") is not None and t.get("score") is not None:
                score_delta = t["score"] - b["score"]
            rows.append(
                {
                    "case_id": c["id"],
                    "case_name": c.get("name") or c["id"][:8],
                    "base": self._case_cell(b),
                    "target": self._case_cell(t),
                    "score_delta": score_delta,
                }
            )
        return rows

    @staticmethod
    def _case_cell(run: dict[str, Any] | None) -> dict[str, Any] | None:
        if not run:
            return None
        return {
            "run_id": run["id"],
            "score": run.get("score"),
            "status": run.get("status"),
            "duration_ms": run.get("duration_ms"),
            "cost_usd": run.get("cost_usd"),
        }