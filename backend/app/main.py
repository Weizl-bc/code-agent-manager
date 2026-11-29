"""FastAPI application entry point."""

from __future__ import annotations

import logging
import os

from fastapi import FastAPI

from .api.docs import router as docs_router
from .api.conversation import (
    router as conversation_router,
    set_global_state as conversation_set_global_state,
    set_messaging as conversation_set_messaging,
    set_process_manager as conversation_set_process_manager,
)
from .api.errors import register_exception_handlers
from .api.health import router as health_router
from .api.instances import router as instances_router, set_global_state, set_process_manager
from .api.requirements import (
    router as requirements_router,
    set_global_state as requirements_set_global_state,
    set_requirement_service,
)
from .api.settings import router as settings_router, set_instance_lister
from .api.skill_tests import (
    router as skill_tests_router,
    set_skill_test_service,
)
from .api.skill_tests import (
    set_skill_iteration_service as set_runs_iteration_service,
)
from .api.skill_iterations import (
    router as skill_iterations_router,
    set_skill_iteration_service as set_iterations_service,
)
from .config.app_config import AppConfig
from .config.claude_config import ClaudeConfig
from .config.model_settings import get_instance, set_model_settings
from .config.notify_settings import (
    get_instance as get_notify_settings_instance,
    set_notify_settings,
)
from .config.project_settings import (
    get_instance as get_project_settings_instance,
    set_project_settings,
)
from .config.provider_settings import get_instance as get_provider_settings_instance
from .config.provider_settings import set_provider_settings
from .config.skill_library import get_instance as get_skill_library_instance
from .config.skill_library import set_skill_library
from .core.global_state import GlobalInstanceState
from .core.health_checker import HealthChecker
from .core.instance_registry import InstanceRegistry
from .core.process_manager import ProcessManager
from .services.messaging import MessagingService
from .services.notifier import DingTalkNotifier
from .services.orchestrator_mcp import build_mcp_app
from .services.plugin_renderer import PluginDirRenderer
from .services.requirement_coordinator import RequirementCoordinator
from .services.requirement_service import RequirementService
from .services.skill_test_service import SkillTestService
from .services.skill_iteration_service import SkillIterationService
from .storage.base import Store, create_storage

logger = logging.getLogger(__name__)


def _create_store() -> Store:
    """按配置构造并初始化数据源 (建库 + 应用迁移)."""
    store = create_storage(
        AppConfig.DB_TYPE,
        db_path=AppConfig.DB_PATH,
        pg_conninfo=AppConfig.pg_conninfo(),
    )
    store.connect()
    store.migrate()
    logger.info("storage ready (dialect=%s)", store.dialect)
    return store


def setup_logging() -> None:
    """Configure structured logging."""
    log_dir = AppConfig.LOG_DIR
    os.makedirs(log_dir, exist_ok=True)
    logging.basicConfig(
        level=AppConfig.LOG_LEVEL,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    setup_logging()

    # 禁用默认 Swagger UI (/docs 由 Scalar 接管), 保留 /openapi.json 供 Scalar 加载
    app = FastAPI(
        title="Code Agent Manager",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
    )

    # 统一错误处理 (校验错误 -> 友好中文格式)
    register_exception_handlers(app)

    # Initialize singletons
    claude_config = ClaudeConfig()
    store = _create_store()
    registry = InstanceRegistry(store=store)
    global_state = GlobalInstanceState(registry=registry, store=store)

    # skill 库单例 (默认持久化到 CAM_CONFIG_DIR/skills/<slug>/)
    skill_library = get_skill_library_instance()
    set_skill_library(skill_library)

    # Provider (服务商) 配置单例: 启动实例子进程时按绑定的 profile 注入 ANTHROPIC_* 环境变量
    provider_settings = get_provider_settings_instance()
    set_provider_settings(provider_settings)

    # 项目配置 (常用 Git 仓库, 创建实例/需求时选择)
    set_project_settings(get_project_settings_instance())

    # 钉钉通知配置单例: 批次完成/单条失败告警 (旁路能力, 发送失败只记日志)
    notify_settings = get_notify_settings_instance()
    set_notify_settings(notify_settings)
    notifier = DingTalkNotifier(notify_settings)

    # 实例挂载的 skill 在启动前渲染成 CAM_CONFIG_DIR/plugins/<instance_id>/,
    # 再以 --plugin-dir 注入 CLI (渲染器不做 I/O 之外的任何决策, 见 plugin_renderer)
    pm = ProcessManager(
        registry=registry,
        claude_config=claude_config,
        state_store=global_state,
        plugin_renderer=PluginDirRenderer(AppConfig.PLUGIN_DIR, skill_library),
        provider_settings=provider_settings,
    )
    health_checker = HealthChecker(pm, interval=AppConfig.HEALTH_CHECK_INTERVAL)

    # 需求编排: 消息门面 → 需求服务 → 协调器 (子实例 result/exit 监听)
    messaging = MessagingService(pm, global_state)
    requirement_service = RequirementService(
        store=store,
        process_manager=pm,
        state=global_state,
        mcp_config_dir=AppConfig.MCP_CONFIG_DIR,
        mcp_url=AppConfig.ORCHESTRATOR_MCP_URL,
        messaging=messaging,
    )
    coordinator = RequirementCoordinator(
        service=requirement_service,
        process_manager=pm,
        state=global_state,
        messaging=messaging,
    )
    requirement_service.set_coordinator(coordinator)
    pm.set_launch_options_resolver(requirement_service.launch_options_for)
    mcp_app, mcp_server = build_mcp_app(requirement_service)

    # Skill 测试框架: 上传/参数化运行 skill, 采集各环节输入输出与证据
    skill_test_service = SkillTestService(
        store=store,
        process_manager=pm,
        state=global_state,
        messaging=messaging,
        skill_library=skill_library,
    )
    set_skill_test_service(skill_test_service)

    # Skill 迭代: 版本/测试集/批次编排, 复用上面的运行引擎; 终态钩子推进批次并触发 AI 评委
    iteration_service = SkillIterationService(
        store=store,
        skill_test_service=skill_test_service,
        provider_settings=provider_settings,
        skill_library=skill_library,
        model_settings=get_instance(),
        notifier=notifier,
    )
    skill_test_service.set_finalize_hook(iteration_service.on_run_finalized)
    set_iterations_service(iteration_service, skill_test_service)
    set_runs_iteration_service(iteration_service)

    set_process_manager(pm)
    set_global_state(global_state)
    conversation_set_process_manager(pm)
    conversation_set_global_state(global_state)
    conversation_set_messaging(messaging)
    set_requirement_service(requirement_service)
    requirements_set_global_state(global_state)

    # 模型配置单例 (默认持久化到 CAM_CONFIG_DIR/config/models.json)
    set_model_settings(get_instance())

    # 挂载关系落在 instances.skills (库外知识): 删除拦截靠它查"谁还在用"
    set_instance_lister(pm.list_instances)

    # Register routers
    app.include_router(docs_router)
    app.include_router(health_router)
    app.include_router(instances_router)
    app.include_router(requirements_router)
    app.include_router(settings_router)
    app.include_router(skill_tests_router)
    app.include_router(skill_iterations_router)
    app.include_router(conversation_router)
    # 编排控制面: /mcp/orchestrator (Bearer capability token)
    app.mount("/mcp", mcp_app)

    # MCP session manager 的 lifespan 需要手动进入 (Mount 不会传播子应用 lifespan)
    mcp_lifespan: dict[str, object] = {}

    # Lifecycle
    @app.on_event("startup")
    async def _startup() -> None:
        # 上一轮遗留的插件目录 (库内已无对应实例行) 在这里清掉, 免得越积越多
        pm.cleanup_orphan_plugin_dirs()
        # 服务重启后内存清空: 把 DB 里残留的实例记录重建回内存, 避免历史实例从列表
        # "消失"且无法重启 (registry.get 高频用于列表/重启/终止, 不在册即 404)。
        restored = pm.load_persisted()
        if restored:
            logger.info("Restored %d persisted instance(s) from DB", restored)
        recovered = requirement_service.recover_interrupted_provisioning()
        if recovered:
            logger.warning("Marked %d requirement(s) with interrupted provisioning", recovered)
        skill_recovered = skill_test_service.recover_interrupted()
        if skill_recovered:
            logger.warning("Marked %d skill test(s) interrupted by restart", skill_recovered)
        skill_test_service.start()
        iteration_recovered = iteration_service.recover_interrupted()
        if iteration_recovered:
            logger.warning("Marked %d skill batch(es) interrupted by restart", iteration_recovered)
        coordinator.start()
        context_manager = mcp_server.session_manager.run()
        await context_manager.__aenter__()
        mcp_lifespan["cm"] = context_manager
        health_checker.start()

    @app.on_event("shutdown")
    async def _shutdown() -> None:
        health_checker.stop()
        coordinator.stop()
        iteration_service.shutdown()
        skill_test_service.shutdown()
        context_manager = mcp_lifespan.pop("cm", None)
        if context_manager is not None:
            await context_manager.__aexit__(None, None, None)  # type: ignore[union-attr]
        pm.terminate_all()

    return app


app = create_app()
