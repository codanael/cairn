# Delta for cmdb-core

## ADDED Requirements

### Requirement: End-user device classes

The metamodel SHALL have, as data, an abstract class `end_user_device` with `pc`, `mobile_phone`, `tablet` and
`peripheral`. A device SHALL have a purchase date and an end of warranty, a PC a form factor (lookup list
`pc_form_factor`), a phone a number of type `phone`, a peripheral a kind (lookup list `peripheral_kind`). A contact
role `device_user` SHALL exist.

#### Scenario: AC1 classes, attributes, lists and role

- **WHEN** a client reads the classes, attributes and contact roles, creates a laptop, then a phone with a number that
  is not a phone number
- **THEN** the paths are under `ci.end_user_device`, the laptop is created, the phone is refused (422), and the role
  "User of the device" is listed

### Requirement: Identity of devices

An end-user device SHALL have IMEIs (new identifier kind `imei`). No uniqueness rule SHALL be seeded. Once an
administrator adds the suggested global rule on the IMEI of `end_user_device`, an IMEI SHALL be unique over all
organizations (409).

#### Scenario: AC2 uniqueness

- **WHEN** a client reads the rules, adds the suggested rule, gives an IMEI to a phone, the same (with spaces around)
  to a tablet of another organization, and one serial number to two PCs
- **THEN** no rule was listed before, the tablet is refused (409) and both PCs are created

### Requirement: Device rules

A device SHALL be located in one place, a PC cabled to peripherals, an IP address assigned to a device, and software
SHALL run on a PC; software on a peripheral SHALL be refused. A person SHALL be a contact of a device with the role
`device_user`.

#### Scenario: AC3 rules and contacts

- **WHEN** a client places a PC and a printer in an office, cables them, gives the printer an address, runs software
  on the PC and on the printer, and makes a person the user of the PC
- **THEN** only the software on the printer is refused; the dependencies of the software list the PC; the contact has
  the role `device_user`

### Requirement: Large seed (pack end user devices)

The large seed SHALL hold 20 PCs, 10 phones with an IMEI and 4 printers, and SHALL add nothing when loaded again.

#### Scenario: AC4 large seed

- **WHEN** the large seed is loaded twice
- **THEN** the counts are as above, and the second load adds nothing
