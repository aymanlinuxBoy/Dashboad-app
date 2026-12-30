"""Validated workload settings keyed by public registry ID, loaded with the installation."""
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from dashboard_core.config import DEFAULT_THRESHOLDS
from .configuration import ConfigurationError, Identifier

Namespace = Annotated[str, StringConstraints(pattern=r'^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$')]


class NamespaceSelection(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    namespaces: dict[Namespace, bool]


class WorkloadSettings(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    clusters: dict[Identifier, NamespaceSelection]
    thresholds: dict[str, Annotated[int, Field(ge=0)]] = Field(default_factory=dict)


class RegistryWorkloads:
    error = None

    def __init__(self, profile, path):
        self.path = path
        try:
            data = WorkloadSettings.model_validate_json(Path(path).read_bytes()) if path else WorkloadSettings(clusters={})
        except (OSError, ValidationError) as exc:
            raise ConfigurationError('Cannot load workload configuration. Check its path and JSON schema.') from exc
        if data.clusters.keys() - {c.id for c in profile.clusters}:
            raise ConfigurationError('Workload configuration references an unregistered cluster ID.')
        if data.thresholds.keys() - DEFAULT_THRESHOLDS.keys():
            raise ConfigurationError('Unknown workload threshold.')
        self._thresholds = {**DEFAULT_THRESHOLDS, **data.thresholds}
        self._namespaces = {key: sorted(ns for ns, enabled in item.namespaces.items() if enabled)
                            for key, item in data.clusters.items()}

    def namespaces(self, view):
        return self._namespaces.get(view, [])

    def thresholds(self):
        return self._thresholds
