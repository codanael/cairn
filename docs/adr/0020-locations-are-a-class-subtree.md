# ADR 0020: Locations are a subtree of CI classes, linked with located_in

- Status: proposed
- Date: 2026-12-09

## Context

Roadmap item 2.6 closes the gap "Locations (sites, buildings) linked to
CIs". iTop has a location tree. The roadmap already says that locations
stay CIs, because a datacenter failure has impact
([ADR 0015](0015-people-are-not-cis.md)). Cairn has one place class since
migration 0005: `datacenter`, a child of the root class `ci`, with the
relationship type `located_in` (impact flows from the place to what is in
it) and the rule host `located_in` datacenter, at most one.

Three questions are left: how the place classes form a tree, how places
nest, and where the datacenter fits.

| Option | For | Against |
| --- | --- | --- |
| An abstract class `location` with `site`, `building`, `floor`, `room`, and `datacenter` moved under it (chosen) | One subtree: a rule, a test or a query on `location` covers every place, datacenters included. | The class tree is immutable once created (migration 0002); the move needs that check turned off once. |
| The same classes, `datacenter` left under `ci` | No change to an existing class. | Every rule, the tree query, the location path and the HA walk name two classes; a new kind of place would have to be added to each. |
| Places in their own module, outside the CIs | A simpler table. | Against the roadmap: places would have no impact, lifecycle, owner or history. |

## Decision

- **Classes are data** (migration 0019): an abstract `location` under `ci`,
  with `site`, `building`, `floor` and `room`. `datacenter` moves under
  `location` (its path becomes `ci.location.datacenter`). The migration
  turns off the trigger `ci_class_path` for this move only. Datacenter CIs,
  their relationships, their history and the rights on them do not change:
  rules and rights follow class paths.
- **Attributes**: a site, a building and a datacenter have an address,
  postal code, city and country (an ISO 3166-1 alpha-2 code, as text); a
  site also has a latitude and a longitude; a floor has a level. All are
  optional.
- **Places nest with `located_in`**, the type that already places hosts,
  not with `contains`: one type, one direction of impact (the place fails,
  what is in it is impacted). The rules: room in floor, building or
  datacenter; floor in building; building in site; datacenter in site or
  building; a host in any place. Each rule allows one target, so a CI is in
  one place at most, and the rules allow no cycle.
- **Impact** follows `located_in` at every level, as before. `cmdb.ha_eval`
  now walks down through places too, so the outcome of a site failure for an
  application is computed like that of a datacenter failure.
- **Reads follow read isolation** (ADR 0017): places are CIs, so their
  owner organization and the policies apply. Shared places usually belong to
  the IT department, marked `shared_read`. `GET /locations/tree` and the
  `location_path` of a CI are read as the caller: a place of another unit is
  left out, a place under it becomes a root of the tree, and a location
  path stops below it. No new SECURITY DEFINER function.

## Consequences

- A new kind of place (a rack, a region) is an insert under `location`,
  with its rules.
- The single points of failure report still tries hosts and datacenters
  only, not sites or buildings; a later change can add them.
- Moving the datacenter class again needs the same care; the migration
  says how to undo it.
- The small demo estate gets no new places, only a city and a country on
  its datacenters: `tests/test_ui_backend.py` (AC13) pins its number of
  classes, and tests are append-only. The large seed puts each datacenter in
  a building of a site, with two rooms.
