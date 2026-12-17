# Delta for collaboration

## ADDED Requirements

### Requirement: Mentions in notes

A note SHALL mention a person by `@username`. When a note is added, the
names of its text SHALL be resolved in the same statement, as the caller,
against the active people the caller may see; each person found SHALL be
recorded once for the note. A name that is not found, and the name of a
person the caller may not see, SHALL stay plain text, and the answer of
the API SHALL be the same for both. A note SHALL hold at most 50 different
names (422). The note SHALL give its mentions (id, user name, name) for
the people the reader may see now, and none once it is removed. An email
address SHALL NOT be a mention. Notes stay append only: a name is resolved
once, when the note is added.

#### Scenario: AC1 a mention is resolved

- **WHEN** a writer adds the note "@jdoe please look, and again @JDoe"
- **THEN** the note answers with one mention, the person `jdoe`

#### Scenario: AC2 no existence leak

- **WHEN** with read isolation on, a writer of unit A mentions a person of
  unit B, and then an unknown name
- **THEN** both notes answer the same, with no mention, and no mention is
  recorded; with read isolation off the person of unit B is mentioned

#### Scenario: AC3 a reader may mention

- **WHEN** a person with a read-only role and a read grant adds a note that
  mentions `@jdoe`
- **THEN** the note has the mention and jdoe is told
