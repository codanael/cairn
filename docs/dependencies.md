# Dependencies

Every runtime and development dependency, and every vendored library, has an
entry here, added by the pull request that introduces it. See
[ADR 0004](adr/0004-dependency-policy.md) for the rules.

| Name | Purpose | Licence | Scan (Trivy, date) | Why not stdlib or vendoring |
|---|---|---|---|---|
| mypy | Strict type checking gate (`mypy --strict`) | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Type checker; no stdlib equivalent |
| pytest | Test runner | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | No stdlib equivalent with fixtures and parametrization |
| ruff | Lint and format gate | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | No stdlib equivalent |
| pymarkdownlnt | Markdown lint (existing `make lint`) | MIT | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Docs lint; was already in the kit image |
| yamllint | YAML lint (existing `make lint`) | GPL-3.0-or-later (**needs owner approval**; dev tool, never shipped or imported) | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Was already in the kit image |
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
| pathspec | Transitive dependency of mypy, yamllint | MPL-2.0 (**needs owner approval**; file-level copyleft, used unmodified) | `trivy fs uv.lock`, 2026-11-30: 0 vulns | Transitive |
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

All are development tools: nothing is a runtime dependency yet. `uv` itself (MIT OR Apache-2.0) is used
only on a developer machine to write `uv.lock`; it is not in the check image.
