# Operating Cairn

For the team that installs and runs Cairn on OpenShift, and for the database
team that runs PostgreSQL. A test (`tests/test_operations_doc.py`) keeps the
settings table true to the code and the chart.

Other guides, not repeated here:

- [deploy/README.md](../deploy/README.md): the deploy script, webhooks, email,
  network policy, sign-in.
- [monitoring.md](monitoring.md): metrics and suggested alerts.
- `docs/sizing.md` (another change): sizing and the restore test.

Cairn runs three kinds of process from one image: the API (a Deployment), the
worker (a Deployment: background jobs and schedules) and the migration Job.
Cairn does not run PostgreSQL: you give it one.

## What the database team provides

- **Version:** PostgreSQL 18.
- **Database:** one database, empty at the first install. The migrations make
  all schemas, so the role needs `CREATE` on the database.
- **Extensions:** `ltree` and `pg_trgm`. Both are trusted, so a role with
  `CREATE` on the database can create them. If not, a DBA runs
  `create extension ltree; create extension pg_trgm;` in the database first.
  Without them the migration Job fails.
- **Role:** one login role. The migration Job, the API and the worker all use
  the URI of the same Secret, so this role owns the tables.
- **Role `cairn_scoped`:** the migrations need it (migration 0016). They
  create it when the Cairn role may create roles. If not, a DBA runs this once
  per PostgreSQL cluster, before the first install:

  ```sql
  create role cairn_scoped nologin nosuperuser nocreatedb nocreaterole noinherit nobypassrls;
  grant cairn_scoped to <cairn role> with set true, inherit false;
  ```

  The migration stops with an error when `cairn_scoped` can log in, bypasses
  row level security, or is a member of the Cairn role.
- **`TEMP` right:** keep the `TEMP` right of PUBLIC on the database. The CSV
  import uses temporary tables.
- **Connections:** the API opens a pool per replica (`CAIRN_DB_POOL_MIN` 1 to
  `CAIRN_DB_POOL_MAX` 10), each worker replica up to 4, the migration Job one.
  Keep the total under `max_connections`: with the defaults,
  `replicas * 10 + worker.replicas * 4 + 1`.
- **Locks:** migration 0016 rewrites `cmdb.ci_history` under an exclusive
  lock. Upgrade a large history in a quiet moment.

## Install with the chart and an external PostgreSQL

1. Build the image (`deploy/Dockerfile`) and push it where the cluster can
   pull it.
2. Create the Secret with the connection URI:

   ```sh
   oc create secret generic cairn-database \
     --from-literal=database-url='postgresql://cairn:<password>@db.corp.example:5432/cairn?sslmode=verify-full'
   ```

   The URI goes unchanged to psycopg (libpq), so the libpq parameters of a URI
   apply. The Secret name and key are `database.secretName` (default
   `cairn-database`) and `database.secretKey` (default `database-url`).
3. Install. `auth.mode` has no default: choose `oidc` (with `auth.issuer` and
   `auth.audience`) or `open` (no sign-in, for tests only).

   ```sh
   helm upgrade --install cairn deploy/helm/cairn --namespace cairn \
     --set-string image.repository=registry.corp.example/cairn/cairn \
     --set-string image.tag=<tag> \
     --set-string auth.mode=oidc \
     --set-string auth.issuer=https://sso.corp.example/realms/cairn \
     --set-string auth.audience=cairn
   ```

4. Before the API starts, a Helm hook runs the migration Job
   (`migrations.enabled`, default true). If it fails, the release fails.
5. Check `/readyz` on the route: it answers 200 when PostgreSQL answers.

The worker is on by default (`worker.enabled`). Without it no schedule runs.

TLS to PostgreSQL: put `sslmode=verify-full` in the URI. Cairn has no setting
for the CA file of the database, and the chart mounts none in the API (see the
open questions).

## Settings

Every variable the code reads. Cairn reads settings only from the
environment. `Chart value` names the value of the chart that sets it; `none`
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
| `CAIRN_SECRETS_DIR` | Folder of secret files, one file per secret. | `/var/run/secrets/cairn` | `webhooks.secretName` | no |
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
- The webhook Secret is mounted at the default `CAIRN_SECRETS_DIR` in the
  worker: the chart does not set the variable.
- A bad value stops the process at start with a message that names the
  variable.

## Upgrade

1. Take a database backup (see [Backup and restore](#backup-and-restore)).
   Migrations have no down step.
2. Read the new migration files in `src/cairn/migrations/`. Some take locks.
3. Run `helm upgrade` with the new `image.tag`. The order:
   1. The pre-upgrade hook runs the migration Job (`python3 -m cairn.migrate`).
      Each file is one transaction, under one advisory lock, so two runs never
      apply the same file. The Job tries up to 3 times (`backoffLimit: 2`) and
      stops after 600 seconds.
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
  - the Secret of the webhooks (`webhooks.secretName`): the webhook secrets
    are its keys;
  - the Secret of the SMTP password (`email.passwordSecret.name`);
  - the ConfigMap of the CA bundle (`webhooks.caBundle.configMap`);
  - your Helm values file.
- **The role `cairn_scoped`.** Roles belong to the PostgreSQL cluster, not to
  a database: a dump of one database does not hold it. Create it before the
  restore (SQL above).
- **The CVE mirror**, if you run one (`CAIRN_VULN_MIRROR`): Cairn only reads
  it.

After a restore:

1. Create the role `cairn_scoped` and the extensions if the target does not
   have them.
2. Restore the database. Run the migrations of the version you deploy (a Helm
   install or upgrade does it).
3. Start the API and the worker. A job that was running is taken back by a
   worker after 120 seconds.
4. Check `/readyz`, the jobs page of the web UI and the alerts of
   [monitoring.md](monitoring.md).

## Retention

Cairn deletes by itself only what these schedules delete. They run once a
day, in UTC, in the worker. Without a worker nothing is deleted.

| Schedule | At | What it does | Default |
| --- | --- | --- | --- |
| `cleanup_old_jobs` | 03:00 | Deletes finished jobs. Failed jobs stay. | older than 30 days |
| `recon_expire_uploads` | 03:15 | Cancels files sent by hand and not imported. | after 24 hours |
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
  No environment variable or chart value changes a retention.
- No schedule deletes the history of items or relationships.

## Open questions

The code does not answer these. They are for the owner.

- How does the pod trust the server certificate of the external PostgreSQL?
  The chart mounts no CA file in the API.
- Is a retention change meant to be done in SQL? No endpoint changes the days.
- Which old versions can run on which newer schema is not stated.
- What a restore of an old backup does to schedules and to webhook events
  (delivered at least once, [ADR 0071](adr/0071-webhooks-signed-allow-list-of-hosts-at-least-once.md))
  is not tested.
