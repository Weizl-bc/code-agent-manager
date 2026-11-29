"""API 测试 — /api/settings/skills (CRUD + 挂载拦截).

每个用例把 skill 库单例指向 tmp_path, 并通过 set_instance_lister 注入受控的
"实例清单" (真实装配里它是 pm.list_instances), 从而不依赖存储层就能验 409。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

BASE = "/api/settings/skills"


@pytest.fixture
def env(tmp_path):
    """临时库 + TestClient; 返回值暴露 set_instances 用于注入挂载集."""
    from app.api import settings as settings_api
    from app.config.skill_library import SkillLibrary, reset as reset_lib, set_skill_library

    root = tmp_path / "skills"
    reset_lib()
    set_skill_library(SkillLibrary(str(root)))
    settings_api.set_instance_lister(lambda: [])

    from app.main import app

    def set_instances(*instances):
        settings_api.set_instance_lister(lambda: list(instances))

    ctx = SimpleNamespace(
        client=TestClient(app), root=root, set_instances=set_instances
    )
    yield ctx
    settings_api.set_instance_lister(lambda: [])
    reset_lib()


def _create(client, slug="demo", **over):
    payload = {
        "slug": slug,
        "description": "演示用 skill",
        "body": "第一步: 读需求\n第二步: 改代码",
        "kind": "skill",
    }
    payload.update(over)
    return client.post(BASE, json=payload)


class TestSkillCRUD:
    def test_list_empty_library(self, env):
        response = env.client.get(BASE)
        assert response.status_code == 200
        assert response.json() == {"items": [], "total": 0}

    def test_create_then_read(self, env):
        response = _create(env.client)
        assert response.status_code == 201
        data = response.json()
        assert data["slug"] == "demo"
        assert data["description"] == "演示用 skill"
        assert data["body"] == "第一步: 读需求\n第二步: 改代码"
        assert data["kind"] == "skill"
        assert data["created_at"] and data["updated_at"]

        # 落盘形态: 目录 + SKILL.md (frontmatter 的 description 是 JSON 串, 亦即合法 YAML 标量)
        text = (env.root / "demo" / "SKILL.md").read_text(encoding="utf-8")
        assert text.startswith("---\nname: demo\n")
        assert 'description: "演示用 skill"' in text

        listed = env.client.get(BASE).json()
        assert listed["total"] == 1
        assert "body" not in listed["items"][0]  # 列表不带正文

        detail = env.client.get(f"{BASE}/demo")
        assert detail.status_code == 200
        assert detail.json()["body"] == data["body"]

    def test_list_sorted_by_slug(self, env):
        for slug in ("zeta", "alpha", "mid"):
            assert _create(env.client, slug=slug).status_code == 201
        slugs = [item["slug"] for item in env.client.get(BASE).json()["items"]]
        assert slugs == ["alpha", "mid", "zeta"]

    def test_create_duplicate_422(self, env):
        assert _create(env.client).status_code == 201
        response = _create(env.client)
        assert response.status_code == 422
        assert "已存在" in response.json()["detail"]

    @pytest.mark.parametrize("slug", ["Demo", "de mo", "-demo", "_demo", "de_mo", "", "x" * 65])
    def test_create_rejects_bad_slug(self, env, slug):
        assert _create(env.client, slug=slug).status_code == 422

    def test_get_missing_404(self, env):
        response = env.client.get(f"{BASE}/nope")
        assert response.status_code == 404
        assert "不存在" in response.json()["detail"]

    def test_create_reserved_name_422(self, env):
        from app.config.skill_library import _RESERVED_SLUGS

        slug = sorted(_RESERVED_SLUGS)[0]
        assert _create(env.client, slug=slug).status_code == 422

    def test_update_partial_keeps_other_fields(self, env):
        created = _create(env.client).json()
        response = env.client.put(f"{BASE}/demo", json={"body": "只改正文"})
        assert response.status_code == 200
        data = response.json()
        assert data["body"] == "只改正文"
        assert data["description"] == created["description"]  # 未提供的字段不变
        assert data["kind"] == "skill"
        assert data["created_at"] == created["created_at"]  # 创建时间不因编辑而刷新

    def test_update_kind_to_command(self, env):
        _create(env.client)
        data = env.client.put(f"{BASE}/demo", json={"kind": "command"}).json()
        assert data["kind"] == "command"
        assert (env.root / "demo" / "meta.json").read_text(encoding="utf-8").count("command")

    def test_update_rejects_rename(self, env):
        _create(env.client)
        response = env.client.put(f"{BASE}/demo", json={"slug": "renamed"})
        assert response.status_code == 422
        assert "不支持修改 slug" in response.json()["detail"]

    def test_update_rejects_empty_payload(self, env):
        _create(env.client)
        response = env.client.put(f"{BASE}/demo", json={})
        assert response.status_code == 422
        assert "至少需要提供" in response.json()["detail"]

    def test_update_missing_404(self, env):
        assert env.client.put(f"{BASE}/nope", json={"body": "x"}).status_code == 404

    def test_update_rejects_bad_kind(self, env):
        _create(env.client)
        assert env.client.put(f"{BASE}/demo", json={"kind": "agent"}).status_code == 422

    def test_delete_removes_dir(self, env):
        _create(env.client)
        assert env.client.delete(f"{BASE}/demo").status_code == 204
        assert not (env.root / "demo").exists()
        assert env.client.get(BASE).json()["total"] == 0

    def test_delete_missing_404(self, env):
        assert env.client.delete(f"{BASE}/nope").status_code == 404

    def test_delete_bad_slug_422(self, env):
        assert env.client.delete(f"{BASE}/Bad Slug").status_code == 422


class TestSkillMountGuard:
    def test_delete_blocked_when_mounted(self, env):
        _create(env.client)
        env.set_instances(SimpleNamespace(id="i1", name="实例甲", skills=["demo"]))

        response = env.client.delete(f"{BASE}/demo")
        assert response.status_code == 409
        assert "实例甲" in response.json()["detail"]
        # 关键: 被拦截时不能已经把目录删掉
        assert env.client.get(f"{BASE}/demo").status_code == 200

    def test_delete_lists_all_mounting_instances(self, env):
        _create(env.client)
        env.set_instances(
            SimpleNamespace(id="i1", name="实例甲", skills=["demo", "other"]),
            {"id": "i2", "name": "实例乙", "skills": ["demo"]},
        )
        detail = env.client.delete(f"{BASE}/demo").json()["detail"]
        assert "实例甲" in detail and "实例乙" in detail

    def test_delete_allowed_when_mounted_elsewhere(self, env):
        _create(env.client, slug="demo")
        _create(env.client, slug="other")
        env.set_instances(SimpleNamespace(id="i1", name="实例甲", skills=["other"]))
        assert env.client.delete(f"{BASE}/demo").status_code == 204

    def test_instance_without_skills_field_is_empty_mount(self, env):
        """迁移 0002 之前 instances 记录没有 skills 键, 不应误报 409."""
        _create(env.client)
        env.set_instances(SimpleNamespace(id="i1", name="实例甲"))
        assert env.client.delete(f"{BASE}/demo").status_code == 204

    def test_non_list_skills_value_ignored(self, env):
        _create(env.client)
        env.set_instances(SimpleNamespace(id="i1", name="实例甲", skills=None))
        assert env.client.delete(f"{BASE}/demo").status_code == 204

    def test_mounted_by_returns_readable_name(self, env):
        from app.api.settings import mounted_by

        env.set_instances(
            {"id": "i1", "skills": ["demo"]},  # 缺 name → 退回 id
            SimpleNamespace(name="实例乙", skills=["demo"]),
            SimpleNamespace(name="实例丙", skills=[]),
        )
        assert mounted_by("demo") == ["i1", "实例乙"]