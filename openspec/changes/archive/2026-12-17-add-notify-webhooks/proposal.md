# Phase 7, step 5: outbound guard, webhooks and deliveries

## Why

Roadmap item 7.2: a ticket tool or a chat bot must hear about the changes
of the items of its unit, without polling Cairn. Events exist (step 4). A
webhook sends data out of Cairn to an address an administrator types, so it
must be signed, go only where the deployer allows, and never carry an event
of another unit. The design of phase 7 (section 2.5) chose thin, signed
calls from the worker and an allow list of hosts.

## What changes

- `src/cairn/net.py`: the guard of calls out of Cairn (allow list,
  refused addresses, https only, resolved once and pinned, no redirect, no
  proxy, TLS checked, time limits) and one HTTPS POST that keeps to it.
- `src/cairn/secrets.py`: `read_secret`, moved from `cairn.recon.sdk`
  (which still exports it) and used by the vulnerability feeds too.
- Migration 0083: `notify.webhook`, `notify.trigger` (event types and
  organization; step 6 adds columns), `notify.delivery` (the outbox),
  `notify.history`; `notify.match` (called by `notify.collect`),
  `notify.take_deliveries`, `notify.record_delivery`,
  `notify.cleanup_deliveries`, and the functions of the API.
- The sender in the job `notify.pump` (`cairn.notify.send`): signing as
  Standard Webhooks, retries 1 min to 24 h, 410 and 3 days of failures turn
  the webhook off.
- Settings `CAIRN_WEBHOOK_ALLOWED_HOSTS`, `CAIRN_WEBHOOK_DENIED_NETS`,
  `CAIRN_WEBHOOK_ALLOWED_PORTS`, `CAIRN_CA_BUNDLE`, `CAIRN_PUBLIC_URL`; Helm
  values and `deploy/README.md`.
- Endpoints `GET`, `POST /webhooks`; `GET`, `PATCH`, `DELETE
  /webhooks/{code}`; `POST /webhooks/{code}/test`; `GET
  /webhooks/{code}/deliveries`; `POST /webhooks/{code}/deliveries/retry?id=`;
  `GET`, `POST /triggers`; `GET`, `PATCH`, `DELETE /triggers/{code}`.
- UI: the page "Webhooks" (`webhooks-page.ts`), loaded on first use.
- ADR 0071.

## Out of scope

- Triggers with origins, a class and a condition, and their own page
  (step 6).
- A notification in Cairn to administrators when a webhook is turned off
  (step 7; the worker writes a version and a log line now).
- The metric `cairn.notify.lag`.
