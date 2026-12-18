"""A Cairn role is listed in several places; a new role must be in all of them (review of U19, role `operator`).

The API (`cairn.auth.api.ROLES`, `WRITER_ROLES`) is the reference. The web UI has a profile for every role
(`ui/src/app/profile.ts`), the same writer roles (`ui/src/app/auth.ts`), and the roles a source may run with
(`ui/src/app/sources.ts`, as `cairn.recon.api.Role`). The Keycloak realm has every role and a demo user for it
(tests/test_keycloak_deploy.py), and the database has every role (tests/test_rights.py).
"""

import re
import typing
from pathlib import Path

from cairn.auth.api import ROLES, WRITER_ROLES
from cairn.recon.api import Role

UI = Path(__file__).resolve().parents[1] / "ui" / "src" / "app"


def _block(text: str, start: str, end: str) -> str:
    return text.split(start, 1)[1].split(end, 1)[0]


def test_every_role_has_a_profile_in_the_ui() -> None:
    profiles = _block((UI / "profile.ts").read_text(encoding="utf-8"), "PROFILE_OF_ROLE", "};")
    keys = {m.group(1) or m.group(2) for m in re.finditer(r"^\s*(?:'([a-z-]+)'|([a-z]+)):", profiles, re.M)}
    assert keys == ROLES, (
        f"ui/src/app/profile.ts: PROFILE_OF_ROLE must give a profile to each role of cairn.auth.api.ROLES; "
        f"missing {sorted(ROLES - keys)}, unknown {sorted(keys - ROLES)}"
    )


def test_the_ui_knows_the_writer_roles_of_the_api() -> None:
    writers = _block((UI / "auth.ts").read_text(encoding="utf-8"), "WRITER_ROLES: readonly string[] = [", "]")
    found = set(re.findall(r"'([a-z-]+)'", writers))
    assert found == WRITER_ROLES, (
        f"ui/src/app/auth.ts: WRITER_ROLES must equal cairn.auth.api.WRITER_ROLES; "
        f"missing {sorted(WRITER_ROLES - found)}, unknown {sorted(found - WRITER_ROLES)}"
    )


def test_sources_run_with_every_role_but_admin() -> None:
    api_roles = set(typing.get_args(Role))
    assert api_roles == ROLES - {"admin"}, "cairn.recon.api.Role: every role of ROLES but `admin` (and migration 0078)"
    ui = _block((UI / "sources.ts").read_text(encoding="utf-8"), "const ROLES = [", "]")
    assert set(re.findall(r"'([a-z-]+)'", ui)) == api_roles, (
        "ui/src/app/sources.ts: ROLES must equal cairn.recon.api.Role"
    )
