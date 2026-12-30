# Customer installation profiles

ClusterPulse reads one optional installation profile when the React API starts. The original dashboard is independent. Use **version 2** to register named Kubernetes clusters in one installation. Version 1 and installations without a file retain their previous routing. Restart the backend after changing a registry profile or its namespace file. Restarting ends existing dashboard sessions.

For EKS, AKS, GKE and OpenShift, and for monitoring stacks installed in other namespaces, see
[CLOUD_ENVIRONMENTS.md](CLOUD_ENVIRONMENTS.md).

## Run the existing AI Production installation locally

[ai-production.yaml](examples/ai-production.yaml) registers GPU workers (`downstream`, default) and Management (`upstream`). Both keep their existing kubeconfig contexts and Loki labels. The [site workload settings](examples/ai-production-workloads.json) list required namespaces and thresholds. Set an optional namespace to `true` to start checking it after installation. GPU telemetry, Run:ai, Overview alerts and rule management are scoped to GPU workers. Terminals remain enabled for both clusters. Review these permissions before reusing this profile elsewhere.

After [building React and installing the API dependencies](../frontend/README.md#start-locally), run these commands from the repository root. The profile contains the installation's HTTPS endpoint. The server prompts for any missing credentials and the dashboard password.

```sh
cd v2/backend
.venv/bin/python -m api --environment-config examples/ai-production.yaml --check-config
FRONTEND_DIST=../frontend/dist .venv/bin/python -m api \
  --environment-config examples/ai-production.yaml --bind-host 127.0.0.1 --port 8094
```

Sign in at [127.0.0.1:8094](http://127.0.0.1:8094/). Open **Overview → All clusters (2)** to compare inventories. Use **Active cluster** in the header to switch between the two clusters. The API reads the profile at startup. The [React release workflow](../../.github/workflows/dashboard-v2.yml) deploys these same two files in [dashboard-v2-profile](../../config/README.md). Keep both files together. Use a separate copy for a different customer.

## Add environments from Settings

The React dashboard needs a version 2 installation profile with at least one Kubernetes
cluster at startup. A signed-in administrator can add targets while the API is running.
The local administrator can register targets even when team sign-in is disabled.

1. Prepare one connection per target on the backend.
   - For Kubernetes, EKS, AKS, GKE or OpenShift, use an authorized kubeconfig context.
     Check that the dashboard process has the required cloud credential plugin and network
     access. The container copies mounted kubeconfig files at startup. Refresh the pod if
     you change those mounted credentials. The UI lists unused context names only.
   - For Slurm or bare metal, add a **dedicated** Prometheus source through **Tools → Data sources**.
     The source must be reachable from the dashboard and allowed by `DATASOURCE_HOSTS`.
     Everyone granted this target can query the entire source through PromQL. Use a separate
     tenant endpoint for each access boundary. Never attach a shared cross-customer source.
2. Open **Settings → Environments → Add environment**. Choose the infrastructure and
   platform, name the first cluster and select its connection. Review the generated IDs.
   To add another cluster under the same environment, choose **Add cluster** on its row.
3. Choose **Test connection**. Kubernetes requires permission to list nodes and pods
   across the cluster. The test also queries the configured Prometheus service and looks
   for a running DCGM exporter pod. Slurm requires current `slurm_jobs*`, `slurm_queue*`,
   `slurm_partition*`, `slurm_cpus*` or `slurm_nodes*` samples. Bare metal requires
   `node_uname_info`. Exporter views use up to 20 series per query and flag truncation.
4. Choose **Save registration**. The backend repeats validation before publishing the
   connection. The registering browser updates immediately. Other open browsers can reload.
   **Recheck** refreshes the capabilities of a saved registration after a monitoring change.
   A failed check leaves the last successful configuration in place.
5. Use the active cluster menu to view data. Global users have access to future targets.
   For new scoped team accounts, grant Read under **Settings → Users → Add user**.
   Registrations made here have monitoring access only. Terminals, rule changes, Loki
   streams and Run:ai settings remain controlled by the installation profile.

Each UI registration can be exported as YAML and imported into the form for review.
The import accepts one registration, separate from the startup profile. It references a
backend context name or a data source ID. Update that reference when moving installations.
Keep credentials out of registration files. Example for an existing EKS context

```yaml
site:
  id: aws-prod
  name: AWS Production
  location: AWS
id: eks-training
name: Training
platform: EKS
target: aws-prod-1
```

The single API process stores registrations by installation ID in `environments.sqlite3`
beside `DATASOURCES_FILE` (in `/data` in the container). Back up both files together.
Keep IDs and context names stable. The API checks for conflicts with the startup profile
when it restores the database. The startup YAML and workload JSON stay unchanged.
UI registrations use the installation-level Kubernetes monitoring endpoints and have
no required namespace checks. Use the startup profile for per-cluster endpoint overrides.

## Assign team access across environments

Use [hybrid.yaml](examples/hybrid.yaml) with [hybrid-workloads.json](examples/hybrid-workloads.json)
as an offline example of on-premises, AWS and Azure clusters in one registry. Each cluster
inherits the installation environment unless it has an explicit `environment` with an ID, display
name and optional location. Use the same name and location for all clusters in one environment.
The location is a display label. Actual access uses the configured kubeconfig context.
Keep all cluster IDs unique and never reuse an installation, environment and cluster ID combination
for a different target. Keycloak grants refer to that combination.

1. Copy both files and replace the example contexts with your own. Follow the
   [platform setup guide](CLOUD_ENVIRONMENTS.md) for credentials and monitoring endpoints.
2. From `v2/backend`, run `.venv/bin/python -m api --environment-config examples/hybrid.yaml --check-config`
   with the path to your copy. Start the [local team dashboard](README.md#local-team-access) with that profile.
3. In **Settings → Administration → Add user** select **Write**, then choose Write for GPU workers
   and Read for AWS Training. Leave other clusters at **No access**. The user can only select these two
   clusters. New targets are excluded until granted. Admin accounts have installation-wide access.

## Register three EKS clusters in one dashboard

Use [aws-prod.yaml](examples/aws-prod.yaml) and [aws-prod-workloads.json](examples/aws-prod-workloads.json) together. The example assumes an NVIDIA exporter on AI Production only. It does not assume a fixed number of pods or GPUs.

| Public ID | Label | Backend kubeconfig context | GPU telemetry |
| --- | --- | --- | --- |
| `eks-ai` | AI Production | `aws-prod-1` | DCGM |
| `eks-apps` | Applications | `aws-prod-2` | Disabled |
| `eks-infra` | Infrastructure | `aws-prod-3` | Disabled |

1. Prepare the [React build and API dependencies](../frontend/README.md#start-locally). From the repository root, copy both examples outside Git. Use a fresh directory so an existing customer file is never overwritten.

   ```sh
   site="$HOME/clusterpulse-customers/aws-prod"
   mkdir -p "$site"
   cp -n v2/backend/examples/aws-prod.yaml v2/backend/examples/aws-prod-workloads.json "$site/"
   export KUBECONFIG="$site/kubeconfig"
   ```

2. Use an existing authorized kubeconfig or create the three contexts with the AWS CLI. Substitute the actual EKS names and regions. The AWS CLI, an authorized identity, kubectl and network access to each EKS endpoint must be available to the local backend. The stock container does not bundle the AWS CLI required by AWS-generated exec credentials.

   ```sh
   aws eks update-kubeconfig --region REGION_1 --name EKS_NAME_1 --alias aws-prod-1 --kubeconfig "$KUBECONFIG"
   aws eks update-kubeconfig --region REGION_2 --name EKS_NAME_2 --alias aws-prod-2 --kubeconfig "$KUBECONFIG"
   aws eks update-kubeconfig --region REGION_3 --name EKS_NAME_3 --alias aws-prod-3 --kubeconfig "$KUBECONFIG"
   for context in aws-prod-1 aws-prod-2 aws-prod-3; do
     kubectl --context "$context" get nodes
     kubectl --context "$context" get pods -A -o name
   done
   ```

3. Set the YAML contexts to the exact names in the backend kubeconfig. Keep the public IDs stable and unique. Each cluster needs its own context. Use the public IDs as keys in the workload JSON. Edit the namespace selections to match the customer. Choose any registered ID as `defaultCluster`. Adding a fourth cluster only requires a new connection in the list and its namespace selection.

4. Start from a clean shell or clear old role overrides. Validate and launch from the same terminal after building the React frontend.

   ```sh
   unset KUBE_CONTEXT CONTROL_CONTEXT LOKI_CLUSTER CONTROL_LOKI_CLUSTER LOKI_CONTEXT
   unset WORKLOAD_CONFIG_PATH DASHBOARD_MODE GPU_PROVIDER AVAILABILITY_PROVIDER LOG_PREWARM_SECONDS
   (cd v2/frontend && npm run build)
   cd v2/backend
   .venv/bin/python -m api --environment-config "$site/aws-prod.yaml" --check-config
   FRONTEND_DIST=../frontend/dist .venv/bin/python -m api \
     --environment-config "$site/aws-prod.yaml" --datasources-file "$site/datasources.json" --port 8095
   ```

5. Open [the local dashboard](http://127.0.0.1:8095/) and sign in. Select a cluster in the top bar. **Overview → All clusters** requests each registered inventory on demand. Check the pod and allocatable GPU counts against Kubernetes. If a cluster fails, unavailable totals remain blank. Different samples can have different collection times. GPU resource units can differ from physical devices when partitioning or sharing is enabled.

## Version 2 routing and permissions

- The authenticated `GET /api/environments` returns only the installation ID, name, default cluster and a map of public IDs to labels. Login and session include this metadata. The existing single dashboard account can access every registered cluster. Configure one installation per customer with appropriate Kubernetes permissions.
- The default is used when the cluster parameter is omitted. Requests such as `/api/kubernetes?cluster=eks-apps` select the corresponding client. A private context name cannot be used as an alias. Unknown, blank and repeated HTTP query IDs are rejected. Provider caches belong to the installation and cluster. The backend has a bounded pool for background jobs.
- Version 2 omits `role`. Public IDs follow the version 1 naming rules below. Only Kubernetes is supported. Do not supply version 1 context or Loki stream overrides. For a mounted multi-context kubeconfig in the existing container entrypoint, set `UPSTREAM_KUBECONFIG` to the file path. Use context names that do not collide with the generated in-cluster context.
- Workload health uses the optional JSON file. Omitting it selects no namespaces and reports missing coverage. A reference to an unknown cluster ID fails validation. Selecting namespaces does not restrict access to Kubernetes resources.
- Use `gpu: dcgm` or `gpu: disabled` on individual clusters. Otherwise they inherit `integrations.gpu` (default disabled). The environment variable `GPU_PROVIDER` overrides all clusters. The existing DCGM reader expects `app=nvidia-dcgm-exporter` in `gpu-operator` and port 9400.
- Availability follows the selected cluster when enabled. Built-in PromQL sources use `cluster-<id>`. Explicit saved queries retain their own data source. Run:ai and Overview Alertmanager apply only to the default cluster. For Loki use one gateway context and one distinct stream label per cluster.
- Version 2 disables interactive terminals, pod shells and rule management by default. Top-level `allowTerminal` and `allowRuleChanges` set installation-wide defaults. An individual cluster's `allowRuleChanges` overrides the default for that cluster. Backend Kubernetes permissions and [local team roles](README.md#local-team-access) still apply. The setup wizard and runtime registration are future work.

## Version 1 examples

Run these offline checks from the repository root after installing the [development dependencies](../frontend/README.md#start-locally).

```sh
cd v2/backend
.venv/bin/python -m api --environment-config examples/kubernetes-only.yaml --check-config
.venv/bin/python -m api --environment-config examples/kubernetes-gpu.yaml --check-config
.venv/bin/python -m api --environment-config examples/environments.yaml --check-config
```

The check validates the file and its startup overrides before prompting for passwords or creating provider clients. It cannot verify cluster connectivity, service health or permissions.

| Starting file | Intended use | What to change |
| --- | --- | --- |
| [kubernetes-only.yaml](examples/kubernetes-only.yaml) | Single cluster without Run:ai, GPU, availability or Loki | Replace `lab-context` with the existing kubeconfig context. |
| [kubernetes-gpu.yaml](examples/kubernetes-gpu.yaml) | Single GPU cluster with DCGM and Prometheus availability, without Run:ai | Replace `gpu-context` with the existing kubeconfig context. |
| [environments.yaml](examples/environments.yaml) | Compute and management with Run:ai, DCGM, Prometheus availability and Loki | Set the site labels, contexts, stream labels and actual HTTPS Run:ai URL. The example uses a reserved invalid hostname. |

Keep customer files outside Git. For the two single-cluster examples, copy [kubernetes-workloads.json](examples/kubernetes-workloads.json) alongside the YAML file. Edit the namespace list to match your site. These examples monitor `default` and `kube-system`. Mount the containing directory when running in a container so both files are available.

To launch a local preview from `v2/backend` after building the frontend, run

```sh
FRONTEND_DIST=../frontend/dist .venv/bin/python -m api \
  --environment-config /path/to/environments.yaml --port 8094
```

For containers, mount the file read-only and set `ENVIRONMENT_CONFIG_PATH` to the mounted path. Existing context names must match the kubeconfig visible to the server. The in-cluster entrypoint creates the compute context using `KUBE_CONTEXT` or `downstream`. The management kubeconfig must contain the selected management context.

## Version 1 configuration reference

| Field | Rules |
| --- | --- |
| `version` | Required integer 1. |
| `environment.id`, `environment.name` | Required site ID and display name. Site and cluster IDs use lowercase letters, digits and internal hyphens or underscores, up to 63 characters. |
| `environment.location`, `environment.platform` | Optional location label. Only `kubernetes` is supported in version 1. |
| `clusters[]` | Each entry needs a unique `id`, a `role` and a kubeconfig `context`. Exactly one `compute` and at most one `management`. The display `name` defaults to the ID. |
| `defaultCluster` | Optional. When present, it must match the compute ID. |
| `integrations.runai` | Disabled by default. Supply `enabled: true` and `baseUrl` or set `RUNAI_BASE_URL`. Optional `projects` lists the project names to filter. |
| `integrations.gpu` | `disabled` by default or `dcgm` for device readings from compute. |
| `integrations.availability` | `disabled` by default or `prometheus` for the availability view. Other Prometheus consumers remain independent. |
| `integrations.alertmanager` | Set to `true` to load active alerts in Overview. Defaults to `false` in profiles. `ALERTMANAGER_URL` selects the service address when enabled. The alert rule editor is separate. |
| `integrations.lokiContext` | Optional gateway kubeconfig context. Set `lokiStream` on each cluster to its Loki label when enabling the gateway. Omit both gateway and stream settings to disable log queries. |
| `workloadConfig` | Optional path to the [namespace and threshold configuration](../../config/dashboard.json), relative to the YAML file. Defaults to the existing dashboard configuration. Supply a site-specific file to avoid using the bundled namespace list. |

Command-line options take precedence over environment variables, then profile values. Existing `--project` entries append to `RUNAI_PROJECTS`. Either replaces the YAML project list. `--no-runai` always disables Run:ai. Unset irrelevant context, gateway and provider overrides when moving between customers. An explicit control context requires a management entry.

The profile contains no passwords, tokens or kubeconfig contents. Use existing backend credentials through `RUNAI_CLIENT_ID`, `RUNAI_CLIENT_SECRET`, `DASHBOARD_USER` and `DASHBOARD_PASSWORD` or local prompts. Unknown fields, duplicate keys, YAML aliases and unsupported provider names fail startup. UI registrations probe for capabilities. Startup profiles use explicit settings.

## Compatibility and rollback

Without `--environment-config` or `ENVIRONMENT_CONFIG_PATH`, the existing two-context startup defaults, provider flags and session responses remain in effect. Removing the profile setting restores those defaults on restart. Reapply the previous site's environment variables when rolling back.

In version 1, the authenticated login and session responses include the profile ID, name, public cluster labels and Loki availability. Profile display names do not change API routing. The compute role uses `downstream`, and management uses `upstream`. The same keys still apply to the namespace JSON. An omitted management connection has no client, collector job or built-in PromQL source. Explicit requests for the missing target fail without querying compute.

For provider prerequisites and monitoring endpoint configuration, see [Cloud environments](CLOUD_ENVIRONMENTS.md).
