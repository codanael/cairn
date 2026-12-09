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
   - without `CAIRN_DATABASE_SECRET`, also builds and runs a throwaway
     PostgreSQL 18 ([dev-postgres](dev-postgres/), dev only, data on a 1 GiB
     volume);
   - installs the [Helm chart](helm/cairn/): a migration Job runs
     `python -m cairn.migrate` first, then the API rolls out; if it does not
     become ready, Helm rolls back to the last good release. The image also
     holds the web UI, served at `/ui/` (`/` redirects there);
   - runs one job worker (`python -m cairn.jobs.worker`, Deployment
     `<release>-worker`) for background jobs and schedules. It is on by
     default (`worker.enabled`, `worker.replicas`): without it no schedule
     runs. More replicas are safe, they share the work;
   - with the throwaway PostgreSQL (or `CAIRN_DEMO_DATA=true`), a Job loads a
     small fictional estate (`demo-...` names) after the migrations. It is
     off by default in the chart (`demoData.enabled`) and safe to run again;
   - calls `/readyz` through the Route and writes the URL in the run summary.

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
secrets.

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

## Sign-in

The API reads `CAIRN_AUTH_MODE` and does not start without it
([ADR 0011](../docs/adr/0011-bearer-token-checks.md)). The chart sets it from
`auth.mode`, which has no default: an install that does not choose fails
with "auth.mode is required".

- `open`: no sign-in. Anyone who reaches the API can read and change
  everything, and the API logs a warning at start. The OpenShift deploy
  script passes `--set-string auth.mode=open` for now, because that
  environment has no Keycloak URL yet and the web UI cannot sign in before
  roadmap item 1.2.
- `oidc`: the API checks Keycloak bearer tokens. Set `auth.issuer` (the realm
  URL, e.g. `https://sso.example.org/realms/cairn`), `auth.audience` (the
  client id that tokens must name in `aud`, or in `azp`) and, if the web UI
  uses another client, `auth.clientId`. If Keycloak uses an internal CA, give
  the pod its bundle and set `SSL_CERT_FILE`.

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
  quiet moment.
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
  `helm uninstall cairn-dev-postgres` and `oc delete pvc,secret -l app.kubernetes.io/name=cairn-dev-postgres`.

## Run it by hand

```sh
OPENSHIFT_SERVER=... OPENSHIFT_NAMESPACE=... OPENSHIFT_TOKEN=... deploy/cd/deploy
```
