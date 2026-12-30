"""Build the long-lived clients and caches owned by a FastAPI process."""
from dataclasses import dataclass, field
from typing import Optional

from api.auth import Auth
from api.cache import TTLCache
from api.collector import Collector, build_jobs
from api.datasources import DataSourceStore, PromQL
from api.environments.configuration import Profile, RegistryProfile
from api.environments.registration import Registrations
from api.environments.registry import ClusterRegistry
from api.environments.workloads import RegistryWorkloads
from api.loki import LogInsights, Loki
from api.providers import Providers
from api.runai_metrics import Runai
from dashboard_core.config import DashboardConfig
from dashboard_core.kubernetes import Kube
from dashboard_core.log_insights import LogAgent


@dataclass
class State:
    api: Optional[Runai]  # None in Kubernetes-only mode
    projects: Optional[set[str]]  # None means every project
    kube: Kube                    # default client for installation-level integrations
    kube_views: dict[str, Kube]
    dash_config: DashboardConfig | RegistryWorkloads
    loki_cluster: dict[str, str]  # view name -> Loki stream label
    loki: Optional[Loki]
    insights: Optional[LogInsights]
    allowed_hosts: set[str]
    log_cache: TTLCache = field(default_factory=TTLCache)  # raw /api/logs responses
    log_ttl: float = 20.0        # seconds a log response stays fresh
    network_cache: TTLCache = field(default_factory=TTLCache)  # node network report, 25 s
    disk_cache: TTLCache = field(default_factory=TTLCache)     # disk health report per cluster, 25 s
    collector: Optional[Collector] = None
    datasources: DataSourceStore = field(default_factory=DataSourceStore)  # in memory unless a path is given
    promql: Optional[PromQL] = None     # set in __post_init__ from datasources
    auth: Optional[Auth] = None  # tests can omit sign-in, __main__ always sets it

    gpu_enabled: bool = True
    availability_enabled: bool = True
    provider_override: Optional[Providers] = None
    profile: Profile | RegistryProfile | None = None
    registrations: Optional[Registrations] = None
    registry: ClusterRegistry = field(init=False)
    gpu_clusters: set[str] = field(default_factory=set)

    @property
    def dynamic(self):
        return isinstance(self.profile, RegistryProfile)

    @property
    def terminal_enabled(self):
        return not self.dynamic or self.profile.allowTerminal

    @property
    def rule_clusters(self):
        if not self.dynamic:
            return {self.registry.default}
        return {c.id for c in self.profile.clusters
                if (self.profile.allowRuleChanges if c.allowRuleChanges is None else c.allowRuleChanges)}

    @property
    def alertmanager_enabled(self) -> bool:
        return self.profile is None or self.profile.integrations.alertmanager

    @property
    def providers(self) -> Providers:
        if self.provider_override is not None:
            return self.provider_override
        return Providers(
            gpu=self.kube if self.gpu_enabled else None,
            workloads=self.api, metrics=self.api,
            availability=self.kube_views if self.availability_enabled else {},
        )

    def __post_init__(self):
        self.registry = ClusterRegistry.create(self.profile, self.kube_views)
        if self.promql is None:
            self.promql = PromQL(self.datasources, clusters={
                'cluster-' + name: kube for name, kube in self.kube_views.items()
            })


def build_state(*, client, secret, runai_base_url, projects, kube_context, kubectl,
                loki_context, loki_cluster, control_context, control_loki_cluster,
                workload_config, allowed_hosts, log_ttl=20.0,
                collector_enabled=True, collector_idle=900.0, log_prewarm=0.0, datasource_path=None, auth=None,
                gpu_enabled=True, availability_enabled=True, profile=None):
    # Each state owns its clients and caches. Creating clients performs no network reads.
    gpu_clusters = set()
    if isinstance(profile, RegistryProfile):
        if not isinstance(workload_config, RegistryWorkloads):
            workload_config = RegistryWorkloads(profile, workload_config)
        views = {c.id: Kube(kubectl, c.context, profile.endpoints_for(c)) for c in profile.clusters}
        kube = views[profile.defaultCluster]
        gpu_clusters = {c.id for c in profile.clusters
                        if (c.gpu == 'dcgm' if c.gpu is not None else gpu_enabled)}
        gpu_enabled = profile.defaultCluster in gpu_clusters
    else:
        workload_config = DashboardConfig(workload_config)
        endpoints = profile.endpoints_for(None) if profile is not None else None
        kube = Kube(kubectl, kube_context, endpoints)
        views = {'downstream': kube}
        if control_context is not None:
            views['upstream'] = Kube(kubectl, control_context, endpoints)
    api = None if client is None else Runai(client, secret, runai_base_url, kube=kube)
    loki = insights = None
    streams = {}
    if loki_context is not None:
        if isinstance(profile, RegistryProfile):
            streams = {c.id: c.lokiStream for c in profile.clusters}
            loki_cluster = streams[profile.defaultCluster]
        else:
            streams['downstream'] = loki_cluster
            if 'upstream' in views:
                streams['upstream'] = control_loki_cluster
        loki = Loki(kubectl, loki_context, loki_cluster,
                    sample_cache=TTLCache(max_entries=4), sample_ttl=log_ttl,
                    service=profile.endpoints_for(None).loki if profile is not None and profile.monitoring.loki else None)
        insights = LogInsights(loki, LogAgent())
    state = State(
        api=api, gpu_enabled=gpu_enabled, availability_enabled=availability_enabled,
        projects=projects,
        kube=kube,
        kube_views=views, profile=profile, gpu_clusters=gpu_clusters,
        dash_config=workload_config,
        loki_cluster=streams,
        loki=loki,
        insights=insights,
        allowed_hosts=set(allowed_hosts),
        log_ttl=log_ttl,
        datasources=DataSourceStore(datasource_path),
        auth=auth,
    )
    if collector_enabled:
        state.collector = Collector(build_jobs(state, log_prewarm), idle_seconds=collector_idle,
                                    default=state.registry.default, scoped_logs=state.dynamic)
    if state.dynamic and state.auth and datasource_path:
        state.registrations = Registrations(state, datasource_path)
    return state
