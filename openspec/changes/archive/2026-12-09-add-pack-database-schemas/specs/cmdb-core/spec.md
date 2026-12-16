# Delta for cmdb-core

## ADDED Requirements

### Requirement: Database schema class

The metamodel SHALL have, as data, the class `database_schema` under `ci`, with the optional attributes `size_mb`
(int), `character_set` and `schema_account`. The seed SHALL NOT write metamodel history.

#### Scenario: AC1 class and attributes

- **WHEN** a client reads the attributes of `database_schema` and creates a schema with a size, then one with a size
  that is not a number
- **THEN** the attributes are listed, the first schema keeps its values, and the second is refused (422)

### Requirement: Schema rules

A schema SHALL run on one database instance at most. An application and an application instance SHALL depend on
schemas, and an application instance MAY have a data flow to a schema. Other pairs SHALL be refused (422).

#### Scenario: AC2 rules

- **WHEN** a client runs a schema on two instances, makes an application and an instance depend on it, adds a data
  flow with a protocol and a port, and runs the schema on a server
- **THEN** the second instance and the server are refused, the others are created, and the instance lists the
  incoming rule `runs_on` from `database_schema`

### Requirement: Impact through schemas

A failing database instance SHALL impact its schemas, the applications that depend on them and the services that
depend on those applications; the dependencies of an application SHALL list its schemas and their instance.

#### Scenario: AC3 impact

- **WHEN** an instance hosts a schema that an application of a business service depends on
- **THEN** the impact of the instance lists the schema via `runs_on` and the service via `runs_on`, `depends_on`,
  `depends_on`, and the dependencies of the application list the schema and the instance

### Requirement: Rights of product owners

Product owners SHALL have the rights `create`, `update`, `delete` and `link` on `database_schema`.

#### Scenario: AC4 rights

- **WHEN** a product owner creates and deletes a schema, then tries to delete a server they created
- **THEN** the schema is created and deleted, and the server delete is refused (403)

### Requirement: Large seed (pack database schemas)

The large seed SHALL hold 100 schemas, each running on a database instance and used by the prod instance of one
application, and SHALL add nothing when loaded again.

#### Scenario: AC5 large seed

- **WHEN** the large seed is loaded twice
- **THEN** there are 100 schemas and 100 dependencies on them, and the second load adds nothing
