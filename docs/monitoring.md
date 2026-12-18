# Monitoring Cairn

What to watch, and what to do when it goes wrong. Cairn sends its telemetry
to an OpenTelemetry (OTLP) collector. It has no `/metrics` page and ships no
dashboard or rule file: you build them in your own tool from the metrics
below. A test (`tests/test_monitoring_doc.py`) keeps this page true to the code.

## Send the telemetry to a collector

Traces, metrics and logs go over OTLP/HTTP (protobuf). Nothing is sent until
you set the endpoint.

- Helm: `otlpEndpoint`, for example `http://otel-collector:4318`. The chart
  sets `OTEL_EXPORTER_OTLP_ENDPOINT` on the API, the worker and the Jobs.
- The exporters also read the standard `OTEL_EXPORTER_OTLP_*` variables, for
  example `OTEL_EXPORTER_OTLP_HEADERS`, `OTEL_EXPORTER_OTLP_CERTIFICATE` and
  `OTEL_EXPORTER_OTLP_TIMEOUT`, and `OTEL_METRIC_EXPORT_INTERVAL` for the
  metrics. The chart has no value for them: add them to the pod environment
  if you need them.
- Two services report, told apart by the resource attribute `service.name`:
  `cairn-api` and `cairn-worker` (`OTEL_SERVICE_NAME`).
- Without an endpoint, logs still go to the standard error of the pod as one
  JSON object per line, with the trace id.
- With a NetworkPolicy, open egress to the collector
  ([Network policy](../deploy/README.md#network-policy)).

Metrics have no label that holds a secret or personal data. Labels hold
fixed words (an outcome, a job kind, a statement name) and route templates
such as `/items/{id}`, never the real path.

## Metrics

Every metric the code creates. "Reported by": the API, the worker, or both.
Durations are in seconds.

| Metric | Type | Unit | Labels | Reported by | Meaning |
| --- | --- | --- | --- | --- | --- |
| `http.server.request.duration` | histogram | s | `http.request.method`, `http.response.status_code`, `http.route` (matched routes only) | API | Duration of each HTTP request. |
| `http.server.active_requests` | up-down counter | {request} | `http.request.method` | API | Requests being served now. |
| `db.client.operation.duration` | histogram | s | `db.system.name`, `db.operation.name` (a fixed statement name) | API, worker | Duration of each PostgreSQL statement. |
| `cairn.api_log.written` | counter | {call} | none | API | Calls written to the log of API calls. |
| `cairn.api_log.dropped` | counter | {call} | `reason`: `full`, `full_anonymous`, `error`, `shutdown` | API | Calls lost before the log of API calls. Any value is a loss of audit entries. |
| `cairn.job.duration` | histogram | s | `cairn.job.kind`, `cairn.job.outcome`: `done`, `queued` (failed, will retry), `failed` (last attempt failed), `lost` (taken back by another worker) | worker | Duration of one run of a job. Its count is the number of runs. |
| `cairn.job.scheduled` | counter | {job} | none | worker | Jobs added by schedules. |
| `cairn.sync.runs` | counter | {run} | `cairn.source.code` (the short code of the source, chosen by the administrator), `cairn.run.state`: the state when the job ends: `done`, `planned` (waits for an approval), `held` (stopped by a safety limit) or `failed` | worker | Sync runs that ended, by source and state. A run that waits for its turn is not counted. |
| `cairn.notify.pass.duration` | histogram | s | none | worker | Duration of one pass of the notification pump. |
| `cairn.events.collected` | counter | {event} | `cairn.event.type` | worker | Events made, by type. |
| `cairn.notifications.created` | counter | {notification} | `cairn.notification.kind`: `trigger`, `mention`, `date_alert` | worker | Notifications made, by kind. |
| `cairn.webhook.deliveries` | counter | {delivery} | `cairn.webhook.outcome`: `sent`, `retry`, `failed`, `refused_host` | worker | Webhook calls, by outcome. |
| `cairn.webhook.duration` | histogram | s | none | worker | Duration of one webhook call. |
| `cairn.email.sent` | counter | {email} | `cairn.email.outcome`: `sent`, `retry`, `failed` | worker | Mails, by outcome. |
| `cairn.email.duration` | histogram | s | none | worker | Duration of one mail. |
| `cairn.attachments.uploaded` | counter | {file} | `outcome`: `stored`, `too_large`, `refused_type`, `infected`, `scan_error` | API | Uploads of files, by outcome. |
| `cairn.attachments.bytes` | counter | By | none | API | Bytes of the files stored. |

The names of job kinds that matter most: `recon.run` (a sync of a source),
`recon.collect`, `vuln.feed_import` (a CVE feed), `vuln.check_feeds`,
`recon.check_silent`, `notify.pump` (every minute).

Not listed, because no test confirms them: metrics of the OpenTelemetry
libraries. Cairn installs only `opentelemetry-instrumentation-logging`
(for the trace id in logs), which makes no metric.

The collector adds the usual suffixes of your backend (for example `_total`
or `_seconds`); the names above are the OpenTelemetry names.

## Suggested alerts

Few on purpose. Every threshold is a suggestion to tune after a few weeks of
real data: Cairn does not know your volumes. Each alert names one metric of
the table.

### Jobs fail

- Metric: `cairn.job.duration`
- Condition: runs with `cairn.job.outcome` = `failed` in the last 15 minutes
  (count of the histogram, any job kind).
- What to do: open the page of jobs in Cairn, find the failed job and read
  its error. For a sync, see the next alert. A failed job is retried first
  (`queued`); `failed` means the last attempt also failed.

### A source does not sync

A sync that the database refuses ends its job as `done`, so `cairn.job.duration`
cannot see it. Use the counter of sync runs.

- Metric: `cairn.sync.runs`
- Condition: any increase with `cairn.run.state` = `failed`, per
  `cairn.source.code`; or no increase with `cairn.run.state` = `done` for a
  source for longer than twice its usual gap between two syncs (the gap is
  yours: it is in the schedule of the source).
- What to do: open the source on the page "Sources" in Cairn, read the error of
  its last run (credentials, certificate, network). With a NetworkPolicy, check
  `networkPolicy.egress.sources`. The daily job `recon.check_silent` also
  adds a note in Cairn for a source without a good run.

### The worker does not run jobs

- Metric: `cairn.job.scheduled`
- Condition: no increase for 15 minutes, **also when the metric is missing**
  (a dead worker sends nothing, so test "no data" as an alert too). The
  schedule `notify.pump` alone adds a job every minute. With one replica, one
  long job stops the schedule tick while it runs: a long sync can fire this
  alert without a dead worker. Use `worker.replicas` of 2 or more, or a
  longer delay.
- What to do: check that the worker pods run (`worker.enabled`,
  `worker.replicas`), read their log, check that PostgreSQL answers. If the
  metric is missing for both services, check `otlpEndpoint` and egress to the
  collector.

### A worker was killed on the last attempt

No metric tells it: a job whose worker died is taken back by another worker,
and only a log line says so.

- Log: `stale jobs taken back` (warning, field `job_count`, in the log of
  `cairn-worker`; with `otlpEndpoint` the collector gets it too).
- Condition: any line. It is normal now and then after a restart of a pod.
- What to do: open the page "Jobs" in Cairn. A job that was on its last
  attempt is `failed` with the error "The job stopped without an answer"; the
  others are `queued` again. Find why the worker stopped (memory, a node
  restart).

### The API fails or is slow

- Metric: `http.server.request.duration`
- Condition: more than 5 percent of the requests of 5 minutes with
  `http.response.status_code` of 500 or more; or the 95th percentile above
  2 seconds for 10 minutes. These numbers are a start.
- What to do: look at the `http.route` that shows it, then the traces of
  that route. If `db.client.operation.duration` is slow too, look at
  PostgreSQL (load, locks, connections).

### CVE feeds are too old

A feed that cannot be read (a broken mirror) ends its job as `done`, so no
metric shows it. Use the log.

- Log: `feed import failed` (warning, fields `feed` and `import_id`), and
  `vulnerability feeds without a recent import` (warning, field `feeds`), both
  in the log of `cairn-worker`. Cairn writes the second one for feeds without
  an import for 48 hours (job `vuln.check_feeds`).
- Condition: any line of the second message; the first one for a feed that
  you use, if you want an earlier warning.
- What to do: open the page "Feeds" in Cairn, read the error of the feed,
  check the mirror and its certificate, and egress to the mirror. The chart
  has no value for the mirror: `CAIRN_VULN_MIRROR` and, for a CA of your own,
  `CAIRN_VULN_MIRROR_CA_FILE` go in the pod environment, with the file mounted
  by you. `webhooks.caBundle` does not apply to it. Until it works, the CVE
  ranking is based on old data.

### Mail or webhooks are not delivered

- Metric: `cairn.email.sent`
- Condition: `cairn.email.outcome` = `retry` or `failed` for 15 minutes in a
  row, with no `sent`.
- What to do: send the test mail from "Notification settings" and read the
  `error_code` in the worker log. The table of codes is in
  [deploy/README.md](../deploy/README.md#email).

- Metric: `cairn.webhook.deliveries`
- Condition: `cairn.webhook.outcome` = `failed` or `refused_host` above
  zero; or `retry` for 15 minutes in a row with no `sent`.
- What to do: open the page "Webhooks" in Cairn and read the last error of
  the webhook. `refused_host` also counts every other refusal (`refused_*`):
  an address not in `webhooks.allowedHosts`, one in `webhooks.deniedNets`, a
  port not in `webhooks.allowedPorts`, or an address of a forbidden kind. Only
  the last error tells which. A webhook with too many failures is turned off
  by Cairn.

### The log of API calls loses entries

- Metric: `cairn.api_log.dropped`
- Condition: any increase.
- What to do: the audit log lost calls. `reason` `full` means writes are too
  slow (look at PostgreSQL); `error` means the database refused them (read the
  API log line `api log entries lost`). Nothing is lost for the data itself.
