"""Health checker for Claude CLI subprocesses."""

from __future__ import annotations

import logging
import threading

from ..models.instance_status import InstanceStatus
from .instance_registry import InstanceRegistry
from .process_manager import ProcessManager

logger = logging.getLogger(__name__)


class HealthChecker:
    """Periodically checks if Claude CLI subprocesses are alive."""

    def __init__(
        self,
        process_manager: ProcessManager,
        registry: InstanceRegistry | None = None,
        interval: int = 30,
    ) -> None:
        self._pm = process_manager
        self._registry = registry or process_manager.registry
        self._interval = interval
        self._timer: threading.Thread | None = None
        self._running = False

    def check(self, instance_id: str) -> bool:
        """Check a single instance; return True if healthy."""
        return self._pm.check_health(instance_id)

    def check_all(self) -> dict[str, bool]:
        """Check all instances; return {instance_id: is_healthy}."""
        results: dict[str, bool] = {}
        for instance in self._registry.list_all():
            results[instance.id] = self.check(instance.id)
        return results

    def start(self) -> None:
        """Start the periodic health check loop."""
        if self._running:
            return
        self._running = True
        self._timer = threading.Thread(target=self._loop, daemon=True)
        self._timer.start()
        logger.info("Health checker started (interval=%ds)", self._interval)

    def stop(self) -> None:
        """Stop the periodic health check loop."""
        self._running = False
        logger.info("Health checker stopped")

    def _loop(self) -> None:
        """Background loop: check all instances periodically."""
        import time

        while self._running:
            try:
                self.check_all()
            except Exception:
                logger.exception("Error during health check")
            time.sleep(self._interval)
