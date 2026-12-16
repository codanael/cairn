# Delta for reconciliation

## ADDED Requirements

### Requirement: The vCenter connector reads clusters, hosts and VMs

The connector `vcenter` SHALL read one vCenter with the user of the setting `username` and the password read by the
name of the secret of the source, over HTTPS with TLS checked (the CA file when set, else the CA certificates of the
system, and the host name). It SHALL read the inventory with the property collector in pages and send the record types
`cluster`, `host` and `vm` in full, keyed by the managed object id. A VM SHALL give its instance UUID as
`cloud_resource_id`, its BIOS UUID as `smbios_uuid`, its guest host name as `hostname` and its MAC addresses as
`mac_address`; a host its BIOS UUID, serial number and host name. A VM SHALL run on its host; a host SHALL be a member
of its cluster. It SHALL log counts only.

#### Scenario: AC1 the items of vcsim are created

- **WHEN** the job `recon.collect` of a `vcenter` source runs against vcsim and its first run is approved
- **THEN** clusters, hosts and VMs are items with their identifiers, `runs_on` and `member_of` links

#### Scenario: AC2 a moved VM changes its link

- **WHEN** a VM moves to another host in vcsim and the next run is applied
- **THEN** the VM runs on the new host, and no longer on the old one

#### Scenario: AC3 a removed VM follows the missing policy

- **WHEN** a VM is removed in vcsim and the grace of the source is over
- **THEN** the policy of the source applies to its item (for example `retire`)

#### Scenario: AC4 a VM made by hand is matched, not doubled

- **WHEN** a person made a VM item with the BIOS UUID of a VM of vcsim before the first run
- **THEN** the run updates that item and creates no other; with the template rules, vCenter's CPU count replaces the
  one typed by hand

#### Scenario: AC5 owner rules by tag, resource pool and folder

- **WHEN** the source has owner rules on `tags.<category>`, `resource_pool` and `folder`
- **THEN** new VMs belong to the organization of the first rule that fits

#### Scenario: AC6 TLS is checked

- **WHEN** the certificate of vCenter is not signed by the CA file, or does not name the host
- **THEN** the collect fails before the sign-in
