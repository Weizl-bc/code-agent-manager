"""Skill 测试服务 — 上传/参数化运行一个 skill, 采集各环节输入输出与证据.

每次运行:
    1. 把 skill 全文拷到独立工作区的 .claude/skills/<slug>/ (项目级 skill, 脚本不丢);
    2. 建一个独立 Claude Code 实例 (cwd=工作区), 切 bypass 无人值守;
    3. 入参原样写入工作区 inputs/, 模板下发文件路径 (正文不进 prompt);
    4. result/exit 监听判终态, 汇总证据 (skill 是否加载/触发、脚本退出码、产物);
    5. 停止实例但保留记录与对话历史, 供页面回看与人工判定。

trace 投影把实例事件流按 tool_use_id 配对成"阶段"(输入→输出), 供详情页时间线渲染。
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import shutil
import threading
import zipfile
from datetime import datetime, timezone
from typing import Any

from ..config.app_config import AppConfig
from ..config.skill_library import (
    SkillLibrary,
    SkillNotFound,
    _parse_frontmatter,
    atomic_write,
    render_skill_markdown,
)
from ..core.global_state import GlobalInstanceState
from ..core.process_manager import ProcessManager
from ..models.skill_test import SkillTestRun
from ..models.task_events import (
    TASK_SUBTYPES,
    task_fields_from_notification,
    task_fields_from_progress,
    task_fields_from_started,
    task_fields_from_updated,
)
from ..storage.base import Store
from ..utils.threading_utils import start_daemon
from .messaging import MessagingService

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT = 600
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")
_SLUG_SANITIZE_RE = re.compile(r"[^a-z0-9-]+")

_TEXT_EXTS = {
    ".md", ".txt", ".json", ".py", ".js", ".ts", ".tsx", ".jsx", ".csv",
    ".yaml", ".yml", ".html", ".css", ".log", ".xml", ".sh", ".bat", ".ps1",
    ".toml", ".ini", ".cfg", ".sql", ".java", ".go", ".rs", ".c", ".cpp",
    ".h", ".rb", ".php", ".vue", ".svelte", ".env", ".properties", ".rst",
}
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".bmp", ".ico"}
_TEXT_PREVIEW_CAP = 500_000


def _artifact_kind(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _TEXT_EXTS or ext == "":
        return "text"
    return "binary"

DEFAULT_TEMPLATE = (
    "请使用「{{skill_name}}」skill 完成下面的测试任务。\n\n"
    "入参文件 (JSON, 值为相对工作目录的文件路径):\n{{params_json}}\n\n"
    "要求:\n"
    "1. 直接读取上述文件获取入参, 不要要求用户重新粘贴内容;\n"
    "2. 严格按该 skill 的指引执行;\n"
    "3. 如需运行脚本, 使用脚本在本 skill 目录内的完整路径;\n"
    "4. 结束时汇报: 调用了哪些脚本、各自退出码、产物文件位置、最终结论。"
)

_INPUTS_DIR = "inputs"
_PARAM_STEM_RE = re.compile(r"[^A-Za-z0-9._-]+")
_PARAM_STEM_MAX = 64


class SkillTestNotFoundError(Exception):
    """测试运行不存在."""


class SkillTestValidationError(Exception):
    """入参/skill 校验失败."""


class SkillTestConflictError(Exception):
    """状态冲突 (如对终态运行再停止)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _derive_slug(name: str) -> str:
    s = _SLUG_SANITIZE_RE.sub("-", (name or "").strip().lower()).strip("-")
    s = re.sub(r"-{2,}", "-", s)[:64]
    if not s or not s[0].isalpha():
        s = f"skill-{s}" if s else "test-skill"
    return s[:64]


def _param_ext(value: str) -> str:
    head = value.lstrip()
    if head.startswith(("{", "[")):
        try:
            json.loads(value)
        except (json.JSONDecodeError, TypeError, ValueError):
            pass
        else:
            return ".json"
    if head.startswith(("#", "---\n", "---\r\n")):
        return ".md"
    return ".txt"


def _param_stem(key: str) -> str:
    stem = _PARAM_STEM_RE.sub("_", key).strip("._-")
    return (stem or "param")[:_PARAM_STEM_MAX]


def param_input_files(params: dict[str, str]) -> dict[str, str]:
    """每个入参落成工作区 inputs/ 下的文件, 返回 key -> 工作区相对路径."""
    files: dict[str, str] = {}
    used: set[str] = set()
    for key, value in params.items():
        stem = _param_stem(str(key))
        ext = _param_ext(value)
        name = f"{stem}{ext}"
        suffix = 2
        while name.lower() in used:
            name = f"{stem}-{suffix}{ext}"
            suffix += 1
        used.add(name.lower())
        files[str(key)] = f"{_INPUTS_DIR}/{name}"
    return files


def render_template(
    template: str,
    params: dict[str, str],
    skill_name: str,
    skill_slug: str,
    param_files: dict[str, str] | None = None,
) -> str:
    """把 {{key}} 替换为入参文件路径; params_json 为 key→路径映射.

    入参正文不进入 prompt: 运行前原样写入工作区 inputs/, 模型按路径自行读取.
    """
    files = param_files if param_files is not None else param_input_files(params)
    builtin = {
        "skill_name": skill_name,
        "skill_slug": skill_slug,
        "params_json": json.dumps(files, ensure_ascii=False, indent=2),
    }
    missing: list[str] = []

    def repl(m: re.Match[str]) -> str:
        key = m.group(1)
        if key in builtin:
            return builtin[key]
        if key in files:
            return files[key]
        missing.append(key)
        return m.group(0)

    rendered = _PLACEHOLDER_RE.sub(repl, template)
    if missing:
        raise SkillTestValidationError(f"模板缺少入参: {', '.join(sorted(set(missing)))}")
    return rendered


class SkillTestService:
    """skill 测试运行的编排与证据采集."""

    def __init__(
        self,
        *,
        store: Store,
        process_manager: ProcessManager,
        state: GlobalInstanceState,
        messaging: MessagingService,
        skill_library: SkillLibrary,
        data_dir: str | None = None,
    ) -> None:
        self._store = store
        self._pm = process_manager
        self._state = state
        self._messaging = messaging
        self._library = skill_library
        self._root = os.path.join(data_dir or AppConfig.DATA_DIR, "skill-tests")
        self._lock = threading.RLock()
        self._active: dict[str, str] = {}  # instance_id -> run_id
        self._timers: dict[str, threading.Timer] = {}
        self._closed = False
        self._finalize_hook: Any = None

    # ------------------------------------------------------------ lifecycle

    def start(self) -> None:
        self._state.add_result_listener(self._on_result)
        self._pm.add_exit_listener(self._on_exit)

    def shutdown(self) -> None:
        self._closed = True
        self._state.remove_result_listener(self._on_result)
        self._pm.remove_exit_listener(self._on_exit)
        with self._lock:
            for timer in self._timers.values():
                timer.cancel()
            self._timers.clear()

    def recover_interrupted(self) -> int:
        """服务重启后把残留 preparing/running 运行落为 failed (进程已不在)."""
        count = 0
        for data in self._store.list_skill_tests():
            if data.get("status") in ("preparing", "running"):
                run = SkillTestRun.from_dict(data)
                run.status = "failed"
                run.error = "服务重启, 运行中断"
                run.finished_at = _now()
                self._store.upsert_skill_test(run.to_dict())
                count += 1
        return count

    # --------------------------------------------------------------- access

    def get(self, run_id: str) -> SkillTestRun:
        data = self._store.get_skill_test(run_id)
        if data is None:
            raise SkillTestNotFoundError(f"测试运行不存在: {run_id}")
        return SkillTestRun.from_dict(data)

    def list(
        self,
        *,
        iteration_id: str | None = None,
        version_id: str | None = None,
        test_set_id: str | None = None,
        batch_id: str | None = None,
        legacy: bool = False,
    ) -> list[SkillTestRun]:
        runs = [SkillTestRun.from_dict(d) for d in self._store.list_skill_tests()]
        if legacy:
            runs = [r for r in runs if not r.iteration_id]
        if iteration_id:
            runs = [r for r in runs if r.iteration_id == iteration_id]
        if version_id:
            runs = [r for r in runs if r.version_id == version_id]
        if test_set_id:
            runs = [r for r in runs if r.test_set_id == test_set_id]
        if batch_id:
            runs = [r for r in runs if r.batch_id == batch_id]
        return runs

    def set_finalize_hook(self, hook: Any) -> None:
        """注册运行终态后的回调 (迭代服务用于推进批次进度与触发 AI 评委)."""
        self._finalize_hook = hook

    def set_score(
        self,
        run_id: str,
        score: float | None,
        reason: str = "",
        scored_by: str = "manual",
        judge_error: str | None = None,
    ) -> SkillTestRun:
        run = self.get(run_id)
        if score is not None:
            score = float(score)
            if not (0.0 <= score <= 100.0):
                raise SkillTestValidationError("评分须在 0-100 之间")
        run.score = score
        run.score_reason = (reason or "")[:2000]
        run.scored_by = scored_by
        run.judge_error = judge_error
        run.judged_at = _now()
        self._save(run)
        return run

    def _save(self, run: SkillTestRun) -> None:
        self._store.upsert_skill_test(run.to_dict())

    # --------------------------------------------------------------- create

    def create(
        self,
        *,
        name: str,
        skill_source: str = "inline",
        skill_slug: str | None = None,
        skill_text: str | None = None,
        params: dict[str, str] | None = None,
        template: str | None = None,
        provider_id: str | None = None,
        model: str | None = None,
        context_window: int | None = None,
        timeout_seconds: int = _DEFAULT_TIMEOUT,
        iteration_id: str | None = None,
        version_id: str | None = None,
        test_set_id: str | None = None,
        case_id: str | None = None,
        batch_id: str | None = None,
    ) -> SkillTestRun:
        name = (name or "").strip()
        if not name:
            raise SkillTestValidationError("测试名称不能为空")
        params = {str(k): str(v) for k, v in (params or {}).items()}
        template = (template or DEFAULT_TEMPLATE).strip() or DEFAULT_TEMPLATE

        resolved_slug, resolved_name, description, text = self._resolve_skill(
            skill_source, skill_slug, skill_text
        )
        rendered = render_template(template, params, resolved_name, resolved_slug)
        warnings = []
        if "${CLAUDE_PLUGIN_ROOT}" in text:
            warnings.append(
                "SKILL.md 引用了 ${CLAUDE_PLUGIN_ROOT}; 项目级 skill 不替换该变量, "
                "模型需靠 skill 基目录提示自行解析脚本路径, 请在 trace 中重点观察。"
            )

        run = SkillTestRun(
            name=name,
            skill_slug=resolved_slug,
            skill_name=resolved_name,
            skill_description=description,
            skill_source=skill_source,
            skill_text=text,
            params=params,
            template=template,
            rendered_prompt=rendered,
            provider_id=provider_id,
            model=model,
            context_window=context_window,
            warnings=warnings,
            status="preparing",
            iteration_id=iteration_id,
            version_id=version_id,
            test_set_id=test_set_id,
            case_id=case_id,
            batch_id=batch_id,
        )
        run.workspace_path = os.path.join(self._root, run.id, "workspace")
        self._save(run)
        timeout = max(30, int(timeout_seconds or _DEFAULT_TIMEOUT))
        start_daemon(
            name=f"skill-test-{run.id[:8]}",
            target=self._provision_and_run,
            args=(run.id, timeout),
        )
        return run

    def _resolve_skill(
        self, source: str, slug: str | None, text: str | None
    ) -> tuple[str, str, str, str]:
        if source == "library":
            if not slug:
                raise SkillTestValidationError("从技能库测试时必须指定 slug")
            try:
                item = self._library.get_skill(slug)
            except SkillNotFound as exc:
                raise SkillTestValidationError(str(exc)) from exc
            full = render_skill_markdown(item["slug"], item["description"], item["body"])
            return item["slug"], item["slug"], item["description"], full
        if source != "inline":
            raise SkillTestValidationError(f"非法 skill 来源: {source}")
        text = (text or "").strip()
        if not text:
            raise SkillTestValidationError("skill 内容不能为空")
        meta, _body = _parse_frontmatter(text)
        name = (meta.get("name") or "").strip()
        description = (meta.get("description") or "").strip()
        if not name:
            raise SkillTestValidationError("SKILL.md frontmatter 缺少 name")
        if not description:
            raise SkillTestValidationError("SKILL.md frontmatter 缺少 description")
        resolved_slug = _derive_slug(name)
        return resolved_slug, name, description, text

    # ----------------------------------------------------------- provision

    def _provision_and_run(self, run_id: str, timeout: int) -> None:
        try:
            run = self.get(run_id)
            if run.status != "preparing":
                return
            skill_dir = os.path.join(run.workspace_path, ".claude", "skills", run.skill_slug)
            os.makedirs(skill_dir, exist_ok=True)
            atomic_write(os.path.join(skill_dir, "SKILL.md"), run.skill_text)
            self._install_version_files(run, skill_dir)
            self._write_param_files(run)

            instance = self._pm.create(
                name=f"skill-test-{run.skill_slug}-{run.id[:8]}",
                project_path=run.workspace_path,
                permission_mode="bypass",
                model=run.model,
                provider_id=run.provider_id,
                extra_env=(
                    {
                        "CLAUDE_CODE_MAX_CONTEXT_TOKENS": str(run.context_window),
                        "CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(run.context_window),
                    }
                    if run.context_window
                    else None
                ),
            )
            run.instance_id = instance.id
            self._save(run)
            with self._lock:
                self._active[instance.id] = run_id

            self._messaging.send(instance.id, run.rendered_prompt, mode="send")

            run.status = "running"
            run.started_at = _now()
            self._save(run)
            self._arm_timeout(run_id, instance.id, timeout)
        except Exception as exc:
            logger.exception("skill test provision failed: run=%s", run_id)
            try:
                run = self.get(run_id)
                run.status = "failed"
                run.error = str(exc)
                run.finished_at = _now()
                self._save(run)
            except Exception:
                logger.exception("record skill test failure failed: run=%s", run_id)

    def _write_param_files(self, run: SkillTestRun) -> None:
        """启动前把入参原样写入工作区 inputs/, prompt 只携带文件路径."""
        for key, rel in param_input_files(run.params).items():
            dest = os.path.join(run.workspace_path, *rel.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            atomic_write(dest, run.params[key])

    def _install_version_files(self, run: SkillTestRun, skill_dir: str) -> None:
        """把版本技能包的附加文件 (scripts/reference) 拷入工作区 skill 目录."""
        if not run.version_id:
            return
        try:
            rows = self._store.list_skill_version_files(run.version_id)
        except Exception:
            logger.exception("list version files failed: run=%s", run.id)
            return
        pkg = os.path.join(os.path.dirname(self._root), "skill-packages", run.version_id)
        for row in rows:
            rel = str(row.get("path") or "").replace("\\", "/")
            if not rel or rel.startswith("/") or ".." in rel.split("/"):
                continue
            src = os.path.join(pkg, rel)
            if not os.path.isfile(src):
                continue
            dst = os.path.join(skill_dir, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            try:
                shutil.copyfile(src, dst)
            except Exception:
                logger.exception("install version file failed: %s", rel)

    def _arm_timeout(self, run_id: str, instance_id: str, timeout: int) -> None:
        def _fire() -> None:
            try:
                run = self.get(run_id)
            except SkillTestNotFoundError:
                return
            if run.status != "running":
                return
            logger.warning("skill test timeout: run=%s", run_id)
            try:
                self._messaging.interrupt(instance_id)
            except Exception:
                logger.exception("interrupt on timeout failed: run=%s", run_id)
            self._finalize(run_id, "timeout", None)

        timer = threading.Timer(timeout, _fire)
        timer.daemon = True
        with self._lock:
            self._timers[run_id] = timer
        timer.start()

    # ------------------------------------------------------------ listeners

    def _on_result(self, instance_id: str, result: dict[str, Any]) -> None:
        if self._closed:
            return
        with self._lock:
            run_id = self._active.get(instance_id)
        if run_id is None:
            return
        subtype = (result or {}).get("subtype") or "success"
        status = "succeeded" if subtype == "success" else "failed"
        self._finalize(run_id, status, result)

    def _on_exit(self, instance_id: str, returncode: int, reason: str) -> None:
        if self._closed:
            return
        with self._lock:
            run_id = self._active.get(instance_id)
        if run_id is None:
            return
        try:
            run = self.get(run_id)
        except SkillTestNotFoundError:
            return
        if run.terminal:
            return
        self._finalize(run_id, "failed", None, error=f"实例退出 ({reason}, code={returncode})")

    def _finalize(
        self,
        run_id: str,
        status: str,
        result: dict[str, Any] | None,
        *,
        error: str | None = None,
    ) -> None:
        with self._lock:
            try:
                run = self.get(run_id)
            except SkillTestNotFoundError:
                return
            if run.terminal:
                return
            instance_id = run.instance_id
            self._active.pop(instance_id, None)
            timer = self._timers.pop(run_id, None)
            if timer is not None:
                timer.cancel()

        run.status = status
        run.finished_at = _now()
        if error:
            run.error = error
        if result:
            run.cost_usd = float(result.get("total_cost_usd") or run.cost_usd)
            run.num_turns = int(result.get("num_turns") or run.num_turns)
        self._extract_result_metrics(run, result)
        # 收口仍活跃的子任务, 保证快照里的任务都是终态 (进程退出回调可能还没跑到)
        if instance_id:
            try:
                if self._state.has(instance_id):
                    self._state.finalize_active_tasks(
                        instance_id, status="killed", reason="skill-run-finished"
                    )
            except Exception:
                logger.exception("finalize active tasks failed: run=%s", run_id)
        try:
            run.evidence = self._collect_evidence(run)
        except Exception:
            logger.exception("collect evidence failed: run=%s", run_id)
        if result:
            run.evidence["result_subtype"] = result.get("subtype") or "success"
            stats = result.get("subagent_stats") or result.get("subagents") or result.get("agent_usage")
            if isinstance(stats, dict) and not run.evidence.get("subagent_stats"):
                run.evidence["subagent_stats"] = stats
        self._save(run)
        hook = self._finalize_hook
        if hook is not None:
            try:
                hook(run)
            except Exception:
                logger.exception("skill test finalize hook failed: run=%s", run_id)
        if instance_id:
            try:
                self._pm.terminate(instance_id)
            except Exception:
                logger.exception("terminate instance after finalize failed: %s", instance_id)

    def _extract_result_metrics(self, run: SkillTestRun, result: dict[str, Any] | None = None) -> None:
        """采集 token/耗时/最终文本. 优先用 result 监听器直传的帧 (可靠),
        缺省时回退到落库的 result 事件, 确保跑完的指标都能落库."""
        src: dict[str, Any] | None = None
        if isinstance(result, dict) and (result.get("usage") or result.get("duration_ms") is not None):
            src = result
        elif run.instance_id:
            try:
                for ev in self._store.query_events(run.instance_id):
                    if ev.get("type") == "result":
                        src = ev
            except Exception:
                logger.exception("query events for metrics failed: run=%s", run.id)
        if not src:
            return
        usage = src.get("usage")
        if isinstance(usage, dict):
            run.input_tokens = int(usage.get("input_tokens") or 0)
            run.output_tokens = int(usage.get("output_tokens") or 0)
            run.cache_read_tokens = int(usage.get("cache_read_input_tokens") or 0)
            run.cache_creation_tokens = int(usage.get("cache_creation_input_tokens") or 0)
        run.duration_ms = int(src.get("duration_ms") or 0)
        text = src.get("result")
        if isinstance(text, str):
            run.final_output = text

    # ------------------------------------------------------------- evidence

    def _collect_evidence(self, run: SkillTestRun) -> dict[str, Any]:
        events = self._store.query_events(run.instance_id) if run.instance_id else []
        skills_loaded: list[str] = []
        skill_invoked = False
        script_calls: list[dict[str, Any]] = []
        result_subtype = None
        tool_outputs: dict[str, dict[str, Any]] = {}
        for ev in events:
            etype = ev.get("type")
            if etype == "system" and ev.get("subtype") == "init":
                skills_loaded = list(ev.get("skills") or [])
            elif etype == "result":
                result_subtype = ev.get("subtype")
            for block in ev.get("blocks") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    name = block.get("name")
                    inp = block.get("input") or {}
                    if name == "Skill":
                        token = str(inp.get("skill") or inp.get("command") or "")
                        if run.skill_slug in token:
                            skill_invoked = True
                    elif name == "Bash":
                        script_calls.append(
                            {
                                "tool_use_id": block.get("id"),
                                "command": inp.get("command"),
                                "output": None,
                                "is_error": None,
                            }
                        )
                elif block.get("type") == "tool_result":
                    tool_outputs[str(block.get("tool_use_id"))] = {
                        "output": _stringify(block.get("content")),
                        "is_error": bool(block.get("is_error")),
                    }
        for call in script_calls:
            out = tool_outputs.get(str(call.get("tool_use_id")))
            if out:
                call["output"] = _truncate(out["output"], 2000)
                call["is_error"] = out["is_error"]
        compactions: list[dict[str, Any]] = []
        subtasks: list[dict[str, Any]] = []
        subagent_stats: dict[str, Any] | None = None
        if run.instance_id:
            # 压缩记录 + 子任务快照: 落进 evidence, 实例数据被清理后仍可回看
            try:
                compactions = self._store.list_compactions(run.instance_id, limit=200)
            except Exception:
                logger.exception("snapshot compactions failed: run=%s", run.id)
            try:
                subtasks = self._store.list_tasks(run.instance_id)
                subtasks = [
                    {**t, "prompt": _truncate(t["prompt"], 2000)}
                    if isinstance(t.get("prompt"), str) and len(t["prompt"]) > 2000
                    else t
                    for t in subtasks
                ]
            except Exception:
                logger.exception("snapshot subtasks failed: run=%s", run.id)
            try:
                if self._state.has(run.instance_id):
                    subagent_stats = self._state.tasks_snapshot(run.instance_id).get("stats")
            except Exception:
                logger.exception("snapshot subagent stats failed: run=%s", run.id)
        return {
            "skill_loaded": run.skill_slug in skills_loaded,
            "skills_loaded": skills_loaded,
            "skill_invoked": skill_invoked,
            "script_calls": script_calls,
            "result_subtype": result_subtype,
            "param_files": param_input_files(run.params),
            "artifacts": self._scan_artifacts(run.workspace_path),
            "compactions": compactions,
            "compaction_count": len(compactions),
            "subtasks": subtasks,
            "subtask_count": len(subtasks),
            "subagent_stats": subagent_stats,
        }

    @staticmethod
    def _scan_artifacts(workspace: str) -> list[str]:
        if not os.path.isdir(workspace):
            return []
        out: list[str] = []
        for root, dirs, files in os.walk(workspace):
            dirs[:] = [d for d in dirs if d != ".claude"]
            for f in files:
                rel = os.path.relpath(os.path.join(root, f), workspace)
                out.append(rel.replace("\\", "/"))
                if len(out) >= 200:
                    return out
        return out

    # ---------------------------------------------------------------- trace

    def trace(self, run_id: str) -> dict[str, Any]:
        run = self.get(run_id)
        events = self._store.query_events(run.instance_id) if run.instance_id else []
        stages: list[dict[str, Any]] = []
        by_tool_id: dict[str, dict[str, Any]] = {}
        subtask_stages: dict[str, dict[str, Any]] = {}
        for ev in events:
            etype = ev.get("type")
            subtype = ev.get("subtype")
            seq = ev.get("seq")
            created = ev.get("created_at")
            if etype == "system" and subtype == "init":
                stages.append(
                    {"kind": "init", "seq": seq, "created_at": created,
                     "skills": list(ev.get("skills") or [])}
                )
                continue
            if etype == "system" and subtype == "compact_boundary":
                meta = ev.get("compact_metadata") or ev.get("compactMetadata") or {}
                if not isinstance(meta, dict):
                    meta = {}
                stages.append(
                    {"kind": "compaction", "seq": seq, "created_at": created,
                     "trigger": meta.get("trigger"),
                     "pre_tokens": meta.get("pre_tokens"),
                     "post_tokens": meta.get("post_tokens"),
                     "dropped_tokens": meta.get("cumulative_dropped_tokens"),
                     "duration_ms": meta.get("duration_ms"),
                     "messages_summarized": meta.get("messages_summarized"),
                     "precomputed": meta.get("precomputed")}
                )
                continue
            if etype == "system" and subtype in TASK_SUBTYPES:
                task_id = str(ev.get("task_id") or "")
                if task_id:
                    stage = subtask_stages.get(task_id)
                    if stage is None:
                        stage = {
                            "kind": "subtask", "task_id": task_id,
                            "seq": seq, "created_at": created,
                            "status": "running", "event_count": 0,
                        }
                        subtask_stages[task_id] = stage
                        stages.append(stage)
                    if subtype == "task_started":
                        fields = task_fields_from_started(ev)
                    elif subtype == "task_progress":
                        fields = task_fields_from_progress(ev)
                    elif subtype == "task_updated":
                        fields = task_fields_from_updated(ev)
                    else:
                        fields = task_fields_from_notification(ev)
                    for key, value in fields.items():
                        if value is not None:
                            stage[key] = value
                    stage["last_seq"] = seq
                    stage["event_count"] = int(stage.get("event_count") or 0) + 1
                continue
            if etype == "result":
                stages.append(
                    {"kind": "result", "seq": seq, "created_at": created,
                     "subtype": ev.get("subtype"),
                     "cost_usd": ev.get("total_cost_usd"),
                     "num_turns": ev.get("num_turns"),
                     "duration_ms": ev.get("duration_ms"),
                     "usage": ev.get("usage")}
                )
                continue
            if ev.get("is_compact_summary") or ev.get("isCompactSummary"):
                stages.append(
                    {"kind": "compaction_summary", "seq": seq, "created_at": created,
                     "text": _stringify(ev.get("blocks") or []).strip(),
                     "repeats": bool(ev.get("repeats_compact_summary") or ev.get("repeatsCompactSummary"))}
                )
                continue
            for block in ev.get("blocks") or []:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "text" and block.get("text"):
                    kind = "user_message" if ev.get("direction") == "outbound" else "assistant_text"
                    stages.append(
                        {"kind": kind, "seq": seq, "created_at": created,
                         "text": block["text"]}
                    )
                elif btype == "tool_use":
                    stage = {
                        "kind": "tool_call", "seq": seq, "created_at": created,
                        "tool": block.get("name"), "input": block.get("input") or {},
                        "tool_use_id": block.get("id"),
                        "output": None, "is_error": None,
                    }
                    stages.append(stage)
                    if block.get("id"):
                        by_tool_id[str(block["id"])] = stage
                elif btype == "tool_result":
                    stage = by_tool_id.get(str(block.get("tool_use_id")))
                    if stage is not None:
                        stage["output"] = _stringify(block.get("content"))
                        stage["is_error"] = bool(block.get("is_error"))
                        stage["result_seq"] = seq
        return {"run_id": run_id, "instance_id": run.instance_id, "stages": stages}

    # -------------------------------------------------------------- actions

    def stop(self, run_id: str) -> SkillTestRun:
        run = self.get(run_id)
        if run.terminal:
            raise SkillTestConflictError("运行已结束, 无需停止")
        if run.instance_id:
            try:
                self._messaging.interrupt(run.instance_id)
            except Exception:
                logger.exception("interrupt failed: run=%s", run_id)
        self._finalize(run_id, "stopped", None)
        return self.get(run_id)

    def set_verdict(self, run_id: str, verdict: str, note: str = "") -> SkillTestRun:
        if verdict not in ("pending", "pass", "fail"):
            raise SkillTestValidationError(f"非法判定: {verdict}")
        run = self.get(run_id)
        run.verdict = verdict
        run.verdict_note = (note or "")[:2000]
        self._save(run)
        return run

    def rerun(self, run_id: str) -> SkillTestRun:
        src = self.get(run_id)
        return self.create(
            name=f"{src.name} (重跑)",
            skill_source="inline",
            skill_text=src.skill_text,
            params=src.params,
            template=src.template,
            provider_id=src.provider_id,
            model=src.model,
            context_window=src.context_window,
        )

    def delete(self, run_id: str) -> None:
        run = self.get(run_id)
        if run.instance_id:
            try:
                self._pm.purge(run.instance_id)
            except Exception:
                logger.exception("purge instance failed: run=%s", run_id)
        run_dir = os.path.join(self._root, run_id)
        if os.path.isdir(run_dir):
            shutil.rmtree(run_dir, ignore_errors=True)
        with self._lock:
            self._active.pop(run.instance_id, None)
            timer = self._timers.pop(run_id, None)
            if timer is not None:
                timer.cancel()
        self._store.delete_skill_test(run_id)

    # ------------------------------------------------------------- artifacts

    def _resolve_artifact(self, run: SkillTestRun, rel: str) -> str:
        """把相对产物路径解析为工作区内的绝对路径, 拒绝越界/绝对路径."""
        ws = os.path.realpath(run.workspace_path)
        rel = (rel or "").replace("\\", "/")
        if not rel or rel.startswith("/") or ".." in rel.split("/"):
            raise SkillTestValidationError("非法产物路径")
        full = os.path.realpath(os.path.join(ws, rel))
        if not (full == ws or full.startswith(ws + os.sep)):
            raise SkillTestValidationError("非法产物路径")
        if not os.path.isfile(full):
            raise SkillTestNotFoundError("产物文件不存在")
        return full

    def list_artifacts(self, run_id: str) -> dict[str, Any]:
        run = self.get(run_id)
        ws = run.workspace_path
        paths = run.evidence.get("artifacts") or self._scan_artifacts(ws)
        items: list[dict[str, Any]] = []
        for rel in paths:
            try:
                full = self._resolve_artifact(run, rel)
            except (SkillTestValidationError, SkillTestNotFoundError):
                continue
            items.append(
                {"path": rel, "size": os.path.getsize(full), "kind": _artifact_kind(rel)}
            )
        return {"items": items, "exists": os.path.isdir(ws)}

    def read_artifact_text(self, run_id: str, rel: str) -> dict[str, Any]:
        run = self.get(run_id)
        full = self._resolve_artifact(run, rel)
        with open(full, "rb") as f:
            data = f.read()
        if b"\x00" in data[:8000]:
            raise SkillTestValidationError("二进制文件不支持文本预览")
        text = data.decode("utf-8", "replace")
        truncated = len(text) > _TEXT_PREVIEW_CAP
        if truncated:
            text = text[:_TEXT_PREVIEW_CAP]
        ext = os.path.splitext(rel)[1].lower().lstrip(".")
        return {
            "path": rel, "content": text, "truncated": truncated,
            "language": ext or "text", "size": len(data),
        }

    def artifact_file(self, run_id: str, rel: str) -> tuple[str, str]:
        run = self.get(run_id)
        full = self._resolve_artifact(run, rel)
        return full, os.path.basename(full)

    def build_artifact_zip(self, run_id: str) -> bytes:
        run = self.get(run_id)
        paths = run.evidence.get("artifacts") or self._scan_artifacts(run.workspace_path)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for rel in paths:
                try:
                    full = self._resolve_artifact(run, rel)
                except (SkillTestValidationError, SkillTestNotFoundError):
                    continue
                z.write(full, rel)
        return buf.getvalue()


def _stringify(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    return str(content)


def _truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + "\n…(已截断)"