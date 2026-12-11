"""CVSS 3.x base scores (phase 5 step 4, migration 0046): `vuln.cvss3_base_score` computes the base score of a CVSS 3.0
or 3.1 vector exactly as the specifications of FIRST, with their Roundup functions, and `vuln.load_osv` stores it.

- The examples of the CVSS v3.1 examples document of FIRST give their published scores.
- Every one of the 2,592 base vectors gives the score of a port of the reference calculator (3.0 and 3.1).
- The Roundup of 3.1 does not add 0.1 for floating point noise; the Roundup of 3.0 is a plain ceiling.
- A vector that is not CVSS 3.x, or is broken, gives null (CVSS 4.0 keeps no score).
- An OSV import stores the score, and the severity from it when the advisory gives none.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import itertools
import json
import math
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from cairn.vuln import feeds, mirror
from test_vuln_feeds import DATA, do_import, rows


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"vuln_cvss_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


# The examples of "CVSS v3.1: Examples" (FIRST), with their base scores.
FIRST_EXAMPLES = {
    "AV:N/AC:L/PR:N/UI:R/S:C/C:L/I:L/A:N": 6.1,  # CVE-2013-1937, phpMyAdmin
    "AV:N/AC:L/PR:L/UI:N/S:C/C:L/I:L/A:N": 6.4,  # CVE-2013-0375, MySQL
    "AV:N/AC:H/PR:N/UI:R/S:U/C:L/I:N/A:N": 3.1,  # CVE-2014-3566, POODLE
    "AV:N/AC:L/PR:L/UI:N/S:C/C:H/I:H/A:H": 9.9,  # CVE-2012-1516, VMware
    "AV:N/AC:L/PR:L/UI:N/S:U/C:H/I:H/A:H": 8.8,  # CVE-2012-0384, Cisco IOS
    "AV:L/AC:L/PR:N/UI:R/S:U/C:H/I:H/A:H": 7.8,  # CVE-2015-1098, Apple iWork
    "AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N": 7.5,  # CVE-2014-0160, Heartbleed
    "AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H": 9.8,  # CVE-2014-6271, Shellshock
    "AV:N/AC:H/PR:N/UI:N/S:C/C:N/I:H/A:N": 6.8,  # CVE-2008-1447, DNS
    "AV:P/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H": 6.8,  # CVE-2014-2005, Sophos
    "AV:N/AC:L/PR:N/UI:N/S:C/C:L/I:N/A:N": 5.8,  # CVE-2010-0467, Joomla
    "AV:N/AC:L/PR:L/UI:R/S:C/C:L/I:L/A:N": 5.4,
    "AV:A/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H": 8.8,  # CVE-2011-1265, Bluetooth
    "AV:P/AC:L/PR:N/UI:N/S:U/C:N/I:H/A:N": 4.6,  # CVE-2014-2019, Apple iOS
    "AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:N": 7.4,  # CVE-2014-0224, OpenSSL CCS
    "AV:N/AC:L/PR:N/UI:R/S:C/C:H/I:H/A:H": 9.6,  # CVE-2012-5376, Chrome IPC
    "AV:N/AC:H/PR:N/UI:R/S:U/C:H/I:H/A:N": 6.8,  # CVE-2016-0128, Badlock
    "AV:L/AC:L/PR:H/UI:N/S:C/C:H/I:H/A:H": 8.2,  # CVE-2016-5729, Lenovo
    "AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H": 10.0,  # CVE-2021-44228, Log4Shell
    "AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:N": 0.0,
}

# A port of the reference calculator of FIRST (cvsscalc30.js and cvsscalc31.js): the same weights, the same order of
# floating point operations, the same Roundup.
_W = {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2}
_AC = {"L": 0.77, "H": 0.44}
_UI = {"N": 0.85, "R": 0.62}
_CIA = {"H": 0.56, "L": 0.22, "N": 0.0}


def roundup31(value: float) -> float:
    whole = math.floor(value * 100000 + 0.5)  # Math.round of JavaScript, for positive values
    if whole % 10000 == 0:
        return whole / 100000.0
    return (math.floor(whole / 10000) + 1) / 10.0


def roundup30(value: float) -> float:
    return math.ceil(value * 10) / 10


def reference(vector: str, version: str) -> float:
    m = dict(p.split(":") for p in vector.split("/"))
    scope = m["S"]
    pr = {"N": 0.85, "L": 0.68 if scope == "C" else 0.62, "H": 0.5 if scope == "C" else 0.27}[m["PR"]]
    iss = 1 - ((1 - _CIA[m["C"]]) * (1 - _CIA[m["I"]]) * (1 - _CIA[m["A"]]))
    impact = 6.42 * iss if scope == "U" else 7.52 * (iss - 0.029) - 3.25 * math.pow(iss - 0.02, 15)
    exploitability = 8.22 * _W[m["AV"]] * _AC[m["AC"]] * pr * _UI[m["UI"]]
    roundup = roundup31 if version == "3.1" else roundup30
    if impact <= 0:
        return 0.0
    if scope == "U":
        return roundup(min(impact + exploitability, 10))
    return roundup(min(1.08 * (impact + exploitability), 10))


def every_base_vector() -> list[str]:
    values = {"AV": "NALP", "AC": "LH", "PR": "NLH", "UI": "NR", "S": "UC", "C": "HLN", "I": "HLN", "A": "HLN"}
    combos = itertools.product(*values.values())
    return ["/".join(f"{k}:{v}" for k, v in zip(values, combo, strict=True)) for combo in combos]


def scores(url: str, vectors: list[str]) -> dict[str, float | None]:
    found = rows(url, "select v, vuln.cvss3_base_score(v)::float8 from unnest(%s::text[]) v", vectors)
    return {str(v): (None if s is None else float(str(s))) for v, s in found}


def test_the_examples_of_first_give_their_published_scores(database: str) -> None:
    for version in ("3.0", "3.1"):
        got = scores(database, [f"CVSS:{version}/{v}" for v in FIRST_EXAMPLES])
        assert got == {f"CVSS:{version}/{v}": s for v, s in FIRST_EXAMPLES.items()}
    # The port of the calculator agrees with the examples, so it can check every other vector.
    assert all(reference(v, "3.1") == s for v, s in FIRST_EXAMPLES.items())


def test_every_base_vector_gives_the_score_of_the_reference_calculator(database: str) -> None:
    vectors = every_base_vector()
    assert len(vectors) == 2592
    for version in ("3.0", "3.1"):
        got = scores(database, [f"CVSS:{version}/{v}" for v in vectors])
        wrong = {v: (got[f"CVSS:{version}/{v}"], reference(v, version)) for v in vectors
                 if got[f"CVSS:{version}/{v}"] != reference(v, version)}  # fmt: skip
        assert wrong == {}, list(wrong.items())[:5]


def test_the_roundup_functions_follow_the_specifications(database: str) -> None:
    # CVSS 3.1, Appendix A: Roundup(4.02) is 4.1, Roundup(4.00) is 4.0, and floating point noise does not round up.
    found = rows(database, "select vuln.cvss31_roundup(x) from unnest(%s::float8[]) x",
                 [4.02, 4.0, 4.000000000000001, 0.0, 9.99, 7.15])  # fmt: skip
    assert [r[0] for r in found] == [4.1, 4.0, 4.0, 0.0, 10.0, 7.2]
    # CVSS 3.0, section 7.4: the smallest number with one decimal that is equal to or higher than the input.
    found = rows(database, "select vuln.cvss30_roundup(x) from unnest(%s::float8[]) x", [4.02, 4.0, 4.000000000000001])
    assert [r[0] for r in found] == [4.1, 4.0, 4.1]


def test_temporal_metrics_do_not_change_the_base_score_and_broken_vectors_give_null(database: str) -> None:
    got = scores(database, [
        "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H/E:P/RL:O/RC:C",
        "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H",  # a base metric is missing
        "CVSS:3.1/AV:N/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H",  # a metric twice
        "CVSS:3.1/AV:X/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H",  # an unknown value
        "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H/ZZ:Q",  # an unknown metric
        "CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:H/SC:N/SI:N/SA:N",  # CVSS 4.0: no score
        "AV:N/AC:L/Au:N/C:P/I:P/A:P",  # CVSS 2
        "cvss:3.1/av:n/ac:l/pr:n/ui:n/s:u/c:h/i:h/a:h",
    ])  # fmt: skip
    assert list(got.values()) == [9.8, None, None, None, None, None, None, None]
    assert rows(database, "select vuln.cvss_severity(s) from unnest('{0, 0.1, 3.9, 4.0, 6.9, 7.0, 8.9, 9.0, 10}'"
                          "::numeric[]) s") == [(s,) for s in ("none", "low", "low", "medium", "medium", "high",
                                                               "high", "critical", "critical")]  # fmt: skip


def test_an_osv_import_stores_the_score_and_a_severity_from_it(database: str, tmp_path: Path) -> None:
    root = tmp_path / "mirror"
    (root / "osv-npm").mkdir(parents=True)
    docs = {
        "GHSA-aaaa-bbbb-cccc": "CVSS:3.1/AV:N/AC:H/PR:N/UI:R/S:U/C:L/I:N/A:N",  # no severity word: low, from 3.1
        "GHSA-dddd-eeee-ffff": "CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:H/SC:N/SI:N/SA:N",
    }
    for code, vector in docs.items():
        doc = {"id": code, "modified": "2026-12-01T00:00:00Z", "summary": "test",
               "severity": [{"type": "CVSS_V4" if "4.0" in vector else "CVSS_V3", "score": vector}],
               "affected": [{"package": {"ecosystem": "npm", "name": "cvss-test"},
                             "ranges": [{"type": "SEMVER",
                                         "events": [{"introduced": "0"}, {"fixed": "1.0.0"}]}]}]}  # fmt: skip
        (root / "osv-npm" / f"{code}.json").write_text(json.dumps(doc))
    mirror.index(root / "osv-npm", "2026-12-10T06:00:00Z")
    assert do_import(database, feeds.FolderMirror(root), "osv-npm")["state"] == "done"
    assert do_import(database, feeds.FolderMirror(DATA), "osv-maven")["state"] == "done"
    found = dict(
        (str(r[0]), (r[1], r[2]))
        for r in rows(database, "select code, cvss_score::float8, severity from vuln.vulnerability")
    )
    assert found["GHSA-aaaa-bbbb-cccc"] == (3.1, "low")
    assert found["GHSA-dddd-eeee-ffff"] == (None, None)
    assert found["CVE-2021-44228"] == (10.0, "critical")
