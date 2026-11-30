# Cairn: vision and scope

## Why Cairn exists

Cairn is an on-premises configuration management database (CMDB). It knows
which configuration items (CIs) exist across the estate, how they depend on
each other, who owns them and what software they run. Its first job is to
answer one question fast when a new CVE drops: **which business services are
at risk, and which items should we fix first?** The Log4Shell incident is the
reference scenario: find every Java application that embeds a vulnerable
log4j version, the servers it runs on, and the business services that depend
on it.

We build rather than buy. The market study (iTop, GLPI, i-doit, NetBox,
Device42, BMC Helix Discovery, Jira Assets and others) found no on-prem
product that fits both our stack and the vulnerability use case. The leading
open-source option, iTop, is PHP and MySQL, which we do not run in-house. The
CMDB core is a well-understood problem, and agentic coding makes a focused
build realistic.

## The estate Cairn describes

- Thousands of assets across 2 datacenters.
- Bare metal, VMware, Hyper-V, Citrix, OpenShift.
- Windows, RHEL and AIX servers, plus laptops.
- Databases: SQL Server, Oracle, PostgreSQL.
- In-house applications in Java, Angular and Python.

## Sources Cairn reconciles

| Source | What it brings | Notes |
|---|---|---|
| Tanium | Endpoints, installed software, files inside apps (e.g. log4j jars), AIX | Detection layer we keep |
| Qualys | Vulnerability findings per host | Detection layer we keep. Hosted by Qualys, so check how the no-cloud rule applies to findings |
| vCenter, Hyper-V, OpenShift | Hosts, VMs, clusters, workloads | Discovery connectors |
| Active Directory / LDAP | People, teams, computers | Owners and support groups |
| Jira Assets (Data Center) | Critical applications and servers, fed by hand | Migrate away: Data Center support ends 28 March 2029 |
| VM demand tool (in-house) | Requested and provisioned VMs | Integration to define |
| Manual edits | Ownership, criticality, business services | Highest priority, acts as a lock |

## In scope for the first release

1. A metamodel stored as data: CI classes with inheritance, attributes,
   lifecycle states, relationship types and the class pairs they may link.
2. CIs and typed relationships, with impact analysis along dependency edges.
3. Reconciliation: identify the same CI across sources, decide which source
   wins for each attribute, and explain the decision.
4. Full history: what the CMDB said at any past date, and who changed what.
5. Software inventory down to library versions, matched against CVEs, so a
   CVE can be ranked by business impact.
6. A REST API (OpenAPI) and a web UI for search, CI detail, relationship
   graph and impact views.
7. Imports from the sources above, starting with the ones the CVE scenario
   needs most.

## Out of scope for now

- ITSM workflows (incidents, changes, requests). Cairn links to tickets by
  reference; it does not replace the ticketing tool.
- Building our own discovery agents. Cairn consumes existing tools.
- Any cloud dependency at runtime. Cairn runs entirely on-prem.

## Constraints

- **On-premises only.** No SaaS, no runtime calls to public cloud services.
  Images, packages and CVE feeds come through internal mirrors.
- **Stack we master.** No PHP or MySQL. See
  [ADR 0002](adr/0002-tech-stack.md). Few, vetted dependencies: see
  [ADR 0004](adr/0004-dependency-policy.md).
- **Open source preferred** for every dependency.
- **Built by agents, owned by a human.** Work flows through the software
  factory: the owner writes intents, agents write specs and code, gates
  enforce the rules. See [AGENTS.md](../AGENTS.md).

## Open questions for the owner

These are not decided yet. Agents must not invent answers; ask the owner.

1. Who uses Cairn day to day (infrastructure ops, security, application
   owners, management), and roughly how many people?
2. How do users sign in: AD through LDAP, Kerberos, or OIDC (e.g. Keycloak)?
3. Is OpenShift the production platform for Cairn itself, or a VM?
4. Which sources come first after the CVE scenario?
5. Which CVE feeds are allowed on-prem (NVD mirror, OSV, vendor feeds)?
