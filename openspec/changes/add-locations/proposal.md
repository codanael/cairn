# Locations: sites, buildings, floors and rooms

## Why

Roadmap phase 2, item 2.6, closes the gap "Locations (sites, buildings)
linked to CIs"; iTop has a location tree. Locations stay CIs, because a
place that fails has impact (ADR 0015). Decisions in
[ADR 0019](../../../docs/adr/0019-locations-are-a-class-subtree.md).

## What changes

- Migration 0018 (metamodel data):
  - an abstract class `location` with `site`, `building`, `floor` and
    `room`; the class `datacenter` moves under `location`
  - address, postal code, city and country on site, building and
    datacenter; latitude and longitude on site; level on floor
  - `located_in` rules: room in floor, building or datacenter; floor in
    building; building in site; datacenter in site or building; a host in
    any place; one place per CI
  - `cmdb.ha_eval` walks down through every level of places
- API:
  - `GET /locations/tree`: every place, depth first, under the place it is
    located in, with the number of places and items in it; one statement,
    as the caller (read isolation)
  - `location_path` on CI read, create and update: the places the CI is
    in, outermost first
- Web UI: a Locations page with the tree, a Locations entry in the main
  navigation, and the location path on the item page.
- Large seed: each datacenter in a building of a site, with two rooms; the
  database servers are in the rooms. The small demo estate gets a city and
  a country on its datacenters only (its number of classes is pinned by a
  test).

## Out of scope

- Racks and positions in a rack.
- Places as candidates of the single points of failure report (hosts and
  datacenters only, as before).
- A map view of the GPS positions.
