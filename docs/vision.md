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

## Who uses Cairn

| Persona | What they need from Cairn |
|---|---|
| IT product owner | Declare their application (components, environments, servers, owner, criticality) and check whether it is impacted by a vulnerability |
| IT risk manager | See exposure across the estate, ranked by business impact, and follow it over time |
| RSSI (CISO) | Answer "are we affected, where, how badly" within minutes of a CVE, and report on it |
| IT manager | Overview of applications, ownership and risk for the teams they run |

Product owners are the main contributors of application data; the other
personas mostly read and report. Access rights follow these roles.

## The estate Cairn describes

- Tens of thousands of items across 2 datacenters (owner, 2026-12-18).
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
- **Built by agents, owned by a human.** Agents write specs and code, the
  owner reviews, and `make check` gates every change. See
  [AGENTS.md](../AGENTS.md).

## Decided with the owner

- **Users:** the four personas above (2026-11-30).
- **Platform:** Cairn runs on OpenShift with an external PostgreSQL. The
  application is stateless, so it can scale up and down and sit behind a
  load balancer for high availability. See
  [ADR 0002](adr/0002-tech-stack.md).
- **Next sources:** ones we can provision or mock locally to test end to
  end: CSV import, an Active Directory directory (Samba AD container, owner
  on 2026-12-17), vCenter through the `vcsim` simulator, and
  Kubernetes/OpenShift through a local cluster. Tanium, Qualys and Jira
  Assets follow once the reconciliation core works. The lab that runs them
  beside Cairn: [design](design/connector-lab.md).
- **CVE feeds:** proposed in [ADR 0006](adr/0006-cve-feeds.md); the owner
  had no preference.
- **Sign-in:** OIDC through Keycloak. See [ADR 0007](adr/0007-authentication.md).

## Open questions for the owner

These are not decided yet. Agents must not invent answers; ask the owner.

1. How many people use Cairn, per persona? The total is known: 50 to 300
   (owner, 2026-12-18), and most are product owners.
