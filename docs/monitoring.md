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
| `cairn.notify.pass.duration` | histogram | s | none | worker | Duration of one pass of the notification pump. |
| `cairn.events.collected` | counter | {event} | `cairn.event.type` | worker | Events made, by type. |
| `cairn.notifications.created` | counter | {notification} | `cairn.notification.kind`: `trigger`, `mention`, `date_alert` | worker | Notifications in Cairn made, by kind. |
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

- Metric: `cairn.job.duration`
- Condition: `cairn.job.kind` = `recon.run` or `recon.collect` with outcome
  `failed`, or no run with outcome `done` for longer than twice the usual
  gap between two syncs (the gap is yours: it is in the schedule of the
  source).
- What to do: open the source in Cairn, read the error of its last run
  (credentials, certificate, network). With a NetworkPolicy, check
  `networkPolicy.egress.sources`. The daily job `recon.check_silent` also
  adds a note in Cairn for a source without a good run.

### The worker does not run jobs

- Metric: `cairn.job.scheduled`
- Condition: no increase for 15 minutes while the worker reports. The
  schedule `notify.pump` alone adds a job every minute.
- What to do: check that the worker pods run (`worker.enabled`,
  `worker.replicas`), read their log, check that PostgreSQL answers. If the
  metric is missing for both services, check `otlpEndpoint` and egress to the
  collector.

### The API fails or is slow

- Metric: `http.server.request.duration`
- Condition: more than 5 percent of the requests of 5 minutes with
  `http.response.status_code` of 500 or more; or the 95th percentile above
  2 seconds for 10 minutes. These numbers are a start.
- What to do: look at the `http.route` that shows it, then the traces of
  that route. If `db.client.operation.duration` is slow too, look at
  PostgreSQL (load, locks, connections).

### CVE feeds are too old

- Metric: `cairn.job.duration`
- Condition: `cairn.job.kind` = `vuln.feed_import` with outcome `failed`, or
  no `done` run for longer than twice its schedule. Cairn itself notes feeds
  without an import for 48 hours (job `vuln.check_feeds`, a warning in the
  worker log `vulnerability feeds without a recent import`).
- What to do: open the feeds page, read the error of the feed, check the
  mirror and the certificate (`webhooks.caBundle`), and egress to the mirror.
  Until it works, the CVE ranking is based on old data.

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
- What to do: open the webhook in Cairn and read its last error. `refused_host`
  means the address is not in `webhooks.allowedHosts` or is in
  `webhooks.deniedNets`. A webhook with too many failures is turned off by
  Cairn.

### The log of API calls loses entries

- Metric: `cairn.api_log.dropped`
- Condition: any increase.
- What to do: the audit log lost calls. `reason` `full` means writes are too
  slow (look at PostgreSQL); `error` means the database refused them (read the
  API log line `api log entries lost`). Nothing is lost for the data itself.
