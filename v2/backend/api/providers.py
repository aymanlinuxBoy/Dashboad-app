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
