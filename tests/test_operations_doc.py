"""docs/operations.md tells the truth about the settings the code reads and the chart sets."""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)
import ast
import re
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import Postgres, in_project_image

if not in_project_image():
    pytest.importorskip("psycopg")

import psycopg

from cairn import migrate
from cairn.config import Settings
from test_keycloak_deploy import CAIRN_MINIMAL, render

pytestmark = pytest.mark.reads_docs
ROOT = Path(__file__).resolve().parent.parent
DOC = (ROOT / "docs" / "operations.md").read_text(encoding="utf-8")
CHART = ROOT / "deploy" / "helm" / "cairn"
NAME = re.compile(r"(CAIRN|OTEL)_[A-Z0-9_]+")


def _section(title: str) -> str:
    return DOC.split(f"\n## {title}\n")[1].split("\n## ")[0]


def _names_of_the_code() -> set[str]:
    found: set[str] = set()
    for path in (ROOT / "src" / "cairn").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and NAME.fullmatch(node.value):
                found.add("CAIRN_SECRET_<NAME>" if node.value == "CAIRN_SECRET_" else node.value)
    return found


def _rows() -> dict[str, tuple[str, str]]:
    """Name -> (chart cell, secret cell) of the settings table."""
    rows: dict[str, tuple[str, str]] = {}
    for line in _section("Settings").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 5 and cells[0].startswith("`"):
            rows[cells[0].strip("`")] = (cells[3], cells[4])
    return rows


def test_every_setting_of_the_code_is_in_the_guide() -> None:
    missing = sorted(_names_of_the_code() - _rows().keys())
    assert not missing, f"add these settings to the table in docs/operations.md: {missing}"


def test_every_setting_of_the_guide_is_read_by_the_code() -> None:
    unknown = sorted(_rows().keys() - _names_of_the_code())
    assert not unknown, f"remove these from docs/operations.md, no code reads them: {unknown}"


def test_the_chart_column_is_true() -> None:
    values = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))
    templates = "\n".join(p.read_text(encoding="utf-8") for p in (CHART / "templates").iterdir() if p.is_file())
    for name, (chart, secret) in _rows().items():
        assert secret in {"yes", "no"}, f"{name}: the Secret column is `yes` or `no`"
        if chart.startswith("none"):
            if "fixes" not in chart:
                assert name not in templates, f"{name} is set by the chart: write its value in docs/operations.md"
            continue
        paths = re.findall(r"`([A-Za-z.]+)`", chart)
        assert paths, f"{name}: write the chart value in backticks, or `none` if the chart cannot set it"
        for path in paths:
            node = values
            for part in path.split("."):
                assert isinstance(node, dict) and part in node, f"{name}: `{path}` is not in values.yaml"
                node = node[part]
            assert f".Values.{path}" in templates, f"{name}: no template reads `{path}`: fix the guide or the chart"


def test_the_retention_table_names_real_schedules() -> None:
    migrations = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "src" / "cairn" / "migrations").glob("*.sql"))
    for name in re.findall(r"^\| `(\w+)` \| \d\d:\d\d", _section("Retention"), re.M):
        assert f"'{name}'" in migrations, f"docs/operations.md names the schedule {name}, no migration makes it"


@pytest.mark.reads_docs
def test_the_readmes_link_to_the_guide() -> None:
    assert "docs/operations.md" in (ROOT / "README.md").read_text(encoding="utf-8"), (
        "link docs/operations.md in README.md"
    )
    assert "operations.md" in (ROOT / "deploy" / "README.md").read_text(encoding="utf-8"), (
        "link docs/operations.md in deploy/README.md"
    )


# The settings that hold a credential, written by hand: a new secret must be added here and marked `yes` in the guide.
SECRET_SETTINGS = {"CAIRN_DATABASE_URL", "CAIRN_SECRET_<NAME>", "CAIRN_TOKEN"}

# Name of a setting -> field of `Settings` (the defaults of the guide are compared with the code).
FIELDS = {
    "CAIRN_OIDC_ISSUER": "oidc_issuer",
    "CAIRN_OIDC_AUDIENCE": "oidc_audience",
    "CAIRN_LOG_LEVEL": "log_level",
    "OTEL_EXPORTER_OTLP_ENDPOINT": "otlp_endpoint",
    "OTEL_SERVICE_NAME": "service_name",
    "CAIRN_DB_POOL_MIN": "db_pool_min_size",
    "CAIRN_DB_POOL_MAX": "db_pool_max_size",
    "CAIRN_API_LOG_BUFFER": "api_log_buffer",
    "CAIRN_SEARCH_TIMEOUT_MS": "search_timeout_ms",
    "CAIRN_EXPORT_TIMEOUT_MS": "export_timeout_ms",
    "CAIRN_DASHBOARD_TIMEOUT_MS": "dashboard_timeout_ms",
    "CAIRN_ATTACHMENT_MAX_BYTES": "attachment_max_bytes",
    "CAIRN_CLAMD_ADDRESS": "clamd_address",
    "CAIRN_CLAMD_TIMEOUT_MS": "clamd_timeout_ms",
    "CAIRN_UI_DIR": "ui_dir",
    "CAIRN_WEBHOOK_ALLOWED_PORTS": "webhook_allowed_ports",
    "CAIRN_PUBLIC_URL": "public_url",
    "CAIRN_CA_BUNDLE": "ca_bundle",
    "CAIRN_SMTP_HOST": "smtp_host",
    "CAIRN_SMTP_PORT": "smtp_port",
    "CAIRN_SMTP_TLS": "smtp_tls",
    "CAIRN_SMTP_USER": "smtp_user",
    "CAIRN_SMTP_FROM": "smtp_from",
}


def _default_cells() -> dict[str, str]:
    rows: dict[str, str] = {}
    for line in _section("Settings").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 5 and cells[0].startswith("`"):
            rows[cells[0].strip("`")] = cells[2]
    return rows


def test_the_defaults_of_the_guide_are_the_defaults_of_the_code() -> None:
    settings = Settings.from_env({"CAIRN_DATABASE_URL": "postgresql://x"})
    cells = _default_cells()
    for name, field in FIELDS.items():
        value = getattr(settings, field)
        expected = "none" if value is None else ",".join(map(str, value)) if isinstance(value, tuple) else str(value)
        assert cells[name].strip("`") == expected, (
            f"{name}: the guide says {cells[name]}, the code says {expected}: fix the default in docs/operations.md"
        )


def test_the_secret_column_is_the_list_of_secret_settings() -> None:
    marked = {name for name, (_, mark) in _rows().items() if mark == "yes"}
    assert marked == SECRET_SETTINGS, f"the Secret column and SECRET_SETTINGS differ: {marked ^ SECRET_SETTINGS}"
    guessed = {n for n in _names_of_the_code() if re.search(r"TOKEN|PASSWORD|KEY", n)}
    assert guessed <= SECRET_SETTINGS, (
        f"{sorted(guessed - SECRET_SETTINGS)} look like credentials: add to SECRET_SETTINGS"
    )


def _envs(objects: list[dict[str, Any]]) -> list[dict[str, str]]:
    out = []
    for o in objects:
        if o["kind"] in {"Deployment", "Job"}:
            pod = o["spec"]["template"]["spec"]
            out.extend({e["name"]: e.get("value", "") for e in c.get("env", [])} for c in pod["containers"])
    return out


def test_each_chart_value_of_the_guide_reaches_its_variable(tmp_path: Path) -> None:
    rows = {n: c for n, (c, _) in _rows().items() if not c.startswith("none")}
    paths = sorted({p for c in rows.values() for p in re.findall(r"`([A-Za-z.]+)`", c)})
    values: dict[str, Any] = {**CAIRN_MINIMAL}
    marks = {}
    for i, path in enumerate(paths):
        node = values
        *parents, last = path.split(".")
        for part in parents:
            node = node.setdefault(part, {})
        node[last] = marks[path] = "oidc" if path == "auth.mode" else f"mark{i}x"  # the mode has two values
    objects = render("cairn", values, tmp_path)
    dump = yaml.safe_dump(objects)
    envs = _envs(objects)
    for name, cell in rows.items():
        for path in re.findall(r"`([A-Za-z.]+)`", cell):
            mark = marks[path]
            if name in {"CAIRN_DATABASE_URL", "CAIRN_CA_BUNDLE", "CAIRN_SECRET_<NAME>"}:  # by reference or path
                ok = mark in dump
            else:
                ok = any(mark in e.get(name, "") for e in envs)
            assert ok, f"{name}: the chart value {path} does not reach it: fix the guide or the chart"


def test_the_sql_of_the_database_team_makes_an_owner_without_special_rights() -> None:
    sql = _section("What the database team provides")
    assert "create database cairn owner cairn;" in sql, "the Cairn role must own the database (public.schema_migration)"
    assert "nosuperuser" in sql and "nocreaterole" in sql and "with set true, inherit false" in sql


@pytest.fixture(scope="module")
def migrated(postgres: Postgres) -> Iterator[str]:
    name = f"operations_doc_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def test_the_retention_table_is_the_data_of_a_migrated_database(migrated: str) -> None:
    with psycopg.connect(migrated) as conn:
        schedules = {r[0]: (r[1], r[2]) for r in conn.execute("select name, cron, payload from jobs.job_schedule")}
        settings = {r[0]: r[1] for r in conn.execute("select key, value from notify.setting")}
    for name, hour, minute, default in re.findall(
        r"^\| `(\w+)` \| (\d\d):(\d\d) \| .*? \| (.*?) \|$", _section("Retention"), re.M
    ):
        cron, payload = schedules[name]
        assert cron == f"{int(minute)} {int(hour)} * * *", (
            f"{name}: the guide says {hour}:{minute}, the database {cron}"
        )
        numbers = [int(n) for n in re.findall(r"\d+", default)]
        if name == "notify_cleanup":
            assert numbers == [settings["event_days"], settings["delivery_days"], settings["notification_days"]]
        elif name == "recon_expire_uploads":
            assert payload.get("hours", numbers[0]) == numbers[0], f"{name}: the guide says {default}"
        else:
            assert payload["days"] == numbers[0], f"{name}: the guide says {default}, the database {payload}"


def test_the_retention_statements_of_the_guide_run_and_change_the_retention(migrated: str) -> None:
    block = _section("Retention").split("```sql\n")[1].split("```")[0]
    with psycopg.connect(migrated) as conn:
        for statement in [s for s in block.split(";\n") if s.strip()]:
            assert conn.execute(statement.encode()).rowcount == 1, f"updates no row: {statement}"
        days = conn.execute("select payload from jobs.job_schedule where name = 'cleanup_old_jobs'").fetchone()
        hours = conn.execute("select payload from jobs.job_schedule where name = 'recon_expire_uploads'").fetchone()
        event = conn.execute("select value from notify.setting where key = 'event_days'").fetchone()
        conn.rollback()
    assert days is not None and days[0]["days"] == 60
    assert hours is not None and hours[0]["hours"] == 48
    assert event is not None and event[0] == 60


def test_the_guide_names_the_real_deployments_and_time_limit(tmp_path: Path) -> None:
    """A wrong name leaves pods that write during a restore."""
    objects = render("cairn", CAIRN_MINIMAL, tmp_path)
    by_kind = {(o["kind"], o["metadata"]["name"]): o for o in objects}
    named = set(re.findall(r"deployment/([a-z-]+)", DOC))
    real = {name.replace("rel-", "cairn-", 1) for kind, name in by_kind if kind == "Deployment"}
    assert named == real, f"docs/operations.md must scale every deployment of the chart: {sorted(real)}"
    limit = next(o["spec"]["activeDeadlineSeconds"] for (kind, _), o in by_kind.items() if kind == "Job")
    assert f"after {limit} seconds, all tries together" in DOC, f"the migration Job stops after {limit} seconds"
