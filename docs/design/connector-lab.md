# Design: the connector lab

- Date: 2026-12-17
- Status: proposal; the owner answered every open question on 2026-12-17
  (section 2). Design only; the change that builds it is
  `openspec/changes/add-connector-lab`.

## 0. Summary

Connectors are tested today against fakes built in test code
(`tests/test_recon_openshift.py`, `tests/test_recon_ldap.py`): fast, in CI,
on every change. What the fakes cannot show is a connector against a system
that speaks the real protocol, with the real Cairn stack around it: run
approval, the missing policy, owner rules, party sync, cron schedules, and
what happens when the source dies mid-run.

The lab is that second layer: a local stack where Cairn runs the way it runs
on OpenShift (Helm chart on a kind cluster) beside simulated source systems,
on one internal network, with one small deterministic estate shared by all of
them. The vision already chose the direction ("Next sources": OpenLDAP,
vcsim, a local Kubernetes cluster); the owner refined it on 2026-12-17.

The lab is developer tooling under `lab/`. It is never part of `make check`
and never ships. Its proof is a scenario script that can be run by hand and,
later, by a manual CI job.

## 1. What it is for

1. End-to-end tests of the built-in connectors (`ldap` against Active
   Directory, `vcenter`, `openshift`) that unit fakes cannot give: real TLS,
   real pagination, real object models.
2. End-to-end tests of the pipeline around a connector: first-run approval,
   review of a dry run, mapping, owner rules, missing and grace policies,
   the grants check on teams, schedules, and a failing source.
3. A place to develop the next connectors (Tanium, Qualys, Jira Assets)
   against something that behaves like the real system before Cairn talks to
   it, and to reproduce owner reports ("the run did this, not that").

## 2. Decisions (the owner, 2026-12-17)

| Question | Answer |
|---|---|
| How Cairn runs in the lab | The Helm chart on a local **kind** cluster: the lab tests the deployment we ship, and Cairn is then itself an application of the lab CMDB. |
| Directory | **Samba AD** (a Samba AD DC), not OpenLDAP: the target in production is Active Directory, so the `active_directory` path of the connector is the one that must work. |
| Kubernetes | **kind** is enough. DeploymentConfig is deprecated, so no OKD: the `deploymentconfig` reading stays covered by the CI fake only. |
| vCenter | **vcsim**, approved before; already built in the check image from the pinned govmomi source. |

## 3. Shape

One kind cluster holds everything, so there is one kubeconfig, one network,
and cluster DNS names for all sources:

- **Cairn** from `deploy/helm/cairn`: API, worker, migrations job, with
  `route.enabled: false` (port-forward to reach the UI) and
  `auth.mode: open` (the lab has no Keycloak). PostgreSQL comes from
  `deploy/helm/cairn-dev-postgres`.
- **Samba AD DC** as a Deployment, seeded from LDIF at start: the OUs
  (`health`, `retail`, ...), 21 users (`sAMAccountName`, `mail`,
  `department`, `manager` links), 5 groups, 2 disabled accounts.
  It serves LDAPS on 636 with a lab certificate.
- **vcsim** as a Deployment, seeded by a script: 1 datacenter `dc1`,
  1 cluster, 4 hosts with BIOS UUIDs, 4 VMs with instance UUIDs and guest
  host names, a folder (`dc1/lab-legacy`), a resource pool, and an `Owner`
  tag category with the tags `health` and `retail`. HTTPS on 443 with a lab
  certificate.
- **The lab estate** is one fixed inventory, shared and deterministic: the
  same organizations (`Health`, `Retail`), the same people names across the
  AD and the CMDB. Cairn's own kind workloads are part of the estate: the
  lab registers its own cluster as a source, and Cairn appears in its own
  CMDB.

### TLS

Every connector checks TLS strictly, follows no redirect and uses no proxy,
so the lab needs a CA. `lab/up.sh` generates a lab CA and the certificates
of the simulators (Samba, vcsim) with `openssl`, mounts them, and gives the
CA to the Cairn worker; sources then name it by `ca_file`. The kind API
server certificate comes from kind's own CA secret. No key or certificate is
ever committed: the CA is generated per lab run and lives in the cluster.

### Secrets

The connectors' secrets (the AD bind password, the vcsim user, the kind
service-account token) go through the existing mechanism: a Kubernetes
Secret whose keys are the variables `CAIRN_SECRET_<secret_name>` of the
pods. The lab creates them at up; nothing secret is in git or in settings.

## 4. Scripts

```text
lab/
  README.md          how to run it, the prerequisites, the scenarios
  up.sh              kind cluster, chart, simulators, CA, secrets, sources
  down.sh            delete the cluster and everything with it
  expose.sh          the UI on localhost, or on an address you give
  images/            the Samba AD image
  manifests/         the simulators, the seed job and the estate of kind
  seed/              the LDIF and the seed script
  setup.py           the organizations, sources and owner rules
  scenarios.py       the end-to-end checks, one function per scenario
  ca.sh              the lab CA and the simulator certificates
```

`up.sh` also registers the three sources (kind `connector` sources with
their settings and secret names) so the lab is ready for the first run to be
approved; it does not approve anything itself, because the first-run
approval is part of what the scenarios test.

`scenarios.py` drives the checks against the running lab through the API
and reads the database where the API does not show something. It is the
proof of the change and the regression check for future connectors.

## 5. Scenarios

1. **Up.** Every simulator is healthy, Cairn answers, the three sources
   exist.
2. **People.** The AD source runs (dry run, then approve): people, teams
   and memberships appear in the party module; the owner rules on
   `department` and `ou` place them. Disabled AD accounts are marked inactive
   by the connector, but the party module creates no party for an account that
   was never active, so they do not appear.
3. **Virtual.** The vCenter source runs: clusters, hosts and VMs with their
   identifiers and `runs_on` / `member_of` links; owner rules by `tags.Owner`
   and `folder`; a VM removed in vcsim follows the missing policy after the
   grace.
4. **Workloads.** The kind source runs: platform, namespaces, nodes and
   workloads, owned by the `cairn.io/owner` label.
5. **A source dies.** vcsim is stopped and the collect runs: the run is
   aborted, nothing is written, the job fails with the kind of error only.
6. **Idempotence.** A second full run of each source changes nothing.

The CVE story (an SBOM landing on a lab VM and the impact list ranking it)
is a follow-up once the connectors are stable: it needs the estate to be
stable first.

## 6. Rules the lab keeps

- Nothing leaves the machine: no simulator calls out, no image is pulled at
  run time beyond the pinned ones fetched by `lab/up.sh`.
- No secret, key or personal data in git: the estate is fictional, and the
  CA is generated per run.
- Every new image is recorded in `docs/dependencies.md` (kind, Apache-2.0;
  Samba, GPL-3.0, approved by the owner on 2026-12-17, dev only, never
  shipped; vcsim is already recorded).
- The lab scripts pass the repo's lints (`shellcheck`, `shfmt`, `yamllint`)
  like every other shell and YAML file.

## 7. Prerequisites and cost

A machine with `kind`, `kubectl`, `helm`, `openssl` and a container runtime,
about 4 GB of RAM for the cluster (Cairn's limits are small; Samba and vcsim
are too). The lab is up in a few minutes; `down.sh` deletes the cluster.
