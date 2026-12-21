# Monitored namespaces and thresholds

`dashboard.json` is the one source of truth for the Kubernetes resources tab. Each cluster has its own
namespace list, and `true` or `false` turns a namespace on or off without removing it.

## Running locally

`python3 app-v2.py` reads `config/dashboard.json` automatically. Edits are picked up on the next refresh.

## Running in the cluster

Both dashboards mount `dashboard.json` at `/config`. Each GitHub Actions workflow updates its own
ConfigMap from the same file in Git. A change to `config/dashboard.json` on `main` triggers both workflows.

For a manual installation or update, select `dashboard-v2-config` for React or `dashboard-config`
for the original dashboard. The next deployment of that dashboard restores the version from Git.

```sh
configmap=dashboard-v2-config
kubectl -n runai-dashboard create configmap "$configmap" \
  --from-file=config/dashboard.json --dry-run=client -o yaml | kubectl -n runai-dashboard apply -f -
```

Kubernetes updates the mounted file within about a minute, and the app re-reads it on the next refresh,
so no restart is needed.

## If the file is missing or invalid

The tab shows a warning banner with the reason and keeps the last good configuration. A missing file
monitors nothing rather than falling back to a default namespace.
