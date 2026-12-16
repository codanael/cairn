# ADR 0066: The role `operator`, and product owners on the application side

- Status: accepted
- Date: 2026-12-16

## Context

Cairn had six roles (ADR 0007). Infrastructure engineers had no role of
their own: they held `product-owner`, which by default could create,
change, link and import every class. ADR 0013 kept these rights "until the
owner decides", because tests of roadmap 1.1 relied on them, and planned to
narrow product owners to the application side later.

Question 2 of the UX plan (section 8, "Open questions for the owner") asked the owner:
"Is there a role for infrastructure engineers?" The recommended default
was: add a role `operator` (a new Keycloak role, write on the
infrastructure classes, Editor profile), and narrow `product-owner` to the
application classes as ADR 0013 planned. The owner approved this default.

## Decision

- **A new role `operator`.** A Keycloak realm role, like the others. It
  reads everything and writes the infrastructure classes. It may write at
  all (`can_write`), so the API lets its writes reach the database
  (ADR 0011), where the rights decide. In the web UI it gets the Editor
  profile (ADR 0064), like `product-owner`. A source may run with it.
- **Defaults are data.** Migration 0078 writes them in
  `rights.class_right`, as migration 0011 did. The Rights page still
  changes them. Both roles get every action (`create`, `update`,
  `delete`, `link`, `import`) on their classes. A right on a class covers
  its subclasses.
- **Application side (`product-owner`):** `application`,
  `application_instance`, `business_service`, `api`, `component`,
  `database_instance`, `database_schema`, `software`, `software_licence`,
  `container_image`, `ci_group`.
- **Infrastructure side (`operator`):** `host` (`server`,
  `virtual_machine`), `cluster` (`openshift_workload`, `redhat_cluster`,
  `vmware_cluster`, `windows_cluster`), `container_platform`, `namespace`,
  `network_device` (`load_balancer`, `network_firewall`,
  `network_router`, `network_switch`), `ip_address`, `subnet`,
  `storage_device` (`nas`, `storage_array`, `tape_library`),
  `logical_volume`, `file_share`, `location` (`building`, `datacenter`,
  `enclosure`, `floor`, `rack`, `room`, `site`), `power_device` (`pdu`,
  `power_source`), `end_user_device` (`mobile_phone`, `pc`,
  `peripheral`, `tablet`), `ci_group`.
- **Groups are shared.** A CI group holds items of both sides, so both
  roles write `ci_group`.
- **Links need either end** (ADR 0013, unchanged): a product owner still
  places an application instance on a server; an operator still links a
  server to an application instance.
- **Product owners lose the root rights.** The rights of `product-owner`
  on `ci` (create, change, link and import on every class) are removed.
- **Rights set by hand stay.** The schema can tell: a right an
  administrator set in the Rights page has a row in
  `rights.class_right_history` (the seeds of migrations 0011, 0025 and
  0030 wrote no history). A right on a class covers its subclasses, so the
  rule is: for a role and an action, migration 0078 never changes the
  effective right (`rights.roles_allow`) on a class where that class or
  one of its ancestors has a hand edit. It adds no default on a class
  with a hand edit on itself, an ancestor or a subclass, and it removes a
  right of product owners on `ci` only when no class under a hand edit
  takes its right from it. For example, an administrator who removed
  the import right of product owners on `ci` (as ADR 0013 said) still
  sees no import for them on any class after the upgrade. This relies on
  the history being complete: nothing prunes it, but a change made by a
  DBA with the trigger off is not seen and counts as a default.
- **The changes are in the rights history** on a database in use (one with
  change sets): one change set of the actor `cairn-migrate`, origin `job`,
  with the reason. A new database gets the defaults as a seed, without
  history, like migration 0011.
- A class an administrator added gets the rights of its parent class. A new
  top-level class gets no default for either role: an administrator gives
  them in the Rights page.

## Consequences

- **Upgrade note.** After migration 0078, a person with only
  `product-owner` can no longer create, change, delete or import servers,
  machines, networks, storage, locations or other infrastructure. Give the
  people who change infrastructure the role `operator` in Keycloak before
  the upgrade. A product owner may have both roles.
- **What product owners gain.** They may now delete `api`, `component`,
  `software_licence` and `container_image` items (migration 0011 gave
  delete only on the other application classes). Import becomes an
  explicit right on the 11 application classes: before, it came only
  through `ci`.
- **Keycloak.** A new install imports the role and the demo user
  `demo-ops` from `deploy/helm/cairn-keycloak/files/cairn-realm.json`. An
  existing realm is not imported again (ADR 0016): add the realm role
  `operator` in the Keycloak admin console. The demo user `demo-ops` is
  not created on an existing realm either.
- A product owner who changed infrastructure by an earlier hand edit of
  the root rights keeps it (the edit has history). To narrow them too,
  remove these rights in the Rights page.
- Ownership (roadmap 2.4) may narrow both roles further later: "only the
  items I own".

## Other options

- **Keep product owners on every class.** No upgrade work, but the rights
  say nothing: every writer may change every item.
- **One role per team (network, storage, servers).** Finer, but many roles
  to keep in Keycloak and in the Rights page, for a few thousand items.
  An administrator can still narrow `operator` in the Rights page.
