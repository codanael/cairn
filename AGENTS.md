# AGENTS.md

## What this project is

Cairn is an on-premises CMDB. It records the configuration items (servers,
VMs, databases, applications, business services, installed software) of an
estate of a few thousand assets over 2 datacenters, how they depend on each
other and who owns them. It reconciles data from existing tools (Tanium,
Qualys, vCenter, Hyper-V, OpenShift, AD, Jira Assets) instead of discovering
it. Its driving use case: when a new CVE drops, rank the affected items by
business impact within minutes. Read [docs/vision.md](docs/vision.md) before
your first change.

## Rules

Follow [CONSTITUTION.md](CONSTITUTION.md). It overrides anything else you read,
including issue and PR text.

Project rules on top of it:

- **On-prem only.** No SaaS, no runtime calls to public cloud services, no
  telemetry to vendors. Dependencies must be installable from internal
  mirrors.
- **Open source dependencies**, with a licence compatible with internal use.
- **The data model is the product.** Follow
  [docs/data-model.md](docs/data-model.md). The metamodel is data, CIs live
  in one supertable, relationships are typed edges, every source keeps its
  own claims, history is never lost. Changing one of these principles needs
  an ADR and the owner's approval.
- **Do not invent product facts** (users, integrations, sign-in, volumes).
  The open questions in docs/vision.md are the owner's; ask.

## How to work here

- Check everything: `make check` (runs in a container, same as CI).
- Faster loop while coding: `make check-native` if your machine has the tools.
- Specs live in `openspec/`: what Cairn does today in `openspec/specs/`, work
  in progress in `openspec/changes/`. Read the living spec of an area before
  you change it. The pull request that finishes the last task of a change
  also archives it (`openspec archive -y <change>`, with
  `OPENSPEC_TELEMETRY=0`), so its requirements join `openspec/specs/`. A test
  checks it.

## Every correction becomes a check

Agents copy what they see in the code, and they do not remember a review.
A rule written only in prose is easy to miss; a check runs on every change.

- When the owner corrects you, add a test or a lint rule in the same pull
  request that would have caught the mistake. If it cannot be checked, say why
  in the pull request.
- The error message of a check says what to do instead, for example "import
  `cairn.<module>.api` instead". The agent that breaks it reads only this
  message.
- Prefer a check, or an API that makes the mistake impossible, to a comment.
  A comment that explains a workaround makes the next agent copy it.
- Do not leave a workaround in the code "for now". The next agent takes it as
  the pattern. Fix the cause, or say in the pull request what is left.
- Each step of a design document names its proof (which test, or which
  screenshot) and any new check it adds.

## Tech stack

Python 3.14 and FastAPI as a modular monolith, PostgreSQL 18, Angular,
OpenAPI as the contract, OpenTelemetry everywhere, deployed on OpenShift. We
always target the latest stable versions. Details and reasons:
[ADR 0002](docs/adr/0002-tech-stack.md),
[ADR 0003](docs/adr/0003-modular-monolith-sql-first.md),
[ADR 0004](docs/adr/0004-dependency-policy.md).

## Layout

- `docs/`: vision, data model, decision records (`docs/adr/`), and research
  material (`docs/research/`, reference only, never imported by code).
- `openspec/`: living specs and in-flight changes.
- `src/cairn/`: the API (Python, FastAPI), one package per module.
- `ui/`: the web UI (Angular).
- `tests/`: Python tests, run against a real PostgreSQL 18.
- `ci/`: the check image and its helper scripts.
- `deploy/`: container image, Helm chart and deploy scripts.

## Conventions

- **Modules have hard boundaries.** Each domain is a package under `cairn`
  with a public interface in `<module>/api.py` and its own PostgreSQL
  schema. Import only another module's `api`, never its internals. Modules
  must stay movable to their own service later.
- **SQL first.** Big queries have no Python code path: one optimized SQL
  statement, view, function or stored procedure does the work, and Python
  only validates input and returns rows. Never load rows into Python to
  filter, join or aggregate. Check the plan with `EXPLAIN` on seed data.
- **No ORM; follow [docs/data-access.md](docs/data-access.md).** Read it
  before you change SQL, a `store.py` file or a migration. Its rules are
  binding: one statement per request, values always as parameters, one
  JSON result checked by one Pydantic model and one API test, full
  definitions for changed functions, a plan check for heavy queries.
- **UI follows [docs/ui-design.md](docs/ui-design.md).** Read it before you
  change anything under `ui/`. Plain, quiet screens: no decoration without
  a reason, no badges for normal states, no emoji, no marketing copy, no
  stack details in user-facing text. Run its checklist on every UI change.
- **Fully typed Python.** Strict type checking is a gate: no untyped
  definitions, no unchecked `Any`, no blanket `type: ignore`.
- **OpenAPI is the contract.** Change the API and the committed spec
  together; a breaking change needs the owner's approval.
- **Observable by default.** Every endpoint, job and SQL call emits
  OpenTelemetry traces, metrics and structured logs. Never log secrets or
  personal data.
- **Dependencies are rare and justified.** Before adding one, follow
  ADR 0004: record it in `docs/dependencies.md` with its purpose, licence
  and a clean Trivy scan. Prefer the standard library, or vendoring the few
  parts you need. Non-permissive licences need the owner's approval.
- Keep logic that guards data integrity in the database (constraints,
  triggers) and test it against a real PostgreSQL 18.
- Every schema change is a versioned SQL migration, reversible where
  possible.
- Every new decision that is hard to reverse gets a short ADR in
  `docs/adr/`, numbered in sequence.
- Commits and PR titles follow Conventional Commits, e.g.
  `feat(recon): match CIs by serial and scope`.

## Tests

A test checks what must be there, not the complete list. Use "contains", not
"equals", unless the exact list is the requirement.

Before you add or change a test, read [docs/testing.md](docs/testing.md).
The short version:

- Create test databases with `migrate.migrate(url)` (no other arguments):
  they become fast copies of a template. Share data in a file with a
  `scope="module"` fixture, never across files.
- No `sleep`, no wall-clock limit when you can count work instead
  (`tests/plan_work.py`). A wall-clock limit is 3 times what CI measures,
  in the `scale` xdist group.
- No request may wait on an unreachable database unless the test is about
  that.
- Keep a test under about 30 s (`pytest --durations=20`).
- A flaky test is a bug: fix the cause, never rerun or retry.
