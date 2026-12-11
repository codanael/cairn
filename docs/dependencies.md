# Dependencies

Every runtime and development dependency, and every vendored library, has an
entry here, added by the pull request that introduces it. See
[ADR 0004](adr/0004-dependency-policy.md) for the rules.

| Name | Purpose | Licence | Scan (Trivy, date) | Why not stdlib or vendoring |
|---|---|---|---|---|
| mypy | Strict type checking gate (`mypy --strict`) | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Type checker; no stdlib equivalent |
| pytest | Test runner | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | No stdlib equivalent with fixtures and parametrization |
| pytest-xdist | Runs the tests of `make check` in parallel (`pytest -n auto`), one process per CPU; dev only. pytest-dev project, several maintainers | MIT | `trivy fs --include-dev-deps uv.lock`, 2026-12-11: 0 vulns | No stdlib way to spread pytest tests over processes; a home-made runner would have to rebuild the fixtures and the report |
| execnet | Transitive dependency of pytest-xdist | MIT | `trivy fs --include-dev-deps uv.lock`, 2026-12-11: 0 vulns | Transitive |
| playwright | Drives headless Chromium for the end-to-end UI tests (`tests/test_e2e_ui.py`, [plan](e2e-ui-test-plan.md)); dev only, never in the runtime image | Apache-2.0 | `trivy fs --include-dev-deps uv.lock`, 2026-12-08: 0 vulns | No stdlib way to drive a browser; Playwright waits for the page itself, so tests are not flaky. Its browser comes from the Playwright image that `ci/e2e` runs (see the row below); the check image only gets `libatomic` for its Node.js driver |
| Playwright container image `mcr.microsoft.com/playwright` (e2e CI job only) | The browser (Chromium) of the end-to-end UI tests, run by `ci/e2e` as a browser server; pinned by version and digest. It also fetches the `playwright` npm package (Apache-2.0) at start. Never part of the check image or the shipped image | Apache-2.0 (image); Chromium BSD-3-Clause; Ubuntu packages under their own licences | not scanned: run, not built on. Approved by the owner on 2026-12-08 (project thread) as the browser source | The hardened image repositories lack Chromium's libraries (atk, at-spi, some X11 libraries, libgbm) |
| greenlet | Transitive dependency of playwright | MIT AND PSF-2.0 | `trivy fs --include-dev-deps uv.lock`, 2026-12-08: 0 vulns | Transitive |
| ruff | Lint and format gate | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | No stdlib equivalent |
| pymarkdownlnt | Markdown lint (existing `make lint`) | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Docs lint; was already in the kit image |
| yamllint | YAML lint (existing `make lint`) | GPL-3.0-or-later (**needs owner approval**; dev tool, never shipped or imported) | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Was already in the kit image |
| vcsim (govmomi v0.56.2, tag commit 10a792c; check image only, never shipped) | The vCenter simulator that `tests/test_recon_vcenter.py` runs. Built in the stage `vcsim` of `ci/Dockerfile` from the source archives of the Go module proxy, with the Go toolchain 1.26.12 (BSD-3-Clause, build only, not in the image); every archive and the binary are checked against pinned SHA-256 values, the Go modules by Go against `go.sum` and the checksum database. It links `github.com/google/uuid` (BSD-3-Clause), `golang.org/x/text` (BSD-3-Clause) and `gopkg.in/yaml.v3` (MIT AND Apache-2.0) | Apache-2.0 (**approved by the owner on 2026-12-10**, design phase 4 question 6) | not scanned: the owner runs `trivy image` on the check image | The only test double of vCenter; a fake SOAP server written here would test the connector against our own guess of the API. The GitHub release archive was not reachable from the agent's sandbox, so its checksum could not be pinned: the stage builds the same release from source instead |
| shellcheck-py | Shell lint for the kit's scripts | MIT (wraps GPL-3.0 shellcheck binary, **needs owner approval**) | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Kit tooling |
| shfmt-py | Shell format for the kit's scripts | MIT AND BSD-3-Clause | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Kit tooling |
| application-file-scanner | Transitive dependency of pymarkdownlnt | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| application-properties | Transitive dependency of pymarkdownlnt | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| columnar | Transitive dependency of pymarkdownlnt | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| pyjson5 | Transitive dependency of pymarkdownlnt | MIT OR Apache-2.0 | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| pyyaml | Transitive dependency of pymarkdownlnt, yamllint | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| tomli | Transitive dependency of pymarkdownlnt | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| typing-extensions | Transitive dependency of pymarkdownlnt, mypy | PSF-2.0 | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| py-walk | Transitive dependency of pymarkdownlnt | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| pathspec | Transitive dependency of mypy, yamllint | MPL-2.0 (approved by the owner on PR #14; file-level copyleft, used unmodified) | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| pygments | Transitive dependency of pytest | BSD-2-Clause | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| iniconfig | Transitive dependency of pytest | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| packaging | Transitive dependency of pytest | Apache-2.0 OR BSD-2-Clause | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| pluggy | Transitive dependency of pytest | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| colorama | Transitive dependency of pytest (Windows only) | BSD-3-Clause | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| ast-serialize | Transitive dependency of mypy | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| librt | Transitive dependency of mypy | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| mypy-extensions | Transitive dependency of mypy | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| sly | Transitive dependency of pymarkdownlnt | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| toolz | Transitive dependency of pymarkdownlnt (columnar) | BSD-3-Clause | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| wcwidth | Transitive dependency of pymarkdownlnt (columnar) | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
| annotated-doc | Transitive runtime dependency (see `uv tree --package annotated-doc --invert`) | MIT | not yet scanned (see above) | Transitive |
| annotated-types | Transitive runtime dependency (see `uv tree --package annotated-types --invert`) | MIT | not yet scanned (see above) | Transitive |
| anyio | Transitive runtime dependency (see `uv tree --package anyio --invert`) | MIT | not yet scanned (see above) | Transitive |
| certifi | Transitive runtime dependency (see `uv tree --package certifi --invert`) | MPL-2.0 (approved by the owner on PR #14; file-level copyleft, used unmodified) | not yet scanned (see above) | Transitive |
| charset-normalizer | Transitive runtime dependency (see `uv tree --package charset-normalizer --invert`) | MIT | not yet scanned (see above) | Transitive |
| click | Transitive runtime dependency (see `uv tree --package click --invert`) | BSD-3-Clause | not yet scanned (see above) | Transitive |
| fastapi | HTTP API framework and OpenAPI generation (ADR 0002) | MIT | not yet scanned (no Trivy in the sandbox; the owner runs `trivy fs uv.lock`) | Mandated by ADR 0002; too large to vendor |
| googleapis-common-protos | Transitive runtime dependency (see `uv tree --package googleapis-common-protos --invert`) | Apache-2.0 | not yet scanned (see above) | Transitive |
| h11 | Transitive runtime dependency (see `uv tree --package h11 --invert`) | MIT | not yet scanned (see above) | Transitive |
| idna | Transitive runtime dependency (see `uv tree --package idna --invert`) | BSD-3-Clause | not yet scanned (see above) | Transitive |
| ldap3 | The LDAP connector (`cairn.recon.ldap`, [ADR 0040](adr/0040-reconciliation-ldap-connector.md)): bind, StartTLS and paged searches against the directory (OpenLDAP, Active Directory). Its mock server (`MOCK_SYNC`) is the test directory of `tests/test_recon_ldap.py` | LGPL-3.0 (**approved by the owner on 2026-12-10**, design phase 4 question 6; pure Python, imported and used unmodified) | not yet scanned (no Trivy in the sandbox; the owner runs `trivy fs uv.lock`) | The standard library has no LDAP client, and the protocol (BER, controls, StartTLS) is too large to write or vendor. Alternative: `python-ldap` (permissive licence) needs the OpenLDAP C library in the image and an OpenLDAP server in the check image for its tests |
| opentelemetry-api | Transitive runtime dependency (see `uv tree --package opentelemetry-api --invert`) | Apache-2.0 | not yet scanned (see above) | Transitive |
| opentelemetry-exporter-http-transport | Transitive runtime dependency (see `uv tree --package opentelemetry-exporter-http-transport --invert`) | Apache-2.0 | not yet scanned (see above) | Transitive |
| opentelemetry-exporter-otlp-common | Transitive runtime dependency (see `uv tree --package opentelemetry-exporter-otlp-common --invert`) | Apache-2.0 | not yet scanned (see above) | Transitive |
| opentelemetry-exporter-otlp-proto-common | Transitive runtime dependency (see `uv tree --package opentelemetry-exporter-otlp-proto-common --invert`) | Apache-2.0 | not yet scanned (see above) | Transitive |
| opentelemetry-exporter-otlp-proto-http | OTLP/HTTP exporter to the on-prem collector | Apache-2.0 | not yet scanned (no Trivy in the sandbox; the owner runs `trivy fs uv.lock`) | Mandated by ADR 0002 (OTLP) |
| opentelemetry-proto | Transitive runtime dependency (see `uv tree --package opentelemetry-proto --invert`) | Apache-2.0 | not yet scanned (see above) | Transitive |
| opentelemetry-sdk | Traces, metrics and logs SDK (ADR 0002) | Apache-2.0 | not yet scanned (no Trivy in the sandbox; the owner runs `trivy fs uv.lock`) | Mandated by ADR 0002 |
| opentelemetry-semantic-conventions | Transitive runtime dependency (see `uv tree --package opentelemetry-semantic-conventions --invert`) | Apache-2.0 | not yet scanned (see above) | Transitive |
| protobuf | Transitive runtime dependency (see `uv tree --package protobuf --invert`) | BSD-3-Clause | not yet scanned (see above) | Transitive |
| psycopg | PostgreSQL driver (ADR 0002) | LGPL-3.0-only (approved by the owner on PR #14; named in ADR 0002, dynamically linked, used unmodified) | not yet scanned (no Trivy in the sandbox; the owner runs `trivy fs uv.lock`) | Mandated by ADR 0002; no stdlib PostgreSQL client |
| psycopg-binary | Prebuilt libpq for psycopg, so the image needs no compiler | LGPL-3.0-only (approved by the owner on PR #14; bundles libpq, used unmodified) | not yet scanned (no Trivy in the sandbox; the owner runs `trivy fs uv.lock`) | Avoids building libpq in the image |
| psycopg-pool | Connection pool for the API (one pool per process, sized by `CAIRN_DB_POOL_MIN` and `CAIRN_DB_POOL_MAX`) | LGPL-3.0-only (**needs owner approval**: same licence, authors and use as psycopg, approved on PR #14; dynamically linked, used unmodified) | not yet scanned (no Trivy in the sandbox; the owner runs `trivy fs uv.lock`) | Separate package by the psycopg authors; a hand-written pool would be less safe than this one |
| pyasn1 | Transitive runtime dependency of ldap3 (BER encoding) | BSD-2-Clause | not yet scanned (see above) | Transitive |
| pyvmomi | The vCenter connector (`cairn.recon.vcenter`, [ADR 0041](adr/0041-reconciliation-vcenter-connector.md)): the vSphere API (SOAP) to read clusters, hosts and VMs with the property collector | Apache-2.0 (**approved by the owner on 2026-12-10**, design phase 4 question 6) | not yet scanned (no Trivy in the sandbox; the owner runs `trivy fs uv.lock`) | The vSphere API is SOAP with a large typed schema; writing a client with the standard library is much more code. pyvmomi is VMware's own client, pure Python, with no other dependency. Alternatives: the REST API alone (no BIOS UUID, MAC addresses or power state of hosts in all versions), `govc` (a binary to run) |
| pydantic | Transitive runtime dependency (see `uv tree --package pydantic --invert`) | MIT | not yet scanned (see above) | Transitive |
| pydantic-core | Transitive runtime dependency (see `uv tree --package pydantic-core --invert`) | MIT | not yet scanned (see above) | Transitive |
| requests | Transitive runtime dependency (see `uv tree --package requests --invert`) | Apache-2.0 | not yet scanned (see above) | Transitive |
| starlette | Transitive runtime dependency (see `uv tree --package starlette --invert`) | BSD-3-Clause | not yet scanned (see above) | Transitive |
| typing-inspection | Transitive runtime dependency (see `uv tree --package typing-inspection --invert`) | MIT | not yet scanned (see above) | Transitive |
| tzdata | Transitive runtime dependency (see `uv tree --package tzdata --invert`) | Apache-2.0 | not yet scanned (see above) | Transitive |
| urllib3 | Transitive runtime dependency (see `uv tree --package urllib3 --invert`) | MIT | not yet scanned (see above) | Transitive |
| uvicorn | ASGI server that runs the API | BSD-3-Clause | not yet scanned (no Trivy in the sandbox; the owner runs `trivy fs uv.lock`) | No stdlib ASGI server |
| @angular/common, @angular/compiler, @angular/core, @angular/platform-browser, @angular/router | Angular framework of the web UI (ADR 0002); these ship in the UI bundle | MIT | `npm audit` on `ui/package-lock.json`, 2026-12-02: 0 vulns (Trivy not run in the sandbox) | The framework chosen in ADR 0002 |
| rxjs | Angular's reactive core (peer of `@angular/core`, used by the router) | Apache-2.0 | `npm audit`, 2026-12-02: 0 vulns | Required by Angular |
| tslib | TypeScript runtime helpers in the UI bundle | 0BSD | `npm audit`, 2026-12-02: 0 vulns | Required by Angular |
| @angular/build, @angular/cli, @angular/compiler-cli | Build, test runner and CLI of the UI (dev only, never shipped) | MIT | `npm audit`, 2026-12-02: 0 vulns | Angular's own toolchain |
| typescript | TypeScript compiler (dev only) | Apache-2.0 | `npm audit`, 2026-12-02: 0 vulns | Required by Angular |
| vitest, jsdom | UI unit tests (dev only) | MIT | `npm audit`, 2026-12-02: 0 vulns | Angular's default test runner and DOM |
| eslint, @eslint/js, typescript-eslint, angular-eslint | UI lint gate (dev only) | MIT | `npm audit`, 2026-12-02: 0 vulns | No alternative that Angular supports |
| @hey-api/openapi-ts | Generates the TypeScript client of `openapi.json` into `ui/src/app/api` (dev only) | MIT | `npm audit`, 2026-12-02: 0 vulns, after pinning `cross-spawn` and `js-yaml` with `overrides` in `ui/package.json` | ADR 0002 asks for a generated client; writing a generator is more code than the dependency |
| Upstream Keycloak image `quay.io/keycloak/keycloak@sha256:410dba713cf9941eb26caf66ab3e382d7a5600b478906f476345503432cfaa51` (26.8.2, digest of the linux/amd64 image, pulled with `--platform linux/amd64`; the tag's multi-arch index is `sha256:b12c63c23040beff917078db3d32acfefae21383dc96362cd4b47dd7a9e3ec43`; OpenShift sandbox deploy only) | The identity provider of the sandbox, so the deployed Cairn runs with sign-in on ([ADR 0016](adr/0016-keycloak-on-the-sandbox.md)). Run unchanged, pulled anonymously by digest and copied to the cluster's registry; never in Cairn's image | Apache-2.0 (Keycloak); UBI 9 micro packages under their own licences. **Approved by the owner on 2026-12-09 (project thread)**: an exception to ADR 0005 (not under the approved prefix `registry.access.redhat.com/hi/`). No hardened Keycloak image exists, and the Red Hat build of Keycloak (`registry.redhat.io/rhbk/keycloak-rhel9`) needs a Red Hat registry account that the repository does not have (`REDHAT_REGISTRY_*` secrets are empty). Swap to the Red Hat build when the owner adds those secrets | not scanned: quay.io is not reachable from the agent sandbox. Digests read on 2026-12-08 from Docker Hub's copy `keycloak/keycloak:26.8.2` (same index digest, pushed by keycloakbot on 2026-12-07; the amd64 digest is the linux/amd64 entry of that index). The owner runs `trivy image` on it | Sign-in needs a Keycloak (ADR 0007) and the sandbox has none; the Red Hat hardened catalog has no Keycloak image |
| Lucide icons (31 SVG files, lucide-static 0.460.0) | Icons of the design system in `docs/design-system/assets/Icons/`; the UI will inline them when the overhaul starts. Reference only for now: nothing in `ui/` uses them yet | ISC (notice in `docs/design-system/assets/Icons/LICENSE-lucide.txt`) | not scanned: static SVG drawings, no code | Vendored as copied SVG paths: no package, no icon font, nothing loaded at run time |
| npm packages below those (about 590 in `ui/package-lock.json`) | Transitive dependencies of the above, pinned by the lock file | MIT, Apache-2.0, ISC, BSD, 0BSD, and: MPL-2.0 for `lightningcss` and its platform binaries (approved by the owner on PR #26: dev only, a build tool of Angular, used unmodified, never shipped), BlueOak-1.0.0 (`minimatch`, `lru-cache`, dev only), Python-2.0 (`argparse`, dev only), CC-BY-4.0 (`caniuse-lite`, browser data, dev only) | `npm audit`, 2026-12-02: 0 vulns | Transitive |

Dev tools are listed first; the runtime dependencies are at the end of the table. Trivy could not run in the
sandbox, so every row marked "not yet scanned" must be scanned before merge. For the UI's npm packages, the owner
accepted `npm audit` instead of Trivy on PR #26, until Trivy runs in CI. `uv` itself (MIT OR Apache-2.0) is used
only on a developer machine to write `uv.lock`; it is not in the check image.
