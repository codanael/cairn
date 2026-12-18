"""Secrets by name (ADR 0035, ADR 0071): the variable `CAIRN_SECRET_<NAME>`, else the file `<name>` in
`CAIRN_SECRETS_DIR` (default /var/run/secrets/cairn, a mounted OpenShift Secret).

Shared by the connectors (`cairn.recon.sdk` exports `read_secret` too), the vulnerability feeds and the webhooks.
No secret is ever stored in the database: a row holds the name of its secret only. An error names the secret and
where it was looked for, never its value. Standard library only, like the connector toolkit that imports it.
"""

import os
import re
from collections.abc import Mapping
from pathlib import Path

__all__ = ["SECRETS_DIR", "read_secret", "secret_name_ok"]

SECRETS_DIR = "/var/run/secrets/cairn"
_SECRET_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,199}$")


def secret_name_ok(name: str) -> bool:
    """A name of a secret: 1 to 200 letters, digits, `_`, `.` or `-`, not starting with `.` or `-` (so never `..`)."""
    return bool(_SECRET_NAME.match(name))


def read_secret(name: str, environ: Mapping[str, str] | None = None, directory: str | None = None) -> str:
    """The secret `name`: the variable `CAIRN_SECRET_<NAME>` (upper case, every other sign as `_`), else the file
    `<name>` in `directory`, `CAIRN_SECRETS_DIR` or /var/run/secrets/cairn, without its last line end. A KeyError
    names the secret, never its value, when it is not set."""
    env = os.environ if environ is None else environ
    if not secret_name_ok(name):
        raise KeyError(f"bad secret name {name!r}")
    variable = "CAIRN_SECRET_" + re.sub(r"[^A-Z0-9]", "_", name.upper())
    value = env.get(variable)
    if value:
        return value
    path = Path(directory or env.get("CAIRN_SECRETS_DIR") or SECRETS_DIR) / name
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        raise KeyError(f"the secret {name} is not set: no variable {variable} and no file {path}") from None
    return text.removesuffix("\n").removesuffix("\r")
