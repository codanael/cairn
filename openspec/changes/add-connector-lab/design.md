# Design

The full design is [docs/design/connector-lab.md](../../../docs/design/connector-lab.md);
the decisions are the owner's, taken on 2026-12-17. The short version:

- **One kind cluster** holds Cairn (from `deploy/helm/cairn`, with
  `route.enabled: false` and `auth.mode: open`, PostgreSQL from
  `cairn-dev-postgres`) and the simulators, so there is one kubeconfig, one
  network and one estate.
- **Samba AD DC** seeded from LDIF (OUs, users, groups, disabled accounts),
  LDAPS with a lab certificate: the `active_directory` path is the target.
- **vcsim** seeded by script (datacenter, clusters, hosts, VMs, folders,
  resource pools, an `Owner` tag category), HTTPS with a lab certificate.
- **A lab CA generated per run** by `lab/ca.sh`; nothing secret in git. The
  kind API server certificate comes from kind's own CA secret.
- **The estate is fixed and shared**: the same organizations and people
  across the AD and the CMDB, and Cairn's own workloads registered as
  a source.
- **Proof**: `lab/scenarios.py`, six scenarios (up, people, virtual,
  workloads, a dead source, idempotence), run by hand and later by a manual
  CI job.
