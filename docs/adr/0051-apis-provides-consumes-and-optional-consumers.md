# ADR 0051: APIs, `provides` and `consumes`, and optional consumers

- Status: proposed
- Date: 2026-12-11

## Context

Roadmap item 8.10, the third step of phase 8 (design
`docs/design/application-sources-and-api-map.md`, sections 5.1 to 5.5, 3.2,
7 and 9.1). The in-house APIs call each other. We want to know which
components provide an API and which consume it, what breaks when an API is
down, and who still uses an old version. The design chose option B: an API
is an item. The owner decided on 2026-12-10 that the map holds HTTP APIs
only, that the `api` items stay per contract and major version (about 3,000
API instances, far fewer contracts), and that 8.10 works with hand links
only. The design left one question to this ADR: should the criticality of a
consumer change the impact walk? Declarations from `.cairn.yaml` and the
links per environment (8.11), and observed flows (8.12), come later. No new
dependency, extension, table or SECURITY DEFINER function.

## Decision

### The class `api`: a class pack (ADR 0026)

- Migration 0055 adds the class `api` under `ci`, as data and without
  metamodel history: a style (lookup list `api_style`: REST, SOAP, gRPC,
  GraphQL), the major version (`version_major`, a whole number), the
  address of its specification (`spec_url`), its base path and who may call
  it (`visibility`, lookup list `api_visibility`: internal, partners,
  public).
- **One item per contract and major version.** `payments-api v1` and
  `payments-api v2` are two items: consumers move from one to the other.
- **Versions by code.** The new identifier kind `api_id` (exact) is the
  code of the API in its specification or gateway. Its major versions share
  the code, so no uniqueness rule is seeded on it. The "Other versions" of
  an API are the live APIs that share one of its `api_id` values.
- **Status through the lifecycle.** No new lifecycle state: a deprecated
  version is in `maintenance` (it still serves, so it still carries
  impact), a version not yet live is `planned`, an old one `retired`. A
  new state would show for every class; the design allowed both.
- The owner of an API is a contact, as for any item, usually the team of
  the provider. An API belongs to the organization that builds it
  (design 3.5); with `shared_read`, every unit reads it.

### `provides` and `consumes`

- Two new relationship types, both only from a `component` to an `api`
  (rules): `provides` ("provides" / "is provided by"), and `consumes`
  ("consumes" / "is consumed by"). Rights, write scope, row level security
  and history are those of every relationship (`link` right; the caller
  writes one end and reads the other, ADR 0017). A unit may declare that
  its component consumes a shared API without the right to change the API.
- Links between instances per environment are not here: they are derived
  in 8.11. Until then the map is logical (component level), and an
  instance is reached through `instance_of` (ADR 0049).
- `consumes` has attributes (ADR 0025): `criticality` (lookup list
  `consumer_criticality`: blocking, degraded, optional), `protocol` (the
  list `protocol` of migration 0023), `auth` (lookup list `api_auth`:
  mutual TLS, OAuth 2, API key, none), `since_version` and `notes`. None is
  required. `provides` has none.

### How a down API affects its consumers

- **Impact flows from the provider, through the API, to every consumer.**
  `provides` flows to its target (a bad component takes its API down);
  `consumes` flows to its source (a down API hits its consumer). From the
  consumer, impact goes on as before: to its instances (`instance_of`),
  then the applications and the business services. So the impact of an API
  answers "what breaks if this API is down", and the CVE ranking of phase 5
  reaches the consumers of a vulnerable provider with no change in `vuln`.
- **The criticality of the link softens the walk** (the "small change to
  the walk" the design asked for). Both walks, `cmdb.impacted_by_set` and
  `cmdb.depends_on_set`, are replaced in full and read the attribute
  `criticality` of each relationship:
  - `blocking`, or no value: as before. The consumer is down when the API
    is down. No value means blocking, so a link declared in a hurry never
    hides impact.
  - `degraded`: the consumer is hit, but this link never makes it `down`,
    only `degraded`, and what it serves is degraded too. In the severity
    computation such a provider counts for "impaired", never for "down"
    (an `any_of` group with such a link is never lost).
  - `optional`: the link carries no impact. The walk stops there: the
    consumer is not listed in the impact of the API, the API is not in the
    dependencies of the consumer, and the impact graph draws no edge for
    the link. The consumer still shows in the API map and in the lists.
- The rule reads the attribute `criticality` of any relationship type that
  defines one. Only `consumes` does today; an administrator who adds an
  attribute `criticality` with these values to another type gets the same
  behaviour. Other values change nothing.
- Without this rule every consumer would show as hit, including a report
  batch that only reads the API once a night. The other choice, a type of
  its own for optional consumers, would split one fact in two and break the
  lists of consumers.
- The stored reach of the CVE ranking (`vuln.ci_reach`) follows at its
  next refresh, as for any change of the graph.

### Reads and screens

- `GET /cis/{ci_id}/apis`: for a component, the APIs it provides and
  consumes; for an API, its providers, its consumers (with the label of the
  criticality, protocol and authentication of each link) and its other
  versions. One statement as the caller.
- `GET /cis/{ci_id}/api-map`: the graph of `provides` and `consumes` around
  an application (its components first), a component or an API, bounded
  (default 4 steps, at most 10; at most 500 nodes, the nearest first), as
  ADR 0022 asks. Each node has a column (`layer`): a provider one column
  left of its API, a consumer one column right, so the drawing reads as a
  call goes. Unlike the impact graph, this walk runs as the caller (it is
  a map, not an impact answer): items and links of organizations the
  caller may not read are not walked, not drawn and not counted. The
  impact view still counts them. No new walk function in SQL and no new
  SECURITY DEFINER function.
- The item page gets an "APIs" section (a chunk of its own, `@defer`): on a
  component, "Provides" and "Consumes" with a form to add one (the form
  "Add a relationship", limited to these two types) and "Remove" on each
  row; on an API, "Providers", "Consumers" with the attributes of each
  link, and "Other versions"; on an application, a component or an API,
  "Show the API map". The map reuses the graph drawing of ADR 0022; a
  dashed arrow is an optional consumer. The impact view of 2.5 is the
  Impact tab of an API.
- No "API page" of its own: the item page of class `api` is it (the design
  says so). Tabs are sections, as everywhere on the item page.

## Consequences

- 8.11 derives `depends_on` links between instances per environment from
  this map, and reads declarations from `.cairn.yaml` as suggestions.
- 8.12 compares observed flows with this map.
- The large seed has 20 APIs: the API component of application n provides
  API n, its UI component consumes it (blocking), and the API component of
  application n+1 consumes it (degraded or optional).
- The walk reads one more key of `ci_rel.attrs` per edge; the plans of the
  impact and dependency walks do not change (no new join).
- The class and the types cannot be removed without a migration; an
  administrator can deprecate them (ADR 0020).
