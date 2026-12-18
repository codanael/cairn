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
  the database. A connector script that copied `sdk.py` alone must now copy
  `cairn/secrets.py` too, in the layout of `docs/connectors.md`; otherwise
  it fails with `No module named 'cairn.secrets'`
  (`tests/test_recon_sdk_copy.py`).
- **The guard** (`src/cairn/net.py`, standard library only, also for the
  REST connector of item 8.3): `CAIRN_WEBHOOK_ALLOWED_HOSTS` (names,
  suffixes, networks; empty: webhooks are off); always refused: loopback,
  link-local with 169.254.169.254 and fe80::/10, unspecified, multicast,
  reserved, IPv4 hidden in IPv6 (`::ffff:127.0.0.1`, NAT64 `64:ff9b::/96`
  and the local `64:ff9b:1::/48`, 6to4, Teredo), IP addresses in an unusual
  form (`2130706433`, `0x7f.1`, `127.1`), the hosts of the database and
  `CAIRN_WEBHOOK_DENIED_NETS`. The hosts of the database are read as libpq
  reads `CAIRN_DATABASE_URL` (a URI or `key=value` words, with `?host=` and
  `hostaddr`, through `psycopg.conninfo`); each address is compared with
  the address of a call and with every IPv4 address hidden in it, for a
  name and for an address written in the URL. The local NAT64 prefix is
  read as a /96 (the IPv4 address in the last 32 bits), the usual use.
- **The names of the database fail closed.** They are resolved once per
  guard, at its first call (the job makes a guard per run). When one does
  not resolve, that guard sends nothing: each delivery gets the error
  `database_dns` and is retried as any error. We chose this over sending
  anyway: without the addresses of the database the guard cannot refuse
  them. A short DNS failure costs one retry (1 minute), not a webhook
  turned off, unless it lasts 3 days. https only, ports 443 and 8443 or
  `CAIRN_WEBHOOK_ALLOWED_PORTS`, no user name in the URL. The name is
  resolved once, every address is checked (one refused address refuses the
  call), and the connection goes to a checked address with the host name
  kept for SNI and the certificate check. No redirect is followed, no proxy
  is used (`http.client`, which never reads `HTTPS_PROXY`), TLS is always
  checked (system authorities plus `CAIRN_CA_BUNDLE`); 5 seconds to
  connect to one address (TCP and TLS together), 10 in all. Every wait (the
  name, TCP, TLS, the request, the answer, for each address) comes from one
  deadline, and a timer shuts the socket at the deadline, so a server that
  sends byte by byte cannot hold a call longer. The answer is read up to
  4 kB and dropped. The check
  runs on save (422, a plain message, without the network) and at every
  call.
- **At least once, sent by the worker only.** The job `notify.pump` sends
  the due deliveries after its collect passes. `notify.take_deliveries`
  takes them with `for update skip locked` and a lease of 5 minutes, so two
  senders never send one delivery at the same time; a worker that stops
  after a call sends it again after the lease (the receiver drops doubles by
  `webhook-id`). No order promise: the event id gives the order.
- **A run keeps well inside the lease.** The send passes keep to the
  deadline of the run (`seconds`, 50 by default, at most 55). A pass takes
  only the calls that fit before it (one call counts 12 seconds: the 10 of
  the guard and the time to record it), checks the time before each call,
  and gives back the deliveries it did not call
  (`notify.release_deliveries`: the attempt is not counted, the lease
  ends). A pass with no deadline ends within 4 minutes. So a delivery is
  never called after its lease of 5 minutes has ended, which would let a
  second worker send it too. A run with `seconds` under 12 sends nothing.
- **Retries.** 2xx is success. 410 fails the delivery and turns the webhook
  off at once (`disabled_reason = gone`). Any other answer or error waits 1
  min, 5 min, 30 min, 2 h, 6 h, 12 h, 24 h (8 attempts, about 2 days), then
  the delivery has failed. A webhook whose calls all failed for 3 days is
  turned off (`disabled_reason = failing`). Times come from the clock given
  to the sender (`notify.record_delivery(id, now, status, error)`), so the
  tests never sleep. "Retry" queues a failed delivery again from its first
  attempt; turning a webhook on again clears its reason. Only the status
  and a short error code are kept (`status`, `redirect`, `gone`, `timeout`,
  `connect`, `tls`, `dns`, `database_dns`, `io`, `refused_host`,
  `refused_address`, `secret_missing`, `secret_bad`).
- **Telling the administrators.** When Cairn turns a webhook off, the worker
  writes a version in `notify.history` (actor `notify.pump`), a warning log
  line `webhook turned off`, and the page "Webhooks" shows why. The page is
  `ui/src/app/webhooks-page.ts`: the design of phase 7 names one entry file
  `notify-pages.ts`, but we keep one file per page, as for
  `events-page.ts` (step 6 adds the page of triggers in its own file). The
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
