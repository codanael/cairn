# ADR 0069: Ticket links with a URL template, built in the database

- Status: accepted
- Date: 2026-12-17

## Context

Roadmap item 7.4: an item links to tickets of an outside tool (Jira,
GLPI, ServiceNow). The vision says Cairn links to tickets by reference
and does not run a service desk. Every change set already has a
`ticket_ref`. The web UI, and later the emails and webhooks of phase 7,
must show the same address for the same ticket. A reference comes from
people and from tools: it may hold `/`, `?`, `#` or spaces. The owner
decided (answers of 2026-12-12) that links stay with the people who may
change the item, and no tool is seeded (question 14 of the design).

## Decision

- **Two tables of the module `collab`** (migration 0081):
  `collab.ticket_system` (a code, a name, a URL template, an optional
  pattern of references, "the default", on or off) and
  `collab.ci_ticket` (an item, a tool, a reference of 1 to 100
  characters, an optional label; once per item, tool and reference).
- **The address is built by the database**:
  `collab.ticket_url(template, ref)` puts the reference, percent-encoded
  (every byte but letters, digits and `-._~`), in the place of `{ref}`.
  Every answer carries `url`. Cairn never calls the ticket tool.
- **A template** starts with `https://` or `http://`, holds `{ref}` once,
  after the host (not in the host nor its port), no other brace and no
  `javascript:`; with `{ref}` replaced, it passes the rule of web links
  (`collab.url_ok`).
- **A pattern** is a PostgreSQL regular expression that must match the
  whole reference (wrapped as `^(?:...)$`). It is checked to compile when
  it is saved, alone and wrapped: alone, so that unbalanced parentheses
  (`OPS-[0-9]+)|(.*`) cannot escape the wrapper. To keep a bad pattern cheap: at most 200 characters, no
  back reference (`\1` to `\9`, the one feature of the engine that can
  take exponential time), and a reference has at most 100 characters.
- **Rights**: who may change the item adds and removes its ticket links,
  as for web links (readers get 403). Only an administrator (or sign-in
  off) manages the tools; everyone reads them, since they hold no data of
  an organization. A tool with links is not deleted: it is turned off,
  and its links stay.
- **The ticket of a change** (`cmdb.change_set.ticket_ref`) is a link in
  the history of an item when a default tool is on and the reference has
  its form. The database decides: `GET /ticket-links?ref=a&ref=b` (1 to
  100 references; one longer than 100 characters gets null) gives the
  address of each in the default tool, or null. The history of an item
  asks it once for the distinct references of its rows. It reads only
  the tools, so it tells nothing about items. No change of `cmdb`.
- History in `collab.history`: kind `ticket` with the item, kind
  `ticket_system` with no item (`ci_id` is null for it only).

## Consequences

- A change of a template changes the address of every ticket of the
  tool at once: the address is never stored.
- `GET /tickets?system=&ref=` lists the items of one ticket that the
  caller reads, through the policy of `collab.ci_ticket` (the item must
  be visible, `cmdb.ci_info`), by the index `ci_ticket_ref`.
- A pattern is run only by PostgreSQL, never by the browser. Its
  regular expressions are not the ones of JavaScript, and a JavaScript
  regular expression backtracks: a pattern such as `([A-Z]+)+-[0-9]+`
  on a long `ticket_ref` (any writer sets it) could freeze the page. The
  form of a ticket link checks only plain rules (length, invisible
  characters) and shows the reason of the server.
- Rolling back: drop the two tables and the functions of migration 0081,
  delete the versions of kind `ticket` and `ticket_system`, and put back
  the policies of `collab.history` of migration 0079; nothing else
  refers to them.
