# Monitored namespaces and thresholds

## React dashboard

The AI Production installation uses [ai-production.yaml](../v2/backend/examples/ai-production.yaml)
and [ai-production-workloads.json](../v2/backend/examples/ai-production-workloads.json).
The YAML registers clusters and integrations. The JSON controls workload health checks.
A namespace set to `false` is optional here and remains visible in Kubernetes resources.

The React workflow validates the pair, builds the `dashboard-v2-profile` ConfigMap and
deploys a new image on changes to either file on main. The pod requires both files at
`/config`. Startup fails if either file is missing or invalid. Credentials stay in the existing
Kubernetes Secrets. The previous deployment's `dashboard-v2-config` is left in place for rollback.

For a manual installation from the repository root, first validate the profile using the
[local instructions](../v2/backend/ENVIRONMENTS.md#run-the-existing-ai-production-installation-locally).
Then create the ConfigMap in the intended cluster before deploying the React manifest.

```sh
kubectl -n runai-dashboard create configmap dashboard-v2-profile \
  --from-file=v2/backend/examples/ai-production.yaml \
  --from-file=v2/backend/examples/ai-production-workloads.json \
  --dry-run=client -o yaml | kubectl -n runai-dashboard apply -f -
```

The API reads these files at startup. Restart the React deployment after a manual configuration
change. This ends active dashboard sessions.

## Original dashboard

`python3 app-v2.py` reads [dashboard.json](dashboard.json) automatically. The original
workflow deploys that file as `dashboard-config` at `/config/dashboard.json`. The React image
also bundles it for legacy startup without a profile. Changes to this shared file trigger both
image builds. Only the original production dashboard uses it for namespace checks.

The original dashboard reads edits after the file updates and the next refresh runs.
Invalid edits produce a warning and retain the last good settings. If no settings were ever
loaded, no namespaces are monitored.
