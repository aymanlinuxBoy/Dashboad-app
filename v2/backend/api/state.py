"""Build the long-lived clients and caches owned by a FastAPI process."""
from dataclasses import dataclass, field
from typing import Optional

from api.auth import Auth
from api.cache import TTLCache
from api.collector import Collector, build_jobs
from api.datasources import DataSourceStore, PromQL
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
    kube: Kube                    # downstream client for GPU devices
    kube_views: dict[str, Kube]
    dash_config: DashboardConfig
    loki_cluster: dict[str, str]  # view name -> Loki stream label
    loki: Loki
    insights: LogInsights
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
        if self.promql is None:
            self.promql = PromQL(self.datasources, clusters={
                'cluster-' + name: kube for name, kube in self.kube_views.items()
            })


def build_state(*, client, secret, runai_base_url, projects, kube_context, kubectl,
                loki_context, loki_cluster, control_context, control_loki_cluster,
                workload_config, allowed_hosts, log_ttl=20.0,
                collector_enabled=True, collector_idle=900.0, log_prewarm=0.0, datasource_path=None, auth=None,
                gpu_enabled=True, availability_enabled=True):
    kube = Kube(kubectl, kube_context)
    api = None if client is None else Runai(client, secret, runai_base_url, kube=kube)
    loki = Loki(kubectl, loki_context, loki_cluster,
                sample_cache=TTLCache(max_entries=4), sample_ttl=log_ttl)
    state = State(
        api=api, gpu_enabled=gpu_enabled, availability_enabled=availability_enabled,
        projects=projects,
        kube=kube,
        kube_views={'downstream': kube, 'upstream': Kube(kubectl, control_context)},
        dash_config=DashboardConfig(workload_config),
        loki_cluster={'downstream': loki_cluster, 'upstream': control_loki_cluster},
        loki=loki,
        insights=LogInsights(loki, LogAgent()),
        allowed_hosts=set(allowed_hosts),
        log_ttl=log_ttl,
        datasources=DataSourceStore(datasource_path),
        auth=auth,
    )
    if collector_enabled:
        state.collector = Collector(build_jobs(state, log_prewarm), idle_seconds=collector_idle)
    return state
