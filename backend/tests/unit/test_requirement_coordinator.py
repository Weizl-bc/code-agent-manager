"""RequirementCoordinator: 一次性 watch、去重与唤醒失败落事件."""

from __future__ import annotations

import pytest

from app.core.global_state import GlobalInstanceState
from app.models.instance_status import InstanceStatus
from app.models.ndjson_messages import StreamMessage
from app.services.dispatcher import MessageDispatcher
from app.services.requirement_coordinator import RequirementCoordinator
from app.services.requirement_service import RequirementService
from tests.requirement_fakes import FakeMessaging, FakePM


@pytest.fixture
def setup(sqlite_store, tmp_path):
    pm = FakePM(sqlite_store)
    messaging = FakeMessaging()
    state = GlobalInstanceState()
    service = RequirementService(
        store=sqlite_store,
        process_manager=pm,
        state=state,
        mcp_config_dir=str(tmp_path / "mcp"),
        mcp_url="http://127.0.0.1:8000/mcp/orchestrator",
        messaging=messaging,
        model_resolver=lambda raw: raw or "model-default",
        repos_dir=str(tmp_path / "repos"),
    )
    pm.set_launch_options_resolver(service.launch_options_for)
    coordinator = RequirementCoordinator(
        service=service, process_manager=pm, state=state, messaging=messaging
    )
    service.set_coordinator(coordinator)

    workspace = tmp_path / "ws"
    workspace.mkdir()
    frontend = tmp_path / "fe"
    frontend.mkdir()
    requirement = service.create(
        title="协调器测试",
        description="",
        project_path=str(workspace),
        git_url=None,
        git_branch=None,
        permission_mode="default",
        model=None,
        provider_id=None,
        skills=[],
        max_children=4,
    )
    requirement = service.start(requirement.id)
    child = service.create_child(
        requirement.id,
        name="前端",
        project_path=str(frontend),
        git_url=None,
        git_branch=None,
        permission_mode="default",
        model=None,
        skills=[],
        provider_id=None,
        worker_role="frontend",
        task_brief=None,
    )
    return service, coordinator, pm, state, messaging, requirement, child


def _mark_running(child):
    child.status = InstanceStatus.RUNNING


def test_result_wakes_parent_once_and_records_event(setup):
    service, coordinator, pm, state, messaging, requirement, child = setup
    _mark_running(child)
    result = coordinator.watch(
        requirement.orchestrator_instance_id, requirement.id, [child.id]
    )
    assert result["watching"] == [child.id]
    assert result["ended"] == []

    # 模拟 GlobalInstanceState 的结果监听 (真实路径由 record_result 先把状态落成 idle)
    child.status = InstanceStatus.IDLE
    coordinator._on_result(child.id, {"subtype": "success", "total_cost_usd": 0.1, "num_turns": 2})
    events = service.query_events(requirement.id)
    assert any(event["type"] == "child_turn_completed" for event in events)

    # 状态已 idle 后再次回调不会重复唤醒 (watch 已消费)
    before = len(messaging.sent)
    coordinator._on_result(child.id, {"subtype": "success"})
    assert len(messaging.sent) == before
    assert before >= 2  # 初始 brief + child_added + child event (至少有事件消息)
    assert any("CAM_CHILD_EVENT" in item["text"] for item in messaging.sent)


def test_watch_returns_already_ended_once(setup):
    service, coordinator, pm, state, messaging, requirement, child = setup
    state.register(child.id)
    child.status = InstanceStatus.IDLE

    first = coordinator.watch(
        requirement.orchestrator_instance_id, requirement.id, [child.id]
    )
    assert first["watching"] == []
    assert len(first["ended"]) == 1
    assert first["ended"][0]["event"] == "turn_completed"

    second = coordinator.watch(
        requirement.orchestrator_instance_id, requirement.id, [child.id]
    )
    assert second["watching"] == []
    assert second["ended"] == []


def test_notification_failure_records_event(setup):
    service, coordinator, pm, state, messaging, requirement, child = setup
    state.register(child.id)
    _mark_running(child)
    coordinator.watch(requirement.orchestrator_instance_id, requirement.id, [child.id])
    messaging.fail = True

    child.status = InstanceStatus.IDLE
    coordinator._on_result(child.id, {"subtype": "success"})

    events = service.query_events(requirement.id)
    assert any(event["type"] == "child_notification_failed" for event in events)


def test_dispatcher_result_triggers_wake(setup):
    service, coordinator, pm, state, messaging, requirement, child = setup
    coordinator.start()
    try:
        _mark_running(child)
        state.register(child.id)
        coordinator.watch(requirement.orchestrator_instance_id, requirement.id, [child.id])
        dispatcher = MessageDispatcher(
            child.id, state, approval_queue=object()
        )
        dispatcher.handle(
            StreamMessage(
                msg_type="result",
                subtype="success",
                data={
                    "type": "result",
                    "subtype": "success",
                    "total_cost_usd": 0.02,
                    "num_turns": 1,
                },
            )
        )
        assert any("CAM_CHILD_EVENT" in item["text"] for item in messaging.sent)
    finally:
        coordinator.stop()


def test_exit_event_wakes_parent(setup):
    service, coordinator, pm, state, messaging, requirement, child = setup
    state.register(child.id)
    _mark_running(child)
    coordinator.watch(requirement.orchestrator_instance_id, requirement.id, [child.id])
    child.status = InstanceStatus.CRASHED

    before = len(messaging.sent)
    coordinator._on_exit(child.id, 1, "process-exited")
    assert len(messaging.sent) == before + 1
    assert "event: crashed" in messaging.sent[-1]["text"]
