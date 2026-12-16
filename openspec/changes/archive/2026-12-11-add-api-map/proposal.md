# The API map, by hand

## Why

Roadmap phase 8, item 8.10 (design
`docs/design/application-sources-and-api-map.md`, sections 5 and 7). The
in-house APIs call each other. People need to see which components provide
an API and which consume it, what breaks when an API is down, and who still
uses an old version. The owner asked for 8.10 right after 8.1 and 8.2, with
hand declarations only. Decisions in
[ADR 0051](../../../docs/adr/0051-apis-provides-consumes-and-optional-consumers.md).

## What changes

- Migration 0055 (metamodel data, ADR 0026 pattern, and two walks):
  - the class `api` (style, major version, specification, base path,
    visibility) with two lookup lists, and the identifier kind `api_id`;
  - the relationship types `provides` and `consumes`, from a component to
    an API, with the attributes of a consumer on `consumes` (criticality,
    protocol, authentication, since version, notes) and two lookup lists;
  - `cmdb.impacted_by_set` and `cmdb.depends_on_set` read the criticality
    of a link: `degraded` never makes the consumer down, `optional`
    carries no impact.
- API: new `GET /cis/{ci_id}/apis` and `GET /cis/{ci_id}/api-map`; the
  impact graph draws no edge for an optional link (OpenAPI and the UI
  client regenerated).
- Screen: an "APIs" section on the page of an application, a component or
  an API, loaded on first use, with the API map drawn on demand.
- Large seed: 20 APIs with their providers and consumers.

## Out of scope

- Declarations from `.cairn.yaml` and links between instances per
  environment (8.11), observed flows and the "API map gaps" report (8.12).
- Kafka topics and queues (HTTP APIs only, owner, 2026-12-10).
