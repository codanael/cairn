# Delta for connector-lab

## ADDED Requirements

### Requirement: The connector lab runs Cairn beside simulated sources

The repository SHALL hold a lab (`lab/`) that brings up, with one command, a
kind cluster running Cairn from its Helm chart beside simulated source
systems: a Samba Active Directory directory seeded from LDIF, vcsim seeded
with a fixed inventory, and the kind cluster itself as an OpenShift/Kubernetes
source. The lab SHALL generate its own CA at run time (no certificate or key
in git), give the CA to the connectors by `ca_file`, and hold the
connectors' secrets only through Kubernetes Secrets named by `secret_name`.
The estate SHALL be one fixed, fictional inventory shared by the sources, and
the lab SHALL register Cairn's own cluster as a source. Its scripts SHALL act
on the lab cluster only, whatever the current context of `kubectl` is.
`lab/down.sh` SHALL delete the cluster and the generated CA, and fail when it
cannot. The lab SHALL never be part of `make check` and SHALL
never ship.

#### Scenario: AC1 the lab comes up

- **WHEN** `lab/up.sh` runs on a machine with kind, kubectl, helm and openssl
- **THEN** the Cairn API and worker are healthy, the UI answers on a
  port-forward, the Samba AD and vcsim answer over TLS with the lab CA, and
  the three sources (`ad`, `vcenter`, `kubernetes`) exist in Cairn with
  their settings and secret names

#### Scenario: AC2 the people of the directory arrive

- **WHEN** the AD source runs with `directory_type: active_directory`, its
  first run is approved and owner rules on `department` and `ou` are set
- **THEN** the active people, teams and memberships of the seeded estate are
  in the party module, placed in their organizations. The connector marks
  disabled AD accounts inactive, but the party module creates no party for an
  account that was never active, so disabled accounts do not appear

#### Scenario: AC3 the virtual estate arrives and one VM leaves

- **WHEN** the vCenter source runs against vcsim and its first run is
  approved
- **THEN** clusters, hosts and VMs are items with their identifiers
  (`smbios_uuid`, `cloud_resource_id`, `hostname`) and their `runs_on` and
  `member_of` links, owned by the rules on `tags.Owner` and `folder`; and
  when a VM is removed in vcsim and the grace of the source is over, the
  next run applies the missing policy to its item

#### Scenario: AC4 the workloads of the cluster arrive

- **WHEN** the kind source runs with the `cairn.io/owner` label rules
- **THEN** the platform, namespaces, nodes and workloads of the lab cluster
  are items, owned by their namespace label, and Cairn's own workloads are
  among them

#### Scenario: AC5 a dead source aborts its run

- **WHEN** vcsim is stopped and the collect job runs
- **THEN** the run is aborted, nothing is written, and the job fails with
  the kind of error only

#### Scenario: AC6 a second run changes nothing

- **WHEN** each source runs a second full time and the run is applied
- **THEN** no item, claim or relationship changes

### Requirement: The lab keeps the project's rules

The lab's images SHALL be recorded in `docs/dependencies.md` with their
licence and purpose before the lab is used; its shell and YAML files SHALL
pass the repository lints; and nothing in the lab SHALL call out of the
machine or hold real personal data.

#### Scenario: AC7 the lab is checked like the rest

- **WHEN** `make check` runs on the repository that holds the lab
- **THEN** the lab's shell scripts pass shellcheck and shfmt and its YAML
  passes yamllint, and `docs/dependencies.md` holds an entry for every image
  the lab pulls
