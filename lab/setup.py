#!/usr/bin/env python3
"""The setup of the connector lab (docs/design/connector-lab.md), run by lab/up.sh once the stack is up: the
organizations of the estate, the three connector sources with their settings and secret names, and their owner rules.
Idempotent: a second run changes nothing (the organizations and the sources exist, the rules are set again as they
are).

The secrets themselves are Kubernetes Secrets named by `secret_name` (the `cairn-lab-secrets` secret of the lab);
this script never sends a password or a token, only its name.
"""

from typing import Any

from labapi import CFG, Lab

# The organizations of the estate (config.env), then the sources, each with its settings and owner rules.
SOURCES: list[dict[str, Any]] = [
    {
        "code": "ad",
        "label": "Active Directory (lab)",
        "kind": "connector",
        "connector": "ldap",
        "organization": "Health",
        "on_missing": "mark",
        "missing_grace_runs": 2,
        "config": {
            "settings": {
                "url": f"ldaps://samba-ad.{CFG['LAB_NAMESPACE']}.svc:636",
                "directory_type": "active_directory",
                "base_dn": "dc=cairn,dc=lab",
                "bind_dn": "cn=Administrator,cn=users,dc=cairn,dc=lab",
                "ca_file": "/etc/cairn-lab/ca.pem",
                "people_filter": "(&(objectCategory=person)(objectClass=user)(!(sAMAccountName=Administrator)))",
                # The OU is a DN component, not an attribute, so an ou= filter matches no group (Samba answers 0 for
                # it). The teams are named after their organization (health-, retail-, it-), so the filter picks them
                # by name; the built-in Samba groups (Domain Admins and the like) carry no such prefix and stay out.
                "teams_filter": "(&(objectClass=group)(|(cn=health-*)(cn=retail-*)(cn=it-*)))",
                "schedule": "0 2 * * *",
            },
            "secret_name": "ad-bind",
        },
        "owner_rules": [
            {"from_field": "department", "match": "equals", "value": "Health", "organization": "Health"},
            {"from_field": "department", "match": "equals", "value": "Retail", "organization": "Retail"},
            # A team has no department, only its OU; the people of IT are placed by their OU too.
            {"from_field": "ou", "match": "prefix", "value": "health", "organization": "Health"},
            {"from_field": "ou", "match": "prefix", "value": "retail", "organization": "Retail"},
            {"from_field": "ou", "match": "prefix", "value": "it", "organization": "IT"},
        ],
    },
    {
        "code": "vcenter",
        "label": "vCenter (lab)",
        "kind": "connector",
        "connector": "vcenter",
        "organization": "Health",
        "on_missing": "retire",
        "missing_grace_runs": 1,
        "config": {
            "settings": {
                "url": f"https://vcsim.{CFG['LAB_NAMESPACE']}.svc",
                "username": CFG["LAB_VC_USER"],
                "ca_file": "/etc/cairn-lab/ca.pem",
                "tag_categories": ["Owner"],
                "schedule": "0 2 * * *",
            },
            "secret_name": "vcenter",
        },
        "owner_rules": [
            {"from_field": "tags.Owner", "match": "equals", "value": "health", "organization": "Health"},
            {"from_field": "tags.Owner", "match": "equals", "value": "retail", "organization": "Retail"},
            {"from_field": "folder", "match": "prefix", "value": "dc1/lab-legacy", "organization": "Retail"},
        ],
    },
    {
        "code": "kubernetes",
        "label": "Kubernetes (lab cluster)",
        "kind": "connector",
        "connector": "openshift",
        "organization": "Cairn",
        "on_missing": "mark",
        "missing_grace_runs": 2,
        "config": {
            "settings": {
                "url": "https://kubernetes.default.svc",
                "ca_file": "/var/run/secrets/kubernetes.io/serviceaccount/ca.crt",
                "cluster_name": CFG["LAB_CLUSTER"],
                "schedule": "0 2 * * *",
            },
            "secret_name": "kubernetes",
        },
        "owner_rules": [
            {"from_field": "owner", "match": "equals", "value": "Health", "organization": "Health"},
            {"from_field": "owner", "match": "equals", "value": "Retail", "organization": "Retail"},
            {"from_field": "owner", "match": "equals", "value": "Cairn", "organization": "Cairn"},
        ],
    },
]


def _org_id(lab: Lab, name: str) -> str:
    """The id of an organization of the tree, creating it when the estate does not have it yet: the setup is
    re-runnable, so a second run finds the organization and changes nothing. The owner rules and the scenarios name
    these organizations, so every one of them must exist before the sources are registered against them."""
    try:
        return lab.org(name)
    except RuntimeError:
        return str(lab.api("POST", "/organizations", {"name": name})["id"])


def setup(lab: Lab) -> None:
    orgs = {name: _org_id(lab, name) for name in CFG["LAB_ORGANIZATIONS"].split()}
    existing = {source["code"] for source in lab.api("GET", "/sources")}
    for source in SOURCES:
        # The worker runs each collect as the source: DbSink opens every transaction with the source's subject and
        # roles, and recon.check_sender refuses a source whose subject is null, since a run writes as a normal
        # importer client, never as an administrator. The lab has no Keycloak, so the subject is a fictional, stable
        # string; the tests of the recon module give their sources one the same way.
        subject = f"sub-{source['code']}"
        if source["code"] in existing:
            lab.api("PATCH", f"/sources/{source['code']}", {"config": source["config"], "subject": subject})
            print(f"updated the settings of {source['code']}", flush=True)
        else:
            lab.api(
                "POST",
                "/sources",
                {
                    "code": source["code"],
                    "label": source["label"],
                    "kind": source["kind"],
                    "connector": source["connector"],
                    "organization_id": orgs[source["organization"]],
                    "subject": subject,
                    "on_missing": source["on_missing"],
                    "missing_grace_runs": source["missing_grace_runs"],
                    "config": source["config"],
                },
            )
            print(f"created the source {source['code']}", flush=True)
        rules = [
            {
                "from_field": rule["from_field"],
                "match": rule["match"],
                "value": rule["value"],
                "organization_id": orgs[rule["organization"]],
            }
            for rule in source["owner_rules"]
        ]
        lab.api("PUT", f"/sources/{source['code']}/owner-rules", {"rules": rules})
        print(f"set the owner rules of {source['code']}", flush=True)


def main() -> None:
    with Lab() as lab:
        setup(lab)
    print("the lab is set up; run lab/scenarios.py to check it", flush=True)


if __name__ == "__main__":
    main()
