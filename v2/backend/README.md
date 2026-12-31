# React dashboard backend

[app.py](api/app.py) creates the FastAPI app, applies HTTP host and session checks,
registers the feature routers and serves the frontend. The static mount comes last
so it cannot intercept API or WebSocket requests.

[The CLI](api/__main__.py) reads the environment and creates the [process state](api/state.py).
FastAPI starts the optional [collector](api/collector.py) on startup and signals it to
stop on shutdown. Session checks, login, logout and collector status requests do
not wake an idle collector. Routes and collector jobs share the same client caches.

## Startup and refresh

- Password verification runs in a separate worker slot. The session check runs
  independently of blocking provider reads.
- Each successful read activates only its matching background job. Jobs expire
  independently after `COLLECTOR_IDLE_SECONDS` (default 900). The optional
  `LOG_PREWARM_SECONDS` setting warms the selected stream in version 2 and both configured streams in legacy mode.
  Check each job's `active` field in `/api/collector` to see what is running.
- Overview and Nodes request `/api/metrics?scope=cluster` to skip per-project
  history. The Run:ai monitor and Projects & quotas use the full report from
  `/api/metrics`, which honors the configured project filter. Both scopes
  share recent cluster telemetry.
- Only fingerprinted public assets use long-lived browser caching. HTML and
  API responses remain `no-store`.

## Route map

| Feature | Request handling | Data access and logic |
| --- | --- | --- |
| Registry metadata | `GET /api/environments` | [Cluster registry](api/environments/registry.py) |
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

## Production team access

The deployed React dashboard uses a [dedicated Keycloak realm](../../deploy/k8s/v2/sso/README.md).
The public HTTPS origins are configured with `DASHBOARD_PUBLIC_ORIGIN` and
`KEYCLOAK_PUBLIC_ORIGIN`. The private `KEYCLOAK_BACKEND_ORIGIN` and `KEYCLOAK_CA_FILE`
are used for server requests. Provision the separate realm and client Secrets before rollout.

## Local team access

Local Keycloak is optional for the React preview at `http://127.0.0.1:8094`.
It uses a dedicated development realm on port 8096. The production deployment and the
Run:ai identity provider are independent. Keep the existing local administrator login.

From `v2/backend`, install the current requirements and build the React frontend first.
With Docker running, start the local directory and API as follows.

```sh
.venv/bin/python local-keycloak/start.py
KEYCLOAK_SECRET_FILE="$PWD/data/keycloak-client" FRONTEND_DIST=../frontend/dist \
  .venv/bin/python -m api --bind-host 127.0.0.1 --port 8094 \
  --environment-config examples/ai-production.yaml
```

Expand **Emergency administrator access** and sign in as the local administrator. Open **Settings → Users → Add user**.
Enter a username and a temporary password of at least 12 characters. Choose a role.
With a registry profile, assign Read or Write on individual clusters under **Environment access**.
Select **Create user** and share the temporary password privately. Team members
choose **Continue with SSO**, change their password and complete their profile.
Admins can disable or re-enable other team members. Disabling ends active dashboard
sessions. The local administrator cannot be disabled from the UI.

| Role | Access |
| --- | --- |
| Read | Monitoring, inventory, logs and queries on assigned clusters |
| Write | Read access plus alert-rule changes on permitted clusters |
| Admin | All current and future clusters, user management, data sources and permitted terminals and pod shells |

For [mixed cloud and on-premises installations](ENVIRONMENTS.md#assign-team-access-across-environments),
select Write as the maximum role and choose Read on less privileged clusters. The API limits rule
changes to eligible clusters. Scoped accounts cannot access shared custom data sources or
installation-wide collector diagnostics. Existing accounts with global role groups retain their access.

The backend validates the authorization code flow with PKCE and signed identity tokens.
The separate directory client manages users in the dedicated realm. Each user must belong
to either one global role group or one or more scoped groups. The API enforces dashboard roles and uses
the configured Kubernetes connections. These roles do not create Kubernetes RoleBindings.

The Docker volume `clusterpulse-keycloak-data` persists the realm. Keep the ignored files
`data/keycloak-client` and `data/keycloak-directory` private and together with that installation.
The [realm template](local-keycloak/clusterpulse-realm.json) is imported on first startup.
Run `docker stop clusterpulse-local-keycloak` to stop the directory and rerun the start
script to resume. Omit `KEYCLOAK_SECRET_FILE` to use only the local administrator.

## Customer environments

For the current two-cluster dashboard, follow [Run the existing AI Production installation locally](ENVIRONMENTS.md#run-the-existing-ai-production-installation-locally).
Use the [installation profile guide](ENVIRONMENTS.md) for a [named cluster registry](examples/aws-prod.yaml), a single compute cluster
or a compute and management pair. Validate a profile with `--check-config` before
connecting. Existing installations can keep the current startup settings.

## Provider settings

Set these optional environment variables before starting the React backend.
Existing installations can keep their current settings. Restart the API after changes.

| Variable | Default | Alternative | Scope |
| --- | --- | --- | --- |
| `DASHBOARD_MODE` | `runai` | `kubernetes` | Kubernetes mode skips Run:ai credentials, metrics and workload inventory, just like `--no-runai`. Dashboard sign-in stays enabled. |
| `GPU_PROVIDER` | `dcgm` | `disabled` | Controls per-device inventory at `/api/gpu` on the downstream cluster. |
| `AVAILABILITY_PROVIDER` | `prometheus` | `disabled` | Controls `/api/availability` and its background jobs for both clusters. |

For a Kubernetes environment without Run:ai or GPU exporters, run this from
`v2/backend` with the virtual environment installed and kubeconfig set up.

```sh
DASHBOARD_MODE=kubernetes GPU_PROVIDER=disabled .venv/bin/python -m api
```

The [provider interfaces](api/providers.py) separate each read operation.
[State](api/state.py) selects the clients used by routes and collector jobs.
Use `provider_override` when injecting a complete alternative set before constructing
the jobs and routes. Missing capabilities return HTTP 503 and skip collection.
Successful partial reports retain their warnings and errors. Availability uses
the requested cluster exclusively. Pod inspection and resource browsing always
use Kubernetes. See the [contract tests](tests/test_providers.py).
