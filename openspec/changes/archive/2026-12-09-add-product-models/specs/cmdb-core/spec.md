# Delta for cmdb-core

## ADDED Requirements

### Requirement: Lookup lists

Administrators SHALL add lists of values and their values (code, label,
active, sort order). An attribute of type `lookup` SHALL take its values
from one list: a code that is not in the list SHALL be refused (422),
through the API and the CSV import, which also takes the label. A value
SHALL NOT be deleted; an inactive value SHALL stay valid on the items that
have it. A list that an attribute uses SHALL NOT be deleted.

#### Scenario: AC1 a lookup attribute

- **WHEN** an administrator adds a list and a `lookup` attribute that uses
  it, an item stores a code of the list and another item a code that is
  not in it, and the value is made inactive
- **THEN** the first item is saved, the second is refused with 422, and the
  first item can still be saved after the value became inactive

### Requirement: Product models of items

Manufacturers and product models (kind, end of sale, end of support, end of
extended support) SHALL be data. An item SHALL point to at most one
product model and one operating system model. A model SHALL be refused
(422) when its kind does not fit the rules of the class of the item. The
end of support of an item SHALL be the earliest of its two models, with a
status `ended`, `ending_soon` (within 180 days), `supported` or `unknown`,
and the CI list SHALL filter on the status and on a model.

#### Scenario: AC2 models and status

- **WHEN** a server gets a hardware model whose support ended and an OS
  model, and a virtual machine gets a hardware model as its operating
  system
- **THEN** the server shows both models with the status `ended`, the list
  filtered on `ended` holds it, and the virtual machine is refused with 422

### Requirement: Models in the CSV import

The CSV import SHALL read a `product_model` column and an `os` column as
`manufacturer/model[/version]` (case and spaces not counted), and SHALL
report a row whose model is unknown or does not fit the class.

#### Scenario: AC3 CSV columns

- **WHEN** a file names a known model, an unknown model and a model of the
  wrong kind
- **THEN** the first row is imported with its model and the two others
  are reported with a reason

### Requirement: Rights on lists and models

Every role SHALL read lists, manufacturers, models and rules, also under
read isolation. Only administrators SHALL change lists and rules;
administrators and importers SHALL change manufacturers and models. Other
roles SHALL be refused (403). The end-of-support report SHALL list only
the items of the caller's read scope.

#### Scenario: AC4 roles and scope

- **WHEN** an importer, a product owner and an RSSI change a list, a model
  and a rule, and read the report under read isolation
- **THEN** only the importer changes the model, and each caller sees in
  the report only the items it may read

### Requirement: End-of-support report

`GET /reports/end-of-support` SHALL list the items past or near their end
of support within a window, earliest first, without retired and disposed
items, in one statement that stays fast on the large seed.

#### Scenario: AC5 report on the large seed

- **WHEN** the report and the list filter run on the large seed
- **THEN** each answers in less than the time limit of the test, with more
  than 100 items
