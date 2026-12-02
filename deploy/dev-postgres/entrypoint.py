"""Start a throwaway PostgreSQL for prototype environments.

On the first start (empty data directory) it creates the cluster, a password-protected user and a database,
then it runs PostgreSQL in the foreground. Settings come from the environment:

  POSTGRES_PASSWORD  required
  POSTGRES_USER      default "cairn"
  POSTGRES_DB        default "cairn"
  PGDATA             data directory (the image sets it)
"""

import os
import pwd
import subprocess
import sys
import tempfile
from pathlib import Path


def ensure_passwd_entry() -> None:
    uid = os.getuid()
    try:
        pwd.getpwuid(uid)
    except KeyError:
        with open("/etc/passwd", "a", encoding="utf-8") as f:
            f.write(f"postgres:x:{uid}:{os.getgid()}::/tmp:/sbin/nologin\n")


BIN = Path(os.environ.get("PG_BIN", "/opt/pg/bin"))


def first_start(data: Path, user: str, password: str, database: str) -> None:
    print(f"dev-postgres: creating a new cluster in {data}", flush=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir="/tmp", delete=True) as pw:
        pw.write(password)
        pw.flush()
        subprocess.run(  # noqa: S603 (fixed binary; the arguments come from this pod's own settings)
            [
                str(BIN / "initdb"),
                "-D",
                str(data),
                "-U",
                user,
                f"--pwfile={pw.name}",
                "-E",
                "UTF8",
                "--auth-local=scram-sha-256",
                "--auth-host=scram-sha-256",
            ],
            check=True,
        )
    with (data / "pg_hba.conf").open("a", encoding="utf-8") as hba:
        hba.write("host all all 0.0.0.0/0 scram-sha-256\nhost all all ::/0 scram-sha-256\n")
    if database != "postgres":
        # Single-user mode: no server, no socket, no password needed to create the database.
        subprocess.run(  # noqa: S603 (fixed binary; the arguments come from this pod's own settings)
            [str(BIN / "postgres"), "--single", "-D", str(data), "postgres"],
            input=f'CREATE DATABASE "{database}" OWNER "{user}";\n',
            text=True,
            check=True,
        )


def main() -> None:
    password = os.environ.get("POSTGRES_PASSWORD", "")
    if not password:
        sys.exit("dev-postgres: POSTGRES_PASSWORD is required")
    user = os.environ.get("POSTGRES_USER", "cairn")
    database = os.environ.get("POSTGRES_DB", "cairn")
    data = Path(os.environ["PGDATA"])
    ensure_passwd_entry()
    if not (data / "PG_VERSION").exists():
        first_start(data, user, password, database)
    # Kubernetes may add group rights to the volume when it mounts it (fsGroup); PostgreSQL refuses to start
    # unless the data directory is 0700 or 0750.
    data.chmod(0o700)
    os.execv(  # noqa: S606
        BIN / "postgres",
        [str(BIN / "postgres"), "-D", str(data), "-c", "listen_addresses=*", "-c", "unix_socket_directories=/tmp"],
    )


if __name__ == "__main__":
    main()
