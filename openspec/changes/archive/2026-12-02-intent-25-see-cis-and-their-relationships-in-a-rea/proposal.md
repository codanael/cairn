# See CIs and their relationships in a read-only web UI

## Why

Intent #25: the owner cannot look at the data in Cairn. The API cannot even list CIs, and the sandbox database is
empty. This adds the read endpoints, a first read-only Angular UI, and fictional demo data.

## What changes

- `GET /cis` (search, class filter, paging), `GET /cis/{id}/relationships`, `GET /classes`; a trigram index serves
  the name search (migration 0006). `openapi.json` is updated.
- Angular UI under `ui/`: list, detail with attributes, relationships grouped by type and direction, history.
  A TypeScript client is generated from `openapi.json`.
- The API image builds the UI in a `hi/nodejs` stage and serves it at `/ui/`; `/` redirects there.
- `make check` runs the Angular lint, unit tests and build in the check image (now with Node.js).
- `python -m cairn.demo` and an optional Helm Job load about 30 fictional CIs. Off by default, on for the
  throwaway-database sandbox deploy.

## Out of scope

Creating, editing or deleting in the UI, sign-in (#12), graph pictures, impact and single point of failure
screens, dashboards, mobile layout.
