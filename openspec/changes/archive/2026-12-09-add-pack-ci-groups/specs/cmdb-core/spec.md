# Delta for cmdb-core

## ADDED Requirements

### Requirement: CI group class

The metamodel SHALL have, as data, a class `ci_group` under `ci` with a kind (lookup list `group_kind`) and a purpose
(text), and a relationship type `in_group` ("is in group" / "has member") whose impact is `none`. The seed SHALL add no
metamodel history.

#### Scenario: AC1 class, attributes and type

- **WHEN** a client reads the class and its attributes, creates a patch group, then a group with a kind not in the list
- **THEN** the path is `ci.ci_group`, the type `in_group` has impact `none`, the patch group is created and the other
  is refused (422)

### Requirement: Membership

Any CI SHALL be able to be `in_group` any number of groups, a group included. A link to a CI that is not a group SHALL
be refused (422, "no rule"). A link from a CI to itself SHALL be refused with 422 for every type.

#### Scenario: AC2 members

- **WHEN** a client puts a VM in two groups, an application in one, a group in another group, then tries to put the VM
  in the application and a group in itself
- **THEN** the first four links are created, the last two are refused (422), and the group lists its three members

### Requirement: No impact through groups

Impact, dependencies and the HA state SHALL NOT follow `in_group`.

#### Scenario: AC3 no impact

- **WHEN** two VMs are in one group and a client reads the impact of one VM and the dependencies of the group
- **THEN** the impact names neither the group nor the other VM, and the dependencies of the group name no member

### Requirement: Rights on groups

Product owners SHALL be able to create, link and delete groups.

#### Scenario: AC4 product owner

- **WHEN** a product owner creates a group, puts a VM in it and deletes the group, then tries to delete the VM
- **THEN** the group is deleted (204) and the VM is not (403)

### Requirement: Groups in the large seed

The large seed SHALL have four patch groups of 100 VMs each and a landscape with ten applications and a service, and a
second load SHALL add nothing.

#### Scenario: AC5 seed

- **WHEN** the large seed is loaded twice
- **THEN** the groups have 100, 100, 100, 100 and 11 members, and the second load adds no item
