# ClusterPulse React developer guide

Use Node 22.18+ and Python 3.12 to match CI. Run the commands below from the repository root.

## Start locally

Install the dependencies once.

```sh
(cd v2/frontend && npm ci)
python3 -m venv v2/backend/.venv
v2/backend/.venv/bin/python -m pip install -r v2/backend/requirements-dev.txt
```

Start FastAPI in one terminal. For Kubernetes-only development, use the following command.

```sh
(cd v2/backend && .venv/bin/python -m api --no-runai)
```

Enter a local dashboard password of at least 12 characters when prompted.
Omit `--no-runai` to use Run:ai credentials. Live Kubernetes reads use your
`kubectl` contexts. See [provider settings](../backend/README.md#provider-settings).

In a second terminal, start Vite and open the local URL it prints. Sign in as
`admin` unless you set `DASHBOARD_USER`. Vite forwards API requests to port 8088.

```sh
(cd v2/frontend && npm run dev)
```

## Trace a change

| Task | Start here |
| --- | --- |
| Authentication and selected tab | [App.tsx](src/App.tsx) and [Login.tsx](src/Login.tsx) |
| Navigation, search and custom panels | [Workspace.tsx](src/Workspace.tsx), [panels.tsx](src/panels.tsx) and [capabilities.ts](src/capabilities.ts) |
| Overview, alerts and grouped inventory | [overview](src/overview), starting at [Overview.tsx](src/overview/Overview.tsx) |
| Resource browsing, YAML, pods and events | [Kubernetes guide](../RESOURCE_BROWSER.md) and [kubernetes](src/kubernetes) |
| Node readiness, network and storage | [nodes](src/nodes) and [storage](src/storage) |
| Availability calculations and PDF export | [availability](src/availability) |
| Run:ai workloads and GPU devices | [runai](src/runai) and [gpu](src/gpu) |
| PromQL, saved queries and data sources | [promql](src/promql) |
| Terminal and pod shell | [terminal](src/terminal) |
| HTTP, refresh and shared tables | [api.ts](src/api.ts), [main.tsx](src/main.tsx) and [MetricsTable.tsx](src/shared/MetricsTable.tsx) |
| API handlers and provider selection | [Backend guide](../backend/README.md) |

Keep feature components, query hooks and their data transformations together.
Reuse the existing hooks for GPU devices, namespaces, snapshots and data sources
so that panels share cache keys and refresh behavior.

Keep Overview in the initial bundle. Register other screens in
[LazyPanels.ts](src/LazyPanels.ts) so sign-in can load without downloading them.
Overview requests each data source independently. Keep full project history
behind the Projects & quotas view or the Run:ai monitor.

When reviewing a metrics change, check that missing samples remain distinct from
zero, partial results show warnings and refresh preserves the current selection.

## Check a change

Run `npm run check` in `v2/frontend` for the same lint, tests and production build
as CI. Run `npm test` for just the frontend tests. From the repository root,
`./scripts/check.sh` also checks the shared providers and FastAPI backend.

For a single-server preview and deployment details, see the [repository guide](../../README.md).
