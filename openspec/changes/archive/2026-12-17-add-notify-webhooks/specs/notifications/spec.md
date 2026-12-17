# Delta for notifications

## ADDED Requirements

### Requirement: Webhooks go only where the deployer allows

A webhook SHALL have an https address whose host is in
`CAIRN_WEBHOOK_ALLOWED_HOSTS` (names, suffixes, networks; empty: webhooks
are off), on port 443 or 8443 (or `CAIRN_WEBHOOK_ALLOWED_PORTS`), with no
user name. Cairn SHALL always refuse loopback, link-local (with
169.254.169.254 and fe80::/10), unspecified, multicast and reserved
addresses, IPv4 addresses hidden in IPv6, IP addresses in an unusual form,
the host of the database and the networks of `CAIRN_WEBHOOK_DENIED_NETS`,
also when allowed. The address SHALL be checked when it is saved (422, a
plain message without its path) and at every call; the name SHALL be
resolved once, every address checked, and the connection made to a checked
address with the name kept for TLS. No redirect SHALL be followed and no
proxy used; TLS SHALL be checked with the system authorities and
`CAIRN_CA_BUNDLE`.

#### Scenario: AC1 refused addresses

- **WHEN** a webhook names a host not in the list, plain http, loopback,
  169.254.169.254, or an allowed name that resolves to a refused address,
  or the receiver answers with a redirect
- **THEN** it is refused on save or at the call, and the redirect is not
  followed

### Requirement: Signed calls with thin events, at least once

Only the job worker SHALL call a webhook. A call SHALL be a POST of
`{"events": [...]}` with no attribute value, signed as the Standard
Webhooks specification (`webhook-id` = the delivery id, `webhook-timestamp`,
`webhook-signature` `v1,<base64 HMAC-SHA256 of id.timestamp.body>`, one
signature per secret while a previous secret is set). A secret SHALL be read
by name and have the form `whsec_<base64>`; a missing or bad secret SHALL be
a clear error that names it and holds no secret. A trigger SHALL get only the
events of its organization and of the organizations under it. A delivery
SHALL be sent once by two senders at once. A 2xx answer SHALL be a success;
a 410 SHALL turn the webhook off at once; any other outcome SHALL be retried
after 1 min, 5 min, 30 min, 2 h, 6 h, 12 h and 24 h, then fail; a webhook
that fails for 3 days SHALL be turned off. "Retry" SHALL queue a failed
delivery again. No URL path, body or secret SHALL be in a log or a span.

#### Scenario: AC2 a signed call reaches the receiver

- **WHEN** an item of unit A is created and a trigger of unit A calls a
  local HTTPS server
- **THEN** the server gets one call whose signature checks with the secret,
  and no event of unit B

#### Scenario: AC3 retries and turning off

- **WHEN** the receiver answers 500, then 410
- **THEN** the delivery is tried again at the planned times, and the 410
  turns the webhook off

### Requirement: Webhooks and triggers for administrators only

Only an administrator (or every caller with sign-in off) SHALL read and
change webhooks, triggers and deliveries; other roles SHALL get 403 and
read no row. Every change SHALL be kept in `notify.history` with its actor.

#### Scenario: AC4 a product owner reads nothing

- **WHEN** a product owner lists the webhooks or the triggers
- **THEN** the answer is 403
