# Dashboad-app

Read-only Run:ai + Kubernetes monitoring dashboard. See `AGENTS.md` for architecture and routes.

## Running locally

```
python3 app-v2.py --help
```

Running `python3 app-v2.py` prompts for a Run:ai client ID and secret, then serves the dashboard
at `http://127.0.0.1:8088`. All CLI flags have an equivalent env var (e.g. `--kube-context` /
`KUBE_CONTEXT`, `--port` / `PORT`) — see `--help` for the full list. Setting both
`RUNAI_CLIENT_ID` and `RUNAI_CLIENT_SECRET` skips the interactive prompts.

The v2 server (`python3 -m api`, run from `v2/backend`) also asks for a dashboard sign-in password
(at least 12 characters). Set `DASHBOARD_PASSWORD` (and optionally `DASHBOARD_USER`, default `admin`)
to skip the prompt; in a container it is required, because there is no terminal to ask on.

## Running in Docker

```
docker build -t runai-dashboard .
docker run --rm -p 8088:8088 \
  -e RUNAI_CLIENT_ID=... -e RUNAI_CLIENT_SECRET=... \
  runai-dashboard
```

Without a mounted kubeconfig, the Run:ai panels work normally and the Kubernetes/Loki/storage
panels report their existing `errors` sections (same as running locally without kubectl access).

## Deploying to Kubernetes

The dashboard is designed to run as a Deployment **inside the downstream (Run:ai/GPU) cluster**,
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

`.github/workflows/ci-cd.yml` is the whole pipeline:

| Event | What runs |
| --- | --- |
| Pull request to `main` | Backend tests, frontend lint and build, and a build of both images. Nothing is pushed or deployed. |
| Push or merge to `main` | The same checks, then both images are pushed to Docker Hub and both Deployments are rolled out. |
| Manual run (Actions tab) | Same as a push to `main`. |

Images are tagged `<UTC date>-<short commit>`. Setup, once, in the repo settings:

- Secrets: `DOCKERHUB_USERNAME`, `DOCKERHUB_TOKEN`, and `K8S_KUBECONFIG` (kubeconfig of the `ci-deployer`
  ServiceAccount from `deploy/k8s/09-ci-deployer.yaml`, plain or base64).
- Environment `production`: add required reviewers if a person should approve each deploy.
- Branch protection on `main`: require the `Backend tests`, `Frontend lint and build` and image build checks
  before merging.

On every deploy CI applies, in the `runai-dashboard` namespace: both Deployments (with the image tag built in
that run), both Services, both Ingresses, the dashboard-v2 volume claim, and the `dashboard-config` ConfigMap
(created from `config/dashboard.json`). It dry-runs everything against the API server first, so an invalid
manifest fails before the cluster changes. The tag written in the Deployment files (`:latest`, `20261207`) is
only a placeholder, CI replaces it.

CI does **not** apply these, on purpose; apply them by hand with an admin kubeconfig: the namespace and
cluster-wide RBAC (`00`-`03`), the Secrets (`04`, `05`), `09-ci-deployer.yaml` (the pipeline's own
permissions), and `clusterrole-upstream.yaml`. Resources removed from the repo are not deleted from the cluster.
After changing `09-ci-deployer.yaml`, apply it once by hand: `kubectl apply -f deploy/k8s/09-ci-deployer.yaml`.

## dashboard-v2 (React + FastAPI)

Runs next to the original `runai-dashboard` and reuses its ServiceAccount, RBAC and Secrets. It adds the
**PromQL query** and **Data sources** tabs. Its image is built and deployed by the CI/CD workflow above.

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
