"""Rights per role, class and action, checked in the database (roadmap 1.3, ADR 0013).

The database checks every write against `rights.class_right` with the roles the API gives it; a refused write is
SQLSTATE CMD03, which the API answers with 403. With sign-in off nothing is checked.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import threading
import time
from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg"):
        pytest.importorskip(_module)

import psycopg
from psycopg.types.json import Jsonb

from cairn import migrate
from cairn.auth.api import ROLES, WRITER_ROLES
from cairn.config import Settings
from test_auth import Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run

ACTIONS = ["create", "update", "delete", "link", "import"]
APP_SIDE = ["application", "application_instance", "business_service", "database_instance", "software"]


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("rights-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"rights_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def token(key: TestKey, *roles: str, user: str = "ana") -> str:
    return mint(key, claims(realm_access={"roles": list(roles)}, preferred_username=user, sub=f"sub-{user}"))


def make_ci(url: str, cls: str, name: str) -> str:
    """A CI written with no roles set: a trusted caller, as the demo loader."""
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('setup')")
        row = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle) "
            b"select id, %s, 'active' from cmdb.ci_class where code = %s returning id",
            (name, cls),
        ).fetchone()
    assert row is not None
    return str(row[0])


def write_as(url: str, roles: list[str] | None, sql: str, *params: object) -> None:
    """Run one write in a transaction whose change set carries `roles` (None: no roles set)."""
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('t', null, null, null, 'api', null, %s::text[])", (roles,))
        conn.execute(sql.encode(), params)


def refused(url: str, roles: list[str] | None, sql: str, *params: object) -> str:
    with pytest.raises(psycopg.Error) as caught:
        write_as(url, roles, sql, *params)
    assert caught.value.sqlstate == "CMD03", caught.value
    return str(caught.value.diag.message_primary)


def scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
    assert row is not None
    return row[0]


CREATE = "insert into cmdb.ci (class_id, name) select id, %s from cmdb.ci_class where code = %s"
UPDATE = "update cmdb.ci set attrs = attrs, name = name || '-x' where id = %s"
DELETE = "update cmdb.ci set deleted_at = now() where id = %s"
LINK = (
    "insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id) "
    "select id, %s, %s from cmdb.rel_type where code = %s"
)


def effective(matrix: dict[str, object], role: str, cls: str) -> list[str]:
    rows = matrix["effective"]
    assert isinstance(rows, list)
    found = [r["actions"] for r in rows if r["role"] == role and r["class"] == cls]
    assert len(found) == 1, (role, cls)
    actions = found[0]
    assert isinstance(actions, list)
    return [str(a) for a in actions]


# --- AC1: defaults ---------------------------------------------------------------------------------------------------


def test_ac1_the_roles_of_the_database_are_cairns_roles(database: str) -> None:
    with psycopg.connect(database) as conn:
        found = dict(conn.execute(b"select code, can_write from rights.user_role").fetchall())
    assert set(found) == ROLES
    assert {role for role, can_write in found.items() if can_write} == WRITER_ROLES


def test_ac1_default_rights_follow_adr_0007(database: str) -> None:
    async def scenario(api: Api) -> None:
        reply = await api("GET", "/rights")
        assert reply.status == 200, reply.body
        matrix = as_dict(reply.body)
        assert [a["code"] for a in matrix["actions"]] == ACTIONS
        for cls in ("server", "application", "datacenter", "vmware_cluster"):
            assert effective(matrix, "admin", cls) == ACTIONS
            assert effective(matrix, "importer", cls) == ["create", "update", "link", "import"]
            for reader in ("risk-manager", "rssi", "it-manager"):
                assert effective(matrix, reader, cls) == []
        for cls in APP_SIDE:
            assert {"create", "update", "delete", "link"} <= set(effective(matrix, "product-owner", cls))
        for cls in ("server", "virtual_machine", "datacenter", "windows_cluster"):
            assert "delete" not in effective(matrix, "product-owner", cls)
        rules = matrix["rules"]
        assert isinstance(rules, list)
        assert {"role": "admin", "class": "ci", "action": "delete", "allowed": True} in rules
        classes = matrix["classes"]
        assert isinstance(classes, list) and classes[0]["code"] == "ci" and classes[0]["depth"] == 0

    run(Settings(database_url=database), scenario)


# --- AC2: the database checks every write ----------------------------------------------------------------------------


def test_ac2_writes_are_checked_per_role_class_and_action(database: str) -> None:
    server = make_ci(database, "server", "srv-1")
    app = make_ci(database, "application", "app-1")
    inst = make_ci(database, "application_instance", "inst-1")

    # Readers may do nothing, also directly in the database.
    for reader in ("risk-manager", "rssi", "it-manager"):
        assert "creating" in refused(database, [reader], CREATE, "x", "application")
        refused(database, [reader], UPDATE, app)
        refused(database, [reader], DELETE, app)
        refused(database, [reader], LINK, inst, server, "runs_on")
    # A caller with no role at all may do nothing.
    refused(database, [], CREATE, "x", "server")

    # The importer creates, changes and links, but does not delete.
    write_as(database, ["importer"], CREATE, "imp-1", "server")
    write_as(database, ["importer"], UPDATE, server)
    message = refused(database, ["importer"], DELETE, server)
    assert message == "your roles do not allow deleting items of class Server"

    # The product owner deletes on the application side only.
    write_as(database, ["product-owner"], DELETE, inst)
    refused(database, ["product-owner"], DELETE, server)
    write_as(database, ["product-owner"], UPDATE, app)

    # The admin does everything; several roles add up.
    write_as(database, ["admin"], DELETE, server)
    write_as(database, ["importer", "product-owner"], DELETE, app)

    # No roles set (sign-in off, trusted callers): nothing is checked.
    write_as(database, None, DELETE, make_ci(database, "datacenter", "dc-1"))


def test_ac2_a_right_on_a_subclass_wins_over_its_parent_and_links_need_either_end(database: str) -> None:
    server = make_ci(database, "server", "srv-1")
    inst = make_ci(database, "application_instance", "inst-1")
    dc = make_ci(database, "datacenter", "dc-1")
    # Product owners lose every right on `ci` (the root): only the application side is left.
    write_as(database, None, "delete from rights.class_right where role = 'product-owner' and class_id = 1")
    po = ["product-owner"]
    refused(database, po, UPDATE, server)
    assert "linking" in refused(database, po, LINK, server, dc, "runs_on")  # neither end is theirs
    write_as(database, po, LINK, inst, server, "runs_on")  # the instance is theirs: they may place it
    # A right on `host` covers server; a deny on server wins over an allow on host.
    write_as(
        database,
        None,
        "insert into rights.class_right (role, class_id, action, allowed) "
        "select 'product-owner', id, 'update', code = 'host' from cmdb.ci_class where code in ('host', 'server')",
    )
    refused(database, po, UPDATE, server)
    vm = make_ci(database, "virtual_machine", "vm-1")
    write_as(database, po, UPDATE, vm)


def test_ac2_read_only_roles_cannot_hold_rights(database: str) -> None:
    with pytest.raises(psycopg.Error) as caught:
        write_as(
            database,
            None,
            "insert into rights.class_right (role, class_id, action, allowed) values ('rssi', 1, 'update', true)",
        )
    assert caught.value.sqlstate == "CMD01"


# --- AC3: the API answers 403 --------------------------------------------------------------------------------------


def test_ac3_refused_writes_are_403_with_a_plain_message(database: str, key: TestKey) -> None:
    server = make_ci(database, "server", "srv-1")
    app = make_ci(database, "application", "app-1")
    po, importer, reader, admin = (
        token(key, "product-owner"),
        token(key, "importer"),
        token(key, "risk-manager"),
        token(key, "admin"),
    )

    async def scenario(api: Api) -> None:
        reply = await api("DELETE", f"/cis/{server}", token=po)
        assert reply.status == 403, reply.body
        assert as_dict(reply.body)["detail"] == "your roles do not allow deleting items of class Server"
        assert (await api("DELETE", f"/cis/{server}", token=importer)).status == 403
        for method, path, body in (
            ("POST", "/cis", {"class": "application", "name": "x"}),
            ("PATCH", f"/cis/{app}", {"name": "y"}),
            ("DELETE", f"/cis/{app}", None),
            ("POST", "/imports/cis?apply=true", "class,name\napplication,z\n"),
            ("PUT", "/rights", {"rules": [], "version": 0}),
        ):
            assert (await api(method, path, token=reader, body=body)).status == 403, (method, path)
        assert (await api("DELETE", f"/cis/{app}", token=po)).status == 204
        assert (await api("DELETE", f"/cis/{server}", token=admin)).status == 204

    run(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select count(*) from cmdb.ci where deleted_at is not null") == 2


def test_ac3_the_importer_imports_csv_and_others_need_the_right(database: str, key: TestKey) -> None:
    make_ci(database, "server", "srv-1")
    csv = "class,name\nserver,srv-2\napplication_instance,inst-2\n"
    rel_csv = (
        "source_class,source_name,rel_type,target_class,target_name\napplication_instance,inst-2,runs_on,server,srv-1\n"
    )

    async def scenario(api: Api) -> None:
        importer = token(key, "importer", user="svc")
        reply = await api("POST", "/imports/cis?apply=true", token=importer, body=csv)
        assert reply.status == 200 and as_dict(reply.body)["created"] == 2, reply.body
        reply = await api("POST", "/imports/relationships?apply=true", token=importer, body=rel_csv)
        assert reply.status == 200 and as_dict(reply.body)["created"] == 1, reply.body

        # An administrator takes the import right of product owners away: their check and their import say why.
        # (Since migration 0078 product owners import the application side only, so every import right goes.)
        matrix = as_dict((await api("GET", "/rights", token=token(key, "admin"))).body)
        rules = [r for r in matrix["rules"] if not (r["role"] == "product-owner" and r["action"] == "import")]
        body = {"rules": rules, "version": matrix["version"]}
        assert (await api("PUT", "/rights", token=token(key, "admin"), body=body)).status == 200
        po = token(key, "product-owner")
        check = await api("POST", "/imports/cis", token=po, body="class,name\nserver,srv-3\napplication,app-3\n")
        assert check.status == 200
        body = as_dict(check.body)
        assert body["errors"] == 2
        messages = [m for row in body["rows"] for m in row["messages"]]
        assert "your roles do not allow importing items of class Server" in messages
        apply = await api("POST", "/imports/cis?apply=true", token=po, body="class,name\nserver,srv-3\n")
        assert apply.status == 422 and as_dict(apply.body)["applied"] is False

    run(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select count(*) from cmdb.ci where name = 'srv-3'") == 0


# --- AC4: the admin edits the matrix, with history -------------------------------------------------------------------


def test_ac4_only_an_admin_changes_the_matrix_and_each_change_is_kept(database: str, key: TestKey) -> None:
    server = make_ci(database, "server", "srv-1")

    async def scenario(api: Api) -> None:
        admin = token(key, "admin", user="ada")
        matrix = as_dict((await api("GET", "/rights", token=token(key, "rssi"))).body)  # any role reads it
        rules, version = list(matrix["rules"]), matrix["version"]
        assert version == 0  # no change yet
        for role in ("importer", "product-owner"):
            reply = await api("PUT", "/rights", token=token(key, role), body={"rules": rules, "version": version})
            assert reply.status == 403, role
            assert as_dict(reply.body)["detail"] == "only an administrator can change the rights"

        rules.append({"role": "importer", "class": "server", "action": "delete", "allowed": True})
        reply = await api(
            "PUT",
            "/rights",
            token=admin,
            body={"rules": rules, "version": version},
            headers={"X-Change-Reason": "decommissioning"},
        )
        assert reply.status == 200, reply.body
        version = as_dict(reply.body)["version"]
        assert isinstance(version, int) and version > 0
        assert "delete" in effective(as_dict(reply.body), "importer", "server")
        assert "delete" not in effective(as_dict(reply.body), "importer", "virtual_machine")
        assert (await api("DELETE", f"/cis/{server}", token=token(key, "importer"))).status == 204

        history = await api("GET", "/rights/history", token=token(key, "it-manager"))
        assert history.status == 200 and isinstance(history.body, list)
        assert len(history.body) == 1  # only what changed
        change = as_dict(history.body[0])
        assert change["role"] == "importer" and change["class"] == "server" and change["action"] == "delete"
        assert change["old_allowed"] is None and change["new_allowed"] is True
        assert change["actor"] == "ada" and change["actor_subject"] == "sub-ada"
        assert change["reason"] == "decommissioning" and change["at"]

        for bad in (
            [{"role": "rssi", "class": "server", "action": "update", "allowed": True}],
            [{"role": "nobody", "class": "server", "action": "update", "allowed": True}],
            [{"role": "admin", "class": "nothing", "action": "update", "allowed": True}],
            [{"role": "admin", "class": "server", "action": "update", "allowed": True}] * 2,
        ):
            assert (await api("PUT", "/rights", token=admin, body={"rules": bad, "version": version})).status == 422, (
                bad
            )
        assert (
            await api(
                "PUT",
                "/rights",
                token=admin,
                body={
                    "rules": [{"role": "admin", "class": "server", "action": "fly", "allowed": True}],
                    "version": version,
                },
            )
        ).status == 422

    run(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select origin from cmdb.change_set where reason = 'decommissioning'") == "api"


# --- AC5: the caller's rights per class ------------------------------------------------------------------------------


def test_ac5_me_rights_gives_the_actions_per_class(database: str, key: TestKey) -> None:
    async def scenario(api: Api) -> None:
        reply = await api("GET", "/me/rights", token=token(key, "product-owner"))
        assert reply.status == 200 and isinstance(reply.body, list)
        mine = {row["class"]: row["actions"] for row in reply.body}
        assert "delete" in mine["application"] and "delete" not in mine["server"]
        reader = await api("GET", "/me/rights", token=token(key, "risk-manager"))
        assert reader.status == 200 and isinstance(reader.body, list)
        assert all(row["actions"] == [] for row in reader.body)
        both = await api("GET", "/me/rights", token=token(key, "importer", "product-owner"))
        assert isinstance(both.body, list)
        assert {row["class"]: row["actions"] for row in both.body}["application"] == ACTIONS

    run(oidc(database), scenario, FakeIssuer([key]))


# --- AC6: sign-in off allows everything ------------------------------------------------------------------------------


def test_ac6_open_mode_allows_everything(database: str) -> None:
    server = make_ci(database, "server", "srv-1")

    async def scenario(api: Api) -> None:
        mine = await api("GET", "/me/rights")
        assert mine.status == 200 and isinstance(mine.body, list)
        assert all(row["actions"] == ACTIONS for row in mine.body)
        assert (await api("DELETE", f"/cis/{server}")).status == 204
        matrix = as_dict((await api("GET", "/rights")).body)
        rules = [r for r in matrix["rules"] if r["role"] != "admin"]
        body = {"rules": rules, "version": matrix["version"]}
        assert (await api("PUT", "/rights", body=body, headers={"X-Actor": "bob"})).status == 200
        history = await api("GET", "/rights/history")
        assert isinstance(history.body, list) and len(history.body) == 5
        assert all(as_dict(h)["actor"] == "bob" and as_dict(h)["new_allowed"] is None for h in history.body)

    run(Settings(database_url=database), scenario)


# --- Review fixes: cascades, changed ends, changes at the same time --------------------------------------------------


def test_deleting_an_item_deletes_its_relationships_without_the_link_right(database: str) -> None:
    """The cascade of migration 0004 soft-deletes the relationships: the delete right of the item is enough."""
    server = make_ci(database, "server", "srv-1")
    inst = make_ci(database, "application_instance", "inst-1")
    dc = make_ci(database, "datacenter", "dc-1")
    write_as(database, None, LINK, inst, server, "runs_on")
    write_as(database, None, LINK, server, dc, "located_in")
    # The importer may delete servers but may link nothing.
    write_as(
        database, None, "update rights.class_right set allowed = false where role = 'importer' and action = 'link'"
    )
    write_as(
        database,
        None,
        "insert into rights.class_right (role, class_id, action, allowed) "
        "select 'importer', id, 'delete', true from cmdb.ci_class where code = 'server'",
    )
    refused(database, ["importer"], LINK, inst, server, "runs_on")
    write_as(database, ["importer"], DELETE, server)
    assert scalar(database, "select count(*) from cmdb.ci_rel where deleted_at is null") == 0
    assert scalar(database, "select count(*) from cmdb.ci_rel where deleted_at is not null") == 2


def test_changing_the_ends_of_a_relationship_needs_the_link_right_on_the_old_ends_too(database: str) -> None:
    server = make_ci(database, "server", "srv-1")
    inst = make_ci(database, "application_instance", "inst-1")
    dc = make_ci(database, "datacenter", "dc-1")
    write_as(database, None, LINK, server, dc, "located_in")
    write_as(database, None, LINK, inst, server, "runs_on")
    # Product owners keep only the application side: they may not link a server to a datacenter.
    write_as(database, None, "delete from rights.class_right where role = 'product-owner' and class_id = 1")
    po = ["product-owner"]
    # Moving the server's relationship to their instance would remove a link they may not touch.
    message = refused(
        database,
        po,
        "update cmdb.ci_rel set source_ci_id = %s where source_ci_id = %s and target_ci_id = %s",
        inst,
        server,
        dc,
    )
    assert message == "your roles do not allow linking items of class Server and Datacenter"
    refused(database, po, "update cmdb.ci_rel set deleted_at = now() where source_ci_id = %s", server)
    # Their own relationship (the instance is theirs) they may delete.
    write_as(database, po, "update cmdb.ci_rel set deleted_at = now() where source_ci_id = %s", inst)
    assert scalar(database, "select count(*) from cmdb.ci_rel where deleted_at is null") == 1


def test_a_change_of_the_rights_from_an_old_version_is_refused(database: str, key: TestKey) -> None:
    async def scenario(api: Api) -> None:
        admin = token(key, "admin", user="ada")
        matrix = as_dict((await api("GET", "/rights", token=admin)).body)
        old, rules = matrix["version"], list(matrix["rules"])
        first = rules + [{"role": "importer", "class": "server", "action": "delete", "allowed": True}]
        reply = await api("PUT", "/rights", token=admin, body={"rules": first, "version": old})
        assert reply.status == 200, reply.body
        new = as_dict(reply.body)["version"]
        assert isinstance(new, int) and isinstance(old, int) and new > old
        assert as_dict((await api("GET", "/rights", token=admin)).body)["version"] == new

        # A second admin saves the list they read before: refused, nothing written.
        second = rules + [{"role": "importer", "class": "datacenter", "action": "delete", "allowed": True}]
        reply = await api("PUT", "/rights", token=admin, body={"rules": second, "version": old})
        assert reply.status == 409, reply.body
        assert as_dict(reply.body)["detail"] == "the rights were changed by someone else: read them again"
        missing = await api("PUT", "/rights", token=admin, body={"rules": rules})
        assert missing.status == 422  # the version is required

    run(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select count(*) from rights.class_right_history") == 1
    assert (
        scalar(database, "select count(*) from rights.class_right where role = 'importer' and action = 'delete'") == 1
    )


def test_two_changes_of_the_rights_at_the_same_time_do_not_mix(database: str) -> None:
    """The first change locks the rights; the second waits, then sees the new version and is refused."""
    version = scalar(database, "select rights.rights_version()")
    rules = scalar(database, "select rights.rights_matrix() -> 'rules'")
    assert isinstance(rules, list)
    one = rules + [{"role": "importer", "class": "server", "action": "delete", "allowed": True}]
    two = [r for r in rules if r["role"] != "importer"]
    result: dict[str, object] = {}

    def second() -> None:
        try:
            write_as(database, ["admin"], "select rights.set_rights(%s::jsonb, %s)", Jsonb(two), version)
            result["second"] = "saved"
        except psycopg.Error as exc:
            result["second"] = exc.sqlstate

    with psycopg.connect(database) as first:
        first.execute(b"select cmdb.begin_change('t', null, null, null, 'api', null, %s::text[])", (["admin"],))
        first.execute(b"select rights.set_rights(%s::jsonb, %s)", (Jsonb(one), version))
        thread = threading.Thread(target=second)
        thread.start()
        thread.join(timeout=1)
        assert thread.is_alive()  # waits for the lock of the first change
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert result["second"] == "CMD04"
    assert scalar(database, "select count(*) from rights.class_right where role = 'importer'") == 5
