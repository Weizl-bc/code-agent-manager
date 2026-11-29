"""技能包 (zip/文件夹/单文件 + 版本脚本) 单元测试 — 全 tmp_path 隔离."""

from __future__ import annotations

import io
import os
import time
import zipfile

import pytest

from app.core.global_state import GlobalInstanceState
from app.services.skill_iteration_service import (
    SkillIterationNotFoundError,
    SkillIterationService,
    SkillIterationValidationError,
)
from app.services.skill_test_service import SkillTestService
from app.storage.sqlite_store import SQLiteStore
from tests.requirement_fakes import FakeMessaging, FakePM

SKILL = "---\nname: pkg-skill\ndescription: 技能包\n---\n\n# 正文\n调用 scripts/a.py。"


def build(tmp_path):
    store = SQLiteStore(str(tmp_path / "t.db"))
    store.connect()
    store.migrate()
    pm = FakePM(store)
    state = GlobalInstanceState(registry=None, store=store)
    lib = object()
    runs = SkillTestService(
        store=store, process_manager=pm, state=state, messaging=FakeMessaging(),
        skill_library=lib, data_dir=str(tmp_path),
    )
    runs.start()
    it = SkillIterationService(
        store=store, skill_test_service=runs, provider_settings=object(),
        skill_library=lib, data_dir=str(tmp_path),
    )
    runs.set_finalize_hook(it.on_run_finalized)
    return store, pm, runs, it


def make_zip(entries: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for path, content in entries.items():
            z.writestr(path, content)
    return buf.getvalue()


def test_extract_zip_flat_and_nested(tmp_path):
    store, pm, runs, it = build(tmp_path)
    data = make_zip({"SKILL.md": SKILL, "scripts/a.py": "print(1)", "reference/b.py": "X=2"})
    res = it.extract_zip(data)
    assert res["skill_slug"] == "pkg-skill"
    assert {f["path"] for f in res["files"]} == {"scripts/a.py", "reference/b.py"}
    # 公共顶层目录剥离
    nested = make_zip({"pkg-skill/SKILL.md": SKILL, "pkg-skill/scripts/a.py": "print(1)"})
    res2 = it.extract_zip(nested)
    assert {f["path"] for f in res2["files"]} == {"scripts/a.py"}


def test_create_with_files_and_disk(tmp_path):
    store, pm, runs, it = build(tmp_path)
    files = [{"path": "scripts/a.py", "content": "print(1)", "encoding": "text"}]
    iteration = it.create_iteration(name="包迭代", skill_text=SKILL, param_keys=["a"], files=files)
    v1 = it.list_versions(iteration.id)[0]
    got = it.list_version_files(v1["id"])
    assert len(got) == 1 and got[0]["path"] == "scripts/a.py" and got[0]["content"] == "print(1)"
    disk = os.path.join(str(tmp_path), "skill-packages", v1["id"], "scripts", "a.py")
    assert os.path.isfile(disk)


def test_version_inherit_add_delete_file(tmp_path):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(
        name="包迭代", skill_text=SKILL, param_keys=["a"],
        files=[{"path": "scripts/a.py", "content": "print(1)"}],
    )
    v1 = it.list_versions(iteration.id)[0]
    # 新版本默认继承上一版文件
    v2 = it.add_version(iteration.id, skill_text=SKILL, change_note="v2")
    inherited = it.list_version_files(v2.id)
    assert {f["path"] for f in inherited} == {"scripts/a.py"}
    # 新增 py 文件
    it.add_version_file(v2.id, path="reference/helper.py", content="Y=3")
    assert {f["path"] for f in it.list_version_files(v2.id)} == {"scripts/a.py", "reference/helper.py"}
    # 删除文件
    it.delete_version_file(v2.id, "scripts/a.py")
    assert {f["path"] for f in it.list_version_files(v2.id)} == {"reference/helper.py"}
    # 越界路径拒绝
    with pytest.raises(SkillIterationValidationError):
        it.add_version_file(v2.id, path="../evil.py", content="x")


def test_install_files_into_workspace(tmp_path):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(
        name="包迭代", skill_text=SKILL, param_keys=["a"],
        files=[{"path": "scripts/a.py", "content": "print(1)"}],
    )
    v1 = it.list_versions(iteration.id)[0]
    run = runs.create(
        name="r", skill_text=SKILL, params={"a": "1"},
        iteration_id=iteration.id, version_id=v1["id"],
    )
    skill_dir = os.path.join(run.workspace_path, ".claude", "skills", "pkg-skill")
    deadline = time.time() + 5
    installed = os.path.join(skill_dir, "scripts", "a.py")
    while time.time() < deadline and not os.path.isfile(installed):
        time.sleep(0.05)
    assert os.path.isfile(installed)
    assert open(installed, encoding="utf-8").read() == "print(1)"
    assert os.path.isfile(os.path.join(skill_dir, "SKILL.md"))


def test_delete_version_clears_files(tmp_path):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(
        name="包迭代", skill_text=SKILL, param_keys=["a"],
        files=[{"path": "scripts/a.py", "content": "print(1)"}],
    )
    v1 = it.list_versions(iteration.id)[0]
    it.add_version(iteration.id, skill_text=SKILL)
    pkg = os.path.join(str(tmp_path), "skill-packages", v1["id"])
    assert os.path.isdir(pkg)
    it.delete_version(v1["id"])
    assert not os.path.isdir(pkg)
    assert store.list_skill_version_files(v1["id"]) == []


def test_build_version_zip(tmp_path):
    store, pm, runs, it = build(tmp_path)
    iteration = it.create_iteration(
        name="包迭代", skill_text=SKILL, param_keys=["a"],
        files=[
            {"path": "scripts/a.py", "content": "print(1)"},
            {"path": "assets/raw.bin", "content": "AAE=", "encoding": "base64"},
        ],
    )
    v1 = it.list_versions(iteration.id)[0]
    data, filename = it.build_version_zip(iteration.id, v1["id"])
    assert filename == "pkg-skill-v1.zip"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert z.read("SKILL.md").decode("utf-8") == SKILL
        assert z.read("scripts/a.py") == b"print(1)"
        assert z.read("assets/raw.bin") == b"\x00\x01"
    with pytest.raises(SkillIterationNotFoundError):
        it.build_version_zip("other-iteration", v1["id"])