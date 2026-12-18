# Phase 7, step 3: ticket links with a URL template

## Why

Roadmap item 7.4: people keep the tickets of an outside tool (Jira, GLPI)
with an item, and find the items of one ticket. The vision says Cairn
links to tickets by reference and does not run a service desk. Every
change set already has a `ticket_ref`. The owner decided (answers of
2026-12-12) that files and links stay with the people who may change the
item, and that no ticket tool is seeded.

## What changes

- Migration 0081: `collab.ticket_system` (code, name, URL template with
  `{ref}`, optional pattern of references, default, on or off;
  administrators only) and `collab.ci_ticket` (item, tool, reference,
  optional label); `collab.ticket_url` builds the address with the
  reference percent-encoded; versions in `collab.history` (kinds `ticket`
  and `ticket_system`); the ticket links in the delete preview.
- Nine endpoints: `GET`, `POST /ticket-systems`, `PATCH`, `DELETE
  /ticket-systems/{code}`; `GET`, `POST /cis/{ci_id}/tickets`, `DELETE
  /tickets/{ticket_id}`; `GET /tickets?system=&ref=`; `GET
  /ticket-links?ref=` (the address of the ticket of each change in the
  default tool, decided by the database).
- UI: the block "Tickets" in "Files and links" (`ci-tickets.ts`), the page
  "Ticket tools" (`ticket-tools.ts`, Administration area, group System),
  and the ticket of a change as a link in the history of an item.
- ADR 0069.

## Out of scope

- Reading the state or the title of a ticket from the tool: Cairn never
  calls it.
- Ticket links on people, vulnerabilities or sync runs.
