# ClusterPulse

ClusterPulse monitors Kubernetes clusters and Run:ai GPU workloads. The two dashboards
share monitoring clients and deploy independently.

## Developer starting points

| Change | Code and review guide |
| --- | --- |
| React navigation or panels | [Frontend setup and feature map](v2/frontend/README.md) |
| API handlers, settings or background collection | [FastAPI route map](v2/backend/README.md) |
| Kubernetes browsing, pod inspection or events | [Resource browser guide](v2/RESOURCE_BROWSER.md) |
| Monitoring queries for both dashboards | [Shared providers](dashboard_core) use the Python standard library and have no HTTP framework dependency |
| Original dashboard | [app-v2.py](app-v2.py) serves [index.html](index.html) |
| Build and rollout | [Independent workflows](#cicd-github-actions) and [deployment manifests](deploy/k8s) |

After [installing the development dependencies](v2/frontend/README.md#start-locally),
run `./scripts/check.sh` from the repository root. This checks both servers, React
lint, frontend tests and the production build. It needs local loopback access for
API parity tests. It does not connect to the cluster or deploy anything.

## Running locally

### Original dashboard

```sh
python3 app-v2.py --help
```

Running `python3 app-v2.py` prompts for a Run:ai client ID and secret, then serves the dashboard
at `http://127.0.0.1:8088`. All CLI flags have an equivalent env var (e.g. `--kube-context` /
`KUBE_CONTEXT`, `--port` / `PORT`) — see `--help` for the full list. Setting both
`RUNAI_CLIENT_ID` and `RUNAI_CLIENT_SECRET` skips the interactive prompts.

### React dashboard

The v2 server (`python3 -m api`, run from `v2/backend`) also asks for a dashboard sign-in password
(at least 12 characters). Set `DASHBOARD_PASSWORD` (and optionally `DASHBOARD_USER`, default `admin`)
to skip the prompt. A container without a terminal requires the password setting.

To run the React dashboard locally with your kubeconfig and no Run:ai credentials,
use the following commands after installing the v2 dependencies. The dashboard still
prompts for its own sign-in password.

```sh
(cd v2/frontend && npm run build)
(cd v2/backend && FRONTEND_DIST=../frontend/dist .venv/bin/python -m api --no-runai --port 8093)
```

Open [the local preview](http://127.0.0.1:8093). This mode skips Run:ai queries and
background jobs. Kubernetes supplies node readiness, CPU and memory usage, pod counts,
and allocatable GPUs. Restart without `--no-runai` to enable Run:ai inventory and quotas.

## Running the original dashboard in Docker

```
docker build -t runai-dashboard .
docker run --rm -p 8088:8088 \
  -e RUNAI_CLIENT_ID=... -e RUNAI_CLIENT_SECRET=... \
  runai-dashboard
```

Without a mounted kubeconfig, the Run:ai panels work normally and the Kubernetes/Loki/storage
panels report their existing `errors` sections (same as running locally without kubectl access).

## Deploying the original dashboard to Kubernetes

The original dashboard is designed to run as a Deployment **inside the downstream (Run:ai/GPU) cluster**,
reached via `kubectl port-forward` (there's no auth layer in front of it, so it isn't meant to be
exposed on a public Ingress). It needs read access to two clusters:

- **downstream** (the cluster it runs in): granted via an in-cluster ServiceAccount, no kubeconfig
  needed.
- **upstream** (control-plane/logging cluster, hosts Prometheus + Loki): reached remotely, so it
  needs a kubeconfig delivered as a Secret.

Steps, using the manifests in `deploy/k8s/`:

1. Build and push the image: `docker build -t <registry>/runai-dashboard:latest . && docker push ...`,
   and set that image in `deploy/k8s/06-deployment.yaml`.
2. Apply the downstream-cluster manifests, in order:
   `kubectl apply -f deploy/k8s/00-namespace.yaml -f deploy/k8s/01-serviceaccount.yaml \
     -f deploy/k8s/02-clusterrole.yaml -f deploy/k8s/03-clusterrolebinding.yaml`
3. Copy `deploy/k8s/04-secret-runai.example.yaml` to `secret-runai.yaml`, fill in real Run:ai
   credentials, and `kubectl apply -f` it (this file is gitignored).
4. Hand `deploy/k8s/clusterrole-upstream.yaml` to whoever administers the upstream cluster — it's
   self-contained (namespace, ServiceAccount, RBAC) and documents how to mint a token from it.
   Build a kubeconfig from that token (context named `upstream`), copy
   `deploy/k8s/05-secret-upstream-kubeconfig.example.yaml` to `secret-upstream-kubeconfig.yaml`
   with that kubeconfig inside, and `kubectl apply -f` it in the downstream cluster.
5. Apply the rest: `kubectl apply -f deploy/k8s/06-deployment.yaml -f deploy/k8s/07-service.yaml`
6. Reach it: `kubectl -n runai-dashboard port-forward svc/runai-dashboard 8088:8088`

## CI/CD (GitHub Actions)

To deploy one dashboard manually, open **Actions**, select its workflow below, choose
**Run workflow**, and select `main`. Each dashboard has its own tests, image, and rollout queue.

| Workflow | App-specific changes that deploy on `main` | Docker Hub image | ConfigMap |
| --- | --- | --- | --- |
| [runai-dashboard](.github/workflows/runai-dashboard.yml) | `app-v2.py`, `index.html`, `Dockerfile`, manifests 06–08 | `aimocont2020/dashboard-runai` | `dashboard-config` |
| [dashboard-v2](.github/workflows/dashboard-v2.yml) | React frontend, FastAPI code or runtime dependencies, AI Production profile or workload settings, `Dockerfile.v2`, manifests 10–13 | `aimocont2020/dashboard-v2` | `dashboard-v2-profile` |

Both images use `dashboard_core/`, `entrypoint.sh`, `config/dashboard.json`, and the build context defined by
`.dockerignore`. Changing any of these on `main` starts both workflows independently. A pull request
to `main` runs the affected checks and image builds, including for changes to tests and workflow files.
Pull requests and manual runs on other branches do not publish images or deploy.

The workflows call [ci-cd.yml](.github/workflows/ci-cd.yml) to build one image tagged
`<UTC date>-<short commit>`. The deploy job runs a server-side dry run, applies the selected
ConfigMap, Service, Ingress and Deployment in the `runai-dashboard` namespace, then waits for that
Deployment. Only `dashboard-v2` applies the `dashboard-v2-data` volume claim.

When a rollout times out, compare the image and readiness of each pod in the
workflow's **Show deployment** step. The previous replica can remain ready while
the replacement is pending. Check scheduling events and available capacity before
restarting a serving pod.

Both workflows use the `production` environment and the existing repository secrets
`DOCKERHUB_USERNAME`, `DOCKERHUB_TOKEN`, and `K8S_KUBECONFIG` (plain or base64 kubeconfig for
`ci-deployer`). Configure reviewers on the environment if deployments need approval.
An administrator manages the namespace, RBAC, Secrets, `09-ci-deployer.yaml` and
`clusterrole-upstream.yaml` separately. The workflows do not prune cluster resources.

## dashboard-v2 (React + FastAPI)

For a walkthrough of the React components, API routes and local checks, see
[Developing Kubernetes resources](v2/RESOURCE_BROWSER.md#developing-kubernetes-resources).

### Overview lists

On **Overview**, select **GPU workloads** or **GPU nodes** to jump to the matching
list. The same section contains **Projects & quotas** and **All pods**.
Select a project's GPU workload count to filter by project, or a pod name to inspect it.

- GPU workloads include Run:ai jobs with a positive GPU request, including fractions,
  or a linked pod requesting a GPU. Each job counts once, regardless of pod count or phase.
- GPU nodes include hosts reporting GPUs through Kubernetes or Run:ai. The two counts
  are separate because Kubernetes reports allocatable capacity.
- Quota and allocation show the latest Run:ai sample when available. Values from the
  current Kubernetes project are marked **Kubernetes**. A dash indicates missing data.

### Deploying dashboard-v2

Runs next to the original `runai-dashboard` and reuses its ServiceAccount, RBAC and provider credentials.
Create the `dashboard-v2-login` Secret as described in [11-deployment.yaml](deploy/k8s/v2/11-deployment.yaml)
before the first deployment. For a manual installation outside GitHub Actions, also create
[`dashboard-v2-profile`](config/README.md) before applying the Deployment. The deployment uses
the same [AI Production profile](v2/backend/examples/ai-production.yaml) and namespace checks as the local preview.

```
docker buildx build --platform linux/amd64,linux/arm64 -f Dockerfile.v2 \
  -t aimocont2020/dashboard-v2:<tag> --push .
# set <tag> in deploy/k8s/v2/11-deployment.yaml, then:
kubectl apply -f deploy/k8s/v2/10-pvc.yaml -f deploy/k8s/v2/11-deployment.yaml -f deploy/k8s/v2/12-service.yaml
kubectl -n runai-dashboard port-forward svc/dashboard-v2 8088:8088   # send Host: dashboard-v2.runai-dashboard.svc:8088, or add your host to ALLOWED_HOSTS
```

Data sources are saved on a 1Gi volume at `/data`. Register addresses that resolve **inside the cluster**,
for example `http://kube-prometheus-stack-prometheus.monitoring.svc:9090`. `13-ingress.yaml` is optional and
should only be applied behind an IP allowlist or login, because anyone who can open the page can add a
data source.
