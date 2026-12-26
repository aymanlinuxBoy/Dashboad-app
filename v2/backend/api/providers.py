"""Read capabilities shared by API routes and the background collector."""
from dataclasses import dataclass, field
from typing import Mapping, Optional, Protocol


class GPUInventory(Protocol):
    def gpu_devices(self) -> dict: ...


class Workloads(Protocol):
    def workloads(self, projects: Optional[set[str]]) -> list[dict]: ...


class ClusterMetrics(Protocol):
    def metrics(self, projects: Optional[set[str]]) -> dict: ...


class Availability(Protocol):
    def availability(self, days: int, level: str) -> dict: ...


@dataclass(frozen=True)
class Providers:
    """An absent capability is disabled. Provider exceptions indicate a failed read."""
    gpu: Optional[GPUInventory] = None
    workloads: Optional[Workloads] = None
    metrics: Optional[ClusterMetrics] = None
    availability: Mapping[str, Availability] = field(default_factory=dict)

    def session_flags(self) -> dict[str, bool]:
        """Omit enabled providers for compatibility with existing dashboard clients."""
        enabled = {
            'runaiEnabled': self.metrics is not None or self.workloads is not None,
            'gpuEnabled': self.gpu is not None,
            'availabilityEnabled': bool(self.availability),
        }
        return {key: False for key, active in enabled.items() if not active}
