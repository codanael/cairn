# ADR 0016: A Keycloak of our own on the OpenShift sandbox

- Status: accepted (the image is an exception to ADR 0005; the owner
  approved it on 2026-12-09 in the project thread)
- Date: 2026-12-08

## Context

[ADR 0007](0007-authentication.md) says Keycloak runs outside Cairn's chart,
and production will use the company's Keycloak. The OpenShift Developer
Sandbox, where each commit on `main` is deployed, has no Keycloak, so until
now the deploy ran Cairn with sign-in off (`auth.mode=open`,
[ADR 0011](0011-bearer-token-checks.md)). The owner asked for a Keycloak on
the sandbox, so that the deployed Cairn runs with sign-in on. Four questions:
which image, where Keycloak keeps its data, how the realm is set up, and how
its secrets are made.

Images found (December 2026):

| Option | For | Against |
|---|---|---|
| Red Hat hardened image (`registry.access.redhat.com/hi/`) | Approved by [ADR 0005](0005-hardened-base-images.md). | There is none for Keycloak. The catalog (Project Hummingbird) has language runtimes, databases and web servers, no Keycloak. |
| Red Hat build of Keycloak, `registry.redhat.io/rhbk/keycloak-rhel9` | Made and patched by Red Hat on RHEL 9, with errata for each fix. The same vendor as our other images. Runs on OpenShift with any uid. | Not under the approved prefix. `registry.redhat.io` needs a login, and the repository has no Red Hat registry account: its `REDHAT_REGISTRY_USER` and `REDHAT_REGISTRY_TOKEN` secrets are empty (seen in the deploy log), so the deploy cannot pull it. |
| Upstream `quay.io/keycloak/keycloak` (chosen) | Apache-2.0, anonymous pull. Built by the Keycloak project on UBI 9 micro, rebuilt for base image fixes. Gives group 0 write access to `/opt/keycloak`, so it runs on OpenShift with any uid. | Not under the approved prefix. Community builds, no errata. |

Storage:

| Option | For | Against |
|---|---|---|
| A second throwaway PostgreSQL, the `cairn-dev-postgres` chart with another release (chosen) | Reuses an image and chart we already build and run. A real database: Keycloak's supported setup. Independent of Cairn's database, so it works when Cairn uses a real PostgreSQL (`CAIRN_DATABASE_SECRET`). | One more pod (128 MiB). |
| A second database in Cairn's throwaway PostgreSQL | No extra pod. | Changes the dev PostgreSQL's first start; ties Keycloak to Cairn's database, which is absent with `CAIRN_DATABASE_SECRET`. |
| H2 file (`dev-file`) on a volume | No database pod. | Keycloak supports it only for development; not meant for `start` (production mode). |

## Decision

- **Image**: upstream Keycloak 26.8.2, pulled anonymously by the digest of
  its linux/amd64 image
  (`quay.io/keycloak/keycloak@sha256:410dba71...`, pinned in
  `deploy/targets/openshift/deploy` and pulled with
  `--platform linux/amd64`). The tag `26.8.2` points to a multi-arch index
  (`sha256:b12c63c2...`); the amd64 image is one entry of it. We pin the
  amd64 image, not the index, so the runner and the cluster get exactly the
  bytes we recorded. The deploy copies it unchanged to the cluster's own
  registry, like our other images, so the cluster pulls nothing from the
  internet. Its tag there names the version and the start of the digest
  (`cairn-keycloak:26.8.2-410dba71`), so a new pin changes the Deployment
  and rolls out. We build no image
  from it, so `ci/check_base_images.py` is not involved. **This is an
  exception to ADR 0005, approved by the owner on 2026-12-09.** Why: no hardened
  Keycloak image exists, and the Red Hat build of Keycloak needs a Red Hat
  registry account that the repository does not have. It is for the sandbox
  only. **When the owner adds the `REDHAT_REGISTRY_*` secrets, swap to the
  Red Hat build of Keycloak** (`registry.redhat.io/rhbk/keycloak-rhel9`,
  same settings): change the pinned image in the deploy script and the row
  in `docs/dependencies.md`. Until then the Red Hat login stays optional.
- **Chart** `deploy/helm/cairn-keycloak`: one pod (`Recreate`, local cache),
  production mode (`start`, not `start-dev`), `KC_HOSTNAME` set to the Route's
  URL, plain HTTP behind an edge TLS Route (`KC_PROXY_HEADERS=xforwarded`),
  health probes on the management port 9000 (the startup probe allows 10
  minutes, the same as the Helm timeout). Memory: request 1 GiB, limit
  1.5 GiB, and a heap of at most 50% of the limit
  (`JAVA_OPTS_KC_HEAP="-XX:MaxRAMPercentage=50 -XX:InitialRAMPercentage=25"`,
  section "Specifying different memory settings" of
  <https://www.keycloak.org/server/containers>; the image's default is 70%).
  The rest of the limit is for metaspace, threads and the build Keycloak
  runs at each start without `--optimized`. CPU: request 250m, no limit of
  our own. Not `--optimized`: that needs an
  image built for our options; Keycloak builds them at start instead (about a
  minute more). No fixed uid: it runs under OpenShift's restricted SCC.
  The settings were checked against the Keycloak 26 server guides:
  - `KC_BOOTSTRAP_ADMIN_USERNAME` and `KC_BOOTSTRAP_ADMIN_PASSWORD` make the
    first administrator at the first start
    (<https://www.keycloak.org/server/configuration>);
  - `KC_HEALTH_ENABLED=true` puts `/health/started`, `/health/ready` and
    `/health/live` on the management port 9000
    (<https://www.keycloak.org/observability/health>); it is a build option,
    which works here because `start` without `--optimized` builds first;
  - `KC_HOSTNAME` may be a full URL (`https://<host>`)
    (<https://www.keycloak.org/server/hostname>);
  - TLS ends at the proxy, so `KC_HTTP_ENABLED=true` is required, with
    `KC_PROXY_HEADERS=xforwarded` for the router's `X-Forwarded-*` headers
    (<https://www.keycloak.org/server/reverseproxy>);
  - `KC_DB=postgres` with `KC_DB_URL_HOST`, `KC_DB_URL_PORT`,
    `KC_DB_URL_DATABASE`, `KC_DB_USERNAME` and `KC_DB_PASSWORD`
    (<https://www.keycloak.org/server/db>);
  - `start --import-realm` imports the `.json` files of
    `/opt/keycloak/data/import` and skips a realm that already exists
    (<https://www.keycloak.org/server/importExport>).
- **Storage**: a second `cairn-dev-postgres` release, `<release>-keycloak-db`,
  user and database `keycloak`, 1 GiB volume, kept across deploys.
- **Realm** `cairn`, imported at start (`--import-realm`) from a ConfigMap
  (`files/cairn-realm.json`), only when it does not exist yet:
  - realm roles `product-owner`, `risk-manager`, `rssi`, `it-manager`,
    `admin`, `importer` (ADR 0007), and `operator` (ADR 0066);
  - public client `cairn-ui`: standard flow, PKCE S256, redirect URI
    `<cairn>/ui/signed-in`, post-logout redirect URI `<cairn>/ui/signed-out`,
    web origin `<cairn>` ([ADR 0012](0012-web-ui-sign-in.md));
  - confidential client `cairn-importer` with a service account that has
    the role `importer`;
  - an audience mapper on both clients puts `cairn-api` in `aud` of access
    tokens: Cairn runs with `auth.audience=cairn-api` and
    `auth.clientId=cairn-ui`;
  - one demo user per role (`demo-admin`, `demo-po`, `demo-ops`, `demo-risk`,
    `demo-rssi`, `demo-it`, `demo-importer`).
- **Secrets** are never in git or in logs. The chart makes them at the first
  install (random, 32 characters) and keeps them: `lookup` reads the existing
  value on upgrades, and `helm.sh/resource-policy: keep` keeps the Secret
  after an uninstall. The realm file holds only `${...}` placeholders, which
  Keycloak fills from the pod's environment at import ("You are able to use
  placeholders to resolve values from environment variables for any realm
  configuration", <https://www.keycloak.org/server/importExport>). Secrets:
  `<release>-admin` (admin console), `<release>-importer` (client secret),
  `<release>-demo-users` (one key per demo user).
- **Host names**: the deploy sets both Route hosts itself, to the names
  OpenShift would give (`<name>-<namespace>.<apps domain>`), so that Keycloak
  and the realm know Cairn's URL before Cairn's Route exists.
- **Keys from inside the cluster**: Cairn's API reads the discovery document
  and keys through the public Route, as ADR 0011 requires (the discovery
  `issuer` must equal ours, the `jwks_uri` must be on the issuer's host).
  An internal URL would need a change to ADR 0011, so we do not use one. The
  sandbox's Routes have publicly trusted certificates, so no CA bundle is
  needed. After each deploy, the script asks Keycloak for a token of
  `cairn-importer` and calls `GET /me` with it: this fails the deploy when
  the API cannot read the keys.
- `CAIRN_SIGN_IN=off` keeps the old behaviour (no Keycloak, `auth.mode=open`).

## Consequences

- The deploy needs no Red Hat registry account: `REDHAT_REGISTRY_USER` and
  `REDHAT_REGISTRY_TOKEN` stay optional.
- Keycloak adds 1.5 GiB of memory limit (1 GiB requested) and 1 to 2
  minutes to a deploy (more on the first deploy).
- A change to the realm file does not change an existing realm: the import
  skips it. Change the realm in the admin console, or delete the Keycloak
  release and its database to import it again.
- Updates of the image: Renovate reads the pin in the deploy script and
  opens the pull request, with the digest of the linux/amd64 image of the
  new version ([ADR 0056](0056-cve-check-and-automated-updates.md); a new
  major or minor version waits for a tick on the Dependency Dashboard). The
  project rebuilds a tag when its base image gets fixes, so the same version
  can get a new digest: Renovate updates that too.
- This replaces the last consequence of ADR 0011 ("Until the deploy
  environment has a Keycloak URL, its deploy script passes `auth.mode=open`").
- Production still uses the company's Keycloak (ADR 0007); this chart is not
  for production.
