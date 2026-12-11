# ADR 0049: Components and `instance_of`

- Status: proposed
- Date: 2026-12-11

## Context

Roadmap item 8.1, the first step of phase 8 ("Application delivery sources
and API map", design `docs/design/application-sources-and-api-map.md`,
sections 3.1, 3.2, 3.5 and 7). The owner decided on 2026-12-10 that the
level between an application and its instances is called `component`, that
8.1, 8.2 and 8.10 come right after phase 5, and that they work with hand
links only, before any connector. A component is what one repository
builds into one artifact (a Java back end, an Angular front end, a batch).
It is the anchor of the build-time links of 8.2 (repository, Sonar project,
packages) and of the SBOM of 8.6. The design left one question to this
ADR: a new type `instance_of`, or `contains` read from the component side,
and whether it carries impact. No new dependency, extension, table or
SECURITY DEFINER function.

## Decision

### The class: a class pack (ADR 0026)

- Migration 0053 adds the class `component` under `ci`, as data and without
  metamodel history: a kind (lookup list `component_kind`: back end, front
  end, batch, library, other), a language (`programming_language`), a build
  tool (`build_tool`) and the folder of the build in the repository
  (`repository_path`). The codes must be free, as in ADR 0026; a list that
  an administrator made already is used as it is.
- A component is a CI: an owner organization, contacts, documents, history,
  row level security. Product owners create, change and link components
  through the `ci` right; no new right.
- **Tenancy (design 3.5).** A component belongs to the organization that
  builds it, usually the IT development organization. When that
  organization is `shared_read`, every unit reads the component; only the
  builders change it. Each instance belongs to the unit it runs for. A unit
  may link its own instance to a shared component (write scope on one end,
  read scope on the other, ADR 0017).

### `instance_of`: a new type, impact to the instance

- A new relationship type `instance_of` ("is an instance of" / "has
  instance"), from an `application_instance` or an `openshift_workload` to
  a `component`, any number of components per instance (one instance may
  run several components, as an instance of the whole application did
  before).
- **Not `contains` from the component side.** `contains` already means
  "application contains instance", and the HA evaluation reads it so
  (`cmdb.ha_eval` counts the instances an application contains). A second
  meaning would mix the two, and a component would show as a container of
  workloads. A type of its own keeps each walk exact.
- **Impact flows to the instance** (`to_source`, as `uses_image`), not
  "no impact" as the design first said. A component is code: when it is bad
  (a broken build, a vulnerable library), every instance that runs it is
  hit, then the applications and the business services. This is the path
  the phase 5 design asks for ("an SBOM on a component reaches its
  instances through the graph"): the CVE ranking (`vuln.ci_reach`, the walk
  `cmdb.impacted_by_set`) reaches the instances of every unit from one SBOM
  on the component, with no change in `vuln`. Each unit then sees only its
  own instances and services. A failed instance does not reach its
  component.
- **An application `contains` its components**, with no impact (a rule
  override `none`). A bad component reaches its application through its
  instances: down when all of them run it. Impact on this link would put
  the components in the same group of alternative providers as the
  instances (`contains`, `any_of`, grouped by type in
  `cmdb.impacted_by_set`): a healthy component would then keep the
  application only degraded when the host of every instance fails. A
  component with no instance recorded runs nowhere and reaches nothing.
  The HA evaluation still reads only instances.
- An application or a component may `depends_on` a component of another
  application: a shared library or a shared service (design 3.4). The API
  links of 8.10 (`provides`, `consumes`) come later.

### Identifier kinds, and Git addresses in one form

- New kinds (data, ADR 0024): `git_url`, `maven_coordinates` (exact),
  `npm_package` (exact), `image_repository` (lower case),
  `sonar_project_key` (exact) and `k8s_workload` (exact). `image_digest`
  (migration 0024) and `file_sha256` (migration 0043) exist already. A
  component holds the build-time keys, an instance or a workload the
  run-time keys.
- **A new mode of normalization, `git_url`.** The same repository is
  written many ways: `https://git.corp/pay/api.git`,
  `ssh://git@git.corp:7999/pay/api`, `git@git.corp:pay/api.git`. The mode
  drops the scheme, the user, the port, the query, the `.git` and the `/` at
  the end, turns the `:` of the SSH form into `/`, and puts the host in
  lower case: all of them become `git.corp/pay/api`. An IPv6 host stays in
  its brackets (`[2001:db8::1]/pay/api`). The path keeps its
  case, as the design says: some Git servers tell `Api` from `api`. A value
  with a space or with no path is refused. `cmdb.normalize_identifier` is
  replaced in full; the other modes give the same values, so no stored
  value changes.
- **No uniqueness rule is seeded** (ADR 0026: an existing UI test reads a
  new database as having no rule). Suggested: `git_url` global on
  `component`, when no repository builds several components. A repository
  that builds several components (the owner said some do) gives each
  component the same Git URL and its own `repository_path`; the rule then
  stays off, and the record per build folder of 8.4 keys the link instead.

### The screen

- The page of an application gets a "Components" section: each component
  with its kind, language and build tool, its keys in the delivery tools
  and its instances (with their environment); then the instances of the
  application that are linked to no component, so the gaps show. A
  component of another organization says whose it is.
- One read, `GET /cis/{ci_id}/components`, one statement as the caller: a
  unit sees its own instances of a shared component, never those of another
  unit, and nothing counts them.
- The section is a chunk of its own (`@defer`), loaded only on the page of
  an application. It is placed after the other sections, before the
  history. Components are made with the usual form ("New component" opens
  it with the class chosen) and linked with the usual "Add a relationship".

## Consequences

- 8.2 links records of the delivery tools to components; 8.6 sends the SBOM
  of an artifact to the component or to the instances by hash, and the
  ranking follows `instance_of` with no change.
- The large seed has 40 components (an API and a UI for 20 applications),
  each with a Git URL, linked to the prod and test instances and to 20
  OpenShift workloads.
- Admins may add a uniqueness rule on `git_url`, `maven_coordinates` or
  `image_repository` from the "Uniqueness rules" page when their estate has
  no mono-repository.
- The class cannot be removed without a migration; an administrator can
  deprecate it (ADR 0020).
