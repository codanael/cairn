# Demo data: what to try

The sandbox loads a fictional estate after each deploy (the demo data Job,
`python -m cairn.demo --showcase`). Every item name starts with `demo-`,
every person and team is made up, every address ends with `.invalid`. The
load is safe to run again: it adds only what is missing.

It has two parts:

- [demo_data.sql](../src/cairn/demo_data.sql): the small base estate (2
  datacenters, a VMware cluster, VMs, databases, 3 applications, 2 business
  services, 5 organizations). Tests use it.
- The showcase: [demo_showcase.sql](../src/cairn/demo_showcase.sql) (more
  items) and [demo_showcase.py](../src/cairn/demo_showcase.py), which goes
  through the API and the worker, as people and tools do. CVE data comes
  from a small sample mirror in [demo_feeds](../src/cairn/demo_feeds/).

## A short tour

| To see | Open | Look at |
|---|---|---|
| Impact of a failure | `demo-esx-01`, `demo-cmp-billing-core` | Impact and Depends on, list and graph |
| Places and racks | Locations; `demo-rack-n1-01` | Site, building, room, racks with units |
| Network, power, storage | `demo-sw-core-north-01`, `demo-san-north-01` | Cables with ports, two power feeds, volumes and mounts |
| Containers | `demo-ocp-prod`, `demo-wl-shop-api` | Namespace, workloads, images |
| Components and APIs | `demo-app-shop`, `demo-api-payments-v2` | Components, API map, consumers that are blocking, degraded or optional |
| Lifecycle | `demo-srv-old-01` (retired), `demo-srv-new-01` (ordered) | A retired server cannot go back to active: the class `server` has allowed transitions |
| Deleted items | Deleted items | `demo-vm-legacy-01`, to restore |
| Sync sources | Sources | 5 demo sources: virtualization (field mapping), endpoint agent, directory, code hosting, asset register |
| Sync runs | Sync runs | Done runs, one in review mode, one held by the safety stop (too many records missing) |
| Which source wins | `demo-vm-billing-01`, field CPU count | Three sources claim it; the value set by hand wins (a lock) |
| Review queue | Sync review | A package list whose host is unknown |
| Linked records | `demo-cmp-shop-api`; Records to link | Repositories and code quality projects linked to components |
| Software and licences | Software; `demo-cmp-shop-api` | Packages, versions, licences |
| CVEs by business impact | Vulnerabilities | Log4Shell (CVE-2021-44228) first: known exploited, reaches the critical invoicing service |
| Decisions | CVE-2021-45046, CVE-2020-8203 | A mitigated exposure (expires in 60 days), a "not affected" one |
| Patches | Patches | A Red Hat advisory for OpenSSL on the RHEL VMs |
| Feeds | Feeds | OSV, NVD, Red Hat VEX, KEV and EPSS, imported from the sample mirror |
| Search and saved searches | Search; Saved searches | 6 searches shared with everyone, named `Demo: ...` |
| Dashboards | Dashboards; `demo-estate` | Beside the Overview: a count, bars, a line of months, a list and the data quality errors, shared with everyone |

## Notes

- The sample feeds hold only a few advisories. With no feed mirror set
  (`CAIRN_VULN_MIRROR`), the Feeds page shows them as stale after 48 hours.
  This is expected in the sandbox.
- Saved searches belong to the actor `demo-data`. Stars are personal: sign
  in and add your own.
- The load refuses a database with items whose name does not start with
  `demo-`, so it never mixes with real data.
