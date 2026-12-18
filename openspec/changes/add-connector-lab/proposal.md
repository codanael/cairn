# The connector lab

## Why

Connectors are tested against fakes in test code. Nothing tests them against
a system that speaks the real protocol with the real Cairn stack around it
(run approval, missing policy, owner rules, party sync, a source that dies).
The vision asks for sources "we can provision or mock locally to test end to
end"; the owner chose on 2026-12-17: the Helm chart on kind, Samba AD, kind
for Kubernetes (DeploymentConfig is deprecated, so no OKD), vcsim. Design:
[docs/design/connector-lab.md](../../../docs/design/connector-lab.md).

## What changes

- `lab/`: `up.sh`, `down.sh`, `ca.sh`, `scenarios.py` and `seed/` (the LDIF
  of the Active Directory estate, the vcsim seed script, the kind
  manifests). One kind cluster holds Cairn (Helm chart, `auth.mode: open`)
  and the simulators, with a lab CA generated per run and one fixed,
  fictional estate shared by all sources. Cairn's own cluster is a source:
  Cairn appears in its own CMDB.
- New dev-only images, recorded in `docs/dependencies.md`: kind
  (Apache-2.0), Samba AD (GPL-3.0, approved by the owner on 2026-12-17,
  never shipped). vcsim is already recorded.
- `scenarios.py` is the proof: up, people via AD, virtual via vcsim,
  workloads via kind, a dead source, idempotence.

## Out of scope

- Tanium, Qualys, Jira Assets and Hyper-V: no simulator exists; they stay
  on the CI fakes until the reconciliation core work lands.
- A CI job that runs the lab (a manual job may come later).
- Removing the `deploymentconfig` reading from the OpenShift connector.
- The CVE story end to end (follow-up once the estate is stable).
