# React dashboard backend

[app.py](api/app.py) creates the FastAPI app, applies HTTP host and session checks,
registers the feature routers and serves the frontend. The static mount comes last
so it cannot intercept API or WebSocket requests.

## Route map

| Feature | Request handling | Data access and logic |
| --- | --- | --- |
| Login, logout and session | [auth](api/routes/auth.py) | [Session storage](api/auth.py) |
| Kubernetes resources, YAML, pods and events | [kubernetes](api/routes/kubernetes.py) | [Resources](api/resources.py), [pod inspection](api/pod_inspection.py) |
| Logs and log insights | [logs](api/routes/logs.py) | [Loki](api/loki.py) |
| PromQL and data sources | [datasources](api/routes/datasources.py) | [Data source store and queries](api/datasources.py) |
| GPU devices, storage, availability, network, disk health and collector | [monitoring](api/routes/monitoring.py) | [Kubernetes client](../../dashboard_core/kubernetes.py), [network](api/network.py), [disk health](api/disk_health.py), [collector](api/collector.py) |
| Run:ai metrics and workloads | [runai](api/routes/runai.py) | [Project metrics](api/runai_metrics.py), [Run:ai client](../../dashboard_core/runai.py) |
| Active alerts | [alerts](api/routes/alerts.py) | [Alertmanager](api/alertmanager.py) |
| Managed rules and node previews | [alert rules](api/routes/alert_rules.py), [node alerts](api/routes/node_alerts.py) | [Rule writer](api/alert_rules.py), [node expressions](api/node_alerts.py) |
| Terminal commands and WebSockets | [terminal](api/routes/terminal.py) | [Command validation](api/terminal.py), [kubectl sessions](api/kubectl_session.py), [pod shells](api/pod_shell.py) |

## Adding a route

1. Put request models and handlers in the owning router. Register new router factories
   in [create_app](api/app.py) before the static mount.
2. Reuse clients and caches from [State](api/state.py). Keep shared provider logic in
   [dashboard_core](../../dashboard_core) and React-specific adapters in [api](api).
3. Reuse [HTTP helpers](api/http.py) for cluster selection and JSON responses. Preserve
   partial results, warnings and section errors. WebSockets need their own host, origin
   and session checks because the HTTP middleware does not run for them.
4. Test the route using a fake provider. Mock all writes and check that preview requests
   leave the cluster unchanged. See [router tests](tests/test_feature_routes.py).

From the repository root with the backend development dependencies installed, run

```sh
cd v2/backend
.venv/bin/python -m unittest discover -s tests
```

The parity tests start a temporary loopback server. No cluster credentials are required.
