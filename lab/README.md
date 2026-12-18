# The connector lab

A local stack that tests the connectors of Cairn against simulated source systems, the way the estate looks in
production: a kind cluster with Cairn from its Helm chart, a Samba Active Directory domain controller, a vcsim vCenter
simulator, and the kind cluster itself as a Kubernetes source. The design and the decisions:
[docs/design/connector-lab.md](../docs/design/connector-lab.md); the spec:
[openspec/changes/add-connector-lab](../openspec/changes/add-connector-lab/proposal.md).

The lab is for people, not for CI: it is slow (a few minutes to come up), it needs a container engine and about
4 GB of memory, and it is never part of `make check`. The fast, deterministic tests of the connectors live in
`tests/test_recon_*.py` and run on every change.

## Up and down

```sh
nix-shell -p kind kubectl kubernetes-helm openssl python314 docker   # on NixOS; elsewhere, install the same tools
lab/up.sh          # builds the images, creates the cluster, installs, seeds, registers the sources
python3 lab/scenarios.py   # the six scenarios of the spec (AC1 to AC6)
lab/expose.sh      # the UI on http://127.0.0.1:8080
lab/down.sh        # deletes the kind cluster, which holds it all, and the generated CA
```

`lab/expose.sh` serves the API and the UI of the lab on this machine only, in the foreground; Ctrl-C stops it. To reach
the lab from elsewhere, give another address of this machine, for example its VPN address: `lab/expose.sh 10.0.0.1`.
The lab has no sign-in, so whoever reaches that address can read and change everything in it.

`lab/up.sh` builds the check image when it is missing (the vcsim and the Python tools of the lab, built exactly as
`ci/in-container` builds it), and on every run the Cairn image (`deploy/Dockerfile`, tagged `cairn-api:lab`) and the
Samba AD image (`lab/images/samba-ad`). All three are loaded into the cluster. The node image of kind, the PostgreSQL
image and the pause image are pulled, each pinned by digest. `lab/down.sh` leaves the images: remove them with
`docker rmi`. `kind` makes the lab the current context of `kubectl`; the lab scripts always name their cluster.

## What is in the cluster

| What | Name | What it is |
| --- | --- | --- |
| Cairn | `cairn` (Helm) | the API and the worker from `deploy/helm/cairn`, sign-in open, no route (the UI answers on a port-forward) |
| Database | `cairn-db` (Helm) | `deploy/helm/cairn-dev-postgres`, the same pinned image the deploy uses |
| Directory | `samba-ad` | a Samba AD DC, realm `CAIRN.LAB`, seeded from `lab/seed/ad.ldif`: 21 people in three OUs, five teams, two disabled accounts |
| vCenter | `vcsim` | the vcsim of the check image, seeded by `lab/seed/seed.py`: a datacenter, a cluster, four hosts, four VMs (one in a folder of its own), tags `Owner=health` and `Owner=retail` |
| Kubernetes | the cluster itself | the `kubernetes` source reads the lab cluster with a read-only service account (`lab/manifests/k8s-reader.yaml`) |

The estate is one fixed, fictional inventory: the same organizations (Health, Retail, IT, Cairn) in every source. The lab
registers its own cluster, so Cairn's own workloads are items in its own CMDB.

## The sources

`lab/setup.py` registers the three sources (idempotent), with their settings and the name of their secret; the
secrets themselves are keys of the `cairn-lab-secrets` Kubernetes Secret, which the pods read as `CAIRN_SECRET_*`
variables:

| Source | Connector | Settings | Secret | Owner rules |
| --- | --- | --- | --- | --- |
| `ad` | `ldap` | `ldaps://samba-ad...:636`, `directory_type: active_directory`, base DN `dc=cairn,dc=lab` | `ad-bind` | `department` equals Health/Retail, `ou` prefix `health`/`retail`/`it` |
| `vcenter` | `vcenter` | `https://vcsim...`, user `cairn-reader`, tag category `Owner` | `vcenter` | `tags.Owner` equals health/retail, `folder` prefix `dc1/lab-legacy` |
| `kubernetes` | `openshift` | `https://kubernetes.default.svc`, cluster `cairn-lab` | `kubernetes` | `owner` equals Health/Retail/Cairn (the `cairn.io/owner` label of the namespaces) |

The first run of every source waits for an approval; `lab/scenarios.py` approves it (that is part of what the
scenarios check).

## TLS and secrets

`lab/ca.sh` generates a CA and one certificate per simulator at run time, into `lab/.ca` (never committed); the
connectors check TLS strictly and get the CA by `ca_file` (mounted at `/etc/cairn-lab/ca.pem`). Every password in
`lab/config.env` is made up; the lab holds fictional data and nothing leaves the machine.

## The scenarios

`lab/scenarios.py` runs the six scenarios of the spec, in order: the stack comes up (AC1), the people of the
directory arrive (AC2), the virtual estate arrives and one VM leaves (AC3), the workloads of the cluster arrive (AC4),
a dead source aborts its run (AC5), a second run changes nothing (AC6). Each scenario raises with what failed; the
script exits non-zero when one failed.

## Rules

- The lab never ships and is never part of `make check`.
- No secret, key or certificate in git; the generated CA stays in `lab/.ca`.
- No real personal data: every name, mail and hostname is fictional.
- The lab calls out of the machine only to build and pull its images.
- The images the lab pulls are recorded in [docs/dependencies.md](../docs/dependencies.md).
