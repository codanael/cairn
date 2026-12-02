# Describe high availability and find single points of failure

## Why

Product owners need to see which applications stop if one server, VM or datacenter fails, before it happens.
Cairn describes deployments; it does not detect incidents.

## What changes

- Migration 0005: classes `datacenter`, `cluster` (abstract), `vmware_cluster`, `redhat_cluster`,
  `windows_cluster`, `openshift_workload`; attributes `ha_enabled`, `replicas`, `ha_mode`; relationship types
  `located_in` and `member_of`; instances may run on several hosts or on a cluster.
- SQL: `cmdb.ha_eval` (stops, keeps working or unknown from stored data) and
  `cmdb.single_points_of_failure`.
- API: `GET /reports/single-points-of-failure`; `GET /cis/{id}/impact` gains `outcome` and `reason` per
  impacted item (existing fields unchanged).

## Impact

New migration, new endpoint, `openapi.json` updated (additive, not breaking).
