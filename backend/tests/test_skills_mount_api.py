"""挂载 / 重启的 API 合同测试 (Phase 7).

这里测的是"接线"而不是算法本身 —— 渲染落盘规则在 test_plugin_renderer.py, 库的读写
在 test_skill_library.py。本文件盯的是三条容易漏的接缝:

· create 的 skills 真进了记录、真渲染出目录, slug 拼错 → 422 且**不留半启动实例**;
· PATCH /skills 的"没在跑只改记录 / 在跑就地重启"两条分支, 以及整集替换 (旧文件消失);
· POST /restart 按**当前**库重渲染 (库改一次重启即生效), 以及"先渲染后停" —— slug 没
  了时 422 而正在跑的进程毫发无伤;
· skills_mount 的对照取自 init 实报 (运行态事实), 不由记录自说自话; 事实未到时为 None。
"""

from __future__ import annotations

import os
import subprocess
import threading
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api import instances as instances_api
from app.config.claude_config import ClaudeConfig
from app.config.skill_library import SkillLibrary
from app.config.skill_library import reset as reset_skill_library
from app.config.skill_library import set_skill_library
from app.core.global_state import GlobalInstanceState
from app.core.instance_registry import InstanceRegistry
from app.core.process_manager import ProcessManager
from app.main import app
from app.services.plugin_renderer import MARKER_FILE, PluginDirRenderer, skill_token


class RecordingPopen:
    """进程替身: 记下命令行, 只在被 terminate 后才"退出" (哨兵随之收尾).

    wait() 真阻塞 (直到 terminate 置位) 而不是像 MagicMock 那样立刻返回对象 ——
    _watch_exit 对非 int 返回码会走"视为仍在运行"分支, 那样测出来的状态迁移不算数。
    """

    spawned: list["RecordingPopen"] = []

    def __init__(self, command: Any, **kwargs: Any) -> None:
        self.command = list(command)
        self.pid = 50000 + len(RecordingPopen.spawned)
        self.stdin = self.stdout = self.stderr = None
        self.terminated = False
        self._done = threading.Event()
        RecordingPopen.spawned.append(self)

    def poll(self) -> int | None:
        return 0 if self._done.is_set() else None

    def wait(self, timeout: float | None = None) -> int:
        if not self._done.wait(10 if timeout is None else timeout):
            raise subprocess.TimeoutExpired(self.pid, timeout)
        return 0

    def terminate(self) -> None:
        self.terminated = True
        self._done.set()

    def kill(self) -> None:
        self.terminate()

    @property
    def plugin_dir(self) -> str | None:
        """命令行里的 --plugin-dir 值 (未挂载时为 None)."""
        if "--plugin-dir" in self.command:
            return self.command[self.command.index("--plugin-dir") + 1]
        return None


@pytest.fixture
def env(tmp_path):
    RecordingPopen.spawned.clear()

    library = SkillLibrary(str(tmp_path / "skills"))
    library.create("demo-skill", "演示技能", "技能正文")
    library.create("demo-command", "演示命令", "命令正文", kind="command")
    set_skill_library(library)

    project = tmp_path / "proj"
    project.mkdir()
    plugin_root = str(tmp_path / "plugins")

    registry = InstanceRegistry()
    # 状态与 PM 用同一个实例 (生产里也是这么接的): 起进程时登记运行态, 所以
    # set_session_skills 之类的"会话事实"才有地方落。
    gs = GlobalInstanceState(registry=registry)
    pm = ProcessManager(
        registry=registry,
        claude_config=ClaudeConfig(cli_path="claude"),
        state_store=gs,
        plugin_renderer=PluginDirRenderer(plugin_root, library),
    )
    pm._popen = RecordingPopen  # 唯一进进程路径被替换, 命令行随即可断言

    instances_api.set_process_manager(pm)
    instances_api.set_global_state(gs)

    client = TestClient(app)

    def create(**overrides: Any) -> SimpleNamespace:
        payload = {"name": "实例", "project_path": str(project), **overrides}
        return SimpleNamespace(response=client.post("/api/instances", json=payload), payload=payload)

    yield SimpleNamespace(
        client=client,
        pm=pm,
        gs=gs,
        library=library,
        registry=registry,
        plugin_root=plugin_root,
        project=str(project),
        create=create,
    )

    # 不把绑在 tmp_path 上的 pm/库留在模块级单例里, 免得污染同进程的其它测试文件
    instances_api.set_process_manager(None)
    instances_api.set_global_state(None)
    reset_skill_library()


# --------------------------------------------------------------------- helpers


def _dir(env, instance_id: str) -> str:
    return os.path.join(env.plugin_root, instance_id)


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _get(env, instance_id: str) -> dict:
    resp = env.client.get(f"/api/instances/{instance_id}")
    assert resp.status_code == 200, resp.text
    return resp.json()


def _spawns() -> list[RecordingPopen]:
    return RecordingPopen.spawned


# -------------------------------------------------------------- create 路径


def test_create_persists_skills_and_renders_plugin_dir(env):
    """挂载意图要同时落到记录、磁盘、命令行三处, 少一处就等于没挂上。"""
    r = env.create(skills=["demo-skill", "demo-command"]).response
    assert r.status_code == 201, r.text
    data = r.json()

    assert data["skills"] == ["demo-skill", "demo-command"]
    root = _dir(env, data["id"])
    assert os.path.isfile(os.path.join(root, "skills", "demo-skill", "SKILL.md"))
    assert os.path.isfile(os.path.join(root, "commands", "demo-command.md"))
    assert os.path.isfile(os.path.join(root, MARKER_FILE))

    # 命令行里的 --plugin-dir 必须与渲染出的目录逐字一致 (含绝对路径规范化)
    assert _spawns()[-1].plugin_dir == os.path.normpath(root)


def test_create_without_skills_carries_no_plugin_dir(env):
    """空挂载不留插件目录, 命令里也不带标志 —— 与挂载功能上线前的形态一致。"""
    r = env.create().response
    assert r.status_code == 201, r.text
    data = r.json()

    assert data["skills"] == []
    assert _spawns()[-1].plugin_dir is None
    assert not os.path.exists(_dir(env, data["id"]))


def test_create_with_unknown_slug_is_422_and_leaves_no_instance(env):
    """slug 拼错要在启动前失败: 不留幽灵实例, 也不起半个进程。"""
    before = len(_spawns())
    r = env.create(skills=["demo-skill", "nope"]).response

    assert r.status_code == 422
    assert "nope" in r.json()["detail"]
    assert len(_spawns()) == before
    assert env.client.get("/api/instances").json()["total"] == 0


def test_create_dedupes_repeated_slug(env):
    """同一 slug 传两次不落两个文件 (dedupe 在进库之前)。"""
    r = env.create(skills=["demo-skill", "demo-skill"]).response
    assert r.status_code == 201, r.text
    data = r.json()

    assert data["skills"] == ["demo-skill"]
    assert os.path.isfile(os.path.join(_dir(env, data["id"]), "skills", "demo-skill", "SKILL.md"))


# ------------------------------------------------------- PATCH /skills 分支


def test_patch_skills_on_stopped_instance_only_rewrites_record(env):
    """没在跑就不该起进程: 记录即生效, 下次启动自然带上新挂载。"""
    instance_id = env.create(skills=["demo-skill"]).response.json()["id"]
    env.pm.terminate(instance_id)
    before = len(_spawns())

    r = env.client.patch(f"/api/instances/{instance_id}/skills", json={"skills": ["demo-skill", "demo-command"]})
    assert r.status_code == 200, r.text

    assert r.json()["skills"] == ["demo-skill", "demo-command"]
    assert r.json()["status"] == "stopped"
    assert len(_spawns()) == before
    assert os.path.isfile(os.path.join(_dir(env, instance_id), "commands", "demo-command.md"))


def test_patch_skills_on_running_instance_restarts_in_place(env):
    """在跑就就地重启: id 不变, 新进程带上新挂载, 旧文件被整集替换清掉。"""
    instance_id = env.create(skills=["demo-skill"]).response.json()["id"]
    old_proc = _spawns()[-1]

    r = env.client.patch(f"/api/instances/{instance_id}/skills", json={"skills": ["demo-command"]})
    assert r.status_code == 200, r.text
    data = r.json()

    assert data["id"] == instance_id
    assert data["skills"] == ["demo-command"]
    assert data["status"] == "idle"
    assert old_proc.terminated and len(_spawns()) == 2

    new_proc = _spawns()[-1]
    assert new_proc.plugin_dir == os.path.normpath(_dir(env, instance_id))
    assert os.path.isfile(os.path.join(_dir(env, instance_id), "commands", "demo-command.md"))
    assert not os.path.exists(os.path.join(_dir(env, instance_id), "skills", "demo-skill"))


def test_patch_skills_to_empty_removes_plugin_dir(env):
    """清空挂载: 记录为空, 目录删除, 新进程不带 --plugin-dir。"""
    instance_id = env.create(skills=["demo-skill"]).response.json()["id"]

    r = env.client.patch(f"/api/instances/{instance_id}/skills", json={"skills": []})
    assert r.status_code == 200, r.text

    assert r.json()["skills"] == []
    assert not os.path.exists(_dir(env, instance_id))
    assert _spawns()[-1].plugin_dir is None


def test_patch_skills_unknown_slug_keeps_running_process_and_record(env):
    """先渲染后停: 校验失败时挂载集与正在跑的进程都保持原样。"""
    instance_id = env.create(skills=["demo-skill"]).response.json()["id"]
    running_proc = _spawns()[-1]

    r = env.client.patch(f"/api/instances/{instance_id}/skills", json={"skills": ["demo-skill", "nope"]})
    assert r.status_code == 422
    assert "nope" in r.json()["detail"]

    assert _get(env, instance_id)["skills"] == ["demo-skill"]
    assert not running_proc.terminated
    assert len(_spawns()) == 1
    assert os.path.isfile(os.path.join(_dir(env, instance_id), "skills", "demo-skill", "SKILL.md"))


def test_patch_skills_unknown_instance_is_404(env):
    r = env.client.patch("/api/instances/does-not-exist/skills", json={"skills": []})
    assert r.status_code == 404


# ------------------------------------------------------------- POST /restart


def test_restart_rerenders_from_current_library(env):
    """库改了正文, 重启一次即生效 —— 不用重建实例。"""
    instance_id = env.create(skills=["demo-skill"]).response.json()["id"]
    skill_md = os.path.join(_dir(env, instance_id), "skills", "demo-skill", "SKILL.md")
    assert "技能正文" in _read(skill_md)

    env.library.update("demo-skill", body="改过的正文")
    r = env.client.post(f"/api/instances/{instance_id}/restart")
    assert r.status_code == 200, r.text

    assert r.json()["id"] == instance_id
    assert r.json()["skills"] == ["demo-skill"]
    assert len(_spawns()) == 2
    assert _spawns()[0].terminated
    assert "改过的正文" in _read(skill_md)


def test_restart_with_deleted_slug_is_422_and_leaves_process_running(env):
    """引用的 slug 已从库中删除: 422, 正在跑的会话不受影响。"""
    instance_id = env.create(skills=["demo-skill"]).response.json()["id"]
    running_proc = _spawns()[-1]

    env.library.delete("demo-skill")
    r = env.client.post(f"/api/instances/{instance_id}/restart")

    assert r.status_code == 422
    assert not running_proc.terminated
    assert len(_spawns()) == 1
    assert _get(env, instance_id)["status"] == "idle"


def test_restart_after_terminate_starts_fresh_process(env):
    """对已停止的实例重启也成立: 没有活进程可停, 按记录直接起一个。"""
    instance_id = env.create(skills=["demo-skill"]).response.json()["id"]
    env.pm.terminate(instance_id)

    r = env.client.post(f"/api/instances/{instance_id}/restart")
    assert r.status_code == 200, r.text

    assert r.json()["status"] == "idle"
    assert len(_spawns()) == 2
    assert _spawns()[-1].plugin_dir == os.path.normpath(_dir(env, instance_id))


def test_restart_unknown_instance_is_404(env):
    assert env.client.post("/api/instances/does-not-exist/restart").status_code == 404


# ------------------------------------------------------------ skills_mount


def test_skills_mount_is_none_before_init(env):
    """事实未到 (进程还没 init) 时是 None, 不是"未生效" —— 前端据此显示待确认。"""
    instance_id = env.create(skills=["demo-skill"]).response.json()["id"]
    assert _get(env, instance_id)["skills_mount"] is None


def test_skills_mount_reflects_init_report(env):
    """对照只认 init 实报: 记录说挂了, 实报没有 → missing (本次会话真没生效)。"""
    instance_id = env.create(skills=["demo-skill"]).response.json()["id"]

    env.gs.set_session_skills(instance_id, [skill_token("demo-skill")])
    assert _get(env, instance_id)["skills_mount"] == {"ok": True, "missing": [], "extra": []}

    env.gs.set_session_skills(instance_id, [])
    assert _get(env, instance_id)["skills_mount"] == {"ok": False, "missing": ["demo-skill"], "extra": []}

    # 没挂却出现 = 上一次运行的残留目录被读到
    env.gs.set_session_skills(instance_id, [skill_token("demo-command")])
    assert _get(env, instance_id)["skills_mount"] == {
        "ok": False,
        "missing": ["demo-skill"],
        "extra": ["demo-command"],
    }


def test_skills_mount_ignores_foreign_namespace_tokens(env):
    """别人的插件 (内置 skill / 用户自己的 --plugin-dir) 不进对照, 也不算 extra。"""
    instance_id = env.create(skills=["demo-skill"]).response.json()["id"]

    env.gs.set_session_skills(instance_id, ["other-plugin:something", skill_token("demo-skill")])
    assert _get(env, instance_id)["skills_mount"] == {"ok": True, "missing": [], "extra": []}