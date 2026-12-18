# Real SBOMs

Four CycloneDX 1.7 files made by Trivy 0.77.0 from public container images (18 December 2026), each gzipped. They are
a data set for the scale measures (docs/sizing.md), not test fixtures of the unit tests. Load them with
`scripts/slow_queries_report.py --sboms`, which sends them through the normal upload (`POST /cis/{id}/sbom`).

| File | Image | Components | What is special |
| --- | --- | --- | --- |
| `cairn.json.gz` | the Cairn API image (`cairn-api:lab`) | 106 | Python packages (56 with a package URL, 50 without) |
| `keycloak.json.gz` | a Keycloak image | 560 | 515 Java (Maven) libraries and 44 RPM packages, a Java list |
| `postgres.json.gz` | `registry.access.redhat.com/hi/postgresql:18` | 84 | none has a package URL: the whole list is "not identified" |
| `lgtm.json.gz` | `grafana/otel-lgtm:latest` | 5,176 | 5,076 Go modules, 5.7 MiB uncompressed, near the 10 MiB limit |

The files are unchanged, as Trivy wrote them.
