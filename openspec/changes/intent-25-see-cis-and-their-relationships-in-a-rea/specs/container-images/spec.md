# Delta for container-images

## ADDED Requirements

### Requirement: UI in the API image

The API image SHALL serve the built UI as static files at `/ui/` on the same origin, with correct content types,
`index.html` not cached and hashed assets cached. The UI SHALL be built in a build stage from a hardened Node.js image;
the runtime image SHALL NOT contain Node.js.

#### Scenario: AC11 static files

- **WHEN** `/ui/main-<hash>.js` and `/ui/` are requested
- **THEN** the script is `text/javascript` and immutable, and `index.html` is `no-cache`

### Requirement: UI checks in make check

`make check` SHALL run the Angular lint, unit tests and build inside the project check image, which has Node.js.

#### Scenario: AC12 checks

- **WHEN** `make check` runs
- **THEN** the lint, the unit tests and the build of `ui/` run and must pass
