"""The CVE gate of CI (ci/cve_gate.py, ADR 0056): which scan findings fail the build, and the escape hatch."""

import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ci"))
import cve_gate as g  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TODAY = dt.date(2026, 12, 11)


def vuln(vid: str, pkg: str, severity: str = "HIGH", fixed: str = "", version: str = "1.0") -> dict[str, Any]:
    return {
        "VulnerabilityID": vid,
        "PkgName": pkg,
        "InstalledVersion": version,
        "FixedVersion": fixed,
        "Severity": severity,
        "Title": "t",
    }


def report(tmp_path: Path, name: str, *vulns: dict[str, Any]) -> Path:
    path = tmp_path / f"{name}.json"
    data = {"ArtifactName": name, "Results": [{"Target": "uv.lock", "Vulnerabilities": list(vulns)}]}
    path.write_text(json.dumps(data))
    return path


def exceptions(tmp_path: Path, body: str) -> tuple[list[g.Exception_], list[str]]:
    path = tmp_path / "cve-exceptions.toml"
    path.write_text(body)
    return g.load_exceptions(path, TODAY)


def run(tmp_path: Path, vulns: list[dict[str, Any]], body: str = "", *, partial: bool = False) -> g.Result:
    findings = g.load_findings([report(tmp_path, "repo", *vulns)])
    exc, errors = exceptions(tmp_path, body)
    return g.evaluate(findings, exc, errors, TODAY, partial=partial)


def entry(vid: str = "CVE-2026-1111", pkg: str = "openssl", expires: str = "2027-01-31", blocked_fix: str = "") -> str:
    extra = f'blocked_fix = "{blocked_fix}"\n' if blocked_fix else ""
    return (
        f'[[exception]]\nid = "{vid}"\npackage = "{pkg}"\n'
        f'reason = "Not reachable: we never parse untrusted certificates."\nexpires = {expires}\n{extra}'
    )


def test_no_findings_pass(tmp_path: Path) -> None:
    assert run(tmp_path, []).ok


def test_high_and_critical_fail_and_name_the_fix(tmp_path: Path) -> None:
    result = run(tmp_path, [vuln("CVE-2026-1", "a", "CRITICAL", fixed="2.0"), vuln("CVE-2026-2", "b", "HIGH")])
    assert not result.ok
    assert any("CVE-2026-1" in f and "update a to 2.0" in f for f in result.failures)
    assert any("CVE-2026-2" in f and "no fix yet" in f for f in result.failures)


def test_lower_severities_are_listed_but_do_not_fail(tmp_path: Path) -> None:
    result = run(tmp_path, [vuln("CVE-2026-3", "c", "MEDIUM", fixed="1.1"), vuln("CVE-2026-4", "d", "LOW")])
    assert result.ok
    assert {f.id for f in result.other} == {"CVE-2026-3", "CVE-2026-4"}


def test_the_same_finding_in_two_reports_counts_once(tmp_path: Path) -> None:
    v = vuln("CVE-2026-5", "e")
    findings = g.load_findings([report(tmp_path, "repo", v), report(tmp_path, "image", v)])
    assert len(findings) == 1


def test_an_exception_accepts_a_vulnerability_without_a_fix(tmp_path: Path) -> None:
    result = run(tmp_path, [vuln("CVE-2026-1111", "openssl")], entry())
    assert result.ok
    assert any("CVE-2026-1111" in w and "2027-01-31" in w for w in result.waived)


def test_an_exception_does_not_cover_another_package(tmp_path: Path) -> None:
    result = run(tmp_path, [vuln("CVE-2026-1111", "openssl"), vuln("CVE-2026-1111", "libssl")], entry())
    assert any("libssl" in f for f in result.failures)


def test_an_exception_does_not_apply_once_a_fix_exists(tmp_path: Path) -> None:
    result = run(tmp_path, [vuln("CVE-2026-1111", "openssl", fixed="3.5.1")], entry())
    assert not result.ok
    assert any("a fix exists (3.5.1)" in f for f in result.failures)


def test_a_blocked_fix_is_accepted_for_30_days_at_most(tmp_path: Path) -> None:
    found = [vuln("CVE-2026-1111", "openssl", fixed="3.5.1")]
    short = run(tmp_path, found, entry(expires="2027-01-05", blocked_fix="The hardened base image is not rebuilt."))
    assert short.ok
    assert any("blocked" in w for w in short.waived)
    long = run(tmp_path, found, entry(expires="2027-02-28", blocked_fix="The hardened base image is not rebuilt."))
    assert any("30 days at most" in f for f in long.failures)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (entry(expires="2026-12-01"), "expired on 2026-12-01"),
        (entry(expires="2027-06-30"), "more than 90 days ahead"),
        (entry(expires='"2027-01-31"'), "must be a date"),
        (entry(vid="not an id"), "`id` must be"),
        (entry(pkg=""), "`package` must"),
        ('[[exception]]\nid = "CVE-2026-1111"\npackage = "openssl"\nreason = "ok"\nexpires = 2027-01-31\n', "`reason`"),
    ],
)
def test_an_invalid_exception_fails_and_covers_nothing(tmp_path: Path, body: str, message: str) -> None:
    result = run(tmp_path, [vuln("CVE-2026-1111", "openssl")], body)
    assert any(message in f for f in result.failures), result.failures
    assert any("no fix yet" in f for f in result.failures)  # the finding itself is not accepted


def test_an_exception_that_matches_nothing_must_be_removed(tmp_path: Path) -> None:
    result = run(tmp_path, [], entry())
    assert any("matches nothing in the scan: remove it" in f for f in result.failures)
    assert run(tmp_path, [], entry(), partial=True).ok  # a scan without the images cannot tell


def test_an_exception_covers_a_lower_severity_too(tmp_path: Path) -> None:
    result = run(tmp_path, [vuln("CVE-2026-1111", "openssl", "MEDIUM")], entry())
    assert result.ok and result.waived


def test_the_summary_lists_failures_and_accepted_findings(tmp_path: Path) -> None:
    result = run(tmp_path, [vuln("CVE-2026-1111", "openssl"), vuln("CVE-2026-9", "z", "CRITICAL")], entry())
    text = g.summary(result)
    assert "**Failed.**" in text and "### Failures" in text and "### Accepted by an exception" in text


def test_main_writes_the_summary_and_returns_the_status(tmp_path: Path) -> None:
    path = report(tmp_path, "repo", vuln("CVE-2026-9", "z", "CRITICAL"))
    out = tmp_path / "summary.md"
    assert g.main(["--partial", "--summary", str(out), str(path)]) == 1
    assert "CVE-2026-9" in out.read_text()
    assert g.main(["--partial", str(report(tmp_path, "clean"))]) == 0


def test_the_report_names_the_package_path_and_the_os(tmp_path: Path) -> None:
    v = vuln("CVE-2026-9", "setuptools", "CRITICAL") | {"PkgPath": "usr/lib/python3.14/site-packages/x.dist-info"}
    path = tmp_path / "image.json"
    path.write_text(
        json.dumps(
            {
                "ArtifactName": "image",
                "ArtifactType": "container_image",
                "Metadata": {"OS": {"Family": "redhat", "Name": "9.9"}},
                "Results": [{"Target": "Python", "Vulnerabilities": [v]}],
            }
        )
    )
    (finding,) = g.load_findings([path])
    assert "usr/lib/python3.14/site-packages" in g.describe(finding)
    assert g.scanned([path]) == (["image.json: 1 target(s), operating system: redhat 9.9"], [])


def test_an_image_whose_os_trivy_does_not_know_is_flagged(tmp_path: Path) -> None:
    image = tmp_path / "api.json"
    image.write_text(json.dumps({"ArtifactType": "container_image", "Metadata": {"OS": {"Family": "none"}}}))
    lines, warnings = g.scanned([image, report(tmp_path, "repo")])
    assert "not detected" in lines[0] and len(warnings) == 1 and "OS packages are NOT checked" in warnings[0]
    assert "### Not checked" in g.summary(g.Result([], [], []), warnings)


def test_the_repository_exception_list_is_valid() -> None:
    _, errors = g.load_exceptions(g.EXCEPTIONS, dt.date.today())
    assert errors == []


def test_the_scripts_are_executable_and_pin_trivy_by_digest() -> None:
    for name in ("cve-scan", "renovate", "sync-generated"):
        assert os.access(ROOT / "ci" / name, os.X_OK), name
    scan = (ROOT / "ci" / "cve-scan").read_text()
    assert 'DEFAULT_TRIVY_IMAGE="ghcr.io/aquasecurity/trivy:' in scan and "@sha256:" in scan
    assert "ci/cve_gate.py" in scan and "deploy/Dockerfile" in scan and "_SOURCE_DEFAULT" in scan


def test_the_cve_workflow_runs_on_changes_and_every_day() -> None:
    text = (ROOT / ".github" / "workflows" / "cve.yml").read_text()
    assert "pull_request:" in text and "schedule:" in text and "run: ci/cve-scan" in text
    assert "self-hosted" in text
