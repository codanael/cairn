"""The role `operator` and product owners narrowed to the application side (migration 0078, ADR 0066).

Operators write the infrastructure classes, product owners the application classes; both read everything. The
migration keeps the rights an administrator changed by hand (they have history).
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from test_auth import Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_rights import CREATE, DELETE, LINK, UPDATE, effective, make_ci, refused, scalar, token, write_as

ACTIONS = ["create", "update", "delete", "link", "import"]
APPLICATION_SIDE = [
    "application",
    "application_instance",
    "business_service",
    "api",
    "component",
    "database_instance",
    "database_schema",
    "software",
    "software_licence",
    "container_image",
    "ci_group",
]
INFRASTRUCTURE = [
    "server",
    "virtual_machine",
    "vmware_cluster",
    "openshift_workload",
    "container_platform",
    "namespace",
    "network_switch",
    "load_balancer",
    "ip_address",
    "subnet",
    "storage_array",
    "logical_volume",
    "file_share",
    "datacenter",
    "rack",
    "pdu",
    "pc",
    "ci_group",
]


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("operator-key-1")


def _new_database(postgres: Postgres, prefix: str) -> str:
    name = f"{prefix}_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    return f"{base}&dbname={name}"


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    url = _new_database(postgres, "operator")
    assert migrate.migrate(url)
    yield url


# --- AC1: the role and its defaults ----------------------------------------------------------------------------------


def test_ac1_operator_is_a_writer_role_with_the_infrastructure_classes(database: str, key: TestKey) -> None:
    assert scalar(database, "select can_write from rights.user_role where code = 'operator'") is True

    async def scenario(api: Api) -> None:
        reply = await api("GET", "/rights", token=token(key, "it-manager"))
        assert reply.status == 200, reply.body
        matrix = as_dict(reply.body)
        roles = matrix["roles"]
        assert isinstance(roles, list)
        assert {"code": "operator", "label": "Operator", "can_write": True} in roles
        for cls in INFRASTRUCTURE:
            assert effective(matrix, "operator", cls) == ACTIONS, cls
        for cls in APPLICATION_SIDE:
            assert effective(matrix, "product-owner", cls) == ACTIONS, cls
        for cls in ("application", "business_service", "software", "api"):
            assert effective(matrix, "operator", cls) == [], cls
        for cls in ("server", "virtual_machine", "rack", "network_switch", "storage_array", "vmware_cluster"):
            assert effective(matrix, "product-owner", cls) == [], cls
        rules = matrix["rules"]
        assert isinstance(rules, list)
        assert not [r for r in rules if r["role"] == "product-owner" and r["class"] == "ci"]
        assert matrix["version"] == 0  # a new database gets the defaults as a seed, without history

    run(oidc(database), scenario, FakeIssuer([key]))


# --- AC2: the database checks them -----------------------------------------------------------------------------------


def test_ac2_an_operator_writes_a_server_not_an_application(database: str) -> None:
    server = make_ci(database, "server", "srv-1")
    app = make_ci(database, "application", "app-1")
    inst = make_ci(database, "application_instance", "inst-1")
    op = ["operator"]
    write_as(database, op, CREATE, "srv-2", "server")
    write_as(database, op, CREATE, "sw-1", "network_switch")
    write_as(database, op, UPDATE, server)
    assert "creating" in refused(database, op, CREATE, "app-2", "application")
    assert "changing" in refused(database, op, UPDATE, app)
    refused(database, op, DELETE, app)
    write_as(database, op, LINK, inst, server, "runs_on")  # the server end is theirs
    write_as(database, op, DELETE, server)


def test_ac2_a_product_owner_writes_an_application_not_a_server(database: str) -> None:
    server = make_ci(database, "server", "srv-1")
    dc = make_ci(database, "datacenter", "dc-1")
    app = make_ci(database, "application", "app-1")
    inst = make_ci(database, "application_instance", "inst-1")
    po = ["product-owner"]
    write_as(database, po, CREATE, "app-2", "application")
    write_as(database, po, UPDATE, app)
    message = refused(database, po, CREATE, "srv-2", "server")
    assert message == "your roles do not allow creating items of class Server"
    assert "changing" in refused(database, po, UPDATE, server)
    assert "linking" in refused(database, po, LINK, server, dc, "runs_on")
    write_as(database, po, LINK, inst, server, "runs_on")  # the instance end is theirs
    write_as(database, po, DELETE, app)
    # Both roles together write both sides.
    write_as(database, ["product-owner", "operator"], UPDATE, server)


def test_ac2_the_api_lets_an_operator_write_and_sources_may_run_as_operator(database: str, key: TestKey) -> None:
    app = make_ci(database, "application", "app-1")
    op = token(key, "operator", user="olaf")

    async def scenario(api: Api) -> None:
        created = await api("POST", "/cis", token=op, body={"class": "server", "name": "srv-op"})
        assert created.status == 201, created.body
        refused_reply = await api("PATCH", f"/cis/{app}", token=op, body={"name": "app-2"})
        assert refused_reply.status == 403
        assert as_dict(refused_reply.body)["detail"] == "your roles do not allow changing items of class Application"
        mine = await api("GET", "/me/rights", token=op)
        assert mine.status == 200, mine.body

    run(oidc(database), scenario, FakeIssuer([key]))
    write_as(
        database, None, "update recon.source set roles = '{operator}' where code = (select min(code) from recon.source)"
    )


# --- AC3: the upgrade keeps hand-made rights -------------------------------------------------------------------------


def test_ac3_the_upgrade_narrows_product_owners_and_keeps_rights_set_by_hand(
    postgres: Postgres, tmp_path: Path
) -> None:
    before = tmp_path / "migrations"
    before.mkdir()
    for version, path in migrate.discover():
        if version < "0078":
            (before / path.name).symlink_to(path)
    url = _new_database(postgres, "operator_upgrade")
    assert migrate.migrate(url, before)
    server = make_ci(url, "server", "srv-1")
    vm = make_ci(url, "virtual_machine", "vm-1")
    # An administrator changed three rights by hand, as the Rights page does: each change has history.
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('ada', 'hand edits', null, null, 'ui', null, '{admin}'::text[])")
        # Taken away and given back: the right of product owners to change every class stays.
        conn.execute(
            b"delete from rights.class_right where role = 'product-owner' and action = 'update' "
            b"and class_id = (select id from cmdb.ci_class where code = 'ci')"
        )
        conn.execute(
            b"insert into rights.class_right (role, class_id, action, allowed) "
            b"select 'product-owner', id, 'update', true from cmdb.ci_class where code = 'ci'"
        )
        # Product owners may not import applications: the new default does not overwrite it.
        conn.execute(
            b"insert into rights.class_right (role, class_id, action, allowed) "
            b"select 'product-owner', id, 'import', false from cmdb.ci_class where code = 'application'"
        )
    hand_rows = scalar(url, "select count(*) from rights.class_right_history")

    assert migrate.migrate(url)[0] == "0078"

    po = ["product-owner"]
    write_as(url, po, UPDATE, server)  # kept: set by hand
    refused(url, po, CREATE, "srv-2", "server")  # removed: the default of migration 0011
    refused(url, po, LINK, server, vm, "runs_on")
    assert (
        scalar(
            url,
            "select allowed from rights.class_right cr join cmdb.ci_class k on k.id = cr.class_id "
            "where cr.role = 'product-owner' and k.code = 'application' and cr.action = 'import'",
        )
        is False
    )
    write_as(url, ["operator"], DELETE, vm)
    # The changes of the migration are in the rights history, with their reason.
    assert scalar(url, "select count(*) from rights.class_right_history") > hand_rows  # type: ignore[operator]
    assert (
        scalar(
            url,
            "select count(*) from rights.class_right_history h join cmdb.change_set cs on cs.id = h.change_set_id "
            "where cs.actor = 'cairn-migrate' and h.role = 'product-owner' and h.new_allowed is null",
        )
        == 3
    )  # create, link and import on `ci`
    assert scalar(
        url,
        "select count(*) from rights.class_right_history h join cmdb.change_set cs on cs.id = h.change_set_id "
        "where cs.actor = 'cairn-migrate' and h.role = 'operator'",
    ) == 14 * len(ACTIONS)


def _database_at_0077(postgres: Postgres, tmp_path: Path) -> str:
    before = tmp_path / "migrations"
    before.mkdir()
    for version, path in migrate.discover():
        if version < "0078":
            (before / path.name).symlink_to(path)
    url = _new_database(postgres, "operator_upgrade")
    assert migrate.migrate(url, before)
    return url


def _hand_edit(url: str, *statements: bytes) -> None:
    """Change rights in one change set of an administrator, as the Rights page does: each change has history."""
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('ada', 'hand edits', null, null, 'ui', null, '{admin}'::text[])")
        for statement in statements:
            conn.execute(statement)


def _allowed(url: str, role: str, cls: str, action: str) -> bool:
    value = scalar(
        url, "select rights.roles_allow(array[%s], id, %s) from cmdb.ci_class where code = %s", role, action, cls
    )
    assert isinstance(value, bool)
    return value


def _rights_under_hand_edits(url: str) -> dict[tuple[str, str, str], bool]:
    """The effective right of each (role, class, action) where the class or an ancestor has a hand edit."""
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            b"select distinct h.role, c.code, h.action, rights.roles_allow(array[h.role], c.id, h.action) "
            b"from rights.class_right_history h "
            b"join cmdb.ci_class edited on edited.id = h.class_id "
            b"join cmdb.ci_class c on edited.path @> c.path"
        ).fetchall()
    return {(role, cls, action): allowed for role, cls, action, allowed in rows}


def test_ac3_a_right_removed_by_hand_on_ci_does_not_come_back_on_the_subclasses(
    postgres: Postgres, tmp_path: Path
) -> None:
    # ADR 0013 told administrators to narrow product owners by removing their rights on `ci` in the Rights page.
    url = _database_at_0077(postgres, tmp_path)
    _hand_edit(
        url,
        b"delete from rights.class_right where role = 'product-owner' and action in ('import', 'create') "
        b"and class_id = (select id from cmdb.ci_class where code = 'ci')",
    )
    assert not _allowed(url, "product-owner", "application", "import")
    assert not _allowed(url, "product-owner", "api", "create")
    assert not _allowed(url, "product-owner", "api", "delete")
    kept = _rights_under_hand_edits(url)
    assert len(kept) > 2 * len(APPLICATION_SIDE)

    assert migrate.migrate(url)[0] == "0078"

    after = _rights_under_hand_edits(url)  # with the migration's own changes now
    assert {right: after[right] for right in kept} == kept
    assert not _allowed(url, "product-owner", "application", "import")
    assert not _allowed(url, "product-owner", "api", "create")
    assert _allowed(url, "product-owner", "api", "delete")  # a new default: delete was never edited by hand
    assert _allowed(url, "product-owner", "api", "update")
    assert not _allowed(url, "product-owner", "server", "update")  # the rest of the narrowing still happens
    assert _allowed(url, "operator", "server", "create")


@pytest.mark.parametrize("allowed", [True, False], ids=["given", "refused"])
def test_ac3_a_right_added_by_hand_on_ci_stays(postgres: Postgres, tmp_path: Path, allowed: bool) -> None:
    # Product owners had no right to delete on `ci`: an administrator gave it, or refused it, there by hand.
    url = _database_at_0077(postgres, tmp_path)
    _hand_edit(
        url,
        b"insert into rights.class_right (role, class_id, action, allowed) "
        b"select 'product-owner', id, 'delete', %s from cmdb.ci_class where code = 'ci'"
        % (b"true" if allowed else b"false"),
    )
    server = make_ci(url, "server", "srv-1")
    kept = _rights_under_hand_edits(url)
    assert kept[("product-owner", "server", "delete")] is allowed
    assert kept[("product-owner", "api", "delete")] is allowed

    assert migrate.migrate(url)[0] == "0078"

    after = _rights_under_hand_edits(url)  # with the migration's own changes now
    assert {right: after[right] for right in kept} == kept
    assert _allowed(url, "product-owner", "api", "delete") is allowed  # no new default over the hand edit
    if allowed:
        write_as(url, ["product-owner"], DELETE, server)  # kept: added by hand
    else:
        refused(url, ["product-owner"], DELETE, server)
    refused(url, ["product-owner"], CREATE, "srv-2", "server")  # removed: the default of migration 0011
