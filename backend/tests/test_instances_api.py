"""Mock tests for API routes — no real claude.cmd required."""

from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(temp_project_dir):
    """Return a TestClient with a mock process manager."""
    from app.api.instances import set_process_manager
    from app.core.process_manager import ProcessManager

    pm = ProcessManager()
    set_process_manager(pm)

    from app.main import app

    return TestClient(app)


class TestInstancesAPI:
    def test_create_instance(self, client, temp_project_dir):
        with patch("app.core.process_manager.subprocess.Popen") as mock_popen:
            mock_proc = MagicMock()
            mock_proc.pid = 12345
            mock_proc.poll.return_value = None
            mock_popen.return_value = mock_proc

            response = client.post(
                "/api/instances",
                json={
                    "name": "test",
                    "project_path": temp_project_dir,
                    "permission_mode": "default",
                },
            )
        assert response.status_code == 201
        data = response.json()
        assert data["id"] is not None
        assert data["status"] == "idle"

    def test_create_missing_field(self, client):
        response = client.post("/api/instances", json={"name": "test"})
        assert response.status_code == 422

    def test_create_invalid_permission_mode(self, client, temp_project_dir):
        response = client.post(
            "/api/instances",
            json={
                "name": "test",
                "project_path": temp_project_dir,
                "permission_mode": "invalid",
            },
        )
        assert response.status_code == 422

    def test_create_instance_background_returns_starting(self, client, temp_project_dir, monkeypatch):
        from app.api import instances as instances_api

        pm = instances_api._get_pm()
        monkeypatch.setattr(pm, "provision_pending", lambda *args, **kwargs: None)

        response = client.post(
            "/api/instances",
            json={
                "name": "bg",
                "project_path": temp_project_dir,
                "permission_mode": "default",
                "background": True,
            },
        )
        assert response.status_code == 201, response.text
        data = response.json()
        assert data["status"] == "starting"
        assert pm.get_instance(data["id"]).status.value == "starting"

    def test_list_instances_empty(self, client):
        response = client.get("/api/instances")
        assert response.status_code == 200
        data = response.json()
        assert data["items"] == []
        assert data["total"] == 0

    def test_get_instance_not_found(self, client):
        response = client.get("/api/instances/nonexistent-id")
        assert response.status_code == 404

    def test_terminate_not_found(self, client):
        response = client.delete("/api/instances/nonexistent-id")
        assert response.status_code == 404

    def test_health_endpoint(self, client):
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"

    # ------------------------------------------------------------ 列表查询过滤

    def _create(self, client, temp_project_dir, name, mode="default"):
        """创建实例并返回响应 (mock 掉真实 Popen, 保持 idle)."""
        with patch("app.core.process_manager.subprocess.Popen") as mock_popen:
            mock_proc = MagicMock()
            mock_proc.pid = 12345
            mock_proc.poll.return_value = None
            mock_popen.return_value = mock_proc
            resp = client.post(
                "/api/instances",
                json={"name": name, "project_path": temp_project_dir, "permission_mode": mode},
            )
        assert resp.status_code == 201, resp.text
        return resp.json()

    def test_list_instances_filter_by_keyword(self, client, temp_project_dir):
        a = self._create(client, temp_project_dir, "frontend-web")
        b = self._create(client, temp_project_dir, "backend-api")

        # 按名称模糊 (大小写不敏感)
        resp = client.get("/api/instances", params={"q": "FRONTEND"})
        assert resp.status_code == 200
        assert [i["id"] for i in resp.json()["items"]] == [a["id"]]

        # 按 ID 模糊
        resp = client.get("/api/instances", params={"q": a["id"][-6:]})
        items = resp.json()["items"]
        assert [i["id"] for i in items] == [a["id"]]
        assert items[0]["name"] == "frontend-web"

        # 无匹配 → 空列表
        resp = client.get("/api/instances", params={"q": "no-such-instance"})
        assert resp.json()["items"] == []

        # 空 q 等价于不过滤
        resp = client.get("/api/instances", params={"q": "  "})
        assert {i["id"] for i in resp.json()["items"]} == {a["id"], b["id"]}

    def test_list_instances_filter_by_status(self, client, temp_project_dir):
        a = self._create(client, temp_project_dir, "web")
        self._create(client, temp_project_dir, "api")

        assert client.delete(f"/api/instances/{a['id']}").status_code == 200

        stopped = client.get("/api/instances", params={"status": "stopped"})
        assert stopped.status_code == 200
        assert [i["id"] for i in stopped.json()["items"]] == [a["id"]]

        idle = client.get("/api/instances", params={"status": "idle"})
        idle_items = idle.json()["items"]
        assert len(idle_items) == 1
        assert idle_items[0]["name"] == "api"

    def test_list_instances_filter_combined(self, client, temp_project_dir):
        a = self._create(client, temp_project_dir, "frontend-web")
        self._create(client, temp_project_dir, "backend-api")
        client.delete(f"/api/instances/{a['id']}")

        hit = client.get("/api/instances", params={"q": "frontend", "status": "stopped"})
        assert [i["id"] for i in hit.json()["items"]] == [a["id"]]

        miss = client.get("/api/instances", params={"q": "frontend", "status": "idle"})
        assert miss.json()["items"] == []

    def test_list_instances_invalid_filter(self, client):
        # 非法的状态取值 → 422
        resp = client.get("/api/instances", params={"status": "bogus"})
        assert resp.status_code == 422
        # 关键字超长 → 422
        resp = client.get("/api/instances", params={"q": "x" * 101})
        assert resp.status_code == 422

    # ------------------------------------------------------------ 分页

    def _create_many(self, client, temp_project_dir, n):
        """批量创建实例, 返回按创建顺序排列的 id (最早的在前)."""
        ids = []
        for idx in range(n):
            ids.append(self._create(client, temp_project_dir, f"page-{idx:02d}")["id"])
        return ids

    def test_list_instances_pagination(self, client, temp_project_dir):
        ids = self._create_many(client, temp_project_dir, 25)

        def ids_in(resp):
            return [i["id"] for i in resp.json()["items"]]

        # 第 1 页 (每页 10 条): 最新创建的在前 (倒序)
        d1 = client.get("/api/instances", params={"page": 1, "page_size": 10}).json()
        assert d1["total"] == 25
        assert d1["page"] == 1
        assert d1["page_size"] == 10
        assert len(d1["items"]) == 10

        r1 = client.get("/api/instances", params={"page": 1, "page_size": 10})
        r2 = client.get("/api/instances", params={"page": 2, "page_size": 10})
        r3 = client.get("/api/instances", params={"page": 3, "page_size": 10})
        assert ids_in(r1) == ids[15:][::-1]   # 最新 10 条
        assert ids_in(r2) == ids[5:15][::-1]  # 中间 10 条
        assert len(ids_in(r3)) == 5           # 末页余 5 条
        assert ids_in(r3) == ids[0:5][::-1]   # 最早的 5 条

        # 跨页无重叠且覆盖全部
        all_ids = ids_in(r1) + ids_in(r2) + ids_in(r3)
        assert len(all_ids) == 25
        assert len(set(all_ids)) == 25

    def test_list_instances_pagination_with_filter(self, client, temp_project_dir):
        self._create_many(client, temp_project_dir, 5)
        self._create(client, temp_project_dir, "needle")

        data = client.get(
            "/api/instances", params={"q": "needle", "page": 1, "page_size": 1}
        ).json()
        assert data["total"] == 1
        assert len(data["items"]) == 1
        assert data["items"][0]["name"] == "needle"

        # 分页参数与过滤叠加: 空页返回空 items, total 仍为过滤后总数
        data2 = client.get(
            "/api/instances", params={"q": "needle", "page": 2, "page_size": 1}
        ).json()
        assert data2["total"] == 1
        assert data2["items"] == []

    def test_list_instances_pagination_invalid(self, client):
        assert client.get("/api/instances", params={"page": 0}).status_code == 422
        assert client.get("/api/instances", params={"page_size": 0}).status_code == 422
        assert client.get("/api/instances", params={"page_size": 101}).status_code == 422
