# Kubernetes resources

Open **Cluster → Kubernetes resources → Browse** in the React dashboard and select a cluster. The browser discovers
listable API collections, including custom resources. Choose a type to load its rows. The namespace selector applies immediately. If listing namespaces is restricted,
enter a namespace manually and choose **Apply**. Cluster-scoped
types ignore this filter. Switch to **Workload health** to check only configured namespaces in the same cluster.
Select a workload name to inspect it in **Browse**, or use the arrow to expand its pods.

The browser reads one collection at a time through `/api/resources`, follows Kubernetes
pagination and refreshes visible results every 30 seconds.
The server caches discovery for five minutes per cluster. Access follows the dashboard kubeconfig's list permissions.
The detail pane shows selected monitoring fields and conditions where available. A dash means
there is no recognized status. Collection responses omit raw manifests and annotations. Select a pod to open its existing details and logs.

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
