# Monitored namespaces and thresholds

`dashboard.json` is the one source of truth for the Kubernetes resources tab. Each cluster has its own
namespace list, and `true` or `false` turns a namespace on or off without removing it.

## Running locally

`python3 app-v2.py` reads `config/dashboard.json` automatically. Edits are picked up on the next refresh.

## Running in the cluster

The file is loaded into a ConfigMap and mounted at `/config`. Create or update it with:

```sh
kubectl -n runai-dashboard delete configmap dashboard-config --ignore-not-found
kubectl -n runai-dashboard create configmap dashboard-config \
  --from-file=dashboard.json=config/dashboard.json
```

Kubernetes updates the mounted file within about a minute, and the app re-reads it on the next refresh,
so no restart is needed.

## If the file is missing or invalid

The tab shows a warning banner with the reason and keeps the last good configuration. A missing file
monitors nothing rather than falling back to a default namespace.
