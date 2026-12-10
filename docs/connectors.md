# How to write a connector

A connector reads another system (a directory, vCenter, OpenShift, a
spreadsheet) and gives its data to Cairn as **records**. It does nothing
else. Cairn maps, matches, checks and writes the records itself, as the
source, with the rights of the source.

The toolkit is the Python module `cairn.recon.sdk`. It uses the standard
library only: a script outside Cairn needs this one file and Python 3.14.
Decisions: [ADR 0035](adr/0035-reconciliation-connector-toolkit-and-party-sync.md).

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
   `register_connector("ldap", LdapConnector)`.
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

Secrets never go in the settings (Cairn refuses keys like `password` or
`token`). The worker reads the secret named `ldap-bind` from the variable
`CAIRN_SECRET_LDAP_BIND`, else from the file `ldap-bind` in
`CAIRN_SECRETS_DIR` (default `/var/run/secrets/cairn`, a mounted OpenShift
Secret).

When the connector fails, the run is aborted and the job fails with the
kind of error only (`the connector ldap failed (TimeoutError)`): the error
text may hold data of the system, and jobs are readable by every role.

## 7. The OpenShift connector

The built-in connector `openshift` reads one OpenShift or Kubernetes
cluster through its API server. Add one source of the kind `connector` per
cluster. Decisions:
[ADR 0036](adr/0036-reconciliation-openshift-connector.md).

Access: a service account with **read** rights on the whole cluster (the
role `cluster-reader` on OpenShift). Its token is the secret of the source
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

## 8. Software lists (SBOMs and packages)

A source can say what software an item has. Records of the types `sbom` and
`packages` go to the `vuln` module: they do not use the mapping and never
create an item. Decisions:
[ADR 0038](adr/0038-software-lists-an-sbom-is-a-run-not-claims.md).

| Type | Payload |
|---|---|
| `sbom` | `{"subject": ..., "bom": <a CycloneDX 1.4, 1.5 or 1.6 document in JSON>}` |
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

## 9. Checklist

- The key of a record never changes.
- `record_types` lists only the types you send in full.
- No password, token, personal data or payload in a log or an error text.
- No call leaves the site: a connector talks to an internal system.
- A test runs the connector against a list of records or a fake server
  (see `tests/test_recon_sdk.py` and `tests/test_recon_openshift.py`).
