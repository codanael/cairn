# Brief p9s1, part 2: false duplicates

Plan: [phase9-usability.md](../design/phase9-usability.md), row p9s1.

## The problem

The lab shows four pairs in `GET /reports/duplicates`, all wrong:

1. A Kubernetes cluster and its namespace `kube-system` share a
   `cloud_resource_id`. ADR 0036 uses the UID of `kube-system` as the key of
   the cluster, which is right for the key. Two items of kinds that can never
   be the same thing are not duplicates.
2. Three servers share one `serial_number` with a fourth one (simulated hosts).
   A serial shared by several items of one source says nothing about which of
   them are the same.

## To build (migration 0090 if SQL changes)

- The report, its count and the item page no longer show these pairs. Real
  duplicates stay: the same server from two sources, a server and a virtual
  machine with one serial.
- Check that matching in `recon` does not join items on such a shared serial.
  If it does, it goes to the review queue. Say what you found.
- A value shared by many items is worth one line for an administrator, if a
  place for it exists today. No new screen.

## Done when

Tests for both false cases and for the real ones, a plan check if the query
changed, `make check` passes.
