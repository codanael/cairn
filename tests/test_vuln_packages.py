"""Software inventory and CVEs, step 1: packages, purl and version keys (roadmap 5.1, ADR 0037, migration 0042).

`vuln.version_key(scheme, version)` gives a `bytea` whose byte order is the version order of the scheme. For each
scheme, an ordered list of versions: every version is lower than every version of a later group, and the versions of
one group are equal. The lists come from the specifications (Semantic Versioning 2.0.0, PEP 440, Maven's
ComparableVersion, rpmvercmp) and from real releases; they were checked against `packaging` (PEP 440) and against
ports of ComparableVersion (Maven 3.9) and rpmvercmp. A version that a scheme cannot read gives a null key, never an
error. Purls are written in one normal form, so the same package written two ways is one row.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import time
from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    pytest.importorskip("psycopg")

import psycopg

from cairn import migrate


@pytest.fixture(scope="module")
def database(postgres: Postgres) -> Iterator[str]:
    name = f"vuln_packages_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def keys(url: str, scheme: str, versions: list[str]) -> dict[str, bytes | None]:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "select v, vuln.version_key(%s, v) from unnest(%s::text[]) v", (scheme, versions)
        ).fetchall()
    return {v: (bytes(k) if k is not None else None) for v, k in rows}


def assert_order(url: str, scheme: str, groups: list[list[str]]) -> None:
    """Each group is lower than the next one; the versions of one group are equal. Every pair is checked."""
    flat = [v for g in groups for v in g]
    got = keys(url, scheme, flat)
    unread = [v for v in flat if got[v] is None]
    assert unread == [], f"{scheme}: no key for {unread}"
    ranked = [(i, v, got[v]) for i, g in enumerate(groups) for v in g]
    for i, a, ka in ranked:
        for j, b, kb in ranked:
            assert ka is not None and kb is not None
            if i < j:
                assert ka < kb, f"{scheme}: {a} should be lower than {b}"
            elif i == j:
                assert ka == kb, f"{scheme}: {a} should equal {b}"
    # PostgreSQL sorts the keys the same way.
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "select array_agg(v order by vuln.version_key(%s, v), o) from unnest(%s::text[]) with ordinality u(v, o)",
            (scheme, flat),
        ).fetchone()
    assert row is not None and row[0] == flat


def assert_unread(url: str, scheme: str, versions: list[str]) -> None:
    got = keys(url, scheme, versions)
    assert {v: k for v, k in got.items() if k is not None} == {}, scheme


# --- AC1: semver ------------------------------------------------------------------------------------------------------

SEMVER = [
    ["0.0.0-20210101120000-abcdef123456", "v0.0.0-20210101120000-abcdef123456"],  # a Go pseudo-version
    ["0.0.0-20220101120000-abcdef123456"],
    ["0.0.0"],
    ["0.0.1"],
    ["0.1.0"],
    ["0.9.0"],
    ["0.10.0"],
    ["1.0.0-0"],
    ["1.0.0-1"],
    ["1.0.0-2"],
    ["1.0.0-10"],
    ["1.0.0-1a"],
    ["1.0.0-alpha"],
    ["1.0.0-alpha.1"],
    ["1.0.0-alpha.1.1"],
    ["1.0.0-alpha.beta"],
    ["1.0.0-beta"],
    ["1.0.0-beta.2"],
    ["1.0.0-beta.11"],
    ["1.0.0-rc.1"],
    ["1.0.0", "v1.0.0", "=1.0.0", "1.0.0+build.1", "1.0.0+20130313144700", " 1.0.0 "],
    ["1.0.1"],
    ["1.2.4-0.20210101-abc"],
    ["1.9.0"],
    ["1.10.0"],
    ["2.0.0-rc.1"],
    ["2.0.0"],
    ["4.17.20"],
    ["4.17.21"],  # lodash: CVE-2021-23337 is fixed in 4.17.21
    ["10.0.0"],
    ["14.2.0+incompatible", "v14.2.0+incompatible"],
    ["99999999999999999999.0.0"],
]


def test_ac1_semver_order(database: str) -> None:
    assert_order(database, "semver", SEMVER)


def test_ac1_semver_unreadable(database: str) -> None:
    assert_unread(
        database,
        "semver",
        ["", "1", "1.2", "1.2.3.4", "01.2.3", "1.02.3", "1.2.3-01", "1.2.3-", "1.2.3-a..b", "1.2.3+", "latest", "*",
         "1.2.x", "^1.2.3", ">=1.0.0", "1.2.3 beta", "v.1.2.3"],
    )  # fmt: skip


# --- AC1: PEP 440 -----------------------------------------------------------------------------------------------------

# The example order of PEP 440, then normal forms and real releases.
PEP440 = [
    ["0", "0.0", "00.0"],
    ["0.0.1"],
    ["0.1"],
    ["1.0.dev456", "1.0dev456", "1.0-dev456", "1.0.DEV456"],
    ["1.0a1", "1.0alpha1", "1.0.a1", "1.0-a1", "1.0a.1", "1.0ALPHA1"],
    ["1.0a2.dev456"],
    ["1.0a12.dev456"],
    ["1.0a12"],
    ["1.0b1.dev456"],
    ["1.0b2", "1.0beta2", "1.0-b2"],
    ["1.0b2.post345.dev456"],
    ["1.0b2.post345", "1.0b2-345", "1.0b2.rev345", "1.0b2r345"],
    ["1.0c1.dev456", "1.0rc1.dev456"],
    ["1.0c1", "1.0rc1", "1.0pre1", "1.0preview1", "1.0-RC1"],
    ["1.0rc2"],
    ["1.0c3"],
    ["1.0", "1.0.0", "1.0.0.0", "v1.0", "1.00", " 1.0\n"],
    ["1.0+abc.5", "1.0+ABC.5", "1.0+abc-5", "1.0+abc_5"],
    ["1.0+abc.7"],
    ["1.0+local"],
    ["1.0+local.1"],
    ["1.0+local.1.2"],
    ["1.0+1.local"],
    ["1.0+5"],  # in a local version, numbers are higher than words
    ["1.0.post456.dev34"],
    ["1.0.post456", "1.0-456", "1.0post456", "1.0.r456"],
    ["1.0.1"],
    ["1.1.dev1"],
    ["1.1"],
    ["2.0.0b1"],
    ["2.0.0rc1"],
    ["2.0.0"],
    ["2.25.1"],
    ["2.31.0"],  # requests: CVE-2023-32681 is fixed in 2.31.0
    ["3.2.18"],
    ["3.2.19"],  # Django: CVE-2023-31047 is fixed in 3.2.19
    ["4.0a1"],
    ["4.0"],
    ["4.2.1"],
    ["1!0.1"],
    ["1!1.0"],
    ["2!0.0.1"],
]


def test_ac1_pep440_order(database: str) -> None:
    assert_order(database, "pep440", PEP440)


def test_ac1_pep440_unreadable(database: str) -> None:
    assert_unread(
        database,
        "pep440",
        ["", "latest", "*", "1.0-foo", "1.0+", "1.0..0", "a1", "1.0_", "1.0+-x", "1.0 beta", "1.0.x", "==1.0",
         "1.0+local version", "1!"],
    )  # fmt: skip


# --- AC1: Maven -------------------------------------------------------------------------------------------------------

# The two lists of Maven's own ComparableVersionTest (VERSIONS_QUALIFIER, VERSIONS_NUMBER).
MAVEN_QUALIFIERS = [
    ["1-alpha2snapshot"],
    ["1-alpha2", "1-a2", "1a2", "1-ALPHA-2"],
    ["1-alpha-123"],
    ["1-beta-2"],
    ["1-beta123"],
    ["1-m2"],
    ["1-m11"],
    ["1-rc"],
    ["1-cr2"],
    ["1-rc123"],
    ["1-SNAPSHOT"],
    ["1", "1.0", "1.0.0", "1-ga", "1.final", "1-0", "1.0-final", "1.RELEASE"],
    ["1-sp"],
    ["1-sp2"],
    ["1-sp123"],
    ["1-abc"],
    ["1-def"],
    ["1-pom-1"],
    ["1-1-snapshot"],
    ["1-1"],
    ["1-2"],
    ["1-123"],
]
MAVEN_NUMBERS = [
    ["2.0"],
    ["2.0.a"],
    ["2-1"],
    ["2.0.2"],
    ["2.0.123"],
    ["2.1.0"],
    ["2.1-a"],
    ["2.1b"],
    ["2.1-c"],
    ["2.1-1"],
    ["2.1.0.1"],
    ["2.2"],
    ["2.123"],
    ["11.a2"],
    ["11.a11"],
    ["11.b2"],
    ["11.b11"],
    ["11.m2"],
    ["11.m11"],
    ["11"],
    ["11.a"],
    ["11b"],
    ["11c"],
    ["11m"],
]
# Real releases on Maven Central.
MAVEN_REAL = [
    ["0.9"],
    ["0.10"],
    ["1.0-SNAPSHOT"],
    ["1.0.0"],
    ["1.0-1"],
    ["1.0.0.1"],
    ["1.0.1"],
    ["2.0-beta9"],  # log4j-core: CVE-2021-44228 starts here
    ["2.0-rc1"],
    ["2.0-rc2"],
    ["2.0"],
    ["2.3.1"],
    ["2.3.2"],
    ["2.9.10"],
    ["2.9.10.8"],
    ["2.10.0"],
    ["2.10.0.pr1"],  # jackson-databind: an unknown word after the release is higher
    ["2.12.2"],
    ["2.13.4"],
    ["2.13.4.1"],
    ["2.13.4.2"],
    ["2.13.5"],
    ["2.14.1"],
    ["2.15.0"],
    ["2.16.0"],
    ["2.17.0"],
    ["2.17.1"],
    ["3.0.0-M1"],
    ["3.0.0-M5"],
    ["3.0.0-RC1", "3.0.0-cr1", "3.0.0.RC1"],
    ["3.0.0"],
    ["4.3.0.Beta1"],
    ["4.3.0.CR1"],
    ["4.3.0.Final", "4.3.0"],
    ["5.2.20.RELEASE"],
    ["5.3.17"],
    ["5.3.18", "5.3.18.RELEASE"],  # Spring: CVE-2022-22965 is fixed in 5.3.18
    ["5.4.2.Final"],
    ["5.4.2.Final-redhat-00001"],
    ["9.0.0.M1"],
    ["9.0.0.RC2"],
    ["9.0.0"],
    ["9.0.0.v20130308"],
    ["9.4.44"],
    ["9.4.44.v20210927"],  # Jetty
    ["9.4.45"],
    ["30.0-android"],
    ["30.0-jre"],
    ["31.1-android"],
    ["31.1-jre"],  # Guava
    ["32.0.0-jre"],
]


def test_ac1_maven_order(database: str) -> None:
    assert_order(database, "maven", MAVEN_QUALIFIERS)
    assert_order(database, "maven", MAVEN_NUMBERS)
    assert_order(database, "maven", MAVEN_REAL)


def test_ac1_maven_where_maven_has_no_total_order(database: str) -> None:
    # Maven itself says 1-alpha < 1 < 1.foo-1 < 1-alpha (a cycle). The key keeps the order with the end of the
    # version: 1-alpha < 1 < 1.foo-1. Pinned here so that a change is seen.
    assert_order(database, "maven", [["1-alpha"], ["1"], ["1.foo-1"]])


def test_ac1_maven_unreadable(database: str) -> None:
    assert_unread(database, "maven", ["", " ", "1.0 beta", "1.0\tx", "1.0é", "1." + "9" * 300])


# --- AC1: RPM ---------------------------------------------------------------------------------------------------------

RPM = [
    ["0.9-1"],
    ["1.0~rc1-1"],  # a tilde sorts before everything, even the end
    ["1.0-1", "0:1.0-1", "1.0-01", "1_0-1", "1..0-1"],
    ["1.0-1.el8"],
    ["1.0-2"],
    ["1.0^git1-1"],  # a caret sorts after the end, before anything else
    ["1.0a-1", "1.0.a-1"],
    ["1.0.1-1"],
    ["1.1.1-1"],
    ["1.1.1a-1"],
    ["1.1.1k-7.el8_6"],
    ["1.1.1k-12.el8_9"],
    ["3.0.7-24.el9"],
    ["3.0.7-27.el9"],
    ["3.0.7-27.el9_2"],
    ["3.0.7-27.el9_2.1"],
    ["5.14.0-70.13.1.el9_0"],
    ["5.14.0-284.11.1.el9_2"],
    ["1:0.1-1"],  # the epoch first
    ["1:3.0.7-24.el9"],
    ["2:1.0-1"],
]


def test_ac1_rpm_order(database: str) -> None:
    assert_order(database, "rpm", RPM)


def test_ac1_rpm_unreadable(database: str) -> None:
    # A version without its release is not ordered against a full version by rpm.
    assert_unread(database, "rpm", ["", "3.0.7", "1:3.0.7", "a:1.0-1", "1.0-1-2", "1.0 -1", "-1", "1.0-"])


# --- AC1: generic -----------------------------------------------------------------------------------------------------

GENERIC = [
    ["0.0.1"],
    ["0.9"],
    ["1.0.2"],
    ["1.0.2k"],  # OpenSSL letter releases
    ["1.0.2zh"],
    ["1.0.3"],
    ["2.0.0-dev", "2.0.0-SNAPSHOT"],
    ["2.0.0-alpha1"],
    ["2.0.0-beta2"],
    ["2.0.0-rc1", "2.0.0rc1", "2-rc1", "2.0.0-CR1"],
    ["2.0.0", "2.0", "2", "v2.0.0", "2.0.0.final", "2.0.0-GA"],
    ["2.0.0a"],
    ["2.0.1"],
    ["2.4"],
    ["2.4.49"],
    ["2.4.50"],  # Apache httpd: CVE-2021-41773 is in 2.4.49 only
    ["7.4"],
    ["7.4p1"],  # OpenSSH
    ["8.0.6001"],
]


def test_ac1_generic_order(database: str) -> None:
    assert_order(database, "generic", GENERIC)


def test_ac1_generic_unreadable(database: str) -> None:
    # No digit (the CPE values ANY and NA), or the epoch and tilde of Debian versions, which generic cannot order.
    assert_unread(database, "generic", ["", "*", "-", "latest", "1:2.3-1", "1.0~rc1", "1.0 beta", "1.0/2"])


# --- AC2: unreadable gives null, never an error, and is never "safe" --------------------------------------------------


def test_ac2_an_unreadable_version_gives_null_and_is_never_in_or_out_of_a_range(database: str) -> None:
    with psycopg.connect(database) as conn:
        # An unknown scheme, and a text longer than 256 characters, give null too.
        row = conn.execute(
            "select vuln.version_key('deb', '1.0'), vuln.version_key('maven', repeat('1.', 200)),"
            " vuln.version_key('maven', null), vuln.version_key(null, '1.0')"
        ).fetchone()
        assert row == (None, None, None, None)
        # The comparisons of matching (step 4) give null for a null key: neither "affected" nor "not affected".
        row = conn.execute(
            "select vuln.version_key('semver', 'latest') >= vuln.version_key('semver', '1.0.0'),"
            " vuln.version_key('semver', 'latest') < vuln.version_key('semver', '2.0.0')"
        ).fetchone()
        assert row == (None, None)


# --- Real advisories: the ranges of a feed against versions of the estate ---------------------------------------------

# (scheme, introduced, fixed, versions inside, versions outside)
ADVISORIES = [
    # CVE-2021-44228, log4j-core (OSV: introduced 2.0-beta9, fixed 2.15.0; then 2.12.2 and 2.3.1 on older branches)
    ("maven", "2.13.0", "2.15.0", ["2.14.1", "2.13.0", "2.14.0"], ["2.15.0", "2.16.0", "2.17.1", "2.12.4", "2.0"]),
    ("maven", "2.0-beta9", "2.3.1", ["2.0-beta9", "2.0-rc1", "2.0", "2.3"], ["2.0-beta8", "2.3.1", "1.2.17"]),
    # CVE-2022-22965, spring-beans
    ("maven", "5.3.0", "5.3.18", ["5.3.0", "5.3.17", "5.3.0.RELEASE"], ["5.3.18", "5.3.18.RELEASE", "5.2.20.RELEASE"]),
    # CVE-2023-31047, Django
    ("pep440", "3.2a1", "3.2.19", ["3.2", "3.2.18", "3.2rc1"], ["3.2.19", "3.1.14", "3.2a0", "4.0"]),
    # CVE-2021-23337, lodash
    ("semver", "0.0.0", "4.17.21", ["4.17.20", "1.0.0", "4.17.21-rc.1"], ["4.17.21", "5.0.0"]),
    # A Red Hat fix for openssl on RHEL 9
    ("rpm", "0:0-0", "1:3.0.7-27.el9", ["1:3.0.7-24.el9", "1:3.0.1-43.el9_0"], ["1:3.0.7-27.el9", "1:3.0.7-27.el9_2"]),
    # CVE-2021-41773, Apache httpd (NVD: version 2.4.49 only)
    ("generic", "2.4.49", "2.4.50", ["2.4.49"], ["2.4.48", "2.4.50", "2.4.51"]),
]


@pytest.mark.parametrize(("scheme", "introduced", "fixed", "inside", "outside"), ADVISORIES)
def test_real_advisory_ranges(
    database: str, scheme: str, introduced: str, fixed: str, inside: list[str], outside: list[str]
) -> None:
    with psycopg.connect(database) as conn:
        rows = dict(
            conn.execute(
                "select v, vuln.version_key(%(s)s, v) >= vuln.version_key(%(s)s, %(i)s)"
                " and vuln.version_key(%(s)s, v) < vuln.version_key(%(s)s, %(f)s)"
                " from unnest(%(v)s::text[]) v",
                {"s": scheme, "i": introduced, "f": fixed, "v": inside + outside},
            ).fetchall()
        )
    assert {v: rows[v] for v in inside} == dict.fromkeys(inside, True)
    assert {v: rows[v] for v in outside} == dict.fromkeys(outside, False)


# --- AC3: purl normal form, one row per package -----------------------------------------------------------------------


def test_ac3_parse_purl(database: str) -> None:
    cols = "ecosystem, namespace, name, version, distro, purl_base, scheme"
    with psycopg.connect(database) as conn:

        def parse(purl: str) -> tuple[object, ...] | None:
            return conn.execute(f"select {cols} from vuln.parse_purl(%s)", (purl,)).fetchone()  # noqa: S608 (constant)

        assert parse("pkg:maven/org.apache.logging.log4j/log4j-core@2.14.1") == (
            "maven", "org.apache.logging.log4j", "log4j-core", "2.14.1", "",
            "pkg:maven/org.apache.logging.log4j/log4j-core", "maven",
        )  # fmt: skip
        # PyPI: lower case, runs of - _ . as one -, as PyPI does (PEP 503).
        assert parse("pkg:PYPI/Django_REST.framework@3.14.0") == (
            "pypi", "", "django-rest-framework", "3.14.0", "", "pkg:pypi/django-rest-framework", "pep440",
        )  # fmt: skip
        # npm: the scope, escaped or not, in lower case; qualifiers and subpath are not part of the identity.
        for purl in ("pkg:npm/%40Angular/Core@16.0.0", "pkg:npm/@angular/core@16.0.0?foo=bar#dist/x"):
            assert parse(purl) == ("npm", "@angular", "core", "16.0.0", "", "pkg:npm/%40angular/core", "semver")
        assert parse("pkg://golang/github.com/Azure/go-autorest@v14.2.0%2Bincompatible") == (
            "golang", "github.com/azure", "go-autorest", "v14.2.0+incompatible", "",
            "pkg:golang/github.com/azure/go-autorest", "semver",
        )  # fmt: skip
        # rpm: the product stream from the qualifier distro is part of the identity.
        assert parse("pkg:rpm/RedHat/openssl@1:3.0.7-27.el9?arch=x86_64&distro=RHEL-9") == (
            "rpm", "redhat", "openssl", "1:3.0.7-27.el9", "rhel-9", "pkg:rpm/redhat/openssl?distro=rhel-9", "rpm",
        )  # fmt: skip
        # Maven names keep their case; other types use the generic scheme.
        assert parse("pkg:maven/com.Example/My-Lib")[1:3] == ("com.Example", "My-Lib")  # type: ignore[index]
        assert parse("pkg:generic/openssl@1.1.1k") == (
            "generic", "", "openssl", "1.1.1k", "", "pkg:generic/openssl", "generic",
        )  # fmt: skip
        assert parse("pkg:npm/a%C3%A9@1.0.0")[5] == "pkg:npm/a%C3%A9"  # type: ignore[index]
        # Not a purl: every output is null, and no error.
        not_purls = [
            "not a purl",
            "pkg:x",
            "pkg:/maven/",
            "pkg:maven/a b@1",
            "pkg:npm/%ZZ@1",
            "pkg:npm/%FF@1",
            "pkg:npm/a@%ZZ",
            "cpe:2.3:a:apache:log4j:2.14.1",
            "pkg:1x/a@1",
            "pkg:maven/g/a?q=%ZZ",
            "",
        ]
        for bad in not_purls:
            assert parse(bad) == (None,) * 7, bad


def test_ac3_the_same_package_written_two_ways_is_one_row(database: str) -> None:
    purls = [
        "pkg:pypi/Django@4.2.1",
        "pkg:pypi/django@4.2.1",
        "pkg:PYPI/DJANGO@4.2.01",
        "pkg:pypi/django",
        "pkg:npm/%40Vue/Reactivity@3.3.4",
        "pkg:npm/@vue/reactivity@3.3.4?vcs_url=x",
        "pkg:maven/org.apache.logging.log4j/log4j-core@2.14.1",
        "pkg:maven/org.apache.logging.log4j/log4j-core@2.14.1?type=jar",
        "pkg://maven/org.apache.logging.log4j/log4j-core/@2.17.1",
        "junk",
    ]
    with psycopg.connect(database) as conn:
        first = conn.execute("select purl, package_id, package_version_id from vuln.add_packages(%s)", (purls,))
        ids = {r[0]: (r[1], r[2]) for r in first.fetchall()}
        assert "junk" not in ids
        assert len({ids[p][0] for p in purls[:4]}) == 1
        assert ids["pkg:pypi/django"][1] is None
        assert ids["pkg:pypi/Django@4.2.1"] == ids["pkg:pypi/django@4.2.1"]
        assert ids["pkg:npm/%40Vue/Reactivity@3.3.4"] == ids["pkg:npm/@vue/reactivity@3.3.4?vcs_url=x"]
        assert ids[purls[6]] == ids[purls[7]]
        assert ids[purls[8]][0] == ids[purls[6]][0]
        rows = conn.execute(
            "select p.purl_base, count(v.id), count(distinct v.version_key) from vuln.package p"
            " left join vuln.package_version v on v.package_id = p.id group by p.purl_base order by 1"
        ).fetchall()
        assert ("pkg:pypi/django", 2, 1) in rows  # 4.2.1 and 4.2.01: two texts, one key
        assert ("pkg:npm/%40vue/reactivity", 1, 1) in rows
        assert ("pkg:maven/org.apache.logging.log4j/log4j-core", 2, 2) in rows
        # A second call adds nothing and gives the same rows.
        again = conn.execute("select purl, package_id, package_version_id from vuln.add_packages(%s)", (purls,))
        assert {r[0]: (r[1], r[2]) for r in again.fetchall()} == ids
        assert conn.execute("select count(*) from vuln.package").fetchone() == (len(rows),)
        conn.rollback()


def test_ac3_keys_come_from_the_database_and_identity_never_changes(database: str) -> None:
    with psycopg.connect(database) as conn:
        conn.execute("select vuln.add_packages(array['pkg:maven/g/a@1.0-SNAPSHOT'])")
        # A writer cannot store a key of its own: the trigger computes it.
        conn.execute(
            "insert into vuln.package_version (package_id, version, version_key, key_rev)"
            " select id, '2.0', '\\xff', 99 from vuln.package where purl_base = 'pkg:maven/g/a'"
        )
        row = conn.execute(
            "select v.version_key = vuln.version_key('maven', '2.0'), v.key_rev from vuln.package_version v"
            " join vuln.package p on p.id = v.package_id where p.purl_base = 'pkg:maven/g/a' and v.version = '2.0'"
        ).fetchone()
        assert row == (True, 1)
        with pytest.raises(psycopg.Error) as err:
            conn.execute("update vuln.package set scheme = 'semver' where purl_base = 'pkg:maven/g/a'")
        assert err.value.sqlstate == "CMD01"
        conn.rollback()


def test_ac3_old_keys_are_computed_again(database: str) -> None:
    with psycopg.connect(database) as conn:
        conn.execute("select vuln.add_packages(array['pkg:pypi/requests@2.31.0', 'pkg:pypi/requests@2.25.1'])")
        # Rows made by an older revision of the key function (written here with the trigger off).
        conn.execute("alter table vuln.package_version disable trigger package_version_key")
        conn.execute(
            "update vuln.package_version set version_key = null, key_rev = 0"
            " where package_id = (select id from vuln.package where purl_base = 'pkg:pypi/requests')"
        )
        conn.execute("alter table vuln.package_version enable trigger package_version_key")
        assert conn.execute("select vuln.refresh_version_keys()").fetchone() == (2,)
        assert conn.execute("select vuln.refresh_version_keys()").fetchone() == (0,)
        row = conn.execute(
            "select bool_and(version_key = vuln.version_key('pep440', version)), min(key_rev) from vuln.package_version"
            " where package_id = (select id from vuln.package where purl_base = 'pkg:pypi/requests')"
        ).fetchone()
        assert row == (True, 1)
        conn.rollback()


def test_parse_cpe(database: str) -> None:
    with psycopg.connect(database) as conn:

        def parse(cpe: str) -> tuple[object, ...] | None:
            query = "select part, vendor, product, version, update from vuln.parse_cpe(%s)"
            return conn.execute(query, (cpe,)).fetchone()

        assert parse("cpe:2.3:a:apache:log4j:2.14.1:*:*:*:*:*:*:*") == ("a", "apache", "log4j", "2.14.1", None)
        assert parse("cpe:2.3:a:nodejs:node.js:16.0.0:-:*:*:*:*:*:*") == ("a", "nodejs", "node.js", "16.0.0", None)
        assert parse("cpe:2.3:a:Foo\\:bar:baz\\!x:1.0:rc1:*:*:*:*:*:*") == ("a", "foo:bar", "baz!x", "1.0", "rc1")
        assert parse("cpe:/a:apache:http_server:2.4.49") == ("a", "apache", "http_server", "2.4.49", None)
        assert parse("cpe:/o:Microsoft:Windows_10:%2d") == ("o", "microsoft", "windows_10", None, None)
        for bad in ("cpe:2.3:a:x", "cpe:2.3:z:a:b:1:*:*:*:*:*:*:*", "cpe:2.3:a:*:b:1:*:*:*:*:*:*:*", "x", "cpe:/a"):
            assert parse(bad) == (None,) * 5, bad


# --- AC4: 100,000 keys within the time limit --------------------------------------------------------------------------


def test_ac4_100000_keys_within_the_time_limit(database: str) -> None:
    started = time.monotonic()
    with psycopg.connect(database) as conn:
        row = conn.execute(
            "select count(vuln.version_key(s.scheme, g % 50 || '.' || g % 17 || '.' || g || s.suffix))"
            " from generate_series(1, 20000) g"
            " cross join (values ('semver', '-rc.1'), ('maven', '-SNAPSHOT'), ('pep440', '.post1'),"
            "                    ('rpm', '-3.el9'), ('generic', 'a')) s(scheme, suffix)"
        ).fetchone()
    elapsed = time.monotonic() - started
    assert row == (100000,)
    assert elapsed < 60, f"100,000 keys took {elapsed:.1f} s"


# --- Guards -----------------------------------------------------------------------------------------------------------


def test_every_vuln_table_has_row_level_security_and_no_definer_function(database: str) -> None:
    with psycopg.connect(database) as conn:
        tables = dict(
            conn.execute(
                "select c.relname, c.relrowsecurity from pg_class c join pg_namespace n on n.oid = c.relnamespace"
                " where n.nspname = 'vuln' and c.relkind in ('r', 'p')"
            ).fetchall()
        )
        assert {"package", "package_version"} <= set(tables)
        assert all(tables.values()), tables
        readable = {
            r[0]
            for r in conn.execute(
                "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace"
                " where n.nspname = 'vuln' and c.relkind = 'r' and has_table_privilege('cairn_scoped', c.oid, 'select')"
            ).fetchall()
        }
        policies = {r[0] for r in conn.execute("select tablename from pg_policies where schemaname = 'vuln'")}
        assert readable <= policies, readable - policies
        definers = conn.execute(
            "select p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace"
            " where n.nspname = 'vuln' and p.prosecdef"
        ).fetchall()
        assert definers == []
        views = conn.execute(
            "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace"
            " where n.nspname = 'vuln' and c.relkind in ('v', 'm')"
            " and 'security_invoker=true' <> all (coalesce(c.reloptions, '{}'))"
        ).fetchall()
        assert views == []
        # Step 2 (ADR 0038): the package catalogue is global and readable by every role; what a unit learns is tied
        # to the software lists it may read, which tests/test_vuln_software.py checks.
        conn.execute("select vuln.add_packages(array['pkg:maven/g/secret@1.0'])")
        conn.execute("set local role cairn_scoped")
        assert conn.execute("select count(*) from vuln.package_version").fetchone() is not None
        conn.rollback()


# --- Review fixes -----------------------------------------------------------------------------------------------------


def test_keys_and_purls_do_not_depend_on_the_collation_of_the_database(database: str) -> None:
    # The Kelvin sign (U+212A) lower-cases to an ASCII `k` in a UTF-8 locale but not in "C": a key or a purl that
    # used the database collation would change with it. Case is folded for ASCII only.
    kelvin = "K"
    with psycopg.connect(database) as conn:
        for scheme, version in (("pep440", f"1.0+{kelvin}"), ("maven", f"1.0-{kelvin}"), ("generic", f"1.0{kelvin}")):
            for collation in ("default", "C", "und-x-icu"):
                row = conn.execute(
                    f'select vuln.version_key(%s, %s::text collate "{collation}")',  # noqa: S608 (constant)
                    (scheme, version),
                ).fetchone()
                assert row == (None,), (scheme, collation)
        # A no-break space is not a separator of rpm in any locale: the text is one version, read the same way.
        row = conn.execute(
            "select vuln.version_key('rpm', %s::text collate \"C\")"
            " = vuln.version_key('rpm', %s::text collate \"und-x-icu\")",
            ("1.0 1-1", "1.0 1-1"),
        ).fetchone()
        assert row == (True,)
        row = conn.execute("select name, purl_base from vuln.parse_purl(%s)", ("pkg:npm/%E2%84%AAb",)).fetchone()
        assert row == (f"{kelvin}b", "pkg:npm/%E2%84%AAb")


def test_rpm_epoch_qualifier_goes_into_the_version(database: str) -> None:
    # ECMA-427: an rpm purl gives the epoch as the qualifier `epoch`. Without it, 1:3.0.7 would sort below 3.0.8 of
    # epoch 0 and below the fixed version 1:3.0.7-24.el9 of a feed.
    with psycopg.connect(database) as conn:
        row = conn.execute(
            "select version from vuln.parse_purl(%s)", ("pkg:rpm/redhat/openssl@3.0.7-27.el9?arch=x86_64&epoch=1",)
        ).fetchone()
        assert row == ("1:3.0.7-27.el9",)
        # An epoch already in the version, or a qualifier that is not a number, is left as it is.
        for purl, version in (
            ("pkg:rpm/redhat/openssl@2:3.0.7-27.el9?epoch=1", "2:3.0.7-27.el9"),
            ("pkg:rpm/redhat/openssl@3.0.7-27.el9?epoch=x", "3.0.7-27.el9"),
            ("pkg:maven/g/a@1.0?epoch=1", "1.0"),
        ):
            assert conn.execute("select version from vuln.parse_purl(%s)", (purl,)).fetchone() == (version,), purl
        conn.execute("select vuln.add_packages(array['pkg:rpm/redhat/openssl@3.0.7-27.el9?epoch=1&distro=rhel-9'])")
        row = conn.execute(
            "select v.version, v.version_key > vuln.version_key('rpm', '1:3.0.7-24.el9'),"
            " v.version_key > vuln.version_key('rpm', '3.0.8-1.el9')"
            " from vuln.package_version v join vuln.package p on p.id = v.package_id"
            " where p.purl_base = 'pkg:rpm/redhat/openssl?distro=rhel-9'"
        ).fetchone()
        assert row == ("1:3.0.7-27.el9", True, True)
        conn.rollback()
