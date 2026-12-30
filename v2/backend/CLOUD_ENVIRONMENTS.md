# Running ClusterPulse on EKS, AKS, GKE, OpenShift and on-prem

ClusterPulse reads clusters through `kubectl --context <name>`, so any cluster your kubeconfig can reach
works. Cloud authentication, RBAC and the location of your monitoring stack are the only things that differ.

Ready-to-edit profiles live in `examples/`: `eks.yaml`, `aks.yaml`, `gke.yaml`, `openshift.yaml`, each with a
matching `*-workloads.json`. Check any profile offline with:

    python -m api --check-config --environment-config examples/eks.yaml

## 1. Authentication per platform

The backend never holds cloud credentials itself; kubectl runs the exec plugin named in the kubeconfig.

| Platform | Kubeconfig command | Plugin the backend host or image needs |
| --- | --- | --- |
| EKS | `aws eks update-kubeconfig --name <cluster> --alias <context>` | `aws` CLI v2 and credentials (instance role, IRSA or env) |
| AKS | `az aks get-credentials -n <cluster> -g <group> --context <context>`, then `kubelogin convert-kubeconfig -l azurecli` (or `-l workloadidentity`) | `kubelogin` and `az` (or a workload identity) |
| GKE | `gcloud container clusters get-credentials <cluster> --region <r> --project <p>` | `gke-gcloud-auth-plugin` |
| OpenShift | `oc login` or a service-account token kubeconfig | none beyond kubectl |
| On-prem / k3s / RKE2 | the distribution's kubeconfig | none |

`Dockerfile.v2` bundles kubectl only. For a cloud, build a derived image that adds the plugin, for example:

    FROM clusterpulse-v2:latest
    USER root
    RUN pip install --no-cache-dir awscli   # or install kubelogin / gke-gcloud-auth-plugin
    USER 10001

Use the kubeconfig context names as the profile's `context` values.

## 2. Permissions

Grant the identity read access only. `deploy/k8s/02-clusterrole.yaml` lists what the dashboard needs. Features
that write (alert rules, terminal, pod shell) stay off unless the profile enables them (`allowRuleChanges`,
`allowTerminal`) and the signed-in role allows them. On EKS map the IAM role in `aws-auth` or an access entry;
on AKS use Azure RBAC for Kubernetes or a ClusterRoleBinding; on GKE grant `roles/container.viewer` plus the
bindings above.

## 3. Where the monitoring stack lives

Defaults assume kube-prometheus-stack in `monitoring`, loki-distributed in `logging` and the NVIDIA GPU
Operator in `gpu-operator`. If yours differs, add a `monitoring` block, globally or per cluster:

    monitoring:
      prometheus:   {namespace: observability, name: prometheus-operated, port: 9090}
      alertmanager: {namespace: observability, name: alertmanager-operated, port: 9093}
      loki:         {namespace: observability, name: loki-gateway, port: 80}
      dcgmNamespace: nvidia-gpu
      dcgmSelector: app.kubernetes.io/name=dcgm-exporter
      dcgmPort: 9400
      ruleNamespace: observability     # where managed PrometheusRule objects are created
      ruleRelease: prometheus          # the `release` label your Prometheus selects rules by

Every field is optional; a per-cluster `monitoring` block overrides the global one field by field. Use
`scheme: https` for a service that terminates TLS. Registered data sources still have to match
`DATASOURCE_HOSTS` (default `.monitoring.svc`), so set it when you move Prometheus to another namespace.
Set `ALERTMANAGER_URL` if Alertmanager is reachable at another in-cluster address.

## 4. Known limits

- Queries go through the Kubernetes API service proxy. A managed Prometheus that is not an in-cluster
  service (Amazon Managed Prometheus, Azure Monitor managed Prometheus, Google Managed Prometheus) is not
  reachable yet. Run a Prometheus or a Prometheus-compatible query frontend inside the cluster and point
  `monitoring.prometheus` at it.
- Managed control planes hide scheduler and etcd metrics, so those panels can be empty on EKS, AKS and GKE.
- OpenShift's built-in monitoring runs in `openshift-monitoring` behind authenticated routes; deploy
  kube-prometheus-stack or point `monitoring.prometheus` at an unauthenticated in-cluster service.
- None of these platforms has been exercised live from this repository; the profiles are validated offline and
  the endpoint wiring is covered by unit tests.
