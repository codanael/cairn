# Real SBOMs

Four CycloneDX 1.7 files made by Trivy 0.77.0 from public container images (18 December 2026), each gzipped. They are
a data set for the scale measures (docs/sizing.md), not test fixtures of the unit tests. Load them with
`scripts/slow_queries_report.py --sboms`, which sends them through the normal upload (`POST /cis/{id}/sbom`).

| File | Image | Components | What is special |
| --- | --- | --- | --- |
| `cairn.json.gz` | the Cairn API image `cairn-api:lab` (a local build, not published) | 106 | Python packages (56 with a package URL, 50 without) |
| `keycloak.json.gz` | the Keycloak Server image, version 26.8.3 (the file does not name the registry) | 560 | 515 Java (Maven) libraries and 44 RPM packages, a Java list |
| `postgres.json.gz` | `registry.access.redhat.com/hi/postgresql:18` | 84 | none has a package URL: the whole list is "not identified" |
| `lgtm.json.gz` | `grafana/otel-lgtm:latest` | 5,176 | 5,076 Go modules, 5.7 MiB uncompressed, near the 10 MiB limit |

The files are unchanged, as Trivy wrote them.

Image IDs (`aquasecurity:trivy:ImageID` in each file; the file has no registry digest, and `latest` moves):

| File | Image ID |
| --- | --- |
| `cairn.json.gz` | `sha256:4b77f8d49249b5d5f1f85951c2507295e56152ea622cda5abd8240ac562005e1` |
| `keycloak.json.gz` | `sha256:d5fd4bf6ceebbceb33021b94df45d7f0e494bb8bde22a063138e8aa0127412d6` |
| `postgres.json.gz` | `sha256:a198f2d2280af92b3401e62adb5529ebc624cfd3a40b1f9d38a59a258f1e3786` |
| `lgtm.json.gz` | `sha256:85b6c7a6a51e55b68df60884b31299c1941287e5c16b2b1cef2d93140bf7f98e` |

Licences: the files are lists of facts (names, versions, hashes) that we generated with Trivy. They do not contain
the software of the images. The licences of the listed components are data inside the files, not a licence of the files.
