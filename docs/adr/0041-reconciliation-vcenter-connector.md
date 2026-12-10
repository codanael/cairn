# ADR 0041: Reconciliation: the vCenter connector

- Status: proposed
- Date: 2026-12-10

## Context

Step 11 of phase 4 (roadmap 4.6). Most servers of the estate are virtual
machines in vCenter. Cairn must know the clusters, the ESXi hosts and the
VMs, which VM runs on which host, and find a VM that a person or another
source made already. The toolkit of ADR 0035 runs a connector in the
worker.

The owner approved on 2026-12-10 (design question 6) the library `pyvmomi`
(Apache-2.0) and the simulator `vcsim` of govmomi in the check image, for
the tests.

## Decision

- **pyVmomi for the inventory, the standard library for the tags.** The
  vSphere API (SOAP) with pyVmomi; objects are read with the property
  collector, one container view per kind, in pages of `page_size`. The
  tags are only in the vSphere Automation API (REST, `/rest`): plain HTTPS
  with urllib, only when the setting `tag_categories` names categories.
- **Secure connection.** `https` only; TLS checked by the standard library
  (the CA file of `ca_file`, else the CA certificates of the system, and
  the host name). No setting turns the check off. No proxy, no redirect.
  The user is the setting `username`; its password is the secret of the
  source. Errors name the step and the kind of fault, never a name or a
  value.
- **One source per vCenter.** Three record types, all sent in full:
  `cluster`, `host`, `vm`. The key is the managed object id (`vm-62`),
  unique in one vCenter. Templates are left out. Everything is read before
  the first record goes.
- **Identifiers** (design 5.5): VM instance UUID → `cloud_resource_id`;
  BIOS UUID → `smbios_uuid`; host serial number → `serial_number`; guest
  host name and host name → `hostname`; MAC addresses → `mac_address`
  (kept, not used to match: no rule names them). The seeded identification
  rules of hosts (serial number and SMBIOS UUID, global) match a VM or a
  server that exists already.
- **Links use the types that exist**: VM `runs_on` host (at most one
  target, so a moved VM changes its link), host `member_of` cluster. Names:
  hosts and VMs keep their own names (so other sources can match them by
  host name); a cluster is `<datacenter>/<cluster>`.
- **Default mapping as data**: `cluster` → `vmware_cluster`, `host` →
  `server`, `vm` → `virtual_machine`, with the CPU count, the memory, the
  power state, the FQDN and the OS family.
- **A new attribute `power_state`** of hosts (migration 0045, data only):
  `on`, `off`, `suspended`, `standby`, `unknown`.
- **Template "which source wins" rules as data** (`RULES`): for hosts, the
  source gets priority 10 and `manual` 20 for the CPU count, the memory
  and the power state, so vCenter wins over edits by hand and over other
  sources for these fields. `manual` moves from 0 to 20 only (a priority
  is at least 0 and lower wins), so an edit by hand still wins over the
  files (50) and the other sources (100). The job `recon.collect` adds
  them, in one statement after the lock of the rules (so a rule saved
  meanwhile is not lost), on the first collect of the source only (when it
  has no run yet), keeping every rule that exists. An administrator changes them as
  any rule afterwards. A connector without `rules` is not changed.
- **Owner rules on fields**: hosts and VMs carry `datacenter`, `cluster`,
  `tags` (`{"<category>": "<tag>"}`), and VMs `folder` (the folder path,
  `DC1/health/web`) and `resource_pool` (the pool path below the root pool).
  The owner rules of the source use them. The connector ships no owner
  rule: organizations are local data.
- **vcsim in the check image** (`ci/Dockerfile`, stage `vcsim`): built from
  the source of the govmomi release v0.56.2 with Go 1.26.12. The Go
  toolchain and the two source archives are fetched from the Go module
  proxy and checked against pinned SHA-256 values; the Go modules they
  need are checked by Go against the `go.sum` of vcsim and the checksum
  database; the binary is checked against a pinned SHA-256 (the build is
  reproducible). Only the binary goes into the check image. The release
  archive of GitHub was not reachable from the agent's sandbox, so its
  checksum could not be read and pinned; switching to it later changes
  only this stage.

## Consequences

- Migration 0045 adds one attribute; no table, no function.
- A VM made by hand with the same BIOS UUID becomes the item of the
  record: the template rules then give vCenter's CPU count, memory and
  power state; other fields keep the claim of the person.
- The rules put `manual` at 20 for these three fields of every host
  (global, as every rule of `manual`): a vCenter source (10) wins over an
  edit by hand there, the files (50) and the other sources (100) do not.
  A rule of `manual` that an administrator saved before stays.
- Tags need the REST API of vCenter 6.5 or later; one call per category
  and per tag, then one call for their objects.
- The BIOS UUID of vCenter is the one of the VM's configuration; some
  operating systems show it with the first three fields in another byte
  order. Such a VM is then matched by its host name or its name.
- Undo: delete the module `cairn.recon.vcenter` and its entry in
  `CONNECTOR_MODULES`, the step of `recon.collect` that adds the template
  rules, the stage `vcsim` of the check image, and `pyvmomi`; then the undo
  of migration 0045.
