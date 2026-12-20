# Kubernetes resources

Open **Cluster → Kubernetes resources → Browse** in the React dashboard and select a cluster. The browser discovers
listable API collections, including custom resources. Choose a type to load its rows. The namespace selector applies immediately. If listing namespaces is restricted,
enter a namespace manually and choose **Apply**. Cluster-scoped
types ignore this filter. Switch to **Workload health** to check only configured namespaces in the same cluster.
Select a workload name to inspect it in **Browse**, or use the arrow to expand its pods.

The browser reads collections through `/api/resources`, follows Kubernetes
pagination and refreshes visible results every 30 seconds.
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

## Reviewing pod events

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
