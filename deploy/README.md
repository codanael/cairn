# Deploying Cairn

Each commit on `main` that passes `factory-check` is built and deployed. Today
the target is the OpenShift Developer Sandbox, for quick prototyping. The
final target is not chosen yet, so the target is a setting, not code in the
pipeline.

## How it works

1. GitHub runs `.github/workflows/deploy.yml` (a copy of
   [cd/github-workflow.yml](cd/github-workflow.yml)) after `factory-check`
   succeeds on `main`. You can also start it by hand ("Run workflow").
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

2. Create a deploy account with a token that does not expire:

   ```sh
   oc create serviceaccount cairn-deployer
   oc policy add-role-to-user edit -z cairn-deployer
   oc policy add-role-to-user system:image-builder -z cairn-deployer
   oc apply -f - <<'YAML'
   apiVersion: v1
   kind: Secret
   metadata:
     name: cairn-deployer-token
     annotations:
       kubernetes.io/service-account.name: cairn-deployer
   type: kubernetes.io/service-account-token
   YAML
   ```

3. Give the token and the settings to GitHub. The token goes straight from
   `oc` to `gh`, it is never shown:

   ```sh
   oc get secret cairn-deployer-token -o jsonpath='{.data.token}' | base64 -d |
     gh secret set OPENSHIFT_TOKEN --repo codanael/cairn
   gh variable set OPENSHIFT_SERVER --repo codanael/cairn --body https://api.rm2.thpm.p1.openshiftapps.com:6443
   gh variable set OPENSHIFT_NAMESPACE --repo codanael/cairn --body anael-l-dev
   gh variable set CAIRN_DEPLOY_TARGET --repo codanael/cairn --body openshift
   ```

4. Install the workflow. `.github/` is protected, so agents cannot do this
   step:

   ```sh
   git switch main && git pull
   git switch -c ci/deploy-workflow
   cp deploy/cd/github-workflow.yml .github/workflows/deploy.yml
   git add .github/workflows/deploy.yml
   git commit -m "ci: deploy main after the checks pass"
   git push -u origin ci/deploy-workflow
   ```

   Then open and merge the pull request. The merge itself triggers the first
   deploy.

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

## Changing the target

- **Another OpenShift cluster** (for example an on-prem one): change the
  `OPENSHIFT_*` values and set `CAIRN_DATABASE_SECRET` to a Secret that points
  to the real PostgreSQL. No code change.
- **Something else** (plain Kubernetes, a VM with Podman, ...): add
  `targets/<name>/deploy` (it can reuse [cd/lib.sh](cd/lib.sh) and the Helm
  chart with `--set route.enabled=false`), then set `CAIRN_DEPLOY_TARGET` to
  `<name>`. The workflow does not change.

## Limits of the sandbox

- The Developer Sandbox scales deployments to zero after some hours without
  use, and ends the account after 30 days. A deploy, or a click on "Scale
  up" in the console, brings Cairn back.
- The throwaway PostgreSQL keeps its data across deploys, but it is not
  backed up. Delete it with
  `helm uninstall cairn-dev-postgres` and `oc delete pvc,secret -l app.kubernetes.io/name=cairn-dev-postgres`.

## Run it by hand

```sh
OPENSHIFT_SERVER=... OPENSHIFT_NAMESPACE=... OPENSHIFT_TOKEN=... deploy/cd/deploy
```
