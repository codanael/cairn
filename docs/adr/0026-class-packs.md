# ADR 0026: Class packs

- Status: proposed
- Date: 2026-12-09

## Context

Roadmap item 3.5 asks for small class packs, one pull request each:
containers and images; database schemas; network devices, subnets and IP
addresses; storage; racks and power; end-user devices; CI groups. The
roadmap's default answer 2 says they are built as small, data-only packs.
Since migrations 0019 to 0023 the metamodel can say a lot: classes and typed
attributes, lookup lists, product model rules, identifier kinds, uniqueness
rules, relationship types with attributes, and rules. The question for each
pack is what is data, and what, if anything, needs code.

## Decision: common to every pack

- **One migration per pack, data only by default.** A pack inserts classes,
  attributes, lists, identifier kinds, uniqueness rules, relationship types,
  relationship attributes, relationship rules and product model rules. Code (a
  trigger, a read, a key table) is added only when a rule of integrity or a
  screen needs it, and the pack's section says so.
- **Seeded without metamodel history**, as in migration 0023: a pack comes with
  Cairn, so the metamodel version of a new database stays 0 and
  `cmdb.metamodel_builtin` treats its classes, types and rules as built-in.
  Lookup lists, product model rules and uniqueness rules keep their own
  history, with no change set.
- **The codes must be free.** An administrator may already have made a class
  or a relationship type with a code of a pack. Then the migration stops with
  a plain message that names it, instead of a duplicate key error. A class
  cannot be reused silently: its parent, attributes and rules may not fit. A
  lookup list with the same code is used as it is, as in migration 0023.
- **No uniqueness rule is seeded.** An existing UI test
  (`tests/test_e2e_identifiers.py`) reads a new database as having no
  uniqueness rule, and tests are not edited. So a pack adds the identifier
  kinds, and its section names the rules it suggests; an administrator adds
  them on the "Uniqueness rules" page. If the owner wants them seeded, a
  later migration can add them once that test is changed.
- **Rights and tenancy need nothing new.** The rights of migration 0011 are
  given on the class `ci` and follow the class tree; the items of a pack are
  CIs with an owner organization and row level security.
- **Demo data goes to the large seed.** A test pins the number of classes of
  the small demo estate (as for ADR 0019), so each pack adds a few items of
  its classes to `demo_large.sql` (names `demo-big-...`), in a block of its
  own.
- **Codes avoid the codes that tests make.** Some tests create classes such as
  `firewall`, `printer` or `appliance` through the API, or use `router` as an
  unknown class; the packs use other codes (`network_firewall`,
  `network_router`).

## Containers and images (migration 0024)

- Classes: `container_platform` (an OpenShift or Kubernetes cluster),
  `namespace` and `container_image`, under `ci`. The nodes of a platform are
  members of it (`member_of`: a failed node degrades the platform while
  another node works). The platform is not put under `cluster`: that subtree
  holds what instances run on for the HA evaluation (migration 0005), and a
  test pins its classes. The existing class `openshift_workload` stays as it
  is: a deployment whose pods run on nodes.
- Attributes: the platform has a distribution (lookup list
  `container_distribution`: OpenShift, OKD, Kubernetes, Other), a version, an
  API address and a console address (type `url`); an image a registry, a
  repository and a tag.
- Identity: the digest of an image is an identifier, kind `image_digest`
  (lower case), not an attribute. Suggested rule: one live image per digest
  over all organizations (global, on `container_image`).
- A namespace `runs_on` one platform, a workload `runs_on` one namespace.
- A new type `uses_image` (workload or application instance to image), with
  the attribute `container` (the name of the container). Impact flows from the
  image to who uses it, as for `depends_on`: a vulnerable image reaches the
  workloads, the instances, the applications and the services. This is the
  path the CVE ranking of phase 5 needs.
- An image may point to a software product model (ADR 0021).
- Pods and containers are not items: there are too many and they change
  every minute.

## Database schemas (migration 0025)

- One class, `database_schema` (a schema, or a database inside an instance),
  with a size, a character set and the account that owns it.
- A schema `runs_on` one database instance: the instance hosts it, and its
  failure impacts the schema. An application or an application instance
  `depends_on` the schemas it uses; an instance may also have a `data_flow`
  to a schema, with its protocol and port (ADR 0025). The impact of an
  instance now reaches the applications through their schemas.
- Existing links from applications to database instances stay valid; a
  schema is an extra, finer step that an estate may use or not.
- The HA evaluation (`cmdb.ha_eval`) still reads `depends_on` from
  applications to instances only: an application that depends on a schema is
  not yet in the outcome of a failure scenario, only in the impact list. A
  later change can follow schemas there.
- Product owners get on schemas the rights they have on database instances
  (create, change, delete, link), written without history as the seed of
  migration 0011.

## Network devices, subnets and IP addresses (migration 0026)

Inventory only: Cairn records networks and addresses, it does not run DNS
or DHCP and does not hand out free addresses (roadmap, "Not planned").

- Classes: an abstract `network_device` with `network_switch`, `network_router`,
  `network_firewall` and `load_balancer` (codes chosen not to clash with the
  classes that tests make), with a management address, a firmware version, a
  role (lookup list `network_role`) and a number of ports; `subnet` with a
  network (type `cidr`, required), a gateway and a VLAN number; `ip_address`
  with an address (type `ip`, required), a DNS name and an allocation (lookup
  list `ip_allocation`). VLANs and interfaces are not items: a VLAN is a
  number on the subnet, a port is an attribute of `cabled_to`.
- Relationships: an address `in_subnet` one subnet, and is `assigned_to`
  one host or network device. A failed subnet impacts its addresses, a failed
  address the item it is assigned to. A device is `located_in` a place and
  `cabled_to` hosts and other devices (ADR 0025, with the ports).
- Product models: a device is hardware or an appliance, and runs an
  operating system model.
- Suggested rules: a network and an address once per organization (two units
  may use the same private range). A rule compares the value as text in
  lower case (ADR 0024), so the pack keeps one form: a small trigger
  (`ci_3_net_normalize`) writes an address as `host(v::inet)` and a network
  as `v::cidr::text`. `FD00:0:0::1` and `fd00::1` are then one value.
- **Code: one check of integrity.** The address of an IP address must be
  inside the network of its subnet (CMD01). Two triggers check it: on the
  link (`ci_rel_validate_subnet`), and on a change of the address or of the
  network (`ci_4_subnet`). Advisory locks (per subnet, and per address) make
  a link, a new address and a new network of one subnet take turns. The
  triggers read as the caller, with no SECURITY DEFINER function, so a
  scoped caller does not see the addresses of organizations they may not
  read. Therefore a scoped caller may only make the network of a subnet
  larger (the old network inside the new one, so no address can fall
  outside); a smaller or another network needs a caller who reads every
  organization, such as an administrator (CMD03, 403).
- **Code: one read.** `GET /cis/{ci_id}/addresses` lists the addresses of a
  subnet, by address (not as text), with the item each one is assigned to,
  and the number recorded out of the size of an IPv4 network. It is one
  statement, read as the caller: addresses of other organizations are left
  out and not counted. The page of a subnet shows it as an "Addresses"
  table, in the main bundle (no new chunk).

## Storage (migration 0027)

- Classes: an abstract `storage_device` with `storage_array` (a SAN array),
  `nas` and `tape_library`, with a capacity and a firmware version;
  `logical_volume` (a LUN) with a size, a RAID level (lookup list
  `raid_level`) and a LUN number; `file_share` (an NFS export or an SMB share)
  with a path, a protocol (lookup list `share_protocol`) and a size.
- An array `contains` its volumes, a NAS its shares: a failed device impacts
  them. A new type `mounts` (host to volume or share) carries the mount point
  and the access (read-write or read-only) as attributes; a failed volume
  impacts the host, then what runs on it. SAN switches are network devices
  (`cabled_to` between storage, network devices and hosts).
- Identity: the World Wide Name of a volume is an identifier (kind `wwn`,
  lower case). Suggested rule: global, on `logical_volume`.
- A storage device is located in a place, and is hardware or an appliance.
- The HA evaluation does not read `mounts` yet: a failed array shows in the
  impact list, not in the "keeps working or stops" outcome.

## Racks and power (migration 0028)

- `rack` and `enclosure` (a blade chassis) are places under `location`, as
  ADR 0019 foresaw. The location path, the location tree and the HA walk
  through places cover them with no change. A rack has a height in units
  (required) and is located in a room, a floor, a building or a datacenter;
  an enclosure is located in a rack.
- **The position in a rack is an attribute of `located_in`** (ADR 0025):
  `position_u`, the lowest unit (1 at the bottom), and `height_units`
  (1 when empty). The other choice, a type `mounted_in` for racks, would
  leave racks out of the location path and the HA walk, which follow
  `located_in`. The cost: the two attributes are offered on every
  `located_in` link, with a help text that says "In a rack only".
- **Code: one check of integrity, with a key table.** Triggers keep the
  units inside the rack and free: on the link (`ci_rel_validate_rack`, which
  also refuses a position in a place that is not a rack, and
  `ci_rel_8_rack_units`), and on a change of the height of the rack
  (`ci_4_rack`). That a unit is free is kept by a key table,
  `cmdb.rack_unit (rack_id, unit, rel_id)`, whose primary key is
  `(rack_id, unit)`, as `cmdb.ci_unique_key` keeps a uniqueness rule
  (ADR 0024). The triggers run as the caller (no SECURITY DEFINER function)
  and write the keys with `insert ... on conflict do nothing`: the primary
  key sees the keys of every organization, while the policies let a scoped
  caller read only the keys of the relationships they may read, and write
  them only from inside a trigger. So a scoped caller cannot take a unit
  that a hidden item takes, and the message does not name that item
  ("units 30 to 31 of the rack are taken"). A rack that gets lower is
  checked the same way: the trigger takes the units above the new height
  for a moment, as keys with no relationship, and removes them at once; a
  unit that any item takes makes it fail. An advisory lock per rack, taken
  before the height is read, makes two placements, and a placement and a
  change of the height, take turns. This pack is the one that adds a table.
- Power: an abstract `power_device` with `power_source` (grid feed, UPS or
  generator: lookup list `power_source_kind`) and `pdu`. A new type
  `powered_by` (with the outlet) links hosts, network and storage devices,
  enclosures and PDUs to what powers them. Impact flows from the power, and
  power providers are alternatives (`any_of`): a server on two PDUs is
  degraded, not down, when one fails.
- The page of a rack shows its units from the top, each with the item that
  takes it, and the items with no position (no new chunk; the units come from
  the relationships the page reads already).

## End-user devices (migration 0029)

- Classes: an abstract `end_user_device` with `pc` (form factor from the
  lookup list `pc_form_factor`), `mobile_phone` (a number of type `phone`),
  `tablet` and `peripheral` (kind from the lookup list `peripheral_kind`;
  the code `printer` is left to administrators). Every device has a purchase
  date and an end of warranty.
- **The user of a device is a contact, not an attribute.** People are not
  CIs and are personal data (ADR 0015): a new contact role `device_user`
  ("User of the device", ADR 0018) links a person to a device, with the
  rights and history of contacts.
- Identity: phones and tablets get the new identifier kind `imei`. Suggested
  rule: an IMEI once over all organizations (global, on `end_user_device`).
  No rule on serial numbers is suggested: an existing test of ADR 0024 reads
  the rule on hosts as the only one, and an administrator chooses the
  classes.
- Product models: hardware, and an operating system model, so the
  end-of-support report covers devices. Software `runs_on` a PC, so the CVE
  ranking of phase 5 reaches PCs.
- A device is located in one place (an office is a room), cabled to
  peripherals and network devices, and may have an IP address.
- Laptops are in the estate but not a priority of the vision; the pack is
  small on purpose, and the connectors (Tanium, AD) of phase 4 will fill it.

## CI groups (migration 0030)

- One class, `ci_group`, with a kind (lookup list `group_kind`: application
  landscape, patch group, maintenance window, project, other) and a purpose.
  A group is a CI, so it has an owner, contacts, documents and history.
- **Membership is a new type `in_group`** ("is in group" / "has member"),
  from the member to the group, with one rule: any CI to a group, no limit.
  A group may be in another group. Its impact is `none`: being grouped says
  nothing about what fails with what, so impact, the HA state and the graph
  do not follow it. `member_of` is not reused: it means a cluster member and
  carries redundancy (ADR 0007).
- Product owners may delete groups (they create, update and link them
  through the `ci` right).
- A CI cannot be linked to itself. The database refused it already with a
  check, but the API answered 500; it now answers 422 for every type.
- The page of a group shows its members by class, with a count (no new chunk;
  the members come from the relationships the page reads already).
- Not done: members of nested groups are not expanded, and nothing stops a
  loop of groups (A in B, B in A). With no impact, a loop harms no walk.

## Consequences

- Most packs need no API or screen change: the item page, the forms, the CSV
  import, the graph and the data model page read the metamodel.
- A pack that an administrator does not want can be hidden by deprecating its
  classes (ADR 0020); it cannot be removed without a migration.
- The small demo estate shows none of the packs; the large seed shows them.
