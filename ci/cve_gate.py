"""The CVE gate of CI (ADR 0056): fail on known vulnerabilities in our dependencies and images.

    python3 ci/cve_gate.py [--summary FILE] [--partial] REPORT.json...

Reads the JSON reports of Trivy (`trivy fs` and `trivy image`, `--format json`) and the reviewed list of
exceptions in ci/cve-exceptions.toml. The build fails when:

- a vulnerability of a failing severity (HIGH and CRITICAL by default) has no valid exception;
- an exception covers a vulnerability that has a fix: take the fix instead. An exception may only cover such a
  vulnerability with `blocked_fix`, the reason we cannot take the fix yet, and for at most BLOCKED_FIX_DAYS days;
- an exception is not valid: no reason, no expiry date, expired, or an expiry more than MAX_DAYS days ahead;
- an exception matches nothing in the reports: the vulnerability is gone, so the exception must go too.

Every other vulnerability (lower severities) is listed, but does not fail the build: Renovate keeps those up to date.
"""

import argparse
import datetime as dt
import json
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
EXCEPTIONS = ROOT / "ci" / "cve-exceptions.toml"
MAX_DAYS = 90
BLOCKED_FIX_DAYS = 30
FAILING = ("CRITICAL", "HIGH")
ID_RE = re.compile(r"^(CVE-\d{4}-\d{4,}|GHSA(-[23456789cfghjmpqrvwx]{4}){3}|[A-Z][A-Z0-9]*-[\w.:-]+)$")


@dataclass(frozen=True)
class Finding:
    id: str
    package: str
    version: str
    fixed: str
    severity: str
    target: str
    title: str
    path: str = ""

    def key(self) -> tuple[str, str, str]:
        return (self.id, self.package, self.version)


@dataclass(frozen=True)
class Exception_:
    id: str
    package: str
    reason: str
    expires: dt.date
    blocked_fix: str

    def matches(self, f: Finding) -> bool:
        return self.id == f.id and self.package == f.package


@dataclass
class Result:
    failures: list[str]
    waived: list[str]
    other: list[Finding]

    @property
    def ok(self) -> bool:
        return not self.failures


def load_findings(reports: list[Path]) -> list[Finding]:
    """All vulnerabilities of the reports, once per (id, package, version) however many targets have it."""
    seen: dict[tuple[str, str, str], Finding] = {}
    for report in reports:
        data: dict[str, Any] = json.loads(report.read_text(encoding="utf-8"))
        name = str(data.get("ArtifactName") or report.name)
        for result in data.get("Results") or []:
            target = f"{name}: {result.get('Target', '')}"
            for v in result.get("Vulnerabilities") or []:
                f = Finding(
                    id=str(v["VulnerabilityID"]),
                    package=str(v["PkgName"]),
                    version=str(v.get("InstalledVersion", "")),
                    fixed=str(v.get("FixedVersion") or ""),
                    severity=str(v.get("Severity", "UNKNOWN")).upper(),
                    target=target,
                    title=str(v.get("Title") or ""),
                    path=str(v.get("PkgPath") or ""),
                )
                seen.setdefault(f.key(), f)
    return sorted(seen.values(), key=lambda f: (f.severity not in FAILING, f.id, f.package))


def load_exceptions(path: Path, today: dt.date) -> tuple[list[Exception_], list[str]]:
    """The exceptions of the list, and the errors of the ones that are not valid (those are left out)."""
    if not path.exists():
        return [], []
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    entries: list[Exception_] = []
    errors: list[str] = []
    for n, raw in enumerate(data.get("exception", []), 1):
        where = f"{path.name}: exception {n} ({raw.get('id', 'no id')}, {raw.get('package', 'no package')})"
        problems = []
        vuln_id, package = raw.get("id"), raw.get("package")
        reason, expires, blocked_fix = raw.get("reason"), raw.get("expires"), raw.get("blocked_fix", "")
        if not isinstance(vuln_id, str) or not ID_RE.match(vuln_id):
            problems.append("`id` must be a vulnerability id such as CVE-2026-12345")
        if not isinstance(package, str) or not package.strip():
            problems.append("`package` must name the package, as the scan report names it")
        if not isinstance(reason, str) or len(reason.strip()) < 20:
            problems.append("`reason` must say why the risk is accepted (at least 20 characters)")
        if not isinstance(blocked_fix, str):
            problems.append("`blocked_fix` must be a text")
        if not isinstance(expires, dt.date) or isinstance(expires, dt.datetime):
            problems.append("`expires` must be a date, such as 2027-01-31 (no quotes)")
        elif expires < today:
            problems.append(f"expired on {expires}: fix the vulnerability, or review the exception again")
        elif (expires - today).days > MAX_DAYS:
            problems.append(f"`expires` is more than {MAX_DAYS} days ahead ({expires})")
        if problems:
            errors.append(f"{where}: " + "; ".join(problems))
        elif (
            isinstance(vuln_id, str)
            and isinstance(package, str)
            and isinstance(reason, str)
            and isinstance(expires, dt.date)
            and isinstance(blocked_fix, str)
        ):
            entries.append(Exception_(vuln_id, package, reason.strip(), expires, blocked_fix.strip()))
    return entries, errors


def evaluate(
    findings: list[Finding],
    exceptions: list[Exception_],
    exception_errors: list[str],
    today: dt.date,
    *,
    partial: bool = False,
) -> Result:
    result = Result(failures=list(exception_errors), waived=[], other=[])
    used: set[Exception_] = set()
    for f in findings:
        exc = next((e for e in exceptions if e.matches(f)), None)
        if exc is not None:
            used.add(exc)
        if f.severity not in FAILING and exc is None:
            result.other.append(f)
            continue
        line = describe(f)
        if exc is None:
            hint = f"update {f.package} to {f.fixed}" if f.fixed else "no fix yet: add an exception (see ADR 0056)"
            result.failures.append(f"{line}: {hint}")
        elif f.fixed and not exc.blocked_fix:
            result.failures.append(
                f"{line}: a fix exists ({f.fixed}), so the exception does not apply: update {f.package}, "
                "or say in `blocked_fix` why the fix cannot be taken yet"
            )
        elif f.fixed and (exc.expires - today).days > BLOCKED_FIX_DAYS:
            result.failures.append(
                f"{line}: a fix exists ({f.fixed}); an exception with `blocked_fix` may last "
                f"{BLOCKED_FIX_DAYS} days at most, not until {exc.expires}"
            )
        else:
            note = f" (fix {f.fixed} blocked: {exc.blocked_fix})" if f.fixed else ""
            result.waived.append(f"{line}: until {exc.expires}{note}. Reason: {exc.reason}")
    for e in exceptions:
        if e not in used and not partial:
            result.failures.append(
                f"{EXCEPTIONS.name}: exception {e.id} for {e.package} matches nothing in the scan: remove it"
            )
    return result


def describe(f: Finding) -> str:
    where = f"{f.target}, {f.path}" if f.path else f.target
    return f"{f.severity} {f.id} in {f.package} {f.version} ({where})"


def scanned(reports: list[Path]) -> tuple[list[str], list[str]]:
    """One line per report (what was scanned, and the OS that Trivy found), and a warning for each image whose OS
    Trivy does not know: it then checks only the language packages of that image, not its OS packages."""
    lines: list[str] = []
    warnings: list[str] = []
    for report in reports:
        data: dict[str, Any] = json.loads(report.read_text(encoding="utf-8"))
        os_info = (data.get("Metadata") or {}).get("OS") or {}
        family = str(os_info.get("Family") or "")
        known = family not in ("", "none")
        os_name = f"{family} {os_info.get('Name', '')}".strip() if known else "not detected"
        lines.append(f"{report.name}: {len(data.get('Results') or [])} target(s), operating system: {os_name}")
        if data.get("ArtifactType") == "container_image" and not known:
            warnings.append(
                f"{report.name}: Trivy does not know the operating system of this image, so its OS packages "
                "are NOT checked (only its language packages are). See ADR 0056."
            )
    return lines, warnings


def summary(result: Result, warnings: list[str] | None = None) -> str:
    """The report as Markdown, for the job summary of GitHub Actions."""
    out = ["## CVE check", "", "Passed." if result.ok else "**Failed.**", ""]
    if warnings:
        out += ["### Not checked", "", *[f"- {x}" for x in warnings], ""]
    for title, lines in (("Failures", result.failures), ("Accepted by an exception", result.waived)):
        if lines:
            out += [f"### {title}", "", *[f"- {x}" for x in lines], ""]
    if result.other:
        out += ["### Lower severities (not failing)", ""]
        out += [f"- {describe(f)}{f': fixed in {f.fixed}' if f.fixed else ''}" for f in result.other]
    return "\n".join(out) + "\n"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Fail on known vulnerabilities (ADR 0056).")
    parser.add_argument("reports", nargs="+", type=Path, help="JSON reports of trivy fs and trivy image")
    parser.add_argument("--summary", type=Path, help="write the report as Markdown to this file")
    parser.add_argument(
        "--partial", action="store_true", help="some scans were skipped: do not fail on exceptions that match nothing"
    )
    args = parser.parse_args(argv)
    today = dt.date.today()
    exceptions, errors = load_exceptions(EXCEPTIONS, today)
    result = evaluate(load_findings(args.reports), exceptions, errors, today, partial=args.partial)
    lines, warnings = scanned(args.reports)
    for line in lines:
        print(f"scanned: {line}")
    for line in warnings:
        print(f"WARNING: {line}")
    for f in result.other:
        print(f"note: {describe(f)}" + (f": fixed in {f.fixed}" if f.fixed else ""))
    for line in result.waived:
        print(f"accepted: {line}")
    for line in result.failures:
        print(f"FAIL: {line}")
    print("CVE check passed." if result.ok else f"CVE check failed: {len(result.failures)} problem(s).")
    if args.summary:
        args.summary.write_text(summary(result, warnings), encoding="utf-8")
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
