"""Skill 迭代 API 集成测试 — 独立 FastAPI + 注入服务 (不 import app.main)."""

from __future__ import annotations

import io
import time
import zipfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import skill_iterations, skill_tests
from app.api.skill_tests import _lite_payload
from tests.unit.test_skill_iteration import SKILL_TEXT, SKILL_TEXT_V2, build, drive_batch


@pytest.fixture()
def client(tmp_path):
    store, pm, runs, it = build(tmp_path)
    app = FastAPI()
    app.include_router(skill_tests.router)
    app.include_router(skill_iterations.router)
    skill_tests.set_skill_test_service(runs)
    skill_tests.set_skill_iteration_service(it)
    skill_iterations.set_skill_iteration_service(it, runs)
    with TestClient(app) as c:
        yield c, store, runs, it


def _wait_batch_terminal(c, iteration_id, batch_id, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        items = c.get(f"/api/skill-iterations/{iteration_id}/batches").json()["items"]
        b = next((x for x in items if x["id"] == batch_id), None)
        if b and b["status"] in ("succeeded", "failed", "stopped"):
            return b
        time.sleep(0.05)
    raise AssertionError("batch not terminal in time")


def _create_iteration(client):
    c = client[0]
    resp = c.post("/api/skill-iterations", json={
        "name": "API 迭代", "skill_text": SKILL_TEXT, "param_keys": ["a", "b"],
        "judge_enabled": False,
    })
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_iteration_crud_and_detail(client):
    c = client[0]
    it = _create_iteration(client)
    iid = it["id"]
    assert it["param_keys"] == ["a", "b"]
    lst = c.get("/api/skill-iterations").json()
    assert lst["total"] == 1 and lst["items"][0]["latest_version"] == 1
    detail = c.get(f"/api/skill-iterations/{iid}").json()
    assert len(detail["versions"]) == 1 and len(detail["test_sets"]) == 1
    assert detail["has_runs"] is False
    upd = c.put(f"/api/skill-iterations/{iid}", json={"name": "改名", "judge_enabled": True})
    assert upd.json()["name"] == "改名" and upd.json()["judge_enabled"] is True
    assert c.get("/api/skill-iterations/nope").status_code == 404


def test_version_set_case_endpoints(client):
    c = client[0]
    iid = _create_iteration(client)["id"]
    v2 = c.post(f"/api/skill-iterations/{iid}/versions",
                json={"skill_text": SKILL_TEXT_V2, "change_note": "v2"})
    assert v2.status_code == 201 and v2.json()["version"] == 2
    s = c.post(f"/api/skill-iterations/{iid}/test-sets", json={"name": "集2"})
    sid = s.json()["id"]
    bad = c.post(f"/api/skill-iterations/{iid}/test-sets/{sid}/cases", json={"params": {"a": "1"}})
    assert bad.status_code == 422
    ok = c.post(f"/api/skill-iterations/{iid}/test-sets/{sid}/cases",
                json={"name": "c", "params": {"a": "1", "b": "2"}, "expected": "期望"})
    assert ok.status_code == 201
    cid = ok.json()["id"]
    cases = c.get(f"/api/skill-iterations/{iid}/test-sets/{sid}/cases").json()
    assert cases["total"] == 1
    up = c.put(f"/api/skill-iterations/{iid}/test-sets/{sid}/cases/{cid}",
               json={"params": {"a": "9", "b": "8"}})
    assert up.json()["params"]["a"] == "9"
    assert c.delete(f"/api/skill-iterations/{iid}/test-sets/{sid}/cases/{cid}").status_code == 204


def test_batch_runs_score_comparison(client):
    c, store, runs, it = client
    iid = _create_iteration(client)["id"]
    detail = c.get(f"/api/skill-iterations/{iid}").json()
    sid = detail["test_sets"][0]["id"]
    c.post(f"/api/skill-iterations/{iid}/test-sets/{sid}/cases",
           json={"name": "c2", "params": {"a": "2", "b": "3"}})
    v1 = detail["versions"][0]["id"]
    v2 = c.post(f"/api/skill-iterations/{iid}/versions", json={"skill_text": SKILL_TEXT_V2}).json()["id"]
    b1 = c.post(f"/api/skill-iterations/{iid}/runs", json={"version_id": v1, "test_set_id": sid})
    assert b1.status_code == 201
    assert drive_batch(runs, store, 2)
    assert _wait_batch_terminal(c, iid, b1.json()["id"])["status"] == "succeeded"
    assert c.get(f"/api/skill-iterations/{iid}").json()["has_runs"] is True
    runs1 = c.get(f"/api/skill-iterations/{iid}/runs", params={"batch_id": b1.json()["id"]}).json()
    assert runs1["total"] == 2
    for r in runs1["items"]:
        assert r["input_tokens"] == 10 and r["duration_ms"] == 1234
        sc = c.put(f"/api/skill-tests/{r['id']}/score", json={"score": 60, "reason": "一般"})
        assert sc.json()["score"] == 60 and sc.json()["scored_by"] == "manual"
    b2 = c.post(f"/api/skill-iterations/{iid}/runs", json={"version_id": v2, "test_set_id": sid})
    assert drive_batch(runs, store, 4)
    assert _wait_batch_terminal(c, iid, b2.json()["id"])["status"] == "succeeded"
    for r in c.get(f"/api/skill-iterations/{iid}/runs", params={"batch_id": b2.json()["id"]}).json()["items"]:
        c.put(f"/api/skill-tests/{r['id']}/score", json={"score": 85, "reason": "好"})
    comp = c.get(f"/api/skill-iterations/{iid}/comparison",
                 params={"test_set_id": sid, "base_version_id": v1, "target_version_id": v2}).json()
    by_v = {m["version_id"]: m for m in comp["versions"]}
    assert by_v[v2]["deltas"]["score"] == 25
    assert len(comp["cases"]) == 2
    assert len(comp["runs"]) == 4
    assert sorted(r["score"] for r in comp["runs"]) == [60, 60, 85, 85]
    assert all(r["version"] and r["case_name"] for r in comp["runs"])


def test_batch_conflict_guards_api(client):
    c, store, runs, it = client
    iid = _create_iteration(client)["id"]
    detail = c.get(f"/api/skill-iterations/{iid}").json()
    sid = detail["test_sets"][0]["id"]
    v1 = detail["versions"][0]["id"]
    b1 = c.post(f"/api/skill-iterations/{iid}/runs", json={"version_id": v1, "test_set_id": sid})
    assert b1.status_code == 201
    dup = c.post(f"/api/skill-iterations/{iid}/runs", json={"version_id": v1, "test_set_id": sid})
    assert dup.status_code == 409
    assert c.delete(f"/api/skill-iterations/{iid}").status_code == 409
    c.post(f"/api/skill-iterations/{iid}/batches/{b1.json()['id']}/stop")
    assert _wait_batch_terminal(c, iid, b1.json()["id"])["status"] == "stopped"
    # 终态后可重新发起, 停止后可删除
    b2 = c.post(f"/api/skill-iterations/{iid}/runs", json={"version_id": v1, "test_set_id": sid})
    assert b2.status_code == 201
    c.post(f"/api/skill-iterations/{iid}/batches/{b2.json()['id']}/stop")
    assert _wait_batch_terminal(c, iid, b2.json()["id"])["status"] == "stopped"
    assert c.delete(f"/api/skill-iterations/{iid}").status_code == 204


def test_add_version_normalizes_name_api(client):
    c = client[0]
    iid = _create_iteration(client)["id"]
    bad = "---\nname: other-skill\ndescription: x\n---\n正文"
    resp = c.post(f"/api/skill-iterations/{iid}/versions", json={"skill_text": bad})
    assert resp.status_code == 201
    body = resp.json()
    assert body["name_normalized"] is True
    assert body["skill_slug"] == "demo-skill"
    assert "name: demo-skill" in body["skill_text"]


def test_context_window_api(client):
    c, store, runs, it = client
    resp = c.post("/api/skill-iterations", json={
        "name": "窗口API", "skill_text": SKILL_TEXT, "param_keys": ["a", "b"],
        "context_window": 200_000, "judge_enabled": False,
    })
    assert resp.status_code == 201
    assert resp.json()["context_window"] == 200_000
    iid = resp.json()["id"]
    upd = c.put(f"/api/skill-iterations/{iid}", json={"context_window": 150_000})
    assert upd.status_code == 200 and upd.json()["context_window"] == 150_000
    cleared = c.put(f"/api/skill-iterations/{iid}", json={"context_window": None})
    assert cleared.json()["context_window"] is None

    detail = c.get(f"/api/skill-iterations/{iid}").json()
    vid = detail["versions"][0]["id"]
    sid = detail["test_sets"][0]["id"]
    bad = c.post(f"/api/skill-iterations/{iid}/runs",
                 json={"version_id": vid, "test_set_id": sid, "context_window": 50_000})
    assert bad.status_code == 422
    ok = c.post(f"/api/skill-iterations/{iid}/runs",
                json={"version_id": vid, "test_set_id": sid, "context_window": 300_000})
    assert ok.status_code == 201 and ok.json()["context_window"] == 300_000
    assert drive_batch(runs, store, 1)


def test_add_param_keys_endpoint(client):
    c = client[0]
    iid = _create_iteration(client)["id"]
    resp = c.put(f"/api/skill-iterations/{iid}/param-keys", json={"keys": ["c", "c", " "]})
    assert resp.status_code == 200
    assert resp.json()["param_keys"] == ["a", "b", "c"]
    sid = c.get(f"/api/skill-iterations/{iid}").json()["test_sets"][0]["id"]
    case = c.get(f"/api/skill-iterations/{iid}/test-sets/{sid}/cases").json()["items"][0]
    assert case["params"].get("c") == ""
    assert c.put(f"/api/skill-iterations/{iid}/param-keys", json={"keys": ["params_json"]}).status_code == 422
    assert c.put("/api/skill-iterations/nope/param-keys", json={"keys": ["x"]}).status_code == 404


def test_version_package_zip_endpoint(client):
    c = client[0]
    iid = _create_iteration(client)["id"]
    v1 = c.get(f"/api/skill-iterations/{iid}").json()["versions"][0]["id"]
    add = c.post(f"/api/skill-iterations/{iid}/versions/{v1}/files",
                 json={"path": "scripts/a.py", "content": "print(1)", "encoding": "text"})
    assert add.status_code == 200
    resp = c.get(f"/api/skill-iterations/{iid}/versions/{v1}/package.zip")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/zip")
    assert "attachment" in resp.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(resp.content)) as z:
        assert z.read("SKILL.md").decode("utf-8") == SKILL_TEXT
        assert z.read("scripts/a.py") == b"print(1)"
    assert c.get(f"/api/skill-iterations/nope/versions/{v1}/package.zip").status_code == 404


def test_empty_set_422_and_cascade_delete(client):
    c = client[0]
    iid = _create_iteration(client)["id"]
    detail = c.get(f"/api/skill-iterations/{iid}").json()
    v1 = detail["versions"][0]["id"]
    empty = c.post(f"/api/skill-iterations/{iid}/test-sets", json={"name": "空"}).json()["id"]
    assert c.post(f"/api/skill-iterations/{iid}/runs",
                  json={"version_id": v1, "test_set_id": empty}).status_code == 422
    assert c.delete(f"/api/skill-iterations/{iid}").status_code == 204
    assert c.get(f"/api/skill-iterations/{iid}").status_code == 404


def test_legacy_runs_filter(client):
    c, store, runs, it = client
    runs.create(name="legacy", skill_text=SKILL_TEXT, params={})
    legacy = c.get("/api/skill-tests", params={"legacy": True}).json()
    assert legacy["total"] == 1
    _create_iteration(client)
    all_runs = c.get("/api/skill-tests").json()
    assert all_runs["total"] == 1  # 迭代默认测试集尚未运行

def test_run_detail_lite_and_gzip(client):
    c, store, runs, it = client
    run = runs.create(name="lite", skill_text=SKILL_TEXT, params={"a": "x" * 5000})
    full = c.get(f"/api/skill-tests/{run.id}").json()
    assert len(full["params"]["a"]) == 5000
    assert full["rendered_prompt"]

    lite = c.get(f"/api/skill-tests/{run.id}", params={"lite": 1}).json()
    assert lite["id"] == run.id and lite["skill_slug"] == full["skill_slug"]
    assert lite["params"] == {}
    assert lite["rendered_prompt"] == ""
    assert lite["final_output"] == ""

    gz = c.get(
        f"/api/skill-tests/{run.id}",
        params={"lite": 1},
        headers={"Accept-Encoding": "gzip"},
    )
    assert gz.headers.get("content-encoding") == "gzip"
    assert gz.json()["id"] == run.id


def test_lite_payload_filters_evidence():
    data = {
        "params": {"a": "1"},
        "rendered_prompt": "prompt",
        "final_output": "out",
        "evidence": {
            "script_calls": [{"command": "x"}],
            "subtasks": [{"task_id": "t"}],
            "compaction_count": 2,
            "subtask_count": 1,
            "artifacts": ["a.txt"],
        },
    }
    lite = _lite_payload(data)
    assert lite["params"] == {}
    assert lite["rendered_prompt"] == ""
    assert lite["final_output"] == ""
    assert "script_calls" not in lite["evidence"]
    assert lite["evidence"]["subtasks"] == [{"task_id": "t"}]
    assert lite["evidence"]["compaction_count"] == 2
