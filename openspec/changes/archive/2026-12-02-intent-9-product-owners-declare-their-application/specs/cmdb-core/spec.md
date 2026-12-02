# Delta for cmdb-core

## ADDED Requirements

### Requirement: Declare an application

The system SHALL create an application, a business service that depends on it, and one application instance per
environment (contained in the application) from a name, an owner, a business criticality from 1 to 4 and at
least one unique environment name. The database SHALL refuse a criticality outside 1 to 4.

#### Scenario: AC1 declare an application

- **WHEN** a product owner submits an application with name, owner, criticality 2 and environments prod and test
- **THEN** the application, the business service and two instances exist and are linked
- **AND** a criticality of 0 or 5, no environment or a repeated one gives 422 and stores nothing

### Requirement: Attach an instance to servers

The system SHALL link an application instance to existing servers with `runs_on` and SHALL reject the whole
request with 422 when a server is unknown, deleted or not a host.

#### Scenario: AC2 attach servers

- **WHEN** a product owner attaches an instance to two existing servers
- **THEN** two `runs_on` relationships exist
- **AND** a request that contains an unknown server gives 422 and creates no link

### Requirement: Record SBOM components

The system SHALL accept a CycloneDX 1.5 or 1.6 JSON document for an application instance and record each
component that has a package URL as one software CI (per purl) with its purl and version, linked to the instance.
Anything else (invalid JSON, another format or version) SHALL give 422. Up to 5,000 components SHALL be
recorded in under 10 seconds.

#### Scenario: AC3 upload an SBOM

- **WHEN** a product owner uploads an SBOM with two components
- **THEN** two software CIs with purl and version are linked to the instance
- **AND** a non-CycloneDX or invalid JSON body gives 422

### Requirement: SBOM upload is idempotent and keeps history

The system SHALL change nothing when the same SBOM is uploaded again and SHALL end the link to a component that
a new SBOM no longer lists, keeping it in history.

#### Scenario: AC4 re-upload and dropped component

- **WHEN** the same SBOM is uploaded twice
- **THEN** no CI or relationship version is written the second time
- **WHEN** a new SBOM drops a component
- **THEN** its link is ended and its deleted version stays in the relationship history

### Requirement: Read an application

The system SHALL return an application with its owner, criticality, environments, and for each environment its
instance, servers and components.

#### Scenario: AC5 get an application

- **WHEN** `GET /applications/{id}` is called for a declared application
- **THEN** the response lists each environment with its instance, servers and software components
- **AND** an unknown id or a CI that is not an application gives 404
