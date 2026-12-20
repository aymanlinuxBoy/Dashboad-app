"""Builds the same long-lived clients that app-v2.py's main() builds, held in one object."""
from dataclasses import dataclass, field
from typing import Optional

from api.cache import TTLCache
from api.collector import Collector, build_jobs
from api.datasources import DataSourceStore, PromQL
from api.legacy import app_v2
from api.loki import LogInsights, Loki
from api.runai_metrics import Runai


@dataclass
class State:
    api: object                  # Runai client (workloads, metrics)
    projects: Optional[set]      # None means every project
    kube: object                 # downstream Kube client (GPU devices)
    kube_views: dict             # {'downstream': Kube, 'upstream': Kube}
    dash_config: object          # DashboardConfig
    loki_cluster: dict           # {'downstream': label, 'upstream': label}
    loki: object                 # Loki client
    insights: object             # LogInsights (rule-based analysis, optional LLM review)
    allowed_hosts: set           # accepted Host header values
    log_cache: TTLCache = field(default_factory=TTLCache)  # raw /api/logs responses
    log_ttl: float = 20.0        # seconds a log response stays fresh
    network_cache: TTLCache = field(default_factory=TTLCache)  # node network report, 25 s
    disk_cache: TTLCache = field(default_factory=TTLCache)     # disk health report per cluster, 25 s
    collector: Optional[object] = None  # background collector; None when disabled
    datasources: DataSourceStore = field(default_factory=DataSourceStore)  # in memory unless a path is given
    promql: Optional[PromQL] = None     # set in __post_init__ from datasources
    auth: Optional[object] = None       # api.auth.Auth. None means no sign-in (tests only; __main__ always sets it)

    def __post_init__(self):
        if self.promql is None:
            self.promql = PromQL(self.datasources, clusters={
                'cluster-' + name: kube for name, kube in self.kube_views.items()
            })


def build_state(*, client, secret, runai_base_url, projects, kube_context, kubectl,
                loki_context, loki_cluster, control_context, control_loki_cluster,
                workload_config, allowed_hosts, log_ttl=20.0,
                collector_enabled=True, collector_idle=900.0, log_prewarm=0.0, datasource_path=None, auth=None):
    kube = app_v2.Kube(kubectl, kube_context)
    api = Runai(client, secret, runai_base_url, kube=kube)
    loki = Loki(kubectl, loki_context, loki_cluster,
                sample_cache=TTLCache(max_entries=4), sample_ttl=log_ttl)
    state = State(
        api=api,
        projects=projects,
        kube=kube,
        kube_views={'downstream': kube, 'upstream': app_v2.Kube(kubectl, control_context)},
        dash_config=app_v2.DashboardConfig(workload_config),
        loki_cluster={'downstream': loki_cluster, 'upstream': control_loki_cluster},
        loki=loki,
        insights=LogInsights(loki, app_v2.LogAgent()),
        allowed_hosts=set(allowed_hosts),
        log_ttl=log_ttl,
        datasources=DataSourceStore(datasource_path),
        auth=auth,
    )
    if collector_enabled:
        state.collector = Collector(build_jobs(state, log_prewarm), idle_seconds=collector_idle)
    return state
