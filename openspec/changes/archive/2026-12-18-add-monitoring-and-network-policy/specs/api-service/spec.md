# Delta for api-service

## ADDED Requirements

### Requirement: Monitoring guide

The repository SHALL hold `docs/monitoring.md`, linked from `deploy/README.md`. It SHALL say how to send
telemetry to an OTLP collector, list every metric the code creates (name, type, unit, labels, meaning), and
suggest alerts, each with its metric (or, for a failure that no metric shows, the log message that the code writes),
a condition and what to do. A check SHALL fail when a metric of the code is not listed or has another type or unit
than the code, or when an alert names a metric or a log message that no code creates.

#### Scenario: AC1 A metric is not documented

- **WHEN** the code creates a metric that is not in the table of the guide
- **THEN** the check fails and says to add the metric to the table

#### Scenario: AC2 An alert names an unknown metric

- **WHEN** an alert of the guide names a metric that no code creates
- **THEN** the check fails and names the metric

### Requirement: Network policy of the chart

The Helm chart SHALL hold a NetworkPolicy that is off by default (`networkPolicy.enabled: false`). When on, it
SHALL select the pods of the API, the worker, the migration Job and the demo Job, and hold the ingress and
egress rules given in the values (DNS, PostgreSQL, OIDC, OTLP, SMTP, webhooks, sources). The rules of OTLP, SMTP
and webhooks SHALL open only when the feature is on. Only the API SHALL accept connections. A missing value that
the settings need SHALL stop the render with a message that names the value.

#### Scenario: AC3 Off by default

- **WHEN** the chart is installed with the default values
- **THEN** no NetworkPolicy is created

#### Scenario: AC4 Incomplete setting

- **WHEN** the policy is on and `email.host` is set but `networkPolicy.egress.smtp.to` is empty
- **THEN** the render fails and names `networkPolicy.egress.smtp.to`
