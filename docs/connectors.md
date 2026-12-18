# How to write a connector

A connector reads another system (a directory, vCenter, OpenShift, a
spreadsheet) and gives its data to Cairn as **records**. It does nothing
else. Cairn maps, matches, checks and writes the records itself, as the
source, with the rights of the source.

The toolkit is the Python module `cairn.recon.sdk`. It uses the standard
library only: a script outside Cairn needs this file, `cairn/secrets.py`
(where `read_secret` lives, shared with the webhooks) and Python 3.14.
Decisions: [ADR 0035](adr/0035-reconciliation-connector-toolkit-and-party-sync.md).

Copy the files in this layout, next to your script (the folder on
`sys.path`), and keep their paths:

```text
cairn/__init__.py
cairn/secrets.py
cairn/recon/__init__.py
cairn/recon/sdk.py
cairn/recon/bundle.py   (only for the bundle loader, cairn.recon.load)
cairn/recon/load.py     (only for the bundle loader)
```

**If you copied `sdk.py` alone** (before ADR 0071): the new `sdk.py`
fails with `No module named 'cairn.secrets'`. Copy `cairn/secrets.py` too;
nothing else changes (`from cairn.recon.sdk import read_secret` still
works). `tests/test_recon_sdk_copy.py` checks this layout.

## 1. Words

- **Source**: an origin of data in Cairn (`vcenter-dc1`). An administrator
  adds it on the Sources page. It has an owner organization, a Keycloak
  subject (the machine client that sends its records) and roles
  (`importer`).
- **Run**: one delivery of records by a source. Open, send batches,
  complete.
- **Record**: one thing of the source: a type (`vm`, `host`, `person`), a
  key (its id in the source, unique per type), a payload (its fields, as
  JSON) and links (to other records).

## 2. A connector in 20 lines

```python
from collections.abc import Iterator

from cairn.recon.sdk import Config, Record


class Sample:
    """Hosts and the people who run them, from a small made-up system."""

    name = "sample"
    record_types = ("host", "person")  # sent in full on each run
    mapping = ({"record_type": "host", "target": "identity", "may_create": True},)

    def collect(self, config: Config) -> Iterator[Record]:
        for n in range(int(str(config.settings.get("hosts", 2)))):
            yield Record(
                "host",
                f"h{n}",
                {"class": "server", "name": f"sdk-host-{n}", "lifecycle": "active",
                 "identifiers": {"serial_number": f"SDK-{n}"}},
            )
        yield Record("person", "u1", {"name": "Sam Sample", "username": "ssample"})
```

You write four things:

- `name`: the name of the connector.
- `record_types`: the types you send **in full** on each run. A record of
  these types that stops coming is **missing**, and after the grace of the
  source Cairn follows the missing policy (mark, retire, ...). Leave it
  empty when you send only part of the data each time.
- `mapping`: the default mapping, as rows of `PUT /sources/{code}/mapping`.
  The row `identity` says that the payload already uses Cairn's field names
  (`class`, `name`, `lifecycle`, `organization`, `attrs`, `identifiers`).
  `may_create` lets the source create items.
- `collect(config)`: yield the records. `config.settings` holds the
  settings of the source; `config.secret` holds its secret.

Rules for records:

- The type is lower-case letters, digits and `_`.
- The key is 1 to 500 characters and is the same on every run. Use the id
  of the system (an entry UUID, a managed object id), never a name that
  can change.
- The same type and key only once per run.
- Links name other records of the same source: `{"rel_type": "runs_on",
  "to": "esx-1", "to_type": "host"}`, or any item by an identifier:
  `{"rel_type": "runs_on", "to_identifier": {"kind": "serial_number",
  "value": "X1"}}`.

## 3. People, teams and memberships

People and teams are not items. Records of the types `person`, `team` and
`membership` go to the party module, which writes them with its own rules
and history. They do not use the mapping: use these field names.

| Type | Fields of the payload |
|---|---|
| `person` | `name`, `username`, `email`, `external_id` (default: the key), `manager` (the key of the manager's person record), `organization` (a name or a path), `active` |
| `team` | `name`, `external_id` (default: the key), `organization`, `active` |
| `membership` | `team` (key of a team record), `person` (key of a person record), `role` (`member` or `lead`) |

- A person is found by `external_id`, then by `username`. Never by name.
- A field you leave out keeps its value.
- A missing person or team is **deactivated**, never deleted. A missing
  membership is removed.
- Cairn never takes a sign-in subject (`keycloak_subject`) from a source.
- The organization: an owner rule of the source, else the one the record
  names, else, for a new person or team, the source's own organization.
- With the check of writes on, a source cannot change the members of a team
  that holds an access grant. The record shows an error, and an
  administrator makes the change by hand.

## 4. Run it from a script (the push API)

```python
import os

from cairn.recon.sdk import Config, HttpSink, run_connector

sink = HttpSink.connect("https://cairn.example.internal", os.environ["CAIRN_TOKEN"])
done = run_connector(Sample(), sink, Config(source="sample-src", settings={"hosts": 3}))
print(done.run_id, done.state, done.counts)
```

- The token is a bearer token of the source's machine client (role
  `importer`, its subject is the source's subject).
- `run_connector` opens a run, sends batches of 5,000 records, then
  completes the run with the counts by type. Cairn checks the counts: a
  half-sent list never counts as a full one.
- On any error (of your code or of Cairn), the run is **aborted**: nothing
  of it is applied, and the next run can start.
- Only counts go to the log, never a payload.
- `HttpSink` follows no redirect, so the token goes only to the address you
  give.

Then the worker of Cairn plans and applies the run. The first run of a
source always waits for an administrator.

## 5. Try it first (dry run)

```python
from cairn.recon.sdk import dry_run

plan = dry_run(Sample(), sink, Config(source="sample-src"))
print(plan.state, plan.actions())  # {"h0": "create", ...}
```

`dry_run` sends the run in mode `review`: Cairn plans it and stops. Nothing
is written. Read the plan, then approve or cancel the run on the Sources
page (or `POST /sync-runs/approve?run_id=` and `/sync-runs/cancel?run_id=`):
until then the source takes no other run. `ListConnector(records)` is a
connector that yields a list of records, to try a mapping.

## 6. Run it inside Cairn (built-in connectors)

A built-in connector runs in the worker, with no HTTP and no token
(`DbSink`):

1. Register it in a module of `cairn.recon` and add that module to
   `CONNECTOR_MODULES` of `cairn.recon.collect`:
   `register_builtin("ldap", LdapConnector)`.
2. An administrator adds a source of the kind `connector` that names it,
   with a subject, its settings and the **name** of its secret:
   `{"settings": {"url": "ldaps://dir.internal", "schedule": "0 2 * * *"},
   "secret_name": "ldap-bind"}`.
3. The setting `schedule` (cron, 5 fields, UTC) adds a schedule
   `recon_collect_<code>` on the Jobs page: it can be turned off, or run
   now. Without it, nothing runs on its own.
4. The job `recon.collect` reads the settings and the secret, gives the
   source the connector's default mapping when it has none, and runs the
   connector. The run then goes on as the job `recon.run`.
5. A connector may also have `rules`: template "which source wins" rules
   (rows of `PUT /recon-rules`, `source: None` for its own source). The job
   adds them on the first collect of the source only, and keeps every rule
   that exists.

Secrets never go in the settings (Cairn refuses keys like `password` or
`token`). The worker reads the secret named `ldap-bind` from the variable
`CAIRN_SECRET_LDAP_BIND`, else from the file `ldap-bind` in
`CAIRN_SECRETS_DIR` (default `/var/run/secrets/cairn`, a mounted OpenShift
Secret). The same function (`cairn.secrets.read_secret`, also exported by
`cairn.recon.sdk`) reads the secrets of the vulnerability mirror and of the
webhooks.

When the connector fails, the run is aborted and the job fails with the
kind of error only (`the connector ldap failed (TimeoutError)`): the error
text may hold data of the system, and jobs are readable by every role.

## 7. The OpenShift connector

The built-in connector `openshift` reads one OpenShift or Kubernetes
cluster through its API server. Add one source of the kind `connector` per
cluster. Decisions:
[ADR 0036](adr/0036-reconciliation-openshift-connector.md).

Access: a service account with **read** rights on the whole cluster (the
role `cluster-reader` on OpenShift). With your own role, also let it list
`deploymentconfigs` of the API group `apps.openshift.io`, on a plain
Kubernetes too: without that right the API server answers 403, and a 403
fails the run (read as "none", it would retire what the source does not
see). `lab/manifests/k8s-reader.yaml` is such a role. Its token is the secret of the source
(`secret_name`). The connector uses plain HTTPS with the standard library:
it checks TLS, follows no redirect, uses no proxy (unless `use_proxy`), and
logs counts only. One call ends within `timeout` seconds and reads at most
256 MB; a list holds at most 1,000,000 items. Otherwise the run fails.

Settings:

| Setting | Meaning |
|---|---|
| `url` | The API server, `https://api.ocp1.example:6443`. Required. |
| `ca_file` | A CA file to check the certificate of the API server. Default: the CA certificates of the system. |
| `cluster_name` | The name of the platform item. Default: the host of `url` without `api.`. |
| `owner_label` | The namespace label that names the owner. Default `cairn.io/owner`. |
| `exclude_namespaces` | Name prefixes of namespaces to leave out, for example `["openshift-", "kube-"]`. |
| `page_size` | Items per page of a list (`limit`). Default 500. |
| `timeout` | Seconds per call, from 1 to 600. Default 60. |
| `use_proxy` | Use the proxy of the worker's environment. Default false. |
| `schedule` | Cron (UTC), as for any connector. |

Records (all sent in full; the key is the Kubernetes UID, also sent as the
identifier `cloud_resource_id`):

| Type | Class (default mapping) | Name | Links |
|---|---|---|---|
| `platform` | `container_platform` | `cluster_name` | - |
| `node` | `virtual_machine` | node name | `member_of` the platform |
| `namespace` | `namespace` | `<cluster>/<namespace>` | `runs_on` the platform |
| `workload` | `openshift_workload` | `<cluster>/<namespace>/<name>` | `runs_on` its namespace, `uses_image` its images |
| `image` | `container_image` | `<repository>@<digest>` | - |

- The key of the platform is the UID of the namespace `kube-system`.
- Workloads are Deployments, StatefulSets, DaemonSets and DeploymentConfigs.
- An image is known by its digest (key, and identifier `image_digest`):
  from the pods of the workloads, and from templates that name a digest.
  A pod that gives only the id of the image on the node (`sha256:...`
  without a repository) gives no image, unless its container names that
  digest.
- Nodes also give the identifier `hostname`, and the attributes CPU count
  and memory. Change the class in the mapping if your nodes are servers.
- To match one image seen by two clusters, an administrator can add the
  identification rule `container_image`: `image_digest`, global.

**Owner.** Namespaces and their workloads carry two fields for owner rules:
`owner` (the value of the label `owner_label` of the namespace) and
`namespace` (its name). For example:

```json
{"rules": [
  {"from_field": "owner", "match": "equals", "value": "health", "organization_id": "<Health>"},
  {"from_field": "namespace", "match": "prefix", "value": "retail-", "organization_id": "<Retail>"},
  {"from_field": "owner", "match": "org_path"}
]}
```

The third rule reads the label as the name or path of an organization. The
platform, nodes, images and other namespaces get the organization of the
source.

## 8. The LDAP connector

The built-in connector `ldap` reads the people and teams of one directory
(OpenLDAP or Active Directory) and sends them to the party module (section
3). Add one source of the kind `connector` per directory. Decisions:
[ADR 0040](adr/0040-reconciliation-ldap-connector.md).

Access: an account that may read the people and groups (`bind_dn`). Its
password is the secret of the source (`secret_name`). The connector uses
`ldaps://`, or `ldap://` with StartTLS. It always checks TLS (the CA file,
and the host name in the certificate), follows no referral, reads in pages,
and logs counts only: never a name, an address or a DN.

Settings:

| Setting | Meaning |
|---|---|
| `url` | The directory, `ldaps://dir.example.internal` (port 636) or `ldap://dir.example.internal` (port 389, with StartTLS). Required. |
| `base_dn` | Where people and teams are, `dc=example,dc=internal`. Required. |
| `bind_dn` | The account that reads. Without it, the bind is anonymous. |
| `ca_file` | A CA file to check the certificate of the directory. Default: the CA certificates of the system. |
| `start_tls` | For `ldap://` only. Default true; false only for a directory on this machine (tests). |
| `directory_type` | `openldap` (default) or `active_directory`: the defaults below. |
| `people_base`, `people_filter` | Where and which entries are people. Default: `base_dn`; `(objectClass=inetOrgPerson)`, or `(&(objectCategory=person)(objectClass=user))` for Active Directory. |
| `teams_base`, `teams_filter` | Where and which entries are teams. Default: `base_dn`; `groupOfNames`, `groupOfUniqueNames` and `posixGroup`, or `(objectClass=group)` for Active Directory. |
| `key_attribute` | `entryUUID` (default) or `objectGUID` (default for Active Directory). |
| `attributes` | Other attribute names for the fields `name`, `username`, `email`, `department`, `manager` and `team_name`, for example `{"name": "displayName"}`. |
| `page_size` | Entries per page. Default 500. |
| `timeout` | Seconds, from 1 to 600. Default 60. |
| `schedule` | Cron (UTC), as for any connector. |

Default attributes: `cn`, `uid`, `mail`, `departmentNumber` and `manager`
(OpenLDAP); `displayName`, `sAMAccountName`, `mail`, `department` and
`manager` (Active Directory). A team's name is its `cn`.

Records (all sent in full):

| Type | Key | Payload |
|---|---|---|
| `person` | `entryUUID` or `objectGUID`, as a UUID in lower case | `name`, `username`, `email`, `department`, `ou`, `manager` (the key of the manager's record), `active` (Active Directory: false for a disabled account) |
| `team` | the same | `name`, `ou` |
| `membership` | `<team key>/<person key>` | `team`, `person`, `role` (`member`) |

- `ou` holds the organizational units of the DN from the top down:
  `uid=ann,ou=nurses,ou=health,dc=example` gives `health/nurses`.
- Members come from `member` and `uniqueMember` (DNs) and `memberUid`
  (user names). A member that is not a person of the people filter (a
  nested group, for example) is left out. So is a disabled Active Directory
  account: a person who is disabled leaves their teams after the grace of
  the source, and comes back when the account is enabled again.
- An entry without a key is left out.

**Owner.** Owner rules of the source on `department` or `ou` give the
organization of a person or a team, for example:

```json
{"rules": [
  {"from_field": "ou", "match": "prefix", "value": "health", "organization_id": "<Health>"},
  {"from_field": "department", "match": "org_path"}
]}
```

Else a new person or team gets the organization of the source.

**Teams that hold a grant.** The source keeps the role `importer`. With the
check of writes on, it cannot change the members of a team that holds an
access grant: the record shows an error, and an administrator makes the
change by hand.

## 9. The vCenter connector

The built-in connector `vcenter` reads the clusters, ESXi hosts and virtual
machines of one vCenter. Add one source of the kind `connector` per
vCenter. Decisions:
[ADR 0041](adr/0041-reconciliation-vcenter-connector.md).

Access: a vCenter user with the role `Read-only` on the inventory
(`username`). Its password is the secret of the source (`secret_name`). The
connector uses HTTPS only, always checks TLS (the CA file, and the host name
in the certificate), uses no proxy, follows no redirect, and logs counts
only.

Settings:

| Setting | Meaning |
|---|---|
| `url` | vCenter, `https://vcenter.example.internal`. Required. |
| `username` | The vCenter user that reads, `cairn-reader@vsphere.local`. Required. |
| `ca_file` | A CA file to check the certificate of vCenter. Default: the CA certificates of the system. |
| `datacenters` | Names of the datacenters to read. Default: all. |
| `tag_categories` | Tag categories whose tags go into the records, for owner rules, for example `["Owner"]`. Default: none (no call to the REST API). |
| `page_size` | Objects per page of the property collector. Default 500. |
| `timeout` | Seconds per call, from 1 to 600. Default 60. |
| `schedule` | Cron (UTC), as for any connector. |

Records (all sent in full; the key is the managed object id, `vm-62`):

| Type | Class (default mapping) | Name | Identifiers | Links |
|---|---|---|---|---|
| `cluster` | `vmware_cluster` | `<datacenter>/<cluster>` | - | - |
| `host` | `server` | host name | BIOS UUID (`smbios_uuid`), serial number, host name | `member_of` its cluster |
| `vm` | `virtual_machine` | VM name | instance UUID (`cloud_resource_id`), BIOS UUID (`smbios_uuid`), guest host name (`hostname`), MAC addresses | `runs_on` its host |

- Hosts and VMs also give the attributes CPU count, memory, power state
  (`on`, `off`, `suspended`, `standby`, `unknown`) and FQDN; VMs the OS
  family when VMware Tools runs.
- MAC addresses are kept, but no identification rule uses them.
- A VM made by hand, or by another source, with the same BIOS UUID is
  matched, not doubled.
- Templates are left out.

**Template rules.** On its first collect, the source gets "which source
wins" rules for hosts (servers and VMs): the source has priority 10 and
`manual` 20 for the CPU count, the memory and the power state. So vCenter
wins over edits by hand for these fields; other sources still do not. Change them on the rules page
like any rule.

**Owner.** Hosts and VMs carry fields for owner rules: `datacenter`,
`cluster`, `tags` (`{"<category>": "<tag>"}`), and VMs also `folder` (the
folder path from the datacenter, `DC1/health/web`) and `resource_pool` (the
pool path below the root pool, `health/web`). For example:

```json
{"rules": [
  {"from_field": "tags.Owner", "match": "org_path"},
  {"from_field": "resource_pool", "match": "prefix", "value": "retail", "organization_id": "<Retail>"},
  {"from_field": "folder", "match": "prefix", "value": "DC1/health", "organization_id": "<Health>"}
]}
```

The first rule reads the tag of the category `Owner` as the name or path of
an organization. Clusters and other hosts get the organization of the
source.

## 10. Software lists (SBOMs and packages)

A source can say what software an item has. Records of the types `sbom` and
`packages` go to the `vuln` module: they do not use the mapping and never
create an item. Decisions:
[ADR 0038](adr/0038-software-lists-an-sbom-is-a-run-not-claims.md).

| Type | Payload |
|---|---|
| `sbom` | `{"subject": ..., "bom": <a CycloneDX 1.4, 1.5, 1.6 or 1.7 document in JSON>}` |
| `packages` | `{"subject": ..., "packages": ["pkg:rpm/redhat/openssl@3.0.7-27.el9?distro=rhel-9", ...]}` |

The subject is one of:

- `{"identifiers": {"serial_number": "SN-1"}}`: the one item, among those
  the source reads, that holds one of these identifiers;
- `{"image_digest": "sha256:..."}` or `{"file_sha256": "..."}`: an
  artifact. The list reaches every item that holds this hash as an
  identifier, now or later.

- One record is one full list: it replaces the list the source gave for the
  same subject. The same document again changes nothing.
- A subject that no item holds, or that several items hold, waits in the
  review queue ("Records to review"). A person links it to an item or
  ignores it. A list of an artifact is kept and reaches the items that get
  the hash later.
- Give each subject one record key: two records of one source for one
  subject are "ambiguous".
- A record that disappears from a full run loses its list after the missing
  grace of the source.
- The source needs the right to update items of the subject's class and
  write access to its organization.
- Limits: 50,000 components, components nested 32 levels at most.
- People upload an SBOM on the item page: that is the built-in source
  `sbom-upload`, not a connector.

## 11. Checklist

- The key of a record never changes.
- `record_types` lists only the types you send in full.
- No password, token, personal data or payload in a log or an error text.
- No call leaves the site: a connector talks to an internal system.
- A test runs the connector against a list of records or a fake server
  (see `tests/test_recon_sdk.py`, `tests/test_recon_openshift.py`,
  `tests/test_recon_ldap.py` and `tests/test_recon_vcenter.py`).
- The connector works against a real protocol: run the connector lab
  (`lab/up.sh`, then `python3 lab/scenarios.py`) before you call it done.

## 12. The connector lab

The fast tests above run connectors against fakes. The lab runs them against
simulated source systems that speak the real protocol (a Samba Active
Directory domain controller, a vcsim vCenter simulator, and the kind cluster
itself as a Kubernetes source), beside Cairn running from its Helm chart on a
local kind cluster. It is for people, not for CI: slow, needs a container
engine, never part of `make check`.

- Up and down: `lab/up.sh`, then `lab/down.sh` (the kind cluster holds
  everything).
- The six scenarios (AC1 to AC6 of the spec): `python3 lab/scenarios.py`.
- The estate (four organizations, 21 people, five teams, a virtual estate,
  a lab cluster) is fixed and fictional: `lab/seed/`.
- Design and decisions: `docs/design/connector-lab.md`; the spec:
  `openspec/changes/add-connector-lab/`; the how-to: `lab/README.md`.
