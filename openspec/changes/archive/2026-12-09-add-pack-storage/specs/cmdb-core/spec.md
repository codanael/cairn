# Delta for cmdb-core

## ADDED Requirements

### Requirement: Storage classes

The metamodel SHALL have, as data, an abstract class `storage_device` with `storage_array`, `nas` and `tape_library`,
and the classes `logical_volume` and `file_share`. A device SHALL have a capacity and a firmware version, a volume a
size, a RAID level (lookup list `raid_level`) and a LUN number, a share a path, a protocol (lookup list
`share_protocol`) and a size. A relationship type `mounts` SHALL carry the attributes `mount_point` and `access`
(`read-write` or `read-only`) and flow impact to its source.

#### Scenario: AC1 classes, attributes and lists

- **WHEN** a client reads the classes, attributes and metamodel, and creates a volume with RAID 6, then with RAID 7
- **THEN** the paths are under `ci.storage_device`, `ci.logical_volume` and `ci.file_share`, the first volume is
  created and the second refused (422), and `mounts` has its two attributes

### Requirement: Storage rules

An array SHALL contain volumes and a NAS shares; a host SHALL mount volumes and shares; a device SHALL be located in
one place and cabled to hosts and network devices. Other pairs SHALL be refused (422).

#### Scenario: AC2 rules

- **WHEN** a client places an array in a room, puts a volume in it and a share in a NAS, mounts both on hosts with
  attributes, mounts with an access outside the list, puts a volume in a NAS and makes a volume mount a server
- **THEN** the access outside the list and the last two are refused; the others are created with their attributes

### Requirement: Impact of storage

A failed array SHALL impact its volumes, the hosts that mount them and what runs on those hosts.

#### Scenario: AC3 impact

- **WHEN** an array holds a volume mounted by a server that runs a database instance
- **THEN** the impact of the array lists the volume via `contains`, the server via `contains`, `mounts` and the
  instance via `contains`, `mounts`, `runs_on`

### Requirement: WWN

The WWN of a volume SHALL be an identifier of kind `wwn`, compared in lower case. No uniqueness rule SHALL be seeded;
once an administrator adds the suggested global rule on `logical_volume`, a WWN SHALL be unique over all
organizations.

#### Scenario: AC4 WWN

- **WHEN** a client reads the rules, adds the suggested rule, gives a WWN to a volume, then the same WWN in lower case
  to a volume of another organization
- **THEN** no rule was listed before, the second volume is refused (409), and the kind is listed

### Requirement: Large seed (pack storage)

The large seed SHALL hold 54 storage items (2 arrays, 2 NAS, 40 volumes with a WWN, 10 shares) and 50 mounts with a
mount point, and SHALL add nothing when loaded again.

#### Scenario: AC5 large seed

- **WHEN** the large seed is loaded twice
- **THEN** the counts are as above, and the second load adds nothing
