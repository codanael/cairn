# ADR 0065: An application may provide an API

- Status: proposed
- Date: 2026-12-16

## Context

ADR 0051 made an API an item, provided and consumed by components only.
The owner saw APIs that "live on their own", with no link to what exposes
them (design note "APIs and the CIs that expose them", 2026-12-16). Two
causes: some APIs have no component in Cairn (bought software, an old
application that nobody split into components), so no link was possible;
and nothing showed an API with no provider.

Other tools: Backstage links an API to a component; LeanIX links an
interface to one provider application. Both keep the API as its own item.

## Decision

- **Keep the API as an item, provided by a component** (ADR 0051). A
  component stays the normal way.
- **An application may provide and consume an API, as a fallback.**
  Migration 0072 adds the rules `provides` and `consumes` from `application`
  to `api`. The types do not change: a bad application takes its API down,
  a down API hits the application that consumes it. The attributes of
  `consumes` work the same.
- **Where an API runs** reads, for an application provider, the
  application instances it `contains` (for a component: its
  `instance_of` items).
- **No hard rule on providers.** An API may have no provider (a planned API,
  an import in progress) and may have several (a move from an old component
  to a new one). Two data quality rules show them instead:
  `api-without-provider` (active or maintenance, no active or maintenance
  provider) and `api-with-several-providers` (2 or more).
- The API page offers "Add a provider"; the application page offers to add
  an API it provides or consumes itself.

## Consequences

- When the components of an application become known, a person moves the
  links from the application to the component. Nothing does it for them.
- An application can now be both a provider through its components and a
  provider itself. The impact walk visits an item once, so impact is not
  counted twice.
- The derived instance links of roadmap 8.11 must also read application
  providers.
