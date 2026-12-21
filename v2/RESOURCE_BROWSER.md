# Kubernetes resources

Open **Cluster → Kubernetes resources → Browse** in the React dashboard and select a cluster. The browser discovers
listable API collections, including custom resources. Choose a type to load its rows. The namespace selector applies immediately. If listing namespaces is restricted,
enter a namespace manually and choose **Apply**. Cluster-scoped
types ignore this filter. Switch to **Workload health** to check only configured namespaces in the same cluster.
Select a workload name to inspect it in **Browse**, or use the arrow to expand its pods.

The browser requests up to 500 objects per page through `/api/resources` and shows the
first results while it loads the remaining pages. **Show more resources** displays another
100 rows at a time. Search and sorting cover all loaded objects, including rows outside
the visible batch. If a page fails, use **Refresh resources** to restart the list.
Active lists refresh every 30 seconds. Returning to the same list within 10 seconds
reuses its cached results.
The server caches discovery for five minutes per cluster. Access follows the dashboard kubeconfig's list permissions.
The detail pane shows selected monitoring fields and conditions where available. A dash means
there is no recognized status. Collection responses omit raw manifests and annotations. Select a pod to inspect its details or open **Pod logs**.

## Inspecting Deployments and pods

Choose **Browse → Deployments** and select a Deployment. The **Pods** section follows
controller UIDs from the Deployment through its ReplicaSets to their pods, including
both revisions during a rollout. This requires list access to ReplicaSets and pods
in the namespace. Select a child pod to inspect it. Closing the dialog returns to
the selected Deployment.

Select a pod name in **Cluster → Pods** or choose **Expand** in the resource browser.
The inspector reads the current pod through `/api/pod-inspect`. **Details** shows
identity, labels, conditions, readiness, restarts and previous exits. **Spec** includes
scheduling, mounts, ports, probes, requests and limits. **Environment** searches
variable names and references per container. Literal values are masked, and references
to Secrets and ConfigMaps are never resolved.

**Metrics** shows the last 30 minutes of Prometheus CPU, working set memory and
network traffic for the pod name and namespace, starting no earlier than pod creation.
CPU and network rates use two-minute windows. Current per-container usage comes
from the Kubernetes Metrics API. Missing series and provider errors are shown separately.

## Reviewing Deployment and pod events

Choose **Browse → Deployments**, select a Deployment and open **Events**. The
`/api/deployment-events` endpoint checks the selected Deployment's UID before listing its
events. Use **Overview** to open a child pod and inspect that pod's events separately.

Select a pod in **Browse → Pods** and choose **Events** in the detail pane. You can also use **Events**
beside **Logs** in the **Cluster → Pods** table or switch from **Logs** to **Events** on an open pod.
The dashboard reads up to 20 recent Kubernetes events from the selected cluster and namespace through
`/api/pod-inspect?section=events`, filtered by pod UID. This requires permission to get the pod and list events in its namespace. Loki is not required.
Use **Warnings only** to filter the displayed events. The view refreshes every 30 seconds and on demand.

## Reviewing YAML

Select a row and choose **View YAML** in its details. The dialog shows a read-only snapshot
of the live Kubernetes object, including server defaults and status. **Refresh** rereads the
same object. Press **⌘F** or **Ctrl+F** inside the dialog to search the displayed YAML.
Search ignores case. **Enter** and **Shift+Enter** cycle through matches in either direction.
**Copy YAML** always copies the complete displayed text. The view requires Kubernetes `get`
permission for that object in addition to the collection's `list` permission.

The v2 backend omits annotations and managed fields. Secret and ConfigMap payloads show only
key names with masked values. Literal environment values, commands, arguments and HTTP headers
are also masked. Arbitrary fields in custom resources can still contain sensitive content.
Review the text before sharing it. This redacted snapshot is unsuitable for redeployment.

## Developing Kubernetes resources

Start in [KubernetesResources.tsx](frontend/src/kubernetes/KubernetesResources.tsx).
It owns the cluster picker and navigation between Browse and Workload health. Both
views use the same cluster, and switching clusters resets the selection and filters.

| Change | Where to work |
| --- | --- |
| Add a resource group or adjust filtering, sorting and selection | [resourceModel.ts](frontend/src/kubernetes/resourceModel.ts) and [its tests](frontend/tests/resourceModel.test.mjs) |
| Change discovery, pagination or the shared list cache | [resourceQueries.ts](frontend/src/kubernetes/resourceQueries.ts) |
| Change list layout, focus or namespace controls | [ResourceBrowser.tsx](frontend/src/kubernetes/ResourceBrowser.tsx) and [ResourceRows.tsx](frontend/src/kubernetes/ResourceRows.tsx) |
| Add an inspector for a resource kind | [ResourceDetails.tsx](frontend/src/kubernetes/ResourceDetails.tsx), using [DeploymentDetails.tsx](frontend/src/kubernetes/DeploymentDetails.tsx) as an example |
| Edit health filters, expanded rows or links back to Browse | [WorkloadHealthPanel.tsx](frontend/src/kubernetes/WorkloadHealthPanel.tsx) |
| Change a request parameter or error response | [routes/kubernetes.py](backend/api/routes/kubernetes.py) |
| Change fields returned by Kubernetes | [resources.py](backend/api/resources.py) and [pod_inspection.py](backend/api/pod_inspection.py) |
| Change the Kubernetes client or workload checks shared by both servers | [kubernetes.py](../dashboard_core/kubernetes.py) and [workload_health.py](../dashboard_core/workload_health.py) |

For example, to add a field to Deployment events, trace the request from
[ResourceEvents.tsx](frontend/src/kubernetes/ResourceEvents.tsx) through
`deployment_history` in the router to `deployment_events` in the provider.
The provider checks the Deployment identity and calls `resource_events`, which pods
also use. Update the response type and tests for both callers when changing a shared field.
Keep the cluster, namespace and UID in the query key so cached events stay with the right object.

### Local checks

Run these commands from the repository root with the backend virtual environment
activated and the frontend dependencies installed. The tests use fixtures and local
test servers. They do not require cluster credentials.

```sh
(cd v2/backend && python -m unittest discover -s tests)
(cd v2/frontend && npm run lint && node --test tests/*.test.mjs && npm run build)
```

When checking the app manually, restart FastAPI after route changes. If FastAPI serves
the React build from `FRONTEND_DIST`, rebuild the frontend after editing it. Check that
a workload opens the correct namespace in Browse, then return to Workload health and
confirm that the filters and expanded rows are still there.
