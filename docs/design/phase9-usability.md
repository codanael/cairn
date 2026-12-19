# Phase 9: usability first

The owner said on 2026-12-18: user experience is the most important point of
Cairn. A CMDB that is complicated to use is not maintained. Nobody wants to
inventory their things by hand. So:

1. **What can be automated is automated.**
2. **What stays manual is easy.**
3. **A screen shows what its reader needs, and the rest on request.**

This phase comes before the French pages and before more connectors of
phase 8. A new feature that makes a screen harder to read is not done.

## Decisions of the owner (2026-12-18)

- The fixes found in phase 7 step 13 come before the French pages.
- Product owners may edit only the applications they own (issue #12).
- Most users are product owners. Design for them first.
- The user guides (p7s15) are on hold: the product will still change a lot.
- Cairn must be usable with tens of thousands of items, in speed and above all
  in the way people find and read them.
- Nobody uploads an SBOM by hand on an item. SBOMs come from other tools
  (Artifactory, Xray, Tanium).

## What the owner saw, and what we found

| Remark | Finding | Step |
|---|---|---|
| The settings of a connector are typed as JSON | True: one text field (`ui/src/app/sources.ts`). Each connector already checks its own settings in Python, so a form can come from the same definition | p9s6 |
| No clean way to give credentials | A source holds only the name of a secret. Somebody must first create it in OpenShift, and the screen cannot say if it exists | p9s6 |
| Can Cairn use a replicated PostgreSQL? | Several hosts in the address: the driver supports it (`host1,host2` with `target_session_attrs=read-write`), but Cairn never tested it. A read-only endpoint: no, every request uses one address | p9s10 |
| Duplicates in the lab | Four pairs, all wrong. Three are simulated hosts that share one serial number. One is a real bug: the Kubernetes connector gives the cluster the same identifier as its `kube-system` namespace | p9s1 |
| Too much on each screen | With sign-in off, as in the lab, an item opens on "All sections": every section on one page | p9s3, p9s4 |
| What is "All sections" for? | Printing the whole item, and the default page when sign-in is off. Neither needs a tab | p9s4 |
| Cramped, not aligned, text over text on dashboards | No check looks for it today. It needs a review of every screen at real sizes | p9s3, p9s5 |
| Names open on hover and are cut too early | A shared table style (`c-truncate`) cuts at a fixed width and unfolds on hover | p9s5 |
| A loading screen at each change of tab | Each panel of the item page is loaded when its tab opens (`@defer`), so the content goes away and comes back | p9s4 |
| End of support from a provider | Product models already have the dates, typed by hand | p9s8 |
| SBOM upload on an item | A form in the Security tab | p9s4 |
| Redfish scan of an address range, ranges linked to locations | Subnets are items today, but a subnet cannot be linked to a location | p9s9 |
| Choosing a random date for "item at a date" | A plain date field. The history of changes is already stored | p9s7 |
| Regular reviews of SQL speed | Tests check the heavy queries on seeds. The large seed has 5,794 items, which is too small | p9s2, then each phase |

## Steps

Each step is one pull request, unless it says otherwise. Screens are shown to
the owner before they are built (p9s3).

| Step | Holds | Proof | Size |
|---|---|---|---|
| p9s1 | Fixes before the first installation: fresh table statistics after a large import, the slow report, the impact of a datacenter, the false duplicate of the Kubernetes cluster, a duplicate report that ignores a serial shared by many hosts | the CVE load test passes right after an import; a plan check per query; the lab shows no false duplicate | M |
| p9s2 | Scale: a seed of 50,000 items with realistic names, owners and links, and libraries at the size of "Size goals", with upgrades that replace many lists. A report of the slowest queries on it, with their plans. Fixes of what is too slow | every screen answers in under 1 s at 50,000 items (p95, 300 people); plan checks on the new seed | L |
| p9s3 | Review of every screen with the 50,000 items: who reads it, which question it answers, what to remove, what to fold. Mock-ups of the main screens for the owner: home, list, item, CVE, dashboard | screenshots before, mock-ups after, the owner's answer | M |
| p9s4 | The item page: a short first page (what it is, who owns it, what is wrong, what depends on it), no "All sections" tab, a print view instead, tabs that change without a flash, no SBOM form. The API that receives SBOMs stays | browser test: the old content stays until the new one is ready; print test; same start page with sign-in on and off | L |
| p9s5 | Space and text: one grid, one spacing scale, aligned columns. Long names are cut in the middle (`start…end`), only when the line is full, and never move on hover. The full name shows in a tip and can be copied. Dashboards without overlaps | a browser check on every screen at three widths: no text over text, no text cut while there is room | L |
| p9s6 | Sources with a form for each connector, built from the settings the connector declares. "Test the connection" before saving, with a clear reason when it fails. Credentials in the same form | browser test: add a vCenter source without writing JSON; a test that no API answer, log or history holds a credential | L |
| p9s7 | Time line of an item: the days with changes are marked, a click shows the item on that day, arrows go to the change before and after, and the differences are shown | browser test on an item with many changes; plan check | M |
| p9s8 | End of support dates from an endoflife.date mirror, matched to product models. A date typed by hand wins | test with a sample of the data; the source of each date is on the screen | M |
| p9s9 | Networks and bare metal, two pull requests. First: a subnet can be linked to one or several locations. Then: a connector that looks for Redfish endpoints in chosen ranges | tests with a simulated Redfish server; a range with two locations never guesses | L |
| p9s10 | PostgreSQL cluster: several hosts tested with a real switch of the primary. An optional read-only address for lists, reports and dashboards | a test that stops the primary; a test that a person always sees their own change | M |
| p9s11 | Product owners edit only their own applications (issue #12) | rights tests in the database, for an owner, a member of the owner team and somebody else | M |
| p9s15 | Releases: one version, an SBOM, a signature; the same source gives the same files, and a second run changes nothing. See "Releases" | CI builds twice and compares; a second run of one version publishes nothing; a changed file under an old version is refused | L |
| p9s16 | Network devices, three pull requests. First: LibreNMS in the lab, with simulated devices. Then: a LibreNMS connector (devices, parts, ports, neighbours, addresses). Then: the applications behind each virtual server of a BIG-IP. See "Network devices" | the lab scenario: the simulated devices go through LibreNMS and arrive in Cairn; tests with recorded answers of LibreNMS; a second run changes nothing; no answer, log or history holds a credential | L |
| p9s12 | "My applications": the home page of a product owner, with what is wrong and what to do next | browser test as a product owner with three applications | M |
| p9s13 | Confirm instead of fill in: Cairn proposes servers and links for an application, the owner says yes or no | tests on the rules of the proposals; a refused proposal never comes back | L |
| p9s17 | The item list: counts by class first, at most 4 filters in view, tick boxes after "Select", Search merged into it. See the [screen review](phase9-screen-review.md) | browser test: 12 groups with no filter, rows after a search, old `/search` links still work; plan check | L |
| p9s18 | The CVE list and the CVE page of the mock-ups, without "By upgrade" | browser test: the page starts with "What to do" and is 3 screens high at most; plan check | L |
| p9s19 | Faster walk of the links: the report of single points of failure, and the impact and graph of a datacenter. Before the first installation | same answers as before on the 50,000 items; work counters in the tests; each under 1 s, or the reason why not | M |
| p9s14 | The yearly check: "Is this still right?" with one click, in the bell and by email, and the age of the last check | browser test; a job test with a fixed clock | M |

**Order:** p9s1, p9s2 and p9s3 first: the fixes, then real data, then the
review on that data. p9s4 and p9s5 follow the owner's answer on the mock-ups.
p9s12, p9s17, p9s18, p9s6, p9s7 and p9s11 come next, then p9s13 and p9s14. p9s8, p9s9, p9s10 and p9s19
do not depend on the others. p9s15 does not either, but it comes before the first installation.
p9s16 comes after p9s6 (credentials).

**After this phase:** the Artifactory and Xray connectors (8.5 and 8.6) come
first in phase 8, because SBOMs must come from them. Tanium and Qualys are
named in [vision.md](../vision.md) but have no connector and no step yet.

## Points to know

- **Credentials.** Today Cairn never stores a secret in the database
  (ADR 0035, ADR 0071). Typing one in a form changes this. It needs a new ADR
  and the choice of the owner, see "Answers of the owner".
- **endoflife.date is a public site, and Cairn makes no call to public cloud
  services.** So Cairn reads an internal copy, like the mirror of the CVE
  feeds, or a file. The licence of the data is to be checked.
- **Redfish without a password.** The owner tested it on HPE: `/redfish/v1`
  gives the SMBIOS identifier, the iLO version and the host name. Other makers
  may give less, and the standard does not say that this identifier is the one
  of the server. Check each maker before using it to match items. Without a
  match, the result goes to the review queue.
- **A scan touches the company network.** It only reads the ranges an
  administrator chose, slowly, on a schedule, and it can be stopped. The
  network and security teams must know about it.
- **A range with several locations** gives no location by itself. Cairn asks
  once, with the possible locations, and remembers the answer.
- **The read-only copy of PostgreSQL is always a little late.** Somebody who
  saves a change must see it at once, so the read after a change goes to the
  primary.

## Regular SQL reviews

At the end of each phase, and before each installation:

1. Load the 50,000 items and the CVE data, then run the load test of
   [sizing.md](../sizing.md).
2. List the slowest queries and those that read many more rows than they
   return, with their plans.
3. Fix them or write them in [roadmap-state.md](../roadmap-state.md), and add a
   plan check for each fix.

After the installation, do the same with the statistics of the real database.

## Other ideas to make Cairn easy

Less to type:

1. **"My applications" as the home page of a product owner.** Only what they
   own, what is wrong with it and what to do next.
2. **Confirm instead of fill in.** Cairn proposes ("these 4 servers look like
   yours, they run your application"). The owner says yes or no.
3. **One question at a time.** A short list "5 things to check", one click
   each, instead of a long form with empty fields.
4. **A yearly check in one click.** "Is this still right?" for each
   application, by email or in the bell, with a "Yes, nothing changed" button.
   The age of the last check is shown.
5. **Create an application in three fields:** name, owner, criticality. The
   rest comes from the sources or later.

Easier to find and read:

6. **One search for everything,** open with a key on any page, that accepts a
   name, an address, a serial number or a CVE.
7. **Group the big lists.** Show "web-prod: 48 servers" before 48 lines.
   Start from the person's own scope, not from 50,000 items.
8. **Say where a value comes from only when it matters:** when two sources do
   not agree, or when somebody must decide.
9. **Hide what is empty.** An empty section takes no room.

Less to maintain:

10. **Do not ask a person for what a source already gives.** The field is
    shown as "comes from vCenter" and is not editable by mistake.
11. **Clean up alone.** An item no source has seen for some time is proposed
    for retirement in one batch, not one by one.
12. **Measure the effort.** Count the clicks and the time of the five most
    common tasks in the browser tests. A change that makes one longer fails.

The owner chose 1, 2 and 4 first: steps p9s12, p9s13 and p9s14.

## Answers of the owner (2026-12-18)

1. **Credentials of a source:** typed in the form and stored encrypted in the
   database, for now. The key is in an OpenShift Secret. Nobody can read them
   back. It needs an ADR that changes ADR 0035 and ADR 0071.
2. **Ideas to build first:** "My applications" as the home page (1), confirm
   instead of fill in (2) and the yearly check in one click (4). Counting the
   clicks (12) and the others wait.
3. **Size:** 50,000 items may be right for items, but not for libraries. One
   Spring Boot API has hundreds of them, and one upgrade changes them all. The
   company Artifactory says it serves 827,212 artifacts. See "Size goals".
4. **French waits** for the new screens.

## Answers of the owner on the mock-ups (2026-12-19)

The owner said "All as recommended" to the six questions of the
[screen review](phase9-screen-review.md#7-questions-for-the-owner):

1. The item list first shows the counts by class; rows come after a choice.
2. A person who owns at least one application gets a short menu of four links,
   and "All pages".
3. "All sections" goes away. "Print everything" is in "More".
4. The CVE list and page are built now, without "By upgrade" (it waits for
   Xray). "Who must act" groups by support team, then by owner when there is
   no team.
5. Row actions hide until asked. `relationships`, `impact` and `history`
   return pages: this breaking change of the API is approved.
6. Retired items are in no total. Each page says how many are not shown.

## Network devices

Asked by the owner on 2026-12-18: import switches, BIG-IP and other network
devices with a protocol like SNMP. Cairn already has the classes (switch,
router, firewall, load balancer, subnet, IP address) and the links
`located_in` and `cabled_to`. No connector fills them today.

Answers of the owner (2026-12-18): LibreNMS already knows the devices. There
are F5, Check Point and Cisco devices; their number is not known. The plan
counts on LibreNMS for all network devices. SNMP version 3 is probably in use. A
read-only account on the BIG-IP is hoped for, not sure.

**LibreNMS first.** It already asks the devices by SNMP. So Cairn reads
LibreNMS by its REST API, with a read-only token, and does not ask the devices:
no SNMP library, no SNMP password in Cairn, no new opening in the firewalls.
This is how Cairn works with its other sources. It gives:

- name, maker, model, serial number, system version and location. The serial
  number matches the device;
- the parts of a stack or chassis;
- the neighbours on each port. They give the `cabled_to` links, with the ports.
  A neighbour that Cairn does not know goes to the review queue;
- the addresses and networks of the device, as proposals only.

**BIG-IP second.** The most useful part is what it serves: a virtual server, its
pool, and the servers in the pool. This shows which applications stop when the
BIG-IP stops, and which server can stop without harm. LibreNMS 26.12 reads the
virtual servers, pools and members of an F5 by SNMP and gives them in its API
(`/devices/:hostname/components`). The lab shows if this is enough. If not, the
REST API of the BIG-IP is the second way, with a read-only account. Cairn has no
class for a virtual server: the step proposes one, and how the impact crosses it,
in an ADR for the owner.

**Asking devices by SNMP from Cairn** is not planned.

### LibreNMS in the lab

Asked by the owner on 2026-12-18: the latest LibreNMS in the
[connector lab](connector-lab.md), with a sample of devices, to test the whole
way.

- **LibreNMS** in the kind cluster, with its database and its Redis: the latest
  version on the day of the step (26.12.2 on 2026-12-18), pinned by digest.
  Renovate proposes the next ones, so the lab tells us early when a new version
  breaks the connector.
- **Simulated devices:** an SNMP simulator (snmpsim, BSD licence) answers with
  recordings. LibreNMS publishes recordings for its own tests, with F5, Check
  Point and Cisco devices. One of F5 holds virtual servers. The licence of these
  files is to be checked: the lab downloads them at a fixed version, and the
  repository does not hold a copy.
- **A small network that fits together:** most of these recordings hold no
  neighbours (seen on 2026-12-18), and the devices do not know each other. So the
  lab adds a few recordings of its own: two switches, a pair of firewalls and a
  pair of BIG-IP, cabled to each other and to the hosts of the vcsim, with a
  virtual server in front of an application of the lab estate.
- **SNMP version 3** between LibreNMS and the devices, with a password made when
  the lab starts. The API token of Cairn is read-only, made at the same time.
- **Scenarios:** the devices arrive with their serial number and place; a second
  run changes nothing; a cable that moves, a new version and a device that
  leaves are followed; the impact of a BIG-IP reaches the application behind it;
  LibreNMS down or a wrong token gives a clear error and loses nothing.
- **It is optional** (`lab/up.sh` starts it with an option), because it adds
  several containers. CI does not run the lab: its tests use answers of the API
  recorded from this lab.

### Points to know about network devices

- What the API of LibreNMS gives depends on its version and on what it polls.
  The lab has the latest version; the one of the company may be older.
- LibreNMS also watches servers. Cairn takes the network devices only, unless an
  administrator chooses more: vCenter and the others know the servers better.
- The members of a pair or cluster (BIG-IP, Check Point) are several devices with
  shared addresses. They must not become several owners of the same virtual
  server or address.
- A device that leaves LibreNMS is not deleted in Cairn at once: the usual rules
  of the sources apply.

### Question for the owner about network devices

Which version of LibreNMS does the company run, and can Cairn get a read-only
token?

## Size goals

| What | Goal | Why |
|---|---|---|
| Items | 50,000 | tens of thousands (owner) |
| Library versions Cairn knows | 1,000,000 | the order of size of the company Artifactory. Only a part of its artifacts are libraries in use |
| Lines "this application holds this library" | 1,000,000 | assumption: some 3,000 deployed applications and images with some 300 libraries each |

- **Only what is deployed counts.** Cairn does not copy Artifactory: the design
  of 8.5 and 8.6 takes the versions that are deployed, or the last few.
- **An upgrade replaces hundreds of lines at once.** The test replaces the
  lists of many applications, not only loads them once.
- **Old library versions pile up.** A new list replaces the old one, but no job
  removes the versions nobody uses any more. Step p9s2 measures it and adds the
  clean-up if it is needed.
- **People never browse a million libraries.** They ask "who uses log4j-core
  below 2.17?" or "what changed in this application?". The screens start from
  a search or from an application, never from the full list.

### Real SBOMs in the test data

Made-up libraries miss what real ones hold. So p9s2 also imports the SBOMs of
Cairn itself and of what it runs with. First try on 2026-12-18 with Trivy
0.77.0:

| Image | Libraries with a package address (purl) | Components without one | File |
|---|---|---|---|
| Cairn | 54 (Python) | 50 | 144 KiB |
| Keycloak 26.8.3 | 532 (488 Maven, 44 RPM) | 1 | 748 KiB |
| PostgreSQL 18, Red Hat hardened image | 0 | 84 | 145 KiB |
| A monitoring image (Grafana and others) | 2,241 (2,171 Go) | 30 | 5.7 MiB |

What it showed:

- **Cairn refused all four.** Trivy writes CycloneDX 1.7, and Cairn reads 1.4
  to 1.6. Version 1.7 can also name components that are not part of the product
  (`isExternal`), and can mix licence names and licence expressions. This is
  part 3 of step p9s1.
- **The system packages of the hardened Red Hat images have no purl,** because
  Trivy does not know this system. Cairn cannot match them to CVEs. Step p9s2
  looks for a way, and the screen must say "not checked", not "no CVE".
- **The web libraries of Cairn are missing** from the SBOM of its image: they
  are compiled into the pages. The SBOM of a release must add them from the
  lock file.
- One file took more than half of the limit of 10 MiB. Check the limit.

## Releases

Asked by the owner on 2026-12-18. Today there is no release: no tag, the
version is `0.0.0`, and no SBOM or signature is made. The base images are
already pinned by digest and the packages by hash.

- **One version** for the image, the chart and the application.
- **Reproducible:** the same source gives the same image digest and the same
  chart file. Fixed dates, a fixed order of files, no date of the build inside.
- **Idempotent:** a second run of a published version checks and changes
  nothing. Other content under the same version is an error. A published
  version is never overwritten.
- **SBOM** of everything shipped, web libraries included, in CycloneDX. A test
  imports it in Cairn.
- **Published on GitHub, for now** (owner, 2026-12-18): the image, the chart and
  the SBOM.
- **Keyless signature, for now** (owner, 2026-12-18) of the image, the chart and
  the SBOM. The release workflow signs with its own GitHub identity, so there is
  no key to keep. Two effects to know:
  - the signature is written in a public log, with the name of the repository
    and of the workflow;
  - an on-premises site has no internet. So the release holds what is needed to
    check the signature offline, and the operator guide gives the command. Step
    p9s15 proves it without a network.
- The company copies a release to its own registry. The digest stays the same,
  so the signature still holds. Cairn itself makes no call to GitHub.
- A workflow file in `.github/` is needed: the owner approves it first.
