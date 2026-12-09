# ADR 0027: Reconciliation: sources, runs and the identity of a run

- Status: proposed
- Date: 2026-12-09

## Context

Phase 4 of the roadmap reconciles data from several sources (vCenter, the
directory, OpenShift, files). The phase 4 design proposes 13 steps; this is
step 1 (roadmap 4.1, part 1): where sources, runs and raw records live, how
a source sends its records, who may send and read them, and as whom a run
will write. These choices are hard to change once connectors exist.

Facts that shape them:

- The lists of SECURITY DEFINER functions in the tests are exact sets, and
  tests are append-only: a new definer function cannot pass CI.
- The leak suite of `tests/test_tenancy_rls.py` calls every GET of
  `openapi.json` and knows only some path parameter names (`code`, `name`,
  the CI and party ids).
- A grant may name a Keycloak subject (machine clients, ADR 0017).

## Decision

- **A module `recon`, schema `recon`**, with its own `api.py` and
  `store.py`. It uses the session and change sets of the cmdb module (as
  the party module does), reads organizations through
  `party.organization_info` and change sets through `cmdb.change_set_info`.
  No foreign key leaves the module, except `source_record.ci_id` to
  `cmdb.ci` (ADR 0003 allows it).
- **A source** (`recon.source`) has a code that never changes, a kind
  (`file`, `push`, `connector`; one `manual` source is seeded for edits by
  hand, step 3), a default owner organization (an active organization,
  checked by a trigger), the Keycloak subject of its machine client, the
  roles its runs write with (default `importer`), and the settings of later
  steps (priority, missing policy, safety stop limits, first run approval).
  The roles never include `admin` (a check): a run writes as a normal
  client. A change of the settings alone also moves the source's
  `row_version`, so two administrators get 409 instead of overwriting each
  other.
  Only administrators add and change sources (CMD03). Every change of a
  source and of its settings is a row of `recon.config_history` with the
  change set. A source is never deleted in this step: it is turned off.
- **Settings name secrets, never hold them.** `recon.source_config` holds the
  connection settings and the name of the secret; a key that looks like a
  password, a token or a secret is refused (CMD01): its last word (split on
  `_`, `-`, `.` and camelCase) is `password`, `passwd`, `pwd`,
  `passphrase`, `secret`, `token`, `apikey`, `credential(s)` or `bearer`, or
  it ends with `api key`, `private key`, `access key` or `secret key`. Keys
  that name where a secret is (`token_url`, `token_file`,
  `password_attribute`) are allowed. A URL with a password
  (`ldaps://user:pw@host`) is refused too. The secret itself stays
  in an OpenShift Secret of the worker.
- **The push API.** `POST /sources/{code}/runs` opens a run,
  `POST /sources/{code}/runs/{run_id}/records` stores a batch (at most 5,000
  records, 10 MiB), `POST .../complete` closes it with the counts by type,
  `POST .../abort` gives it up. Each call is one statement (a function of
  `recon`). One run per source is open, loaded or in a later working state
  at a time (a unique index); a second `open` gets 422, also when two come
  at the same time.
  - **Records of an open run are staged.** A batch goes to
    `recon.run_record` (run, type, key). A batch is one upsert; a record
    already stored by this run with the same payload is not touched, so a
    batch sent twice (a retry after a timeout) changes nothing.
  - **Counts.** `complete` compares the counts the source sent with the
    staged records of the run. Equal: the records move to
    `recon.source_record` (source, type, key), the latest state of each
    record from runs that **completed**, not one copy per run; the hash of
    payload and links decides whether `last_changed_run` moves. Different:
    the run fails, its staged records are dropped, and the API answers 409
    after the state is saved. So a half-sent list never counts as a full
    one and can never retire the rest (step 6). The same `complete` again
    after a success (a retry) returns the run.
  - Batches and `complete` of one run lock the run row, so they run one
    after the other: a batch that comes after `complete` is refused.
  - **Body size.** The API reads the body of a batch itself, after the
    sign-in, and stops with 413 as soon as it is over 10 MiB (also a
    chunked body with no Content-Length).
  - A complete run waits in `loaded`: nothing reads the records yet. Step 2
    adds the job that matches them.
- **Who may send: the source's own identity.** An administrator, or a caller
  with the role `importer` whose token subject is the source's subject;
  with sign-in off, everyone, as for every write. The caller also needs
  write access to the source's organization while the check of writes is on.
  The database checks it (CMD03), from the change set of the request.
- **As whom a run will write (owner question 1).** The run copies the
  source's subject and roles when it opens (`run_as_subject`,
  `run_as_roles`). Later steps open each transaction of the run with
  `cmdb.begin_change` and these, so the class rights, the write scope
  triggers and row level security check the run as they check an API call.
  The worker is not a trusted writer: a mistake ends as a refused row, not
  as a write across tenants.
- **Who reads what.** Every table of `recon` has row level security. Sources
  hold no data of an organization: every role reads them, and their
  organization is shown only to those who may read it. Runs and records are
  read only by those who may **write** the source's organization: the raw
  records of a shared vCenter must not be readable by every unit, even if
  the shared organization is readable. Past runs and records follow the
  source's current organization; it cannot change while a run of the source
  is open or loaded. Settings: a policy that lets no
  scoped caller through (administrators are never scoped). History: no grant
  to `cairn_scoped`, and the API answers 403 to non-administrators.
- **No new SECURITY DEFINER function.** Everything in `recon` runs as the
  caller.
- **Ids in the query string.** New GET operations use only the path
  parameter `code`; a run is read with `GET /sync-runs?run_id=`, so the leak
  suite covers them with no change.

## Consequences

- A source whose subject has no grant on its organization cannot send while
  the check of writes is on: an administrator gives the subject a grant on
  the "Access by organization" page, as for the importer today.
- `recon.source_record` holds only records of runs that completed (counts
  equal): a run that fails or is cancelled while open changes nothing there.
  Step 2 reads the records of a loaded run from `source_record` where
  `last_seen_run` is that run, and finds the records it did not send (when
  the run is full) as those of its types with an older `last_seen_run`. A
  loaded run that is cancelled keeps its records in `source_record` (they
  arrived complete); the next run starts from them.
- The party module does not know that a source names an organization: an
  organization can be deactivated or deleted while a source names it. A
  source whose organization is inactive opens no run; a later step can add
  the check to the party module.
- A run in `loaded` blocks the next run of the source until step 2 matches
  it or someone cancels it: the records of the next run would otherwise
  overwrite the ones not yet matched. A source that sends every hour needs
  step 2 to keep up; until step 2 exists, its client cancels the loaded run
  before it opens the next one.
