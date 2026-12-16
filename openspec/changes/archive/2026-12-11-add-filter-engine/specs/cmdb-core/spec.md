# Delta for cmdb-core

## ADDED Requirements

### Requirement: Filter engine

`POST /search/cis` SHALL take a query (format version 1: `class`, `where`
with field tests in groups `and`, `or` and `not`, `columns`, `sort`,
`include_obsolete`) with `limit` (1 to 200) and `offset` (0 to 10,000), and
SHALL answer the total and a page of the live items that match, each with
its id and its cells by column, as the caller. Every field and operator of
design section 2.4 (item fields and `attr:<code>` of every data type) SHALL
work. An unknown field, class or key, an operator the field does not take,
or a value of the wrong type SHALL be refused (422) with a plain message
that names the place in the query and no value of the data. A test on a
field that is not set SHALL be false, and its `not` true.

#### Scenario: AC1 every field and operator

- **WHEN** a client searches servers with each field and operator, once
  with a right value and once with a wrong one
- **THEN** each right value finds the expected servers, each wrong value is
  422, and a wrong field names its place (`where.and[1].field`)

#### Scenario: AC2 groups, sort, columns and paging

- **WHEN** a client nests `and`, `or` and `not`, sorts on an attribute and
  on two fields, chooses columns and pages
- **THEN** the items, their order (empty values last, then the id), the
  cells and the total are right, obsolete items come only when asked, and
  groups deeper than 5 levels are refused

### Requirement: Safe statements

The engine SHALL build its statement from the metamodel only: values SHALL
be read from the query parameter by their path, names SHALL come from the
metamodel tables, and operators and words SHALL be constants. The functions
SHALL be SECURITY INVOKER and the search SHALL NOT write.

#### Scenario: AC3 hostile input

- **WHEN** quotes, comment signs, `$1`, long strings and wrong types are
  sent in every position of a query, to the API and to the database
  functions directly
- **THEN** the answer is an error (422, SQLSTATE CMD01) or a normal result,
  never 500, the statement text holds nothing of the input, and no item
  changes

### Requirement: Search under tenancy

A search SHALL run as the caller. A scoped caller SHALL NOT get an item, a
total, a sort position, a name or an id of an organization they may not
read, through any field, group, column or sort key.

#### Scenario: AC4 no leak

- **WHEN** a caller of unit A searches by name, organization (with its
  subtree), id and attribute of unit B, sorts by organization and pages one
  item at a time
- **THEN** no answer holds a name or id of unit B, the totals equal the
  number of items of the list of CIs, and an administrator finds the items
  of unit B with the same queries

### Requirement: Cost guards

A query SHALL be refused (422) over 32 kB, 50 conditions, groups 5 levels
deep, 200 values in a list, 30 columns or 3 sort keys, by the API and by
the database. A search SHALL stop after its time limit (10 seconds by
default) with 503 "this search takes too long; add a class or a condition".

#### Scenario: AC5 limits and time

- **WHEN** a query passes a limit, or a search runs longer than its limit
- **THEN** the first is 422 from the API and CMD01 from the database, the
  second 503 with the plain message, and the next request runs normally

### Requirement: Search tools and reads by POST

`POST /search/check` SHALL give the errors of a query in words.
`GET /classes/{code}/filter-fields` SHALL list the fields of a class with
their kind, operators and values (an attribute code with two data types
left out); 404 for an unknown class. `GET /search/sql` SHALL give the
statement of a query to administrators only. The two search POSTs SHALL be
allowed to every role that reads and SHALL NOT be in the log of API calls
unless refused.

#### Scenario: AC6 tools and log

- **WHEN** a reader searches, a client checks a query, reads the fields and
  asks for the statement, and a caller without a role searches
- **THEN** the reader gets 200, the check names the place of the error,
  the fields list operators and values, the statement holds no value and is
  refused to a non-administrator, and the log holds the refused search but
  no search that ran
