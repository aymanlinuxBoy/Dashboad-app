# ClusterPulse React developer guide

Use Node 22.12+ and Python 3.12 to match CI. Run the commands below from the repository root.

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
| Overview counts and health | [ClusterMetrics.tsx](src/ClusterMetrics.tsx) and [overview](src/overview) |
| Resource browsing, YAML and events | [Kubernetes guide](../RESOURCE_BROWSER.md) |
| Requests and refresh | [api.ts](src/api.ts), [main.tsx](src/main.tsx), [runaiQueries.ts](src/runaiQueries.ts) and [usePromQL.ts](src/usePromQL.ts) |
| API handlers and provider selection | [Backend guide](../backend/README.md) |

When reviewing a metrics change, check that missing samples remain distinct from
zero, partial results show warnings and refresh preserves the current selection.

## Check a change

```sh
(cd v2/frontend && npm run lint && node --test tests/*.test.mjs && npm run build)
(cd v2/backend && .venv/bin/python -m unittest discover -s tests)
python3 -m unittest discover -s tests
```

The last command covers providers shared with the original dashboard.
For a single-server preview and deployment details, see the [repository guide](../../README.md).
