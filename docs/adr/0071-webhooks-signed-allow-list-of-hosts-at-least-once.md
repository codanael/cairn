# ADR 0071: Webhooks: signed, allow list of hosts, at least once

- Status: accepted
- Date: 2026-12-17

## Context

Roadmap item 7.2: a ticket tool or a chat bot must hear about changes of the
items, without polling Cairn. Events exist since ADR 0070. A webhook sends
data out of Cairn, and its address is typed by an administrator: on premises
every target is an internal address, so a webhook is also a way into the
internal network (SSRF). The design of phase 7 (section 2.5, question 3)
chose thin, signed calls from the worker, and an allow list that only the
deployer sets.

## Decision

- **Tables** (schema `notify`, migration 0083): `webhook` (code, name, https
  address, the *name* of its secret and of a previous secret, on or off, why
  Cairn turned it off), `trigger` (event types, organization with its
  subtree, action `webhook`), `delivery` (the outbox) and `history` (the
  versions of webhooks and triggers, with the actor). Administrators only,
  through the policies (`notify.may_manage`); the API says 403 first. No
  SECURITY DEFINER function. Step 6 adds columns to `trigger` (origins,
  class, condition) and replaces only `notify.match`.
- **Tenancy.** A trigger gets an event only when the organization of the
  event is in the subtree of the organization of the trigger. A webhook has
  no scope of its own. One delivery holds up to 100 events of one trigger
  and one organization. The events are matched in the transaction that
  inserts them (`notify.collect` calls `notify.match`), so an event is
  matched once.
- **Thin body.** `POST`, JSON `{"events": [...]}`: id, type, time,
  organization, item (id, name, class), the codes of the changed fields, the
  actor, the origin, the reason and the ticket of the change, and links to
  the item in the API and the web UI (`CAIRN_PUBLIC_URL`). No attribute
  value: the receiver reads the item with its own token and rights.
- **Signed as the Standard Webhooks specification**, so a receiver can use a
  ready library: `webhook-id` (the delivery id, the same at every attempt),
  `webhook-timestamp` (seconds), `webhook-signature` (`v1,` and the base64
  of HMAC-SHA256 of `id.timestamp.body`). While a previous secret is set,
  two signatures are sent, separated by a space. A secret has the format of
  the specification: `whsec_` and the base64 of 24 to 64 random bytes; the
  key is those bytes. Any other value is refused with the code
  `secret_bad` (we chose the strict format, so that the same secret works in
  the libraries of the receivers). Secrets are read by name at each call
  (`cairn.secrets.read_secret`, moved from `cairn.recon.sdk`, which still
  exports it), from the Secret mounted in the worker. No secret is stored in
  the database.
- **The guard** (`src/cairn/net.py`, standard library only, also for the
  REST connector of item 8.3): `CAIRN_WEBHOOK_ALLOWED_HOSTS` (names,
  suffixes, networks; empty: webhooks are off); always refused: loopback,
  link-local with 169.254.169.254 and fe80::/10, unspecified, multicast,
  reserved, IPv4 hidden in IPv6 (`::ffff:127.0.0.1`, NAT64, 6to4, Teredo),
  IP addresses in an unusual form (`2130706433`, `0x7f.1`, `127.1`), the
  host of the database (name and addresses) and
  `CAIRN_WEBHOOK_DENIED_NETS`; https only, ports 443 and 8443 or
  `CAIRN_WEBHOOK_ALLOWED_PORTS`, no user name in the URL. The name is
  resolved once, every address is checked (one refused address refuses the
  call), and the connection goes to a checked address with the host name
  kept for SNI and the certificate check. No redirect is followed, no proxy
  is used (`http.client`, which never reads `HTTPS_PROXY`), TLS is always
  checked (system authorities plus `CAIRN_CA_BUNDLE`); 5 seconds to
  connect, 10 in all; the answer is read up to 4 kB and dropped. The check
  runs on save (422, a plain message, without the network) and at every
  call.
- **At least once, sent by the worker only.** The job `notify.pump` sends
  the due deliveries after its collect passes. `notify.take_deliveries`
  takes them with `for update skip locked` and a lease of 5 minutes, so two
  senders never send one delivery at the same time; a worker that stops
  after a call sends it again after the lease (the receiver drops doubles by
  `webhook-id`). No order promise: the event id gives the order.
- **Retries.** 2xx is success. 410 fails the delivery and turns the webhook
  off at once (`disabled_reason = gone`). Any other answer or error waits 1
  min, 5 min, 30 min, 2 h, 6 h, 12 h, 24 h (8 attempts, about 2 days), then
  the delivery has failed. A webhook whose calls all failed for 3 days is
  turned off (`disabled_reason = failing`). Times come from the clock given
  to the sender (`notify.record_delivery(id, now, status, error)`), so the
  tests never sleep. "Retry" queues a failed delivery again from its first
  attempt; turning a webhook on again clears its reason. Only the status
  and a short error code are kept (`status`, `redirect`, `gone`, `timeout`,
  `connect`, `tls`, `dns`, `io`, `refused_host`, `refused_address`,
  `secret_missing`, `secret_bad`).
- **Telling the administrators.** When Cairn turns a webhook off, the worker
  writes a version in `notify.history` (actor `notify.pump`), a warning log
  line `webhook turned off`, and the page "Webhooks" shows why. The
  notification in Cairn to administrators comes with the notifications of
  step 7, which reads these versions.
- **Observability.** A span `webhook POST` (kind CLIENT) per call with the
  host, the status, the webhook code, the delivery id and the attempt;
  metrics `cairn.webhook.deliveries` (outcome: sent, retry, failed,
  refused_host) and `cairn.webhook.duration`. Never the path or the query
  of the address (they may hold a token), the body or a secret, in a log or
  a span.

## Consequences

- An install sends nothing until the deployer sets the allow list, and an
  administrator cannot widen it. Adding a webhook needs the deployer once,
  for its secret (question 4 of the design).
- The deployer must put the service and pod networks of the cluster in
  `CAIRN_WEBHOOK_DENIED_NETS`: Cairn cannot know them (`deploy/README.md`).
- Receivers must accept doubles and any order.
- Deliveries sent or failed are deleted after 30 days (setting
  `delivery_days`, daily job `notify.cleanup`).
- Undo: drop the four tables and the functions of migration 0083, and create
  `notify.collect` of migration 0082 again. Events are not lost.
