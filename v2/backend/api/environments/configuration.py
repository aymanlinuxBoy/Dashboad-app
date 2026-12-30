"""Opt-in, versioned installation configuration. No I/O with providers at startup."""
from pathlib import Path
from typing import Annotated, Literal, Optional
from urllib.parse import urlsplit

import yaml
from dashboard_core.kube_types import Endpoints, Service
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator


class ConfigurationError(ValueError):
    """Safe to print without including the contents of the configuration file."""


class _Loader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise ConfigurationError('YAML aliases are unsupported.')
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key, _ in node.value:
            if key.tag != 'tag:yaml.org,2002:str' or key.value in seen:
                raise ConfigurationError(f'Expected a unique text key at line {key.start_mark.line + 1}.')
            seen.add(key.value)
        return super().construct_mapping(node, deep)


class _Config(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)


Identifier = Annotated[str, StringConstraints(pattern=r'^[a-z0-9]+(?:[-_][a-z0-9]+)*$', max_length=63)]
Text = Annotated[str, StringConstraints(min_length=1, max_length=512, pattern=r'^[^\x00-\x1f]+$')]
Stream = Annotated[str, StringConstraints(pattern=r'^[A-Za-z0-9_.:-]+$', max_length=128)]


class Environment(_Config):
    id: Identifier
    name: Text
    location: Optional[Text] = None
    platform: Literal['kubernetes'] = 'kubernetes'


class ServiceRef(_Config):
    namespace: Annotated[str, StringConstraints(pattern=r'^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$')]
    name: Annotated[str, StringConstraints(pattern=r'^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$')]
    port: int = Field(ge=1, le=65535)
    scheme: Literal['http', 'https'] = 'http'

    def service(self):
        return Service(self.namespace, self.name, self.port, self.scheme)


_NAMESPACE = Annotated[str, StringConstraints(pattern=r'^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$')]
_LABEL = Annotated[str, StringConstraints(pattern=r'^[A-Za-z0-9_.\-/]{1,63}=[A-Za-z0-9_.\-]{0,63}$')]


class Monitoring(_Config):
    """Where the monitoring stack runs. Anything left out keeps the kube-prometheus-stack default."""
    prometheus: Optional[ServiceRef] = None
    alertmanager: Optional[ServiceRef] = None
    loki: Optional[ServiceRef] = None
    dcgmNamespace: Optional[_NAMESPACE] = None
    dcgmSelector: Optional[_LABEL] = None
    dcgmPort: Optional[int] = Field(default=None, ge=1, le=65535)
    ruleNamespace: Optional[_NAMESPACE] = None
    ruleRelease: Optional[Annotated[str, StringConstraints(pattern=r'^[A-Za-z0-9_.-]{1,63}$')]] = None

    def endpoints(self, base=None):
        return (base or Endpoints()).with_changes(
            prometheus=self.prometheus and self.prometheus.service(),
            alertmanager=self.alertmanager and self.alertmanager.service(),
            loki=self.loki and self.loki.service(),
            dcgm_namespace=self.dcgmNamespace, dcgm_selector=self.dcgmSelector, dcgm_port=self.dcgmPort,
            rule_namespace=self.ruleNamespace, rule_release=self.ruleRelease)


class Connection(_Config):
    id: Identifier
    name: Optional[Text] = None
    context: Text
    lokiStream: Optional[Stream] = None


class Cluster(Connection):
    role: Literal['compute', 'management']


class NamedCluster(Connection):
    environment: Optional[Environment] = None
    gpu: Optional[Literal['dcgm', 'disabled']] = None
    allowRuleChanges: Optional[bool] = None
    monitoring: Optional[Monitoring] = None


class RunaiSettings(_Config):
    enabled: bool = False
    baseUrl: Optional[Text] = None
    projects: list[Text] = Field(default_factory=list)


class Integrations(_Config):
    runai: RunaiSettings = Field(default_factory=RunaiSettings)
    alertmanager: bool = False
    gpu: Literal['dcgm', 'disabled'] = 'disabled'
    availability: Literal['prometheus', 'disabled'] = 'disabled'
    lokiContext: Optional[Text] = None


class Installation(_Config):
    environment: Environment
    integrations: Integrations = Field(default_factory=Integrations)
    workloadConfig: Optional[Text] = None
    monitoring: Monitoring = Field(default_factory=Monitoring)

    def endpoints_for(self, cluster):
        base = self.monitoring.endpoints()
        override = getattr(cluster, 'monitoring', None)
        return override.endpoints(base) if override else base

    @model_validator(mode='after')
    def validate_installation(self):
        if len({c.id for c in self.clusters}) != len(self.clusters):
            raise ConfigurationError('clusters must have unique IDs.')
        if self.integrations.runai.baseUrl:
            validate_runai_url(self.integrations.runai.baseUrl)
        return self


class RegistryProfile(Installation):
    version: int = Field(ge=2, le=2)
    clusters: list[NamedCluster] = Field(min_length=1)
    defaultCluster: Identifier
    allowTerminal: bool = False
    allowRuleChanges: bool = False

    @model_validator(mode='after')
    def validate_registry(self):
        if self.defaultCluster not in {c.id for c in self.clusters}:
            raise ConfigurationError('defaultCluster must reference a registered cluster.')
        if len({c.context for c in self.clusters}) != len(self.clusters):
            raise ConfigurationError('Cluster contexts must be unique.')
        environments = {self.environment.id: self.environment}
        for cluster in self.clusters:
            env = cluster.environment or self.environment
            if environments.setdefault(env.id, env) != env:
                raise ConfigurationError('Clusters in the same environment must share its name and location.')
        return self


class Profile(Installation):
    version: int = Field(ge=1, le=1)
    clusters: list[Cluster] = Field(min_length=1, max_length=2)
    defaultCluster: Optional[Identifier] = None

    @model_validator(mode='after')
    def validate_connections(self):
        roles = [c.role for c in self.clusters]
        if roles.count('compute') != 1:
            raise ConfigurationError('clusters must contain exactly one compute role.')
        if self.defaultCluster is not None and self.defaultCluster != self.compute.id:
            raise ConfigurationError('defaultCluster must reference the compute cluster ID.')
        return self

    @property
    def compute(self):
        return next(c for c in self.clusters if c.role == 'compute')

    @property
    def management(self):
        return next((c for c in self.clusters if c.role == 'management'), None)

    def public_info(self):
        # Until arbitrary cluster IDs are supported, keep the existing API routing keys.
        labels = {'downstream': self.compute.name or self.compute.id}
        if self.management:
            labels['upstream'] = self.management.name or self.management.id
        return {'id': self.environment.id, 'name': self.environment.name, 'clusters': labels}


def validate_runai_url(value):
    try:
        url = urlsplit(value)
        valid = (url.scheme == 'https' and url.hostname and url.username is None and
                 not url.query and not url.fragment and url.port != 0 and
                 not any(ch.isspace() for ch in value) and '\\' not in value)
    except ValueError:
        valid = False
    if not valid:
        raise ConfigurationError('Run:ai requires an HTTPS base URL without credentials, query or fragment.')


def load_profile(path) -> Profile | RegistryProfile:
    try:
        with Path(path).open(encoding='utf-8') as stream:
            data = yaml.load(stream, Loader=_Loader)
    except (OSError, UnicodeError) as exc:
        raise ConfigurationError('Cannot read environment configuration. Check the path and encoding.') from exc
    except ConfigurationError:
        raise
    except (yaml.YAMLError, RecursionError, OverflowError) as exc:
        mark = getattr(exc, 'problem_mark', None)
        line = f' at line {mark.line + 1}' if mark else ''
        raise ConfigurationError(f'Invalid environment YAML{line}.') from exc
    except ValueError as exc:
        raise ConfigurationError('Invalid YAML value.') from exc
    try:
        schema = RegistryProfile if isinstance(data, dict) and data.get('version') == 2 else Profile
        return schema.model_validate(data)
    except ValidationError as exc:
        # Avoid echoing rejected values or YAML fragments, including misplaced secrets.
        error = exc.errors(include_input=False)[0]
        cause = error.get('ctx', {}).get('error')
        if isinstance(cause, ConfigurationError):
            raise cause from None
        loc = error['loc']
        if error['type'] == 'extra_forbidden':
            loc = loc[:-1]
        field = '.'.join(map(str, loc)) or 'root'
        raise ConfigurationError(f'Invalid environment configuration at {field}: {error["msg"]}.') from None
