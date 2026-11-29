"""Instance status enumeration."""

from enum import Enum


class InstanceStatus(Enum):
    """Lifecycle states for a Claude CLI instance."""

    STARTING = "starting"
    IDLE = "idle"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    CRASHED = "crashed"
    STOPPED = "stopped"

    @classmethod
    def from_string(cls, value: str) -> "InstanceStatus":
        """Create from string value, raising ValueError if invalid."""
        try:
            return cls(value)
        except ValueError:
            raise ValueError(
                f"Invalid status '{value}'. "
                f"Valid values: {[s.value for s in cls]}"
            )
