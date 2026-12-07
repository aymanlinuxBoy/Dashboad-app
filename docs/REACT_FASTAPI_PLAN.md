# Plan: React + TypeScript frontend, Python + FastAPI backend

Status: proposal. No code changed yet.

Written for: the maintainer of this dashboard, who will decide the open questions at the end.

## Goal

Move the dashboard to a stack that supports configurable views, server-side roles and filters, and a maintainable UI:

- Frontend: React + TypeScript (replaces the single `index.html`).
- Backend: Python + FastAPI (replaces the `BaseHTTPRequestHandler` routing in `app-v2.py`).

The data classes stay. `Runai`, `Kube`, `Loki`, `LogAgent`, `LogInsights`, `DashboardConfig` and their caches are reused as they are. Only the HTTP layer and the UI change.

## What changes and what does not

| Area | Today | After |
| --- | --- | --- |
| HTTP layer | `ThreadingHTTPServer` + `Handler.do_GET` routing | FastAPI routers, one per area |
| Host check | `ALLOWED_HOSTS` in the handler | Middleware with the same allowlist |
| JSON output | Hand-built dicts | Pydantic response models (same JSON shape at first) |
| Config | `config/dashboard.json`, re-read on mtime change | Pydantic model for the same file; the reload logic stays |
| UI | `index.html` (about 65 KB, one file) | `frontend/` React + TypeScript app, built with Vite |
| Runtime deps | Python 3.12 standard library only | `fastapi`, `uvicorn`, `pydantic`, plus Node only at build time |
| Image | `python:3.12-slim` + kubectl | Node build stage, then `python:3.12-slim` with the built assets |
| Data classes | Unchanged | Unchanged |

## Endpoints to move

These are the routes from the table in `AGENTS.md`, plus the routes added since. Each keeps its path, query parameters and JSON shape during the migration, so the old UI and the new UI can both work against the same API.

- `/api/workloads`
- `/api/metrics`
- `/api/gpu`
- `/api/kubernetes`
- `/api/pod`
- `/api/availability`
- `/api/storage`
- `/api/logs`
- `/api/log-insights`
- `/api/namespaces`
- `/api/workloads-health`
- `/` (static page; replaced by the React build in phase 4)

## Phases

### Phase 1: FastAPI on the existing classes

- Add `api/` package: `main.py` (app factory, Host middleware, error handlers), one router per area.
- Keep `Handler` out of the picture. Serve the existing `index.html` at `/` so nothing changes for users.
- Use plain `def` endpoints for handlers that call `Runai` or `Kube`. Those calls block, and FastAPI runs `def` endpoints in a thread pool. Do not use `async def` for them.
- Preserve the error contract: partial results stay HTTP 200 with `errors` or `warning`. Preserve the `KubeError` mapping to status codes.
- Acceptance: every endpoint returns the same JSON as before for the same input. Compare with a saved set of responses from the current server (the timing script in `scratchpad/` is a starting point).

### Phase 2: Typed config and filter models

- Pydantic models for `dashboard.json` (clusters, namespaces, thresholds). Reject unknown keys at load time, so a typo fails loudly instead of being ignored.
- Models for filter and view definitions. This is where the namespace filter and the context filter from the earlier discussion go. They are data only, never queries.
- Acceptance: current `dashboard.json` loads unchanged.

### Phase 3: Frontend scaffold

- `frontend/`: Vite + React + TypeScript, strict mode.
- Typed API client generated from FastAPI's OpenAPI schema (`openapi-typescript` or similar), so a backend change that breaks the UI fails the TypeScript build.
- Port one tab first (Kubernetes resources, the smallest self-contained one) to prove the pattern, then the rest.
- Keep the 30-second auto-refresh behaviour and the cluster switch.

### Phase 4: Full UI parity and cut-over

- Port Overview, GPU, Nodes, Uptime, Storage, Workloads, Kubernetes, Logs.
- Run both UIs side by side for a short period. Remove `index.html` only after parity is confirmed.
- Serve the built assets from FastAPI (`StaticFiles` at `/`, API under `/api`).

### Phase 5: Customization and access (separate plan)

- Views, context filters and panel registry, as discussed earlier.
- Login and roles (oauth2-proxy or FastAPI dependency with SSO headers), once the public ingress is closed.

Phases 1 to 4 do not change behaviour for users. Phase 5 is where new features start.

## Build, image and deploy

- `Dockerfile`: add a `node:20-slim` stage that runs `npm ci && npm run build`. Copy `frontend/dist` into the final image. Keep the kubectl stage as it is.
- Final stage: `pip install -r requirements.txt` instead of relying on the standard library. Pin versions.
- `entrypoint.sh`: switch from starting `app-v2.py` directly to `uvicorn` (single worker is fine: the caches are in-process, and multiple workers would each keep their own).
- `.github/workflows/ci-cd.yml`: add steps for `npm ci`, `npm run build`, `tsc --noEmit`, and the Python tests. Image tag and `kubectl set image` stay the same.
- Local run: `uvicorn api.main:app --port 8088` for the backend, `npm run dev` for the frontend with a proxy to the backend.

## Tests

- Backend: keep `tests/test_workloads_health.py` and `tests/test_log_insights.py` as they are. Add FastAPI `TestClient` tests for the routes, using the saved-response comparison from phase 1.
- Frontend: TypeScript strict build, plus a small Vitest suite for the pure functions (signature grouping display, date formatting, filter state). Browser tests are optional at first.
- Parity check before cut-over: the same cluster, both UIs, same data.

## Risks

1. **Scope creep during the rewrite.** Porting the UI is a chance to redesign it. Keep phases 1 to 4 to parity. Redesign belongs in phase 5.
2. **Blocking calls in async code.** An `async def` endpoint that calls `Kube` will stall the event loop and slow every page. Mitigation: `def` endpoints only, and a review check for this.
3. **Caching semantics change.** The stale-while-revalidate caches are per process. Keep one uvicorn worker, and say so in the deploy notes.
4. **Dependency surface.** The app currently has no third-party Python packages. FastAPI adds a small set. Pin them and keep the list short.
5. **Node in the build.** Build-time only, but the CI image and any local build now need Node. Mitigation: pin the Node major version in the Dockerfile and `package.json` `engines`.
6. **Kubernetes cut-over.** A broken image could take the dashboard down. Mitigation: keep the previous image tag for rollback (`kubectl rollout undo`), and check `/api/namespaces` and one live panel after each deploy.
7. **Security regressions.** The Host allowlist and the "credentials stay in the backend" rule must be carried over exactly. Add a test that a request with a foreign Host header is refused.

## Effort (rough, one developer)

- Phase 1: a few days. Most of the work is the saved-response comparison.
- Phase 2: 1 to 2 days.
- Phase 3: about a week, including the typed client and CI.
- Phase 4: one to two weeks, depending on how much of the current UI needs rework.
- Phase 5: scoped separately.

## Open decisions

1. Accept Node as a build-time dependency (not a runtime one)?
2. Vite as the bundler, or a framework such as Next.js? This plan assumes Vite, since the app is an internal tool and needs no server-side rendering.
3. One container serving both UI and API, or separate frontend and backend images? This plan assumes one container, to keep the current deployment shape.
4. Start phase 1 now, while the public ingress is still open? It can run in parallel with the security fix, since phase 1 changes no behaviour.
