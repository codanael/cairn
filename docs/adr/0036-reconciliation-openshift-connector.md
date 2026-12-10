# ADR 0036: Reconciliation: the OpenShift connector

- Status: proposed
- Date: 2026-12-10

## Context

Step 12 of phase 4 (roadmap 4.7). Cairn runs on OpenShift and must know
the clusters, their nodes, namespaces, workloads and images, so that a CVE
in an image reaches the business services. The container class pack
(migration 0024) has the classes, the identifier kind `image_digest` and
the relationship rules. The toolkit of ADR 0035 runs a connector in the
worker. No new dependency (ADR 0004).

## Decision

- **Plain HTTPS, standard library.** urllib with the token of a read-only
  service account (the secret of the source). TLS is checked, with a CA
  file when set. No redirect is followed, so the token goes only to `url`.
  No proxy unless `use_proxy`. `http` is only accepted for a loopback
  address (tests). No client library. One call ends within `timeout`
  seconds and reads at most 256 MB; a list holds at most 1,000,000 items.
  The body of a refusal is not read, and an answer is never quoted in an
  error.
- **Lists in pages.** Every list uses `limit` and `continue`. A list whose
  continue token expired (410) is read again from its start, at most twice.
  All lists are read before the first record is sent: a failing list
  aborts the run, and a full run is never half a cluster.
- **One source per cluster.** Five record types, all sent in full. The key
  is the Kubernetes UID, also the identifier `cloud_resource_id`. The
  platform key is the UID of `kube-system`. An image is keyed by its
  digest (identifier `image_digest`), found in the pods (`imageID`) of the
  workloads and in templates that name a digest.
- **Names hold the cluster.** `<cluster>/<namespace>` and
  `<cluster>/<namespace>/<workload>`, so the match by name inside an
  organization never joins two clusters.
- **Links use the types of the pack.** Namespace `runs_on` platform,
  workload `runs_on` namespace, workload `uses_image` image, node
  `member_of` platform. No new relationship type, so no migration.
- **Owner from a record field.** Namespaces and workloads carry `owner`
  (the namespace label `owner_label`, default `cairn.io/owner`) and
  `namespace`. The owner rules of the source (ADR 0029) use them. The
  connector ships no rule: organizations are local data.
- **Default mapping as data.** Nodes map to `virtual_machine`; an
  administrator can change it.

## Consequences

- A renamed cluster (`cluster_name`) renames its items on the next run.
- An image seen by two clusters is two items unless an administrator adds
  the identification rule `container_image`: `image_digest`, global.
- Pods are read to find image digests: on a large cluster the job reads
  every pod once per run, in pages.
- Bare pods, Jobs and CronJobs are not workloads here.
- Node names do not carry the cluster name, so a node can match the VM of
  vCenter by host name. Two clusters with the same node names in one
  organization share these items.
- Undo: delete the module `cairn.recon.openshift` and its entry in
  `CONNECTOR_MODULES`. Sources of this connector then fail with "this
  worker has no connector named openshift".
