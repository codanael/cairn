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
- Enable the git hooks once per clone: `make hooks`.
- Intents arrive as issues labelled `factory:run`; specs live in
  `openspec/` (living specs in `openspec/specs/`, work in progress in
  `openspec/changes/`). See the factory's intent pipeline docs.
- Running the app locally: not available yet. The first code intent adds it.

## Tech stack

Recorded in [docs/adr/0002-tech-stack.md](docs/adr/0002-tech-stack.md).
PostgreSQL is the system of record ([ADR 0001](docs/adr/0001-postgresql-core.md)).
Backend, frontend and deployment follow ADR 0002; if it is still marked
proposed, ask the owner before writing application code.

## Layout

- `docs/`: vision, data model, decision records (`docs/adr/`), and research
  material (`docs/research/`, reference only, never imported by code).
- `openspec/`: living specs and in-flight changes.
- `.factory/`: the software factory kit. Protected; do not edit.
- Application code directories are created by the first code intent and
  listed here then.

## Conventions

- Write SQL for PostgreSQL directly; keep logic that guards data integrity in
  the database (constraints, triggers) and test it against a real PostgreSQL.
- Every schema change is a migration, reversible where possible.
- Every new decision that is hard to reverse gets an ADR in `docs/adr/`,
  numbered in sequence, short.
- Commits and PR titles follow Conventional Commits, e.g.
  `feat(recon): match CIs by serial and scope`.
