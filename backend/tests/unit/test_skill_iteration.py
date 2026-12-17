"""Skill 迭代框架单元测试 — 模型/存储/服务/评委 (全 tmp_path 隔离)."""

from __future__ import annotations

import io
import threading
import time
import urllib.error
import urllib.request

import pytest

from app.core.global_state import GlobalInstanceState
from app.models.skill_iteration import (
    SkillIteration,
    SkillTestBatch,
    SkillTestCase,
    SkillTestSet,
    SkillVersion,
)
from app.models.skill_test import TERMINAL_SKILL_TEST_STATUSES, SkillTestRun
from app.services import skill_judge
from app.services.skill_iteration_service import (
    SkillIterationConflictError,
    SkillIterationService,
    SkillIterationValidationError,
)
from app.services.skill_test_service import SkillTestService
from app.storage.sqlite_store import SQLiteStore
from tests.requirement_fakes import FakeMessaging, FakePM

SKILL_TEXT = "---\nname: demo-skill\ndescription: 演示 skill\n---\n\n# 正文\n按指引执行。"
SKILL_TEXT_V2 = "---\nname: demo-skill\ndescription: 演示 skill v2\n---\n\n# 正文 v2\n更严格。"


class FakeProviders:
    def resolve(self, provider_id):
        return {"base_url": "http://judge.local", "api_key": "k", "auth_token": ""}


class FakeModels:
    def get_state(self):
        return {"default_model": "judge-model"}


def build(tmp_path):
    store = SQLiteStore(str(tmp_path / "t.db"))
    store.connect()
    store.migrate()
    pm = FakePM(store)
    messaging = FakeMessaging()
    state = GlobalInstanceState(registry=None, store=store)
    lib = object()
    runs = SkillTestService(
        store=store, process_manager=pm, state=state, messaging=messaging,
        skill_library=lib, data_dir=str(tmp_path),
    )
    runs.start()
    it = SkillIterationService(
        store=store, skill_test_service=runs, provider_settings=FakeProviders(),
        skill_library=lib, model_settings=FakeModels(),
    )
    runs.set_finalize_hook(it.on_run_finalized)
    return store, pm, runs, it


def test_context_window_default_and_override(tmp_path):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(
        name="窗口", skill_text=SKILL_TEXT, param_keys=["a"], context_window=200_000,
    )
    assert it.get_iteration(iteration.id).context_window == 200_000
    default_set = it.list_sets(iteration.id)[0]
    v1 = it.list_versions(iteration.id)[0]

    b1 = it.start_batch(iteration.id, version_id=v1["id"], test_set_id=default_set["id"])
    assert b1.context_window == 200_000
    assert drive_batch(runs, store, 1)
    assert wait_batch(it, b1.id)
    assert pm.created[-1]["extra_env"] == {
        "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "200000",
        "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "200000",
    }
    run1 = [r for r in store.list_skill_tests() if r.get("batch_id") == b1.id][0]
    assert run1["context_window"] == 200_000

    b2 = it.start_batch(
        iteration.id, version_id=v1["id"], test_set_id=default_set["id"],
        context_window=150_000,
    )
    assert b2.context_window == 150_000
    assert drive_batch(runs, store, 2)
    assert pm.created[-1]["extra_env"] == {
        "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "150000",
        "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "150000",
    }

    with pytest.raises(SkillIterationValidationError):
        it.start_batch(
            iteration.id, version_id=v1["id"], test_set_id=default_set["id"],
            context_window=90_000,
        )
    with pytest.raises(SkillIterationValidationError):
        it.create_iteration(name="坏窗口", skill_text=SKILL_TEXT, context_window=50_000)
    # 更新为 null 表示清除
    updated = it.update_iteration(iteration.id, {"context_window": None})
    assert updated.context_window is None


def test_run_snapshot_and_trace_of_compactions_subtasks(tmp_path):
    store, pm, runs, it = build(tmp_path)
    run = runs.create(name="快照运行", skill_text=SKILL_TEXT, params={})
    iid = wait_instance(store, run.id)
    base = store.max_event_seq(iid)

    def add_event(offset, msg_type, subtype, data):
        store.append_event(iid, {
            "seq": base + offset, "type": msg_type, "subtype": subtype,
            "created_at": "2026-01-01T00:01:00+00:00", "data": data,
        })

    meta = {"trigger": "auto", "pre_tokens": 900, "post_tokens": 300,
            "cumulative_dropped_tokens": 600, "duration_ms": 2100,
            "messages_summarized": 8, "precomputed": False}
    add_event(1, "system", "compact_boundary", {"compact_metadata": meta})
    add_event(2, "system", "task_started", {
        "task_id": "t1", "tool_use_id": "tu1", "subagent_type": "Explore",
        "description": "检索资料", "status": "running",
    })
    add_event(3, "system", "task_notification", {
        "task_id": "t1", "status": "completed", "summary": "已完成",
        "usage": {"duration_ms": 1200, "total_tokens": 50, "tool_uses": 3},
    })
    add_event(4, "user", None, {
        "isCompactSummary": True, "blocks": [{"type": "text", "text": "历史摘要正文"}],
    })

    # 模拟落库的压缩记录与任务记录 (evidence 快照的数据来源)
    cid = store.start_compaction(iid, started_at="2026-01-01T00:00:59+00:00")
    store.apply_compaction_boundary(
        iid, completed_at="2026-01-01T00:01:00+00:00",
        data={"compact_metadata": meta}, compaction_id=cid,
    )
    store.attach_compaction_summary(
        iid, summary="历史摘要正文", summary_seq=base + 4, repeats=False,
        received_at="2026-01-01T00:01:01+00:00",
    )
    store.upsert_task({
        "instance_id": iid, "task_id": "t1", "status": "completed",
        "subagent_type": "Explore", "description": "检索资料", "summary": "已完成",
        "duration_ms": 1200, "total_tokens": 50, "tool_uses": 3,
        "started_at": "2026-01-01T00:01:00+00:00",
    })

    finalize_run(runs, store, run.id)
    fresh = runs.get(run.id)
    ev = fresh.evidence
    assert ev["compaction_count"] == 1
    assert ev["compactions"][0]["summary"] == "历史摘要正文"
    assert ev["compactions"][0]["pre_tokens"] == 900
    assert ev["subtask_count"] == 1
    assert ev["subtasks"][0]["task_id"] == "t1"
    assert ev["subtasks"][0]["status"] == "completed"

    stages = runs.trace(run.id)["stages"]
    kinds = [s["kind"] for s in stages]
    assert "compaction" in kinds and "compaction_summary" in kinds and "subtask" in kinds
    comp = next(s for s in stages if s["kind"] == "compaction")
    assert comp["trigger"] == "auto" and comp["pre_tokens"] == 900 and comp["post_tokens"] == 300
    sub = next(s for s in stages if s["kind"] == "subtask")
    assert sub["status"] == "completed" and sub["total_tokens"] == 50
    assert sub["event_count"] == 2 and sub["subagent_type"] == "Explore"
    summ = next(s for s in stages if s["kind"] == "compaction_summary")
    assert summ["text"] == "历史摘要正文" and summ["repeats"] is False


def test_params_are_written_to_workspace_inputs(tmp_path):
    store, pm, runs, it = build(tmp_path)
    prd = '{\n  "schema_version": 1,\n  "title": "原样写入"\n}'
    text = "# 标题\n\n正文"
    run = runs.create(
        name="落盘", skill_text=SKILL_TEXT,
        params={"prd_struct_json": prd, "prd_text": text},
        template="入参: {{params_json}}\n单键: {{prd_struct_json}}",
    )
    # prompt 只带路径, 不带正文
    assert run.rendered_prompt.count("inputs/prd_struct_json.json") == 2
    assert "inputs/prd_text.md" in run.rendered_prompt
    assert "schema_version" not in run.rendered_prompt
    wait_instance(store, run.id)
    ws = tmp_path / "skill-tests" / run.id / "workspace" / "inputs"
    assert (ws / "prd_struct_json.json").read_text(encoding="utf-8") == prd
    assert (ws / "prd_text.md").read_text(encoding="utf-8") == text


def test_param_input_files_sanitize_and_dedupe():
    from app.services.skill_test_service import param_input_files

    files = param_input_files({"a/b": "x", "a?b": "y", "list": "[1, 2]", "": "z"})
    assert files["a/b"] == "inputs/a_b.txt"
    assert files["a?b"] == "inputs/a_b-2.txt"
    assert files["list"] == "inputs/list.json"
    assert files[""] == "inputs/param.txt"


def test_add_param_keys_backfill_guard(tmp_path):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(name="补键", skill_text=SKILL_TEXT, param_keys=["a"])
    default_set = it.list_sets(iteration.id)[0]
    updated = it.add_param_keys(iteration.id, ["b", " c ", "b"])
    assert updated.param_keys == ["a", "b", "c"]
    case = it.list_cases(default_set["id"])[0]
    assert case["params"] == {"a": "", "b": "", "c": ""}
    it.update_case(case["id"], params={"a": "1", "b": "2", "c": "3"})
    updated2 = it.add_param_keys(iteration.id, ["d"])
    assert updated2.param_keys == ["a", "b", "c", "d"]
    assert it.list_cases(default_set["id"])[0]["params"] == {"a": "1", "b": "2", "c": "3", "d": ""}
    with pytest.raises(SkillIterationValidationError):
        it.add_param_keys(iteration.id, ["a"])
    with pytest.raises(SkillIterationValidationError):
        it.add_param_keys(iteration.id, ["params_json"])
    runs.create(name="r", skill_text=SKILL_TEXT, params={"a": "1", "b": "2", "c": "3", "d": ""}, iteration_id=iteration.id)
    with pytest.raises(SkillIterationConflictError):
        it.add_param_keys(iteration.id, ["e"])


def finalize_run(runs, store, run_id, *, output="done", subtype="success", duration=1234):
    data = store.get_skill_test(run_id)
    iid = data["instance_id"]
    seq = store.max_event_seq(iid) + 1
    store.append_event(iid, {
        "seq": seq, "type": "result", "subtype": subtype,
        "created_at": "2026-01-01T00:00:00+00:00",
        "data": {
            "usage": {"input_tokens": 10, "output_tokens": 20,
                      "cache_read_input_tokens": 1, "cache_creation_input_tokens": 2},
            "duration_ms": duration, "result": output,
            "total_cost_usd": 0.01, "num_turns": 2, "subtype": subtype,
        },
    })
    runs._on_result(iid, {"subtype": subtype, "total_cost_usd": 0.01, "num_turns": 2})


def wait_instance(store, run_id, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = store.get_skill_test(run_id)
        if data and data.get("instance_id"):
            return data["instance_id"]
        time.sleep(0.02)
    raise AssertionError("instance not provisioned")


def drive_batch(runs, store, expected, timeout=15):
    deadline = time.time() + timeout
    finalized = set()
    while time.time() < deadline:
        done = 0
        for r in store.list_skill_tests():
            if not r.get("batch_id"):
                continue
            if r["id"] not in finalized and r.get("instance_id") and r["status"] == "running":
                finalize_run(runs, store, r["id"])
                finalized.add(r["id"])
            if r["status"] in TERMINAL_SKILL_TEST_STATUSES:
                done += 1
        if done >= expected:
            return True
        time.sleep(0.03)
    return False


def wait_batch(it, batch_id, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if it._get_batch(batch_id).terminal:
            return True
        time.sleep(0.03)
    return False


# ------------------------------------------------------------------ models


def test_model_roundtrips():
    it = SkillIteration("demo", param_keys=["a", "b"], judge_enabled=True)
    assert SkillIteration.from_dict(it.to_dict()).param_keys == ["a", "b"]
    v = SkillVersion(it.id, 1, SKILL_TEXT)
    assert SkillVersion.from_dict(v.to_dict()).version == 1
    s = SkillTestSet(it.id, "set")
    c = SkillTestCase(s.id, params={"a": "1", "b": "2"})
    assert SkillTestCase.from_dict(c.to_dict()).params == {"a": "1", "b": "2"}
    b = SkillTestBatch(it.id, v.id, s.id, case_ids=[c.id], total_cases=1)
    assert SkillTestBatch.from_dict(b.to_dict()).case_ids == [c.id]
    snap = {"case_id": c.id, "name": "c", "params": {"a": "1", "b": "2"}, "expected": "e"}
    b2 = SkillTestBatch(it.id, v.id, s.id, case_snapshots=[snap], total_cases=1)
    assert b2.case_ids == [c.id] and b2.case_snapshots == [snap]
    assert SkillTestBatch.from_dict(b2.to_dict()).case_snapshots == [snap]
    r = SkillTestRun("r", "slug", "txt", iteration_id=it.id, score=88.5,
                     input_tokens=10, duration_ms=99, scored_by="ai")
    rr = SkillTestRun.from_dict(r.to_dict())
    assert rr.score == 88.5 and rr.input_tokens == 10 and rr.duration_ms == 99


def test_migration_and_store_crud(tmp_path):
    store = SQLiteStore(str(tmp_path / "m.db"))
    store.connect()
    applied = store.migrate()
    assert 11 in applied
    assert store.migrate() == []  # 幂等
    it = SkillIteration("demo", param_keys=["a"])
    store.upsert_skill_iteration(it.to_dict())
    assert store.get_skill_iteration(it.id)["param_keys"] == ["a"]
    assert store.get_skill_iteration(it.id)["judge_enabled"] is True
    v = SkillVersion(it.id, 1, SKILL_TEXT)
    store.upsert_skill_version(v.to_dict())
    assert len(store.list_skill_versions(it.id)) == 1
    # 旧 skill_tests 行 (无新字段) 仍可读写
    legacy = SkillTestRun("legacy", "slug", "txt")
    store.upsert_skill_test(legacy.to_dict())
    assert store.get_skill_test(legacy.id)["iteration_id"] is None


# ----------------------------------------------------------------- service


def test_create_iteration_and_schema_lock(tmp_path):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(name="迭代", skill_text=SKILL_TEXT, param_keys=["a", "b"])
    detail = it.get_detail(iteration.id)
    assert detail["iteration"]["param_keys"] == ["a", "b"]
    assert len(detail["versions"]) == 1
    assert len(detail["test_sets"]) == 1  # 默认测试集
    # 用例键集合须一致
    set_id = detail["test_sets"][0]["id"]
    with pytest.raises(SkillIterationValidationError):
        it.add_case(set_id, params={"a": "1"})  # 缺 b
    case = it.add_case(set_id, name="c1", params={"a": "1", "b": "2"})
    assert case.params == {"a": "1", "b": "2"}


def test_add_version_name_check(tmp_path):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(name="迭代", skill_text=SKILL_TEXT, param_keys=["a"])
    v2 = it.add_version(iteration.id, skill_text=SKILL_TEXT_V2, change_note="改进")
    assert v2.version == 2 and v2.name_normalized is False
    # name 不一致: 自动统一为迭代 slug, 不再拒绝
    bad = "---\nname: other-skill\ndescription: x\n---\n正文"
    v3 = it.add_version(iteration.id, skill_text=bad)
    assert v3.name_normalized is True
    assert v3.skill_slug == iteration.slug
    assert "name: demo-skill" in v3.skill_text and "other-skill" not in v3.skill_text
    # 缺 name: 自动补齐
    no_name = "---\ndescription: x\n---\n正文"
    v4 = it.add_version(iteration.id, skill_text=no_name)
    assert v4.name_normalized is True
    assert v4.skill_text.startswith("---\nname: demo-skill")
    # 缺 frontmatter: 拒绝
    with pytest.raises(SkillIterationValidationError):
        it.add_version(iteration.id, skill_text="正文")
    # 删到只剩最后一个再删则拦截
    it.delete_version(v2.id)
    for v in it.list_versions(iteration.id)[1:]:
        it.delete_version(v["id"])
    with pytest.raises(SkillIterationConflictError):
        it.delete_version(it.list_versions(iteration.id)[0]["id"])


def test_single_run_metrics(tmp_path):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(name="迭代", skill_text=SKILL_TEXT, param_keys=["a"])
    v1 = it.list_versions(iteration.id)[0]
    set_id = it.list_sets(iteration.id)[0]["id"]
    case = it.list_cases(set_id)[0]
    run = runs.create(
        name="r", skill_text=SKILL_TEXT, params=case["params"],
        iteration_id=iteration.id, version_id=v1["id"],
        test_set_id=set_id, case_id=case["id"],
    )
    wait_instance(store, run.id)
    finalize_run(runs, store, run.id, output="最终结论")
    got = runs.get(run.id)
    assert got.status == "succeeded"
    assert got.input_tokens == 10 and got.output_tokens == 20
    assert got.cache_read_tokens == 1 and got.duration_ms == 1234
    assert got.final_output == "最终结论"


def test_metrics_from_listener_dict_without_event(tmp_path):
    """加固验证: 即使没有落库 result 事件, 监听器直传的帧也能采到指标."""
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(name="迭代", skill_text=SKILL_TEXT, param_keys=["a"], judge_enabled=False)
    run = runs.create(name="r", skill_text=SKILL_TEXT, params={"a": "1"}, iteration_id=iteration.id)
    wait_instance(store, run.id)
    iid = store.get_skill_test(run.id)["instance_id"]
    runs._on_result(iid, {
        "subtype": "success", "total_cost_usd": 0.5, "num_turns": 7,
        "usage": {"input_tokens": 100, "output_tokens": 200,
                  "cache_read_input_tokens": 5, "cache_creation_input_tokens": 6},
        "duration_ms": 4321, "result": "最终答案",
    })
    got = runs.get(run.id)
    assert got.status == "succeeded"
    assert got.input_tokens == 100 and got.output_tokens == 200
    assert got.cache_read_tokens == 5 and got.cache_creation_tokens == 6
    assert got.duration_ms == 4321 and got.final_output == "最终答案"
    assert got.cost_usd == 0.5 and got.num_turns == 7


def test_batch_sequential_and_comparison(tmp_path):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(name="迭代", skill_text=SKILL_TEXT, param_keys=["a"], judge_enabled=False)
    set_id = it.list_sets(iteration.id)[0]["id"]
    it.add_case(set_id, name="c2", params={"a": "2"})
    v1 = it.list_versions(iteration.id)[0]
    v2 = it.add_version(iteration.id, skill_text=SKILL_TEXT_V2)
    b1 = it.start_batch(iteration.id, version_id=v1["id"], test_set_id=set_id)
    assert drive_batch(runs, store, 2)
    assert wait_batch(it, b1.id)
    b1g = it._get_batch(b1.id)
    assert b1g.status == "succeeded" and b1g.finished_cases == 2
    # v2 批次
    b2 = it.start_batch(iteration.id, version_id=v2.id, test_set_id=set_id)
    assert drive_batch(runs, store, 4)
    assert wait_batch(it, b2.id)
    # 手动给 v1 运行打分, 验证对比差值
    v1_runs = runs.list(batch_id=b1.id)
    for r in v1_runs:
        runs.set_score(r.id, 60, "一般", scored_by="manual")
    v2_runs = runs.list(batch_id=b2.id)
    for r in v2_runs:
        runs.set_score(r.id, 80, "更好", scored_by="manual")
    comp = it.comparison(iteration.id, test_set_id=set_id,
                         base_version_id=v1["id"], target_version_id=v2.id)
    by_v = {m["version_id"]: m for m in comp["versions"]}
    assert by_v[v1["id"]]["avg_score"] == 60
    assert by_v[v2.id]["avg_score"] == 80
    assert by_v[v2.id]["deltas"]["score"] == 20
    assert len(comp["cases"]) == 2
    assert comp["cases"][0]["score_delta"] == 20
    # 运行明细: 每次运行都带版本/用例/分数
    assert len(comp["runs"]) == 4
    assert {r["version_id"] for r in comp["runs"]} == {v1["id"], v2.id}
    assert sorted(r["score"] for r in comp["runs"]) == [60, 60, 80, 80]
    assert all(r["case_name"] for r in comp["runs"])
    assert all(r["verdict"] == "pending" for r in comp["runs"])


def test_batch_snapshot_isolates_case_edits(tmp_path):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(name="快照", skill_text=SKILL_TEXT, param_keys=["a"], judge_enabled=False)
    set_id = it.list_sets(iteration.id)[0]["id"]
    case = it.list_cases(set_id)[0]
    it.update_case(case["id"], params={"a": "old"}, expected="旧期望")
    v1 = it.list_versions(iteration.id)[0]
    batch = it.start_batch(iteration.id, version_id=v1["id"], test_set_id=set_id)
    stored = it._get_batch(batch.id)
    assert stored.case_snapshots[0]["params"] == {"a": "old"}
    assert stored.case_snapshots[0]["expected"] == "旧期望"
    # 批次启动后改用例, 不影响已快照批次
    it.update_case(case["id"], params={"a": "new"}, expected="新期望")
    assert drive_batch(runs, store, 1)
    assert wait_batch(it, batch.id)
    batch_runs = runs.list(batch_id=batch.id)
    assert len(batch_runs) == 1 and batch_runs[0].params == {"a": "old"}
    assert it._expected_for_run(batch_runs[0]) == "旧期望"
    # 后续新批次使用新取值与期望
    b2 = it.start_batch(iteration.id, version_id=v1["id"], test_set_id=set_id)
    assert b2.case_snapshots[0]["params"] == {"a": "new"}
    assert b2.case_snapshots[0]["expected"] == "新期望"
    assert drive_batch(runs, store, 2)
    assert wait_batch(it, b2.id)


def test_version_files_freeze_after_reference(tmp_path):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(
        name="冻结", skill_text=SKILL_TEXT, param_keys=["a"], judge_enabled=False,
        files=[{"path": "scripts/a.py", "content": "print(1)"}],
    )
    set_id = it.list_sets(iteration.id)[0]["id"]
    v1 = it.list_versions(iteration.id)[0]
    v2 = it.add_version(iteration.id, skill_text=SKILL_TEXT_V2)
    # 未被引用前可改
    it.add_version_file(v2.id, path="reference/helper.py", content="Y=3")
    it.delete_version_file(v2.id, "scripts/a.py")
    # 批次引用 v1 后 v1 冻结 (即使尚无 run)
    it.start_batch(iteration.id, version_id=v1["id"], test_set_id=set_id)
    with pytest.raises(SkillIterationConflictError):
        it.add_version_file(v1["id"], path="reference/x.py", content="x")
    with pytest.raises(SkillIterationConflictError):
        it.delete_version_file(v1["id"], "scripts/a.py")
    with pytest.raises(SkillIterationConflictError):
        it.delete_version(v1["id"])
    # 未被引用的 v2 仍可修改
    it.add_version_file(v2.id, path="reference/more.py", content="Z=4")
    # 跨迭代复制源版本被拒绝
    other = it.create_iteration(name="另一迭代", skill_text=SKILL_TEXT, param_keys=["a"])
    other_v1 = it.list_versions(other.id)[0]
    with pytest.raises(SkillIterationValidationError):
        it.add_version(iteration.id, skill_text=SKILL_TEXT_V2, copy_from_version_id=other_v1["id"])


def test_comparison_ignores_unfinished_batch_and_aligns_cases(tmp_path):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(name="对比", skill_text=SKILL_TEXT, param_keys=["a"], judge_enabled=False)
    set_id = it.list_sets(iteration.id)[0]["id"]
    c1 = it.list_cases(set_id)[0]
    v1 = it.list_versions(iteration.id)[0]
    v2 = it.add_version(iteration.id, skill_text=SKILL_TEXT_V2)
    # v1 跑 1 个用例
    b1 = it.start_batch(iteration.id, version_id=v1["id"], test_set_id=set_id)
    assert drive_batch(runs, store, 1)
    assert wait_batch(it, b1.id)
    for r in runs.list(batch_id=b1.id):
        runs.set_score(r.id, 40, "v1", scored_by="manual")
    # 新增用例后 v2 跑 2 个用例
    it.add_case(set_id, name="c2", params={"a": "2"})
    b2 = it.start_batch(iteration.id, version_id=v2.id, test_set_id=set_id)
    assert drive_batch(runs, store, 3)
    assert wait_batch(it, b2.id)
    for r in runs.list(batch_id=b2.id):
        runs.set_score(r.id, 80, "v2", scored_by="manual")
    # 更新的 stopped 批次不应影响对比口径
    stopped = SkillTestBatch(
        iteration.id, v2.id, set_id, case_ids=[c1["id"]], status="stopped", total_cases=1,
    )
    store.upsert_skill_test_batch(stopped.to_dict())
    comp = it.comparison(iteration.id, test_set_id=set_id,
                         base_version_id=v1["id"], target_version_id=v2.id)
    assert comp["coverage_mismatch"] is True
    assert comp["aligned_case_count"] == 1
    by_v = {m["version_id"]: m for m in comp["versions"]}
    assert by_v[v1["id"]]["avg_score"] == 40 and by_v[v1["id"]]["run_count"] == 1
    assert by_v[v2.id]["batch_id"] == b2.id
    assert by_v[v2.id]["avg_score"] == 80 and by_v[v2.id]["run_count"] == 1
    assert by_v[v2.id]["deltas"]["score"] == 40
    # 单版本无 succeeded 批次时指标为空 (不取 running/stopped)
    v3 = it.add_version(iteration.id, skill_text=SKILL_TEXT)
    running = SkillTestBatch(
        iteration.id, v3.id, set_id, case_ids=[c1["id"]], status="running", total_cases=1,
    )
    store.upsert_skill_test_batch(running.to_dict())
    comp3 = it.comparison(iteration.id, test_set_id=set_id, base_version_id=v1["id"])
    by_v3 = {m["version_id"]: m for m in comp3["versions"]}
    assert by_v3[v3.id]["batch_id"] is None and by_v3[v3.id]["run_count"] == 0


def test_batch_guards_and_failed_terminal_status(tmp_path):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(name="竞态", skill_text=SKILL_TEXT, param_keys=["a"], judge_enabled=False)
    set_id = it.list_sets(iteration.id)[0]["id"]
    v1 = it.list_versions(iteration.id)[0]
    b1 = it.start_batch(iteration.id, version_id=v1["id"], test_set_id=set_id)
    # 同版本×测试集运行中不可重复发起, 运行中的迭代不可删除
    with pytest.raises(SkillIterationConflictError):
        it.start_batch(iteration.id, version_id=v1["id"], test_set_id=set_id)
    with pytest.raises(SkillIterationConflictError):
        it.delete_iteration(iteration.id)
    # 让唯一用例运行失败 → 批次终态为 failed
    deadline = time.time() + 5
    target = None
    while time.time() < deadline and target is None:
        for r in store.list_skill_tests():
            if r.get("batch_id") == b1.id and r.get("instance_id") and r["status"] == "running":
                target = r["id"]
                break
        time.sleep(0.03)
    assert target is not None
    runs._finalize(target, "failed", None)
    assert wait_batch(it, b1.id)
    got = it._get_batch(b1.id)
    assert got.status == "failed" and got.error == "全部用例未成功"
    # 终态后允许重新发起
    b2 = it.start_batch(iteration.id, version_id=v1["id"], test_set_id=set_id)
    assert b2.id != b1.id
    assert drive_batch(runs, store, 2)
    assert wait_batch(it, b2.id)


def test_add_version_concurrent(tmp_path):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(name="并发", skill_text=SKILL_TEXT, param_keys=["a"])
    results: list[int] = []
    errors: list[Exception] = []

    def worker():
        try:
            results.append(it.add_version(iteration.id, skill_text=SKILL_TEXT_V2).version)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert sorted(results) == [2, 3, 4, 5]


def test_empty_set_and_cascade_delete(tmp_path):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(name="迭代", skill_text=SKILL_TEXT, param_keys=["a"])
    empty = it.add_set(iteration.id, name="空集")
    v1 = it.list_versions(iteration.id)[0]
    with pytest.raises(SkillIterationValidationError):
        it.start_batch(iteration.id, version_id=v1["id"], test_set_id=empty.id)
    it.delete_iteration(iteration.id)
    assert store.get_skill_iteration(iteration.id) is None
    assert store.list_skill_versions(iteration.id) == []


def test_recover_interrupted(tmp_path):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(name="迭代", skill_text=SKILL_TEXT, param_keys=["a"])
    v1 = it.list_versions(iteration.id)[0]
    set_id = it.list_sets(iteration.id)[0]["id"]
    batch = SkillTestBatch(iteration.id, v1["id"], set_id, status="running", total_cases=1)
    store.upsert_skill_test_batch(batch.to_dict())
    assert it.recover_interrupted() == 1
    assert store.get_skill_test_batch(batch.id)["status"] == "stopped"


# ------------------------------------------------------------------- judge


class FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def read(self):
        import json
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _judge_env(tmp_path):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(name="迭代", skill_text=SKILL_TEXT, param_keys=["a"])
    run = SkillTestRun("r", "demo-skill", SKILL_TEXT, iteration_id=iteration.id,
                       rendered_prompt="任务", final_output="输出", status="succeeded")
    return runs, it, iteration, run


def test_judge_success_and_fence(tmp_path, monkeypatch):
    runs, it, iteration, run = _judge_env(tmp_path)
    payload = {"content": [{"type": "text", "text": '```json\n{"score": 90, "reason": "好"}\n```'}]}
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: FakeResp(payload))
    res = skill_judge.judge_run(run=run, iteration=iteration, provider_settings=FakeProviders(), default_model="judge-model")
    assert res["score"] == 90 and res["reason"] == "好" and res["judge_error"] is None


def test_judge_prompt_includes_skill_text_and_truncates(tmp_path, monkeypatch):
    import json

    runs, it, iteration, run = _judge_env(tmp_path)
    captured = []

    def fake_urlopen(req, timeout=None):
        captured.append(req.data.decode("utf-8"))
        return FakeResp({"content": [{"type": "text", "text": '{"score": 88, "reason": "ok"}'}]})

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    res = skill_judge.judge_run(run=run, iteration=iteration, provider_settings=FakeProviders(), default_model="judge-model")
    assert res["score"] == 88
    prompt = json.loads(captured[0])["messages"][0]["content"]
    assert "待遵循的 Skill 指引" in prompt and "按指引执行" in prompt

    long_run = SkillTestRun(
        "r-long", "demo-skill", "---\nname: x\ndescription: d\n---\n" + "A" * 20000,
        iteration_id=iteration.id, rendered_prompt="任务", final_output="输出", status="succeeded",
    )
    res2 = skill_judge.judge_run(run=long_run, iteration=iteration, provider_settings=FakeProviders(), default_model="judge-model")
    assert res2["score"] == 88
    prompt2 = json.loads(captured[1])["messages"][0]["content"]
    assert "…(已截断)" in prompt2 and "A" * 12001 not in prompt2


def test_judge_http_error_isolated(tmp_path, monkeypatch):
    runs, it, iteration, run = _judge_env(tmp_path)

    def boom(*a, **k):
        raise urllib.error.HTTPError("u", 500, "err", None, io.BytesIO(b"boom"))

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    res = skill_judge.judge_run(run=run, iteration=iteration, provider_settings=FakeProviders(), default_model="judge-model")
    assert res["score"] is None and "500" in res["judge_error"]


def test_judge_garbage_isolated(tmp_path, monkeypatch):
    runs, it, iteration, run = _judge_env(tmp_path)
    payload = {"content": [{"type": "text", "text": "不是 JSON"}]}
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: FakeResp(payload))
    res = skill_judge.judge_run(run=run, iteration=iteration, provider_settings=FakeProviders(), default_model="judge-model")
    assert res["score"] is None and res["judge_error"]


def test_manual_score_not_clobbered(tmp_path, monkeypatch):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(name="迭代", skill_text=SKILL_TEXT, param_keys=["a"])
    run = runs.create(name="r", skill_text=SKILL_TEXT, params={"a": "1"},
                      iteration_id=iteration.id)
    wait_instance(store, run.id)
    runs.set_score(run.id, 50, "人工", scored_by="manual")
    payload = {"content": [{"type": "text", "text": '{"score": 99, "reason": "AI"}'}]}
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: FakeResp(payload))
    it._judge_run(run.id, force=False)
    assert runs.get(run.id).score == 50  # 手动分不被覆盖
    it._judge_run(run.id, force=True)
    assert runs.get(run.id).score == 99  # 强制重评覆盖