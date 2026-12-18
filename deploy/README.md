# Deploying Cairn

Each commit on `main` that passes the `ci` workflow is built and deployed. Today
the target is the OpenShift Developer Sandbox, for quick prototyping. The
final target is not chosen yet, so the target is a setting, not code in the
pipeline.

## How it works

1. GitHub runs `.github/workflows/deploy.yml` (a copy of
   [cd/github-workflow.yml](cd/github-workflow.yml)) after the `ci`
   workflow succeeds on `main`. You can also start it by hand ("Run workflow").
2. The workflow only calls [cd/deploy](cd/deploy). It reads
   `CAIRN_DEPLOY_TARGET` and runs `targets/<target>/deploy`.
3. The `openshift` target:
   - builds the API image ([Dockerfile](Dockerfile)) on the runner, tagged
     with the commit, and pushes it to the cluster's own image registry;
   - without `CAIRN_DATABASE_SECRET`, also runs a throwaway
     PostgreSQL 18 (chart [cairn-dev-postgres](helm/cairn-dev-postgres/), dev
     only, data on a 1 GiB volume). It runs the Red Hat hardened image
     `hi/postgresql:18` unchanged, pinned by digest in
     [targets/openshift/deploy](targets/openshift/deploy) and copied to the
     cluster's registry. A small start script in a ConfigMap does the first
     start (cluster, user, database). So a deploy restarts PostgreSQL only
     when the pin, the script or the chart changes;
   - deploys a Keycloak with the `cairn` realm and its own throwaway
     PostgreSQL, and waits for it (see
     [Sign-in on the sandbox](#sign-in-on-the-sandbox)). Cairn then runs
     with sign-in on;
   - installs the [Helm chart](helm/cairn/): a migration Job runs
     `python -m cairn.migrate` first, then the API rolls out; if it does not
     become ready, Helm rolls back to the last good release. The image also
     holds the web UI, served at `/ui/` (`/` redirects there);
   - runs one job worker (`python -m cairn.jobs.worker`, Deployment
     `<release>-worker`) for background jobs and schedules. It is on by
     default (`worker.enabled`, `worker.replicas`): without it no schedule
     runs. More replicas are safe, they share the work;
   - with the throwaway PostgreSQL (or `CAIRN_DEMO_DATA=true`), a Job loads a
     fictional estate (`demo-...` names) after the migrations, with sync
     runs, CVE feeds, SBOMs and saved searches, so that every screen has
     data ([what to try](../docs/demo-data.md)). It is off by default in the
     chart (`demoData.enabled`) and safe to run again;
   - calls `/readyz` through the Route, checks that a token of the
     `cairn-importer` client opens the API, and writes the URLs in the run
     summary.

Base images come from the Red Hat registry. When it refuses an anonymous
pull, the script retries with a growing pause (10 s, 20 s, 40 s, 80 s). You
can also give it credentials (see below). The cluster pulls nothing from the
internet: it only pulls from its own registry.

## Setup for the OpenShift Developer Sandbox

You do this once. You need `oc` and `gh` on your computer.

1. Log in. In the web console, open your user menu, then **Copy login
   command**, and run it. Then:

   ```sh
   oc project anael-l-dev
   ```

2. Create the deploy account and give its token and the settings to GitHub,
   in one command. The token goes straight from `oc` to `gh`, it is never
   shown:

   ```sh
   deploy/targets/openshift/setup codanael/cairn
   ```

   The script creates the `cairn-deployer` service account with the `edit`
   and `system:image-builder` roles, a token that does not expire, the
   `OPENSHIFT_TOKEN` secret and the `OPENSHIFT_SERVER`,
   `OPENSHIFT_NAMESPACE` and `CAIRN_DEPLOY_TARGET` variables. It is safe to
   run again.

3. The workflow file is already installed (`.github/workflows/deploy.yml`).
   On a new repository, copy `deploy/cd/github-workflow.yml` there in a pull
   request.

Optional: if anonymous pulls from the Red Hat registry fail too often, create
a registry service account at <https://access.redhat.com/terms-based-registry/>
and set `REDHAT_REGISTRY_USER` and `REDHAT_REGISTRY_TOKEN` as repository
secrets:

```sh
gh secret set REDHAT_REGISTRY_USER --repo codanael/cairn
gh secret set REDHAT_REGISTRY_TOKEN --repo codanael/cairn
```

(`gh` asks for each value; paste it, it is not shown.) Keycloak does not need
them: it comes from `quay.io`, which needs no login.

## Settings

| Name | Kind | Meaning |
| --- | --- | --- |
| `CAIRN_DEPLOY_TARGET` | variable | Target directory under `targets/`. Empty: no deploy. |
| `OPENSHIFT_SERVER` | variable | API URL of the cluster. |
| `OPENSHIFT_NAMESPACE` | variable | Namespace (project) to deploy to. |
| `OPENSHIFT_TOKEN` | secret | Token with `edit` and `system:image-builder` in that namespace. |
| `OPENSHIFT_REGISTRY` | variable | Registry host for pushes. Default: `default-route-openshift-image-registry.apps.<cluster>`. |
| `CAIRN_DATABASE_SECRET` | variable | Secret with key `database-url` for a real PostgreSQL. Empty: throwaway PostgreSQL. |
| `REDHAT_REGISTRY_USER`, `REDHAT_REGISTRY_TOKEN` | secrets | Optional login to the Red Hat registry. |

Only for a deploy by hand (the workflow does not pass them):

| Name | Meaning |
| --- | --- |
| `CAIRN_SIGN_IN` | `on` (default): deploy Keycloak, Cairn with sign-in. `off`: no Keycloak, no sign-in. |
| `CAIRN_APPS_DOMAIN` | Domain of the Routes. Default: from `OPENSHIFT_REGISTRY`, else `apps.<cluster>`. |
| `CAIRN_OIDC_ISSUER` | Realm URL of an existing Keycloak, e.g. `https://sso.example.org/realms/cairn`. Set: no Keycloak is deployed. See [Existing Keycloak](#existing-keycloak). |
| `CAIRN_OIDC_AUDIENCE` | Required with the issuer: the client id that tokens name in `aud`. |
| `CAIRN_OIDC_CLIENT_ID` | The public client of the web UI, if it is not the audience. |
| `CAIRN_OIDC_CA_CONFIGMAP` | A ConfigMap (key `ca-bundle.crt`) with the authorities of the issuer's certificate. |
| `CAIRN_KEYCLOAK_SOURCE` | Another Keycloak image to copy to the cluster, pinned by digest (`<image>@sha256:<digest>`, linux/amd64; default: the pinned upstream Keycloak from `quay.io`). |

## Webhooks

Webhooks ([ADR 0071](../docs/adr/0071-webhooks-signed-allow-list-of-hosts-at-least-once.md))
send events to addresses outside Cairn. They are **off** until you allow
hosts. Set these values of the chart `cairn`:

| Value | Variable | Meaning |
| --- | --- | --- |
| `webhooks.allowedHosts` | `CAIRN_WEBHOOK_ALLOWED_HOSTS` | Host names, suffixes (`.corp.example`) and networks (CIDR), separated by commas. Empty: webhooks are off. |
| `webhooks.deniedNets` | `CAIRN_WEBHOOK_DENIED_NETS` | Networks never called, also when allowed. |
| `webhooks.allowedPorts` | `CAIRN_WEBHOOK_ALLOWED_PORTS` | Ports a webhook may use. Empty: 443 and 8443. |
| `webhooks.publicUrl` | `CAIRN_PUBLIC_URL` | The address of Cairn, for the links in each event. |
| `webhooks.secretName` | `CAIRN_SECRETS_DIR` | A Secret mounted in the worker at `/var/run/secrets/cairn`: one key per webhook secret. |
| `webhooks.caBundle.configMap` | `CAIRN_CA_BUNDLE` | A ConfigMap with more certificate authorities (PEM), mounted in the worker. |

**Put the service network and the pod network of the cluster in
`webhooks.deniedNets`** (on OpenShift often `172.30.0.0/16` and
`10.128.0.0/14`): Cairn cannot know them, and an address inside them reaches
the services of the cluster. Loopback, link-local (`169.254.169.254`),
multicast and the host of the database are always refused.

**Only the worker sends.** With a NetworkPolicy, allow egress to the
receivers from the pods `app.kubernetes.io/name: cairn-worker` only, never
from the API. The API reads the allow list too, to refuse an address on
save, but it never calls it.

A webhook secret is `whsec_` followed by the base64 of 24 to 64 random
bytes (the Standard Webhooks format), for example
`printf 'whsec_%s' "$(head -c 32 /dev/urandom | base64)"`. Add it as a key
of the Secret, and give that key as the secret name of the webhook. Cairn
never stores a secret in its database.

## Email

Email ([ADR 0074](../docs/adr/0074-email-plain-text-one-mail-per-person-and-pass.md))
sends the notifications of Cairn as plain-text mails, at most one per
person and pass of the worker. It is **off** until you set a mail server.
Set these values of the chart `cairn`:

| Value | Variable | Meaning |
| --- | --- | --- |
| `email.host` | `CAIRN_SMTP_HOST` | The SMTP server. Empty: email is off, nothing is queued. |
| `email.port` | `CAIRN_SMTP_PORT` | Default 587. |
| `email.tls` | `CAIRN_SMTP_TLS` | `starttls` (default) or `tls`. `none` only for a server on the same machine. |
| `email.from` | `CAIRN_SMTP_FROM` | The sender address, required with a host. |
| `email.user` | `CAIRN_SMTP_USER` | A user name to sign in to the server. Empty: no sign-in. |
| `email.passwordSecret.name` | `CAIRN_SECRET_SMTP_PASSWORD` | A Secret whose key `email.passwordSecret.key` holds the password, given to the worker only. |

The certificate of the server is always checked, with the authorities of
the system and the ConfigMap of `webhooks.caBundle`. The links in a mail
start with `webhooks.publicUrl` (`CAIRN_PUBLIC_URL`); without it a mail has
no link. A person chooses their mails and their language (English or
French) on the page "Notification settings"; an administrator sees there
what is set up and can send a test mail to themselves. Only the worker
sends: allow egress to the SMTP server from the pods
`app.kubernetes.io/name: cairn-worker`.

A wrong setting does not stop the worker or fail the job `notify.pump`: each
mail records it and is tried again (1 min, 5 min, ... up to 24 h), so a
fix within a day lets the waiting mails go. To check a setting, send the
test mail from the page "Notification settings", then look at the worker
log: a warning "email not sent" gives `error_code` and `smtp_code` (never
the address, never the password). The same codes are in `last_error` and
`last_status` of `notify.delivery` (`channel = 'email'`).

| `error_code` | What to fix |
| --- | --- |
| `tls` | The certificate of the server (authority in `webhooks.caBundle`, host name), or `email.tls` (`starttls` on port 587, `tls` on port 465). |
| `starttls_missing` | The server offers no STARTTLS: use `email.tls: tls`, or another port. |
| `auth_missing` | `email.user` is set but the server offers no sign-in. |
| `auth_not_ascii` | The user or the password has a sign that is not ASCII: the standard library sends them in ASCII only. |
| `secret_missing` | The Secret of `email.passwordSecret` is not given to the worker. |
| `smtputf8_missing` | `email.from` is not ASCII and the server does not take it. |
| `smtp_refused` and `smtp_code` 535 | A wrong user or password (failed at once, as every 5xx answer). |
| `connect`, `dns`, `timeout`, `io` | The server cannot be reached (egress, host, port), or it is too slow (30 seconds for one mail). |
| `bad_address` | The address of the person is not a plain ASCII address: fix it on the person (failed at once). |

## Operating guide

[docs/operations.md](../docs/operations.md) covers the external PostgreSQL, every setting, upgrade and
rollback, backup and restore, and retention.

## Monitoring

Cairn sends traces, metrics and logs to an OTLP collector when you set
`otlpEndpoint`. [docs/monitoring.md](../docs/monitoring.md) lists every
metric and suggests alerts.

## Network policy

The chart can limit the network of the Cairn pods with Kubernetes
NetworkPolicies. It is **off** (`networkPolicy.enabled: false`), so an
upgrade cuts nothing. A policy with a mistake cuts production: when you turn
it on, an incomplete setting stops the render with a message that names the
missing value. The cluster needs a network plugin that enforces policies
(OpenShift does).

When it is on, the pods of the release (API, worker, migration Job, demo Job)
may open only the connections below. Only the API accepts connections: the
worker, the migration Job and the demo Job accept none. Everything else is
closed, also between the pods of Cairn. The rules for the collector, the mail
server and the receivers open only when `otlpEndpoint`, `email.host` or
`webhooks.allowedHosts` is set. Every `to` and
`from` is a list of Kubernetes peers (`namespaceSelector`, `podSelector` or
`ipBlock`).

| Value | Required | Opens | Pods |
| --- | --- | --- | --- |
| `networkPolicy.ingress.from` | always | Calls to the API on port 8080, from these peers. | API |
| `networkPolicy.egress.dns.to` | always | DNS, ports 53 and 5353, UDP and TCP. | all |
| `networkPolicy.egress.database.to`, `.port` | always | PostgreSQL (port 5432). | all |
| `networkPolicy.egress.otlp.to`, `.port` | with `otlpEndpoint` | The collector (port 4318). | all |
| `networkPolicy.egress.oidc.to`, `.port` | with `auth.mode: oidc` | The issuer, to read its keys (port 443). | API |
| `networkPolicy.egress.smtp.to` | with `email.host` | The mail server, on port `email.port`. | worker |
| `networkPolicy.egress.webhooks.to` | with `webhooks.allowedHosts` | The receivers, on `webhooks.allowedPorts` (443 and 8443 if empty). | worker |
| `networkPolicy.egress.sources.to`, `.ports` | no | The sources: vCenter, OpenShift, LDAP, the CVE feeds. With `to`, `ports` is required. | worker |

Things to know before you turn it on:

- The peers must match the real destinations. A DNS name is not a peer: give
  the namespace or the pod of a service, or the `ipBlock` of an outside server.
  Set `webhooks.deniedNets` too ([Webhooks](#webhooks)): the policy opens
  addresses by network, Cairn still refuses the ones you denied.
- Nothing in the chart calls the API from inside the namespace except the
  router. If another pod must call it (a monitor, a script), add its peer to
  `networkPolicy.ingress.from`.
- On OpenShift, the router is the peer
  `namespaceSelector: {matchLabels: {policy-group.network.openshift.io/ingress: ""}}`,
  and DNS is `namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: openshift-dns}}`.
  PostgreSQL in the same namespace is a `podSelector` of its labels.
- The ports must match the real URLs: the port of `otlpEndpoint`, of
  `auth.issuer` (443 for https if the URL gives none), of the database in the
  Secret `database`, and `email.port`.
- The policy does not open ClamAV. The API scans uploads (`CAIRN_CLAMD_ADDRESS`,
  which the chart cannot set); if you use it, add your own egress policy for
  the API pods.
- The probes of the kubelet are not cut by these policies.
- To undo: set `networkPolicy.enabled: false` and upgrade. The policies are
  deleted. **Careful:** the migration Job is a `pre-upgrade` hook, so it runs
  under the old policy. With a wrong DNS or database peer, or after the
  database moved, it cannot connect and the upgrade never ends. Delete the
  policy first: `kubectl delete networkpolicy <release>-egress -n <namespace>`
  (and `<release>-egress-api`, `<release>-egress-worker` if you want), then
  upgrade.
- When the database moves, fix `networkPolicy.egress.database.to` the same way:
  the migration Job still runs under the old policy, so delete
  `<release>-egress` first, then upgrade with the new peer.
- Try it first on a test namespace, with `helm template` to see the policies,
  then check that a sync, a mail and a webhook still work.

Example for OpenShift with sign-in and a collector:

```yaml
networkPolicy:
  enabled: true
  ingress:
    from:
      - namespaceSelector: {matchLabels: {policy-group.network.openshift.io/ingress: ""}}
  egress:
    dns:
      to:
        - namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: openshift-dns}}
    database:
      to: [{ipBlock: {cidr: 10.20.0.15/32}}]
    otlp:
      to: [{namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: monitoring}}}]
    oidc:
      to: [{ipBlock: {cidr: 10.20.1.0/24}}]
```

## Sign-in

The API reads `CAIRN_AUTH_MODE` and does not start without it
([ADR 0011](../docs/adr/0011-bearer-token-checks.md)). The chart sets it from
`auth.mode`, which has no default: an install that does not choose fails
with "auth.mode is required".

- `open`: no sign-in. Anyone who reaches the API can read and change
  everything, and the API logs a warning at start. The OpenShift deploy
  script passes it only with `CAIRN_SIGN_IN=off`.
- `oidc`: the API checks Keycloak bearer tokens. Set `auth.issuer` (the realm
  URL, e.g. `https://sso.example.org/realms/cairn`), `auth.audience` (the
  client id that tokens must name in `aud`, or in `azp`) and, if the web UI
  uses another client, `auth.clientId`. If the certificate of the issuer
  comes from an internal authority, set `auth.caBundle.configMap` (see
  below).

`auth.caBundle.configMap` names a ConfigMap, in the namespace of the release,
with the authorities in PEM under the key `auth.caBundle.key` (default
`ca-bundle.crt`). The chart mounts it in the API pod only and sets
`SSL_CERT_FILE` to it. The certificate is always checked. That file replaces
the system authorities of the API: the bundle must also hold any public
authority the API needs. It is off by default. The webhook bundle
`webhooks.caBundle` is for the worker and does not reach the API.

## Existing Keycloak

With `CAIRN_OIDC_ISSUER` set, the OpenShift deploy script uses a Keycloak that
already exists. It deploys no Keycloak and no Keycloak database, copies no
Keycloak image, and never deletes a Keycloak release. Every value comes from
you; nothing is guessed. The values are for a deploy by hand, like
`CAIRN_SIGN_IN`.

```sh
export CAIRN_OIDC_ISSUER=https://sso.example.org/realms/cairn
export CAIRN_OIDC_AUDIENCE=cairn-api
export CAIRN_OIDC_CLIENT_ID=cairn-ui        # only if the web client differs from the audience
export CAIRN_OIDC_CA_CONFIGMAP=sso-ca       # only for an internal authority
```

The script stops, before any build or deploy, with a message that names the
setting when the audience is missing, when an `CAIRN_OIDC_*` value has no
issuer, when the issuer is not an `https` URL of a realm (no final slash, no
user name or password, no query), when the audience, client id or ConfigMap
name holds a character outside letters, digits and `. _ : / -` (a ConfigMap
name: lower case, digits, `-` and `.`), or when `CAIRN_SIGN_IN=off` or
`CAIRN_KEYCLOAK_SOURCE` is also set. The four values reach Helm as literals,
so a comma or a dot in them cannot add a setting.

The deploy machine must reach the issuer: the script reads
`<issuer>/.well-known/openid-configuration` and checks that it names exactly
this issuer. For an internal authority, point curl at it, for example
`CURL_CA_BUNDLE=/path/ca.pem`. TLS is always checked.

The script prints the three addresses to register in Keycloak (redirect URI,
post logout URI, web origin). The Route host is `cairn-<namespace>.<apps
domain>`. The apps domain comes from `CAIRN_APPS_DOMAIN`, or from the registry
host. Set `CAIRN_APPS_DOMAIN` so that an upgrade never changes the host. With
no apps domain known, OpenShift picks the host and the script prints the real
one after the deploy.

After the deploy it checks that `/config` reports the issuer and that a
request without a token is refused. It then sends a well-formed token with an
unknown key id and the right issuer. The API answers 401 when it could read the
keys of the issuer, and 503 when it could not; the deploy then fails and names
the likely causes: the authorities (`CAIRN_OIDC_CA_CONFIGMAP`), the network
policy, the address. The API reads the keys at most once every 30 seconds, so
the script may wait. It cannot check a real token, the roles or the audience
mapper, because it has no client of your Keycloak. Test a sign-in yourself.

After a change of the CA ConfigMap, restart the API, which reads it at start:

```sh
oc rollout restart deployment/<release>-api
```

Create the ConfigMap with the authorities (the key is `ca-bundle.crt`):

```sh
oc create configmap sso-ca --from-file=ca-bundle.crt=<file>
```

### Switching a release that already runs

A release deployed with its own Keycloak, redeployed without `CAIRN_OIDC_*`,
would be pointed back at its own Keycloak. The reverse is also a trap. So the
script reads the issuer of the deployed release and stops when it differs from
the one it would deploy. To go back to the own Keycloak on purpose, set
`CAIRN_OIDC_SWITCH_TO_OWN_KEYCLOAK=true`. The normal first deploy and the
default path are not changed.

When you move from the own Keycloak to an existing one:

- People are linked to their account by the `sub` of the token
  (`keycloak_subject` of the person). A new Keycloak gives new `sub` values,
  so nobody is linked any more. An administrator sets the new subject with
  `PATCH /people/{id}` and `keycloak_subject`. Only an administrator can change
  it.
- The old Keycloak keeps running, with its demo users. Remove it once you have
  signed in with the new one:

```sh
helm uninstall cairn-keycloak cairn-keycloak-db --namespace <namespace>
oc delete pvc,secret -l app.kubernetes.io/instance=cairn-keycloak-db
oc delete secret -l app.kubernetes.io/instance=cairn-keycloak
```

Roles are not mapped in Cairn. The API reads the realm roles of the token,
and the client roles of the audience client and of the web client. It keeps
only the seven names below. Company groups are mapped to these roles inside
Keycloak.

Checklist for the Keycloak administrator (the model is
[cairn-realm.json](helm/cairn-keycloak/files/cairn-realm.json)):

1. The web client (`cairn-ui` in the model): public, no secret, standard flow
   on, implicit and direct access grants off, PKCE method `S256`. Valid
   redirect URI: `<cairn url>/ui/signed-in`. Post logout redirect URI:
   `<cairn url>/ui/signed-out`. Web origin: `<cairn url>`. `<cairn url>` is
   the address of the Cairn Route, with no final slash.
2. The audience (`cairn-api` in the model). Add an "Audience" mapper to the web
   client and to every machine client: included custom audience = the value of
   `CAIRN_OIDC_AUDIENCE`, add to access token on, add to ID token off. The API
   refuses an access token that does not name this audience in `aud` or `azp`.
3. One machine client per script or connector (`cairn-importer` in the model):
   confidential, service account on, standard flow off, direct access grants
   off, the same audience mapper, and the role `importer` on its service
   account. Keep its secret out of Cairn and out of Git.
4. The realm roles: `product-owner`, `operator`, `risk-manager`, `rssi`,
   `it-manager`, `admin`, `importer`. Client roles of the audience client or of
   the web client work too.
5. Map each company group to a role: in the admin console, open the group,
   "Role mapping", assign the realm role. Users in the group get the role in
   `realm_access.roles` of their token. A user with none of the seven roles
   can sign in, but the API refuses their data calls (403).
6. Access tokens are signed with RS256. The client scopes `basic` (gives
   `sub`), `profile` and `roles` stay as default scopes, and the roles are in
   the token: use full scope allowed, or a scope mapping for each role.
7. The authorization, token and keys endpoints are on the origin of the issuer
   (same scheme, host and port).
8. Check with a test user: the access token has the right `iss` (exactly the
   issuer you set), `aud` and role.

## Sign-in on the sandbox

The sandbox has no company Keycloak, so the deploy runs its own
([ADR 0016](../docs/adr/0016-keycloak-on-the-sandbox.md)), for prototyping
only:

- Keycloak: the upstream image `quay.io/keycloak/keycloak` (version 26.8.3,
  pinned by the digest of its linux/amd64 image; waits for the owner's
  approval, see the ADR), copied to the cluster as
  `cairn-keycloak:<version>-<first 8 characters of the digest>`, chart
  [helm/cairn-keycloak](helm/cairn-keycloak/), release `cairn-keycloak`, at
  `https://cairn-keycloak-<namespace>.<apps domain>`. Its data is in a
  second throwaway PostgreSQL, release `cairn-keycloak-db`.
- Realm `cairn`, imported at the first start from
  [cairn-realm.json](helm/cairn-keycloak/files/cairn-realm.json): the seven
  roles, the web UI client `cairn-ui`, the import client `cairn-importer`
  (client credentials, role `importer`), and one demo user per role.
- Cairn runs with `auth.mode=oidc`, issuer
  `https://cairn-keycloak-<namespace>.<apps domain>/realms/cairn`, audience
  `cairn-api`, web UI client `cairn-ui`.

All passwords and secrets are made at the first deploy, kept in OpenShift
Secrets, and never printed. Read them with `oc` (logged in, in the project):

```sh
# Demo users, one per role: demo-admin, demo-po (product-owner), demo-ops (operator),
# demo-risk (risk-manager), demo-rssi, demo-it (it-manager), demo-importer.
oc extract secret/cairn-keycloak-demo-users --to=-

# Admin console: https://cairn-keycloak-<namespace>.<apps domain>/admin/ (user admin)
oc extract secret/cairn-keycloak-admin --to=-

# Import client: client-id, client-secret and token-url, for scripts
oc extract secret/cairn-keycloak-importer --to=-
```

The admin account is Keycloak's first ("temporary") administrator: the console
asks you to create a permanent one. You may, it is not needed.

Good to know:

- The realm file is imported only when the realm does not exist. A later
  change to the file does not change the realm: change it in the admin
  console, or start again from an empty Keycloak:
  `helm uninstall cairn-keycloak cairn-keycloak-db`, then
  `oc delete pvc,secret -l app.kubernetes.io/instance=cairn-keycloak-db` and
  `oc delete secret -l app.kubernetes.io/instance=cairn-keycloak`.
  The next deploy makes new passwords.
- The first deploy with Keycloak is the slowest: Keycloak creates its
  database, imports the realm and builds its configuration (Helm waits up
  to 10 minutes for it). With the image builds and Cairn's own rollout, the
  job may come close to `timeout-minutes: 30` of
  `.github/workflows/deploy.yml`. If the first deploy times out, run it
  again (Keycloak's data is kept), or the owner may raise that timeout (the
  workflow file is protected; only the owner changes it).
- To deploy by hand without sign-in: `CAIRN_SIGN_IN=off deploy/cd/deploy`.
  The workflow cannot do this without a change to
  `.github/workflows/deploy.yml`.
- Cairn's API reads Keycloak's keys through the public Route, from inside the
  cluster. The sandbox's Routes have publicly trusted certificates, so no CA
  bundle is needed.

## Changing the target

- **Another OpenShift cluster** (for example an on-prem one): change the
  `OPENSHIFT_*` values and set `CAIRN_DATABASE_SECRET` to a Secret that points
  to the real PostgreSQL. No code change. If the migration role may not
  create extensions there, the DBA first runs
  `create extension ltree; create extension pg_trgm;` in the Cairn database
  (see the [README](../README.md#database)). Migration 0016 also needs the
  database role `cairn_scoped` (read isolation, ADR 0017). It creates it when
  the Cairn user may create roles (superuser or `CREATEROLE`); otherwise the
  DBA runs once, per PostgreSQL cluster:
  `create role cairn_scoped nologin nosuperuser nocreatedb nocreaterole noinherit nobypassrls;`
  and, per Cairn user, `grant cairn_scoped to <cairn user> with set true, inherit false;`.
  The role must never get `BYPASSRLS`, `LOGIN` or the rights of the Cairn
  user. The PUBLIC right `TEMP` on the database must stay (the CSV import
  uses temporary tables). Migration 0016 also adds a stored generated column
  to `cmdb.ci_history`: PostgreSQL rewrites that table under an exclusive
  lock, so CI writes wait until it ends. On a large history, upgrade in a
  quiet moment. For a company Keycloak, set `CAIRN_OIDC_ISSUER` and
  `CAIRN_OIDC_AUDIENCE` (see [Existing Keycloak](#existing-keycloak)): the
  script then deploys no Keycloak. Without them it still deploys its own.
- **Something else** (plain Kubernetes, a VM with Podman, ...): add
  `targets/<name>/deploy` (it can reuse [cd/lib.sh](cd/lib.sh) and the Helm
  chart with `--set route.enabled=false`), then set `CAIRN_DEPLOY_TARGET` to
  `<name>`. The workflow does not change.

## Limits of the sandbox

- The Developer Sandbox scales deployments to zero after some hours without
  use, and ends the account after 30 days. After you renew it, log in with
  `oc` again and run `deploy/targets/openshift/setup codanael/cairn`. That
  is the only step. A deploy, or a click on "Scale
  up" in the console, brings Cairn back.
- The throwaway PostgreSQL keeps its data across deploys, but it is not
  backed up. Delete it with
  `helm uninstall cairn-dev-postgres` and
  `oc delete pvc,secret -l app.kubernetes.io/instance=cairn-dev-postgres`.
  The label `app.kubernetes.io/name=cairn-dev-postgres` also matches
  Keycloak's database (`cairn-keycloak-db`).

## Run it by hand

```sh
OPENSHIFT_SERVER=... OPENSHIFT_NAMESPACE=... OPENSHIFT_TOKEN=... deploy/cd/deploy
```
