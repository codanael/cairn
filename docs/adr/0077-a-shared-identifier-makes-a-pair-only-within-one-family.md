# ADR 0077: A shared identifier makes a duplicate pair only within one family

- Status: accepted
- Date: 2026-12-18

## Context

ADR 0024 pairs live items that share a normalized identifier. In the lab this
gave four false pairs. A Kubernetes cluster and its namespace `kube-system`
share a `cloud_resource_id` (ADR 0036 uses the UID of that namespace as the
key of the cluster, and this stays). Four simulated servers of one vCenter
share one `serial_number`. A placeholder serial such as "To be filled by
O.E.M." has the same effect.

## Decision

- **One family.** Two items share an identifier as a pair only when their
  classes have the same first class below the root (`host` for a server and a
  virtual machine; a container platform and a namespace are two families).
- **One source, three items.** When one source gives the same value to three
  items or more, those holders make no pair: the source shows it does not
  tell the items apart. Two items from one source (a rename that made a
  second item) and any number of items typed by hand or from different
  sources are still paired.
- The change is in the one SQL statement of the report (`cmdb/store.py`),
  so the count of "To do" and the report give the same number. No migration.

## Consequences

- A real duplicate hidden among three or more items of one source and one
  value is not shown. Fix the value or the source; the names are still
  compared.
- Matching in `recon` is not changed: a record whose identifier is held by
  several items already matches several items and goes to the review queue
  (`recon.match_run`, migration 0033), it is never joined.
