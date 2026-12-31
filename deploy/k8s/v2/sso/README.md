# ClusterPulse production sign-in

[ClusterPulse](https://clusterpulse.runai-cluster-integrant.duckdns.org) uses a dedicated
[Keycloak realm](https://clusterpulse-sso.runai-cluster-integrant.duckdns.org/realms/clusterpulse/.well-known/openid-configuration).
The two public names use the wildcard certificate already managed by the cluster's Traefik
certificate store. The previous HTTP bookmark redirects to the new sign-in page.
Do not enter a password on the old HTTP address.

## First access

1. Open the HTTPS dashboard and expand **Emergency administrator access**.
2. Use the existing administrator account configured by the `dashboard-v2-login` Secret.
3. In **Settings → Users → Add user**, assign an account and a temporary password,
   a role and any cluster grants. Deliver the temporary password privately.
4. In a separate browser session use **Continue with SSO** and complete the password
   change and profile. The initial realm has no human users. Development accounts
   and Run:ai identities are separate.

## Installation

These resources are for the downstream cluster. Install the identity service once,
before the first dashboard release that mounts its credentials. The namespace,
database, Secrets and redirect middleware are managed outside the CI deployment role.
Check that the named hosts resolve to Traefik, both present a trusted certificate,
and that the cluster has cert-manager and the two-replica Longhorn storage class.
Run from the repository root with the intended operator context.

```sh
kubectl --context downstream apply -f deploy/k8s/v2/sso/00-identity.yaml
kubectl --context downstream -n clusterpulse-auth wait --for=condition=Ready certificate/keycloak-server --timeout=120s
python3 deploy/k8s/v2/sso/bootstrap.py --context downstream
kubectl --context downstream apply -f deploy/k8s/v2/sso/01-keycloak.yaml
kubectl --context downstream -n clusterpulse-auth rollout status deployment/keycloak --timeout=10m
kubectl --context downstream apply -f deploy/k8s/v2/sso/02-redirect.yaml
```

Check the public discovery document and the issuer before releasing dashboard-v2.
The dashboard authenticates to the private service over HTTPS using the public CA
certificate in `dashboard-v2-identity-ca`. The public ingress routes only the ClusterPulse
realm and static assets. Keycloak uses a fixed public hostname and Traefik forwards the
original scheme. See [Keycloak hostname configuration](https://www.keycloak.org/server/hostname)
and [reverse proxy configuration](https://www.keycloak.org/server/reverseproxy).

## Operations

- The single Keycloak pod includes a local PostgreSQL server bound to loopback. Its
  database lives on the `keycloak-db` PVC. Pod restarts interrupt new SSO sessions
  and user management. Existing dashboard sessions are held by the dashboard process.
  Plan separate database backups and restoration tests. Volume replication alone
  does not provide point-in-time recovery.
- Preserve the database and `identity-db` Secret together. Client credentials in
  `clusterpulse-auth/keycloak-clients` and `runai-dashboard/dashboard-v2-sso`
  must match the two realm clients. The bootstrap script seeds missing resources on
  first install. Realm import skips an existing realm. Rotate credentials in Keycloak
  and both Secrets together and restart the dashboard to reload them.
- Monitor the public wildcard renewal. cert-manager renews the internal server
  certificate separately. Refresh the dashboard trust ConfigMap and restart
  dashboard-v2 when replacing the internal CA.
- For an identity outage use the emergency account over trusted HTTPS. For rollback
  keep the database and credentials intact. Restore the last working dashboard image,
  matching deployment settings and ingress together. An image-only rollback can
  leave the previous app unable to serve the new hostname.
