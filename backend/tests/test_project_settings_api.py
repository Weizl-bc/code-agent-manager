"""项目配置 (常用 Git 仓库) 模型与 API."""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import settings as settings_api
from app.config.project_settings import ProjectSettings, reset, set_project_settings


@pytest.fixture
def client(tmp_path):
    settings = ProjectSettings(str(tmp_path / "projects.json"))
    set_project_settings(settings)
    app = FastAPI()
    app.include_router(settings_api.router)
    yield TestClient(app), settings
    reset()


def test_project_crud(client):
    http, settings = client
    created = http.post(
        "/api/settings/projects",
        json={"name": "用户中心前端", "git_url": "https://example.com/fe.git", "git_branch": "main"},
    )
    assert created.status_code == 201, created.text
    project = created.json()
    assert project["name"] == "用户中心前端"
    assert project["id"]

    listing = http.get("/api/settings/projects").json()
    assert listing["total"] == 1
    assert listing["projects"][0]["id"] == project["id"]

    updated = http.put(
        f"/api/settings/projects/{project['id']}",
        json={"name": "用户中心 Web", "git_url": "https://example.com/web.git", "git_branch": ""},
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "用户中心 Web"
    assert updated.json()["git_branch"] == ""

    # 持久化: 重新加载文件
    reloaded = ProjectSettings(settings.file_path)
    assert reloaded.list()[0]["git_url"] == "https://example.com/web.git"

    assert http.delete(f"/api/settings/projects/{project['id']}").status_code == 204
    assert http.get("/api/settings/projects").json()["total"] == 0
    assert http.delete(f"/api/settings/projects/{project['id']}").status_code == 404


def test_project_validation_and_unique_name(client):
    http, _ = client
    first = http.post(
        "/api/settings/projects",
        json={"name": "后端", "git_url": "git@github.com:foo/be.git"},
    )
    assert first.status_code == 201

    duplicate = http.post(
        "/api/settings/projects",
        json={"name": "后端", "git_url": "https://example.com/other.git"},
    )
    assert duplicate.status_code == 422
    assert "已存在" in duplicate.json()["detail"]

    missing_url = http.post(
        "/api/settings/projects", json={"name": "空地址", "git_url": " "}
    )
    assert missing_url.status_code == 422

    missing_name = http.post(
        "/api/settings/projects", json={"name": "", "git_url": "https://x.com/a.git"}
    )
    assert missing_name.status_code == 422


def test_project_file_is_json(tmp_path):
    settings = ProjectSettings(str(tmp_path / "p.json"))
    settings.create({"name": "演示", "git_url": "https://example.com/demo.git", "git_branch": "dev"})
    raw = json.loads((tmp_path / "p.json").read_text(encoding="utf-8"))
    assert raw["projects"][0]["name"] == "演示"
    assert raw["projects"][0]["git_branch"] == "dev"
