# Components of applications

## Why

Roadmap phase 8, item 8.1, the first step of "Application delivery sources
and API map" (design `docs/design/application-sources-and-api-map.md`,
sections 3.1, 3.2, 3.5 and 7). An application has several parts that are
built and deployed on their own (a back end, a front end, a batch). Cairn
needs this level, the component, to attach the repository, the Sonar
project and the packages later (8.2), to receive the SBOM of a build (8.6),
and to map APIs (8.10). The owner chose the name `component` and asked for
8.1 right after phase 5, with hand links only. Decisions in
[ADR 0049](../../../docs/adr/0049-components-and-instance-of.md).

## What changes

- Migration 0053 (metamodel data, ADR 0026 pattern, and one function):
  - the class `component` (kind, language, build tool, folder in the
    repository) and three lookup lists;
  - the relationship type `instance_of` from an application instance or an
    OpenShift workload to a component; impact flows from the component to
    its instances; an application `contains` its components (impact to the
    application); an application or a component `depends_on` a component;
  - identifier kinds `git_url`, `maven_coordinates`, `npm_package`,
    `image_repository`, `sonar_project_key`, `k8s_workload`;
  - a new normalization mode `git_url` in `cmdb.normalize_identifier`.
- API: new `GET /cis/{ci_id}/components`; the mode `git_url` in
  `GET /identifier-kinds` (OpenAPI and the UI client regenerated).
- Screen: a "Components" section on the page of an application, loaded on
  first use.
- Large seed: 40 components with their Git URLs and instances.

## Out of scope

- Links from records of the delivery tools (8.2), connectors (8.3 to 8.8),
  suggestions (8.9), APIs (8.10).
- A seeded uniqueness rule on `git_url` (suggested only, ADR 0026).
