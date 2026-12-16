# Delta for reconciliation

## ADDED Requirements

### Requirement: The OpenShift connector reads a cluster

The connector `openshift` SHALL read one cluster through its API server with the token of a read-only service account,
read by the name of the secret of the source. It SHALL check TLS (with a CA file when set), follow no redirect, read
every list in pages (`limit` and `continue`), and log counts only, never the token or a payload. It SHALL send the
record types `platform`, `node`, `namespace`, `workload` and `image` in full. The key SHALL be the Kubernetes UID, sent
as the identifier `cloud_resource_id`; an image SHALL be keyed by its digest, sent as the identifier `image_digest`.
A namespace SHALL run on the platform, a workload SHALL run on its namespace and use its images, a node SHALL be a
member of the platform.

#### Scenario: AC1 the items of a cluster are created

- **WHEN** the job `recon.collect` of an `openshift` source runs against a fake API server that answers in pages, and
  its first run is approved
- **THEN** the platform, the nodes, the namespaces, the workloads and the images are items, with their identifiers and
  links; a second run changes nothing

#### Scenario: AC2 a namespace label sets the owner organization

- **WHEN** the source has an owner rule on the field `owner` (the namespace label `owner_label`) or on the name prefix
  of the field `namespace`
- **THEN** the namespace and its workloads belong to the organization of the rule; the other items belong to the
  organization of the source

#### Scenario: AC3 two units each see only their namespaces

- **WHEN** the checks of reads and writes are on, and two users have a read grant on one unit each
- **THEN** each user lists only the namespaces and workloads of their unit

#### Scenario: AC4 the token goes only to the API server

- **WHEN** the API server answers with a redirect, or its certificate is not signed by the CA file
- **THEN** the collect fails, no call goes to the other address, and no error or log holds the token
