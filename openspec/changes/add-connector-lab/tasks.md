# Tasks

## The lab stack

- [x] `lab/up.sh`, `lab/down.sh`, `lab/ca.sh`: kind cluster, Cairn from the
  Helm chart (`route.enabled: false`, `auth.mode: open`, PostgreSQL from
  `cairn-dev-postgres`), lab CA generated per run, secrets as Kubernetes
  Secrets. Proof: scenario AC1 in `lab/scenarios.py`; the scripts pass
  shellcheck and shfmt, and the Python files pass ruff and mypy
  (`tests/test_lab_scripts.py` runs them on every change; `make lint` does
  not cover `lab/`).
- [x] Samba AD DC Deployment seeded from `lab/seed/ad.ldif` (OUs `health`,
  `retail` and `it`, 21 users with `sAMAccountName`, `mail`, `department`,
  `manager`, five groups, two disabled accounts), LDAPS with a lab
  certificate. Record the Samba image (GPL-3.0, approved by the owner on
  2026-12-17) and kind (Apache-2.0) in `docs/dependencies.md`. Proof:
  scenarios AC2 and AC6.
- [x] vcsim Deployment (from the pinned govmomi source already in
  `ci/Dockerfile`) seeded by `lab/seed/seed.py` (datacenter `dc1`, cluster
  `cl-lab`, four hosts, four VMs renamed from the simulator names, a folder
  `lab-legacy` with one VM in it, `Owner` tag category with the `health` and
  `retail` tags), HTTPS with a lab certificate. Proof: scenarios AC3, AC5 and
  AC6.
- [x] Kind manifests for the lab estate (`lab/manifests/`): namespaces with
  `cairn.io/owner` labels, one pause workload each; the three sources
  registered by `lab/setup.py` with their settings and secret names. The
  scenarios approve the first runs (that is part of what they check). Proof:
  scenario AC4.
- [x] `lab/scenarios.py`: the six scenarios of the spec, driven through the
  API and `kubectl`, with a clear pass or fail per scenario. Proof: the
  script itself, run on a clean machine as the change's acceptance test.
- [x] `lab/README.md`: prerequisites, how to run it, what each scenario
  checks, the cost. Linked from `docs/connectors.md` section 11 and added as
  section 12.

## Done with the owner

- [x] The Samba image builds from a base the hardened family does not
  carry: no `hi/` image and no UBI 9 repository has samba (verified
  2026-12-18). The owner approved the exception on 2026-12-18: Dockerfiles
  under `lab/` are dev-only and outside the check (`ci/check_base_images.py`,
  `DEV_ONLY_DIR`); a test checks the exception. The base is
  `registry.fedoraproject.org/fedora:45` (Red Hat's upstream), recorded in
  `docs/dependencies.md`.

## After the lab is stable (separate changes, listed here so they are not lost)

- [ ] A manual CI job that runs the lab (owner's call on the runner).
- [ ] The CVE story end to end: an SBOM landing on a lab VM, the impact list
  ranking it.
- [ ] Decide whether to drop the `deploymentconfig` reading from the
  OpenShift connector now that the owner calls it deprecated.
