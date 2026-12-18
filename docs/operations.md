# Operating Cairn

For the team that installs and runs Cairn on OpenShift, and for the database
team that runs PostgreSQL. A test (`tests/test_operations_doc.py`) keeps the
settings table true to the code and the chart.

Other guides, not repeated here:

- [deploy/README.md](../deploy/README.md): the deploy script, webhooks, email,
  network policy, sign-in.
- [monitoring.md](monitoring.md): metrics and suggested alerts.
- [sizing.md](sizing.md): what 300 people need, and the restore test.

Cairn runs three kinds of process from one image: the API (a Deployment), the
worker (a Deployment: background jobs and schedules) and the migration Job.
Cairn does not run PostgreSQL: you give it one.

## What the database team provides

- **Version:** PostgreSQL 18.
- **Role and database:** one login role, and one database it owns. The
  migration Job, the API and the worker all use the URI of the same Secret.
  `CREATE` on the database is not enough: the migrations also create the table
  `public.schema_migration`, so the role must own the database. This SQL, run
  by a DBA, was tested by running all migrations as that role (no superuser,
  no `CREATEROLE`):

  ```sql
  create role cairn_scoped nologin nosuperuser nocreatedb nocreaterole noinherit nobypassrls;
  create role cairn login password '<password>' nosuperuser nocreatedb nocreaterole;
  grant cairn_scoped to cairn with set true, inherit false;
  create database cairn owner cairn;
  ```

  `cairn_scoped` is a role of the cluster, not of one database: create it
  once, before the first install and before any restore. If the Cairn role may
  create roles, the migrations create `cairn_scoped` themselves, and the
  `grant` is not needed.
- **Extensions:** `ltree` and `pg_trgm`. Both are trusted, so the owner of the
  database can create them (the migrations do it). Without them the migration
  Job fails.
- **Role `cairn_scoped`:** migration 0016 stops with an error when it can log
  in, bypasses row level security, is a superuser or can create roles (as
  `rolsuper`, `rolbypassrls`, `rolcanlogin`, `rolcreaterole` say), or is a
  member of the Cairn role.
- **`TEMP` right:** keep the `TEMP` right of PUBLIC on the database. The CSV
  import uses temporary tables.
- **Connections:** the API opens a pool per replica (`CAIRN_DB_POOL_MIN` 1 to
  `CAIRN_DB_POOL_MAX` 10). Each API pod also opens one short connection for
  each `/readyz` probe (every 5 seconds). Each worker replica uses up to 4.
  The migration Job uses one. A rolling update adds pods for a while (the
  default is 25 percent, at least 1 per Deployment). Keep the total under
  `max_connections`. With the defaults and up to 4 replicas:
  `(replicas + 1) * 11 + (worker.replicas + 1) * 4 + 1`.
- **Locks:** migration 0016 rewrites `cmdb.ci_history` under an exclusive
  lock. Upgrade a large history in a quiet moment.

## Install with the chart and an external PostgreSQL

Every `oc` and `helm` command below uses `-n cairn`. Use your own namespace
name everywhere or none.

1. Build the image (`deploy/Dockerfile`) and push it where the cluster can
   pull it.
2. Create the namespace, and give it the right to pull the image. The chart
   has no `imagePullSecrets`: link the pull secret to the service account of
   the pods.

   ```sh
   oc new-project cairn
   oc create secret docker-registry registry-pull -n cairn \
     --docker-server=registry.corp.example --docker-username=<user> --docker-password=<password>
   oc secrets link default registry-pull --for=pull -n cairn
   ```

3. Prepare Keycloak (or your OIDC provider): the clients, the realm roles and
   the first administrator. Follow the checklist in
   [deploy/README.md](../deploy/README.md) ("Existing Keycloak", with the clients, roles and the test of a user). The
   first administrator is a user whose group maps to the role `admin`. A
   Keycloak behind a private CA also needs `auth.caBundle` (API only).
4. Create the Secret with the connection URI. Percent-encode the password
   (`python3 -c 'import urllib.parse,sys; print(urllib.parse.quote(sys.argv[1], safe=""))' '<password>'`):
   a `@`, `/`, `:` or `%` in it breaks the URI otherwise.

   ```sh
   oc create secret generic cairn-database -n cairn \
     --from-literal=database-url='postgresql://cairn:<encoded password>@db.corp.example:5432/cairn?sslmode=verify-full&sslrootcert=/etc/cairn/db-ca/ca-bundle.crt'
   ```

   The URI goes unchanged to psycopg (libpq), so the libpq parameters of a URI
   apply. The Secret name and key are `database.secretName` (default
   `cairn-database`) and `database.secretKey` (default `database-url`).
5. `sslmode=verify-full` needs the CA of the database server in a file. Put
   it in a ConfigMap, **before the first install** (the migration Job is a
   pre-install hook: it runs before the chart makes anything, and a missing
   ConfigMap keeps its pod from starting):

   ```sh
   oc create configmap cairn-db-ca -n cairn --from-file=ca-bundle.crt=<ca file>
   ```

   Set `database.caBundle.configMap=cairn-db-ca` (and `database.caBundle.key`
   if the key is not `ca-bundle.crt`). The chart mounts it in the API, the
   worker and the migration Job at `/etc/cairn/db-ca/<key>`. Name that path in
   `sslrootcert=` of the URI. It works together with the two other CA
   bundles (`auth.caBundle`, `webhooks.caBundle.configMap`): each is its own
   volume and folder. Without `sslrootcert`, libpq looks for
   `~/.postgresql/root.crt` and the connection fails.
6. Install. `auth.mode` has no default: choose `oidc` (with `auth.issuer` and
   `auth.audience`) or `open` (no sign-in, for tests only). Give `--timeout
   15m`: the migration Job may run for 600 seconds, and Helm waits 5 minutes
   by default.

   ```sh
   helm upgrade --install cairn deploy/helm/cairn -n cairn --timeout 15m \
     --set-string image.repository=registry.corp.example/cairn/cairn \
     --set-string image.tag=<tag> \
     --set-string auth.mode=oidc \
     --set-string auth.issuer=https://sso.corp.example/realms/cairn \
     --set-string auth.audience=cairn \
     --set-string database.caBundle.configMap=cairn-db-ca
   ```

7. Before the API starts, a Helm hook runs the migration Job
   (`migrations.enabled`, default true). If it fails, the release fails. Look
   at it before you retry or restore: `oc get job -n cairn` and
   `oc logs job/cairn-migrate -n cairn` (the Job is named
   `<release>-migrate`). A half-done run left no change from the failed file,
   but files before it stay applied.
8. Check `/readyz` on the route: it answers 200 when PostgreSQL answers.

The worker is on by default (`worker.enabled`). Without it no schedule runs.

## Settings

Every `CAIRN_*` variable and the `OTEL_*` variables the code names. Cairn reads
settings only from the environment. `Chart value` names the value of the chart that sets it; `none`
means the chart cannot set it. `Secret`: yes means the value is a credential,
so give it by a Secret.

The chart gives the sign-in settings to the API and the migration Job only.
The SMTP password and the files of the webhook Secret go to the worker only.

| Name | Meaning | Default | Chart value | Secret |
| --- | --- | --- | --- | --- |
| `CAIRN_DATABASE_URL` | PostgreSQL connection URI. Required. | none | `database.secretName` | yes |
| `CAIRN_AUTH_MODE` | `oidc` or `open`. Required by the API. | none | `auth.mode` | no |
| `CAIRN_OIDC_ISSUER` | URL of the Keycloak realm. Required with `oidc`. | none | `auth.issuer` | no |
| `CAIRN_OIDC_AUDIENCE` | Audience that tokens must name. Required with `oidc`. | none | `auth.audience` | no |
| `CAIRN_OIDC_CLIENT_ID` | Client of the web UI. | the audience | `auth.clientId` | no |
| `CAIRN_LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`. | `INFO` | `logLevel` | no |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | OTLP collector. Empty: no export. See [monitoring.md](monitoring.md). | none | `otlpEndpoint` | no |
| `OTEL_SERVICE_NAME` | Service name of the telemetry. | `cairn-api` | none: the chart fixes it (`cairn-api`, `cairn-worker`) | no |
| `CAIRN_DB_POOL_MIN` | Smallest connection pool of the API, per replica. | `1` | none | no |
| `CAIRN_DB_POOL_MAX` | Largest connection pool of the API, per replica. | `10` | none | no |
| `CAIRN_API_LOG_BUFFER` | Calls that wait to be written to the API log. | `10000` | none | no |
| `CAIRN_SEARCH_TIMEOUT_MS` | Time limit of a search statement. | `10000` | none | no |
| `CAIRN_EXPORT_TIMEOUT_MS` | Time limit of an export statement. | `60000` | none | no |
| `CAIRN_DASHBOARD_TIMEOUT_MS` | Time limit of a dashboard statement. | `15000` | none | no |
| `CAIRN_ATTACHMENT_MAX_BYTES` | Largest attached file, 1 byte to 10 MiB: it can only lower the limit. | `10485760` | none | no |
| `CAIRN_CLAMD_ADDRESS` | `host:port` of a ClamAV daemon. Empty: files are not scanned. | none | none | no |
| `CAIRN_CLAMD_TIMEOUT_MS` | Time limit of one scan. | `30000` | none | no |
| `CAIRN_UI_DIR` | Folder of the web UI. The image sets `/app/ui`. | none | none | no |
| `CAIRN_WEBHOOK_ALLOWED_HOSTS` | Hosts a webhook may call. Empty: webhooks are off. | none | `webhooks.allowedHosts` | no |
| `CAIRN_WEBHOOK_DENIED_NETS` | Networks a webhook never calls. | none | `webhooks.deniedNets` | no |
| `CAIRN_WEBHOOK_ALLOWED_PORTS` | Ports a webhook may use. | `443,8443` | `webhooks.allowedPorts` | no |
| `CAIRN_PUBLIC_URL` | Public address of Cairn, for links in events and mails. | none | `webhooks.publicUrl` | no |
| `CAIRN_CA_BUNDLE` | PEM file of more certificate authorities for outbound TLS (worker). | none | `webhooks.caBundle.configMap` | no |
| `CAIRN_SECRETS_DIR` | Folder of secret files, one file per secret. | `/var/run/secrets/cairn` | none: the chart mounts `webhooks.secretName` there | no |
| `CAIRN_SECRET_<NAME>` | The secret `<name>` (upper case, other signs become `_`). It wins over the file. | none | `email.passwordSecret.name` | yes |
| `CAIRN_SMTP_HOST` | SMTP server. Empty: the email channel is off. | none | `email.host` | no |
| `CAIRN_SMTP_PORT` | SMTP port. | `587` | `email.port` | no |
| `CAIRN_SMTP_TLS` | `starttls`, `tls` or `none` (`none` only for localhost). | `starttls` | `email.tls` | no |
| `CAIRN_SMTP_USER` | SMTP user name. | none | `email.user` | no |
| `CAIRN_SMTP_FROM` | Sender address of mails. Required with a host. | none | `email.from` | no |
| `CAIRN_VULN_MIRROR` | Mirror of the CVE feeds: https address or folder. Without it the feed import does nothing. | none | none | no |
| `CAIRN_VULN_MIRROR_SECRET` | Name of the secret that holds the token of the mirror. | none | none | no |
| `CAIRN_VULN_MIRROR_CA_FILE` | CA file of the mirror. | none | none | no |
| `CAIRN_VULN_OSV_URL` | Mirror job: where the OSV feed is. | Google OSV bucket | none | no |
| `CAIRN_VULN_KEV_URL` | Mirror job: where the KEV feed is. | CISA address | none | no |
| `CAIRN_VULN_EPSS_URL` | Mirror job: where the EPSS feed is. | EPSS address | none | no |
| `CAIRN_VULN_NVD_URL` | Mirror job: NVD API 2.0. | NVD address | none | no |
| `CAIRN_VULN_NVD_SECRET` | Mirror job: name of the secret of the NVD API key. | none | none | no |
| `CAIRN_VULN_REDHAT_URL` | Mirror job: Red Hat CSAF VEX. | Red Hat address | none | no |
| `CAIRN_URL` | Load tool: address of Cairn. | `http://127.0.0.1:8000` | none | no |
| `CAIRN_TOKEN` | Load tool: access token. | none | none | yes |

Notes:

- The chart has no way to add other variables, and it does not install the
  mirror job (`python -m cairn.vuln.mirror`). The rows with `none` need your
  own manifest or a change of the chart.
- Libraries read more variables. The chart sets `SSL_CERT_FILE` in the API,
  from `auth.caBundle`, so the API trusts the CA of the issuer. The
  OpenTelemetry SDK reads other `OTEL_*` variables (see its documentation);
  they are not in the table because the code does not name them.
- Checked at start, with a message that names the variable: the database URI,
  the log level, the pool sizes (minimum not above maximum), the timeouts and
  sizes, the SMTP settings, the sign-in mode, issuer (https) and audience, the
  ClamAV address and the webhook lists. **Not** checked at start: the
  `CAIRN_VULN_*` variables, a missing secret and the path of a CA file. They
  fail when a job or a call first uses them.
- Secrets are read at each use, by name: the variable `CAIRN_SECRET_<NAME>`
  first, then the file `<name>` in the folder `CAIRN_SECRETS_DIR` (default
  `/var/run/secrets/cairn`). The chart mounts the Secret `webhooks.secretName`
  at that default folder in the worker, and does not set the variable.
  This Secret holds all the secrets the worker reads by name: the webhook
  secrets, and also the credentials of sources (LDAP, vCenter, OpenShift, ...)
  and the token of the CVE mirror (`CAIRN_VULN_MIRROR_SECRET`, the same
  lookup). Add one key per credential, named
  as the source or setting names it. Back it up with the other Secrets.

## Upgrade

1. Take a database backup (see [Backup and restore](#backup-and-restore)).
   Migrations have no down step.
2. Read the new migration files in `src/cairn/migrations/`. Some take locks.
3. Run `helm upgrade` with the new `image.tag`. The order:
   1. The pre-upgrade hook runs the migration Job (`python3 -m cairn.migrate`).
      Each file is one transaction, under one advisory lock, so two runs never
      apply the same file. The Job tries up to 3 times (`backoffLimit: 2`) and
      stops after 600 seconds, all tries together. Give Helm `--timeout 15m`.
      If a migration needs more time, run it by hand (see
      [Rollback](#rollback), last point).
   2. If the Job fails, Helm stops. The old pods keep running. Files already
      applied stay applied; the failed file leaves nothing.
   3. Else the API and worker Deployments roll out.
4. The old pods run on the new schema while the Job runs and until they are
   replaced.

The API does not check the schema version at start. `/readyz` only checks that
PostgreSQL answers.

## Rollback

- `helm rollback <release>` puts the old image back. It does not undo
  migrations: they go forward only ([data-access.md](data-access.md), "Known
  gaps").
- If the old version works on the new schema, that is enough. The code does
  not say which versions do: read the migration files between the two.
- If the old version cannot run on the new schema, restore the backup of
  step 1 of the upgrade, then roll back the image. Changes made after the
  backup are lost. Some migrations list in a comment how to undo them by hand
  (for example 0016).
- To run the migrations by hand, set `migrations.enabled=false` and run
  `python3 -m cairn.migrate` from the same image with the same environment.

## Backup and restore

Back up:

- **The PostgreSQL database.** It holds all data of Cairn, also the files
  attached to items (`collab.attachment_blob`, [ADR 0068](adr/0068-attachments-are-stored-in-postgresql.md)),
  the history, the API log and the jobs. Use `pg_dump` or the backup of your
  database team.
- **What is outside the database.** The database holds only the names of
  secrets, never their values. Keep in your own tool:
  - the Secret of the connection URI (`database.secretName`);
  - the Secret `webhooks.secretName`: the webhook secrets, the credentials of
    the sources (LDAP, vCenter, OpenShift, ...) and the token of the CVE
    mirror are its keys;
  - the Secret of the SMTP password (`email.passwordSecret.name`);
  - the ConfigMaps of the CA bundles (`database.caBundle.configMap`,
    `auth.caBundle`, `webhooks.caBundle.configMap`);
  - your Helm values file.
- **The roles.** Roles belong to the PostgreSQL cluster, not to a database: a
  dump of one database does not hold them. The login role, its `grant` of
  `cairn_scoped` and `cairn_scoped` must exist before the restore (the SQL in
  "What the database team provides").
- **The CVE mirror**, if you run one (`CAIRN_VULN_MIRROR`): Cairn only reads
  it.

Restore, in this order:

1. Scale the API and the worker to 0: `oc scale deployment/cairn-api deployment/cairn-worker --replicas=0 -n cairn`
   (`<release>-api` and `<release>-worker`). Wait until their pods are gone.
2. Make sure the roles exist (see above). Keep the old database under
   another name, and create an empty one owned by the login role:
   `alter database cairn rename to cairn_before_restore; create database cairn owner cairn;`.
   Drop the old one only when step 7 is fine.
3. Restore the dump into it, then run `analyze;` in it. A dump does not hold
   the table statistics by default, and without them the CVE list can take a
   minute ([sizing.md](sizing.md)). Cairn runs `analyze` by itself after a
   large job, but not after a restore.
4. Deploy the image of the version that made the backup (or a newer one: its
   migration Job brings the schema forward). Keep the worker at 0 for now:
   `helm upgrade ... --set worker.replicas=0`.
5. Before the first worker starts, decide what the old data does. The worker
   acts on a restored database as on a live one:
   - A schedule that is overdue fires once, in one job, for the slot that
     passed. To start none, run
     `update jobs.job_schedule set next_run_at = null;`. A schedule with no
     `next_run_at` only gets its next slot and fires nothing.
   - Webhook and email deliveries still `queued` in the backup go out again
     (at least once, [ADR 0071](adr/0071-webhooks-signed-allow-list-of-hosts-at-least-once.md)),
     also those the old system had sent just after the backup. To drop them:
     `update notify.delivery set state = 'failed', last_error = 'restore_skipped', updated_at = now() where state = 'queued';`.
6. Start the worker (`oc scale` or `helm upgrade` with the old `worker.replicas`).
   A job that was running is taken back by a worker after 120 seconds.
7. Check `/readyz`, the jobs page of the web UI and the alerts of
   [monitoring.md](monitoring.md).

The two statements of step 5 were run on a migrated database. The restore
itself and the delivery of a restored queue were not run end to end.

## Retention

Cairn deletes by itself only what these schedules delete. They run once a
day, in UTC, in the worker. Without a worker nothing is deleted.

| Schedule | At | What it does | Default |
| --- | --- | --- | --- |
| `cleanup_old_jobs` | 03:00 | Deletes finished jobs. Failed jobs stay. | older than 30 days |
| `recon_expire_uploads` | 03:15 | Cancels files sent by hand and not imported. | after 24 hours (key `hours`) |
| `cleanup_api_log` | 03:30 | Deletes entries of the log of API calls. | older than 365 days |
| `notify_cleanup` | 03:30 | Deletes events, sent or failed deliveries, and read notifications. | 30, 30 and 90 days |
| `recon_cleanup_items` | 03:40 | Deletes the work rows of finished reconciliation runs. | ended over 30 days ago |
| `collab_purge` | 03:45 | Deletes the bytes of removed attachments. The row stays. | removed over 30 days ago |

- The days of `cleanup_old_jobs`, `cleanup_api_log`, `recon_cleanup_items` and
  `collab_purge` are the key `days` in the payload of the schedule (table
  `jobs.job_schedule`). The days of `notify_cleanup` are the settings
  `event_days`, `delivery_days` and `notification_days` of the table
  `notify.setting`.
- The API only turns a schedule on or off (`PATCH /jobs/schedules/{name}`).
  No environment variable, chart value or endpoint changes a retention. Change
  it in SQL, as the Cairn role. Tested statements:

  ```sql
  update jobs.job_schedule set payload = jsonb_set(payload, '{days}', to_jsonb(60)) where name = 'cleanup_old_jobs';
  update jobs.job_schedule set payload = jsonb_set(payload, '{hours}', to_jsonb(48)) where name = 'recon_expire_uploads';
  update notify.setting set value = to_jsonb(60), updated_by = 'operator' where key = 'event_days';
  ```

  The same pattern works for the other schedules (`days`) and for
  `delivery_days` and `notification_days`. The days of `notify.setting` are
  from 1 to 3650. The key of `recon_expire_uploads` is `hours` (1 to 8760),
  and its payload is empty by default.
- No schedule deletes the history of items or relationships.

## Open questions

The code does not answer these. They are for the owner.

- The API and the worker do not check the schema version at start. Which old
  versions can run on which newer schema is not stated.
- Migrations have no down step.
