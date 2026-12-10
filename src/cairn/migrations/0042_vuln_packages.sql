-- Software inventory and CVEs, step 1: packages, package URLs (purl) and version keys (roadmap 5.1, part 1,
-- ADR 0037), in the new schema `vuln` of the new module `vuln`.
--
-- - `vuln.package`: one row per software product that the estate has, keyed by its purl without version
--   (`pkg:maven/org.apache.logging.log4j/log4j-core`). The parts are written in one normal form per purl type, so the
--   same package written two ways is one row. Installed software is not a CI (ADR 0037).
-- - `vuln.package_version`: one row per version of a package that the estate has, with its sort key. A trigger
--   computes the key on every insert and update, so no write path can store a key of its own.
-- - `vuln.parse_purl` and `vuln.parse_cpe` read a purl and a CPE (2.3 or 2.2). They never raise an error: a text they
--   cannot read gives nulls.
-- - `vuln.version_key(scheme, version)`: a `bytea` whose byte order is the version order of the scheme (`semver`,
--   `maven`, `pep440`, `rpm`, `generic`). PostgreSQL compares two keys with `<`, so matching a version with a range
--   of a feed is a join on an index (step 4), and no version is ever compared in Python. A version that the scheme
--   cannot read gives a null key, never an error: matching treats a null key as "to check", never as "safe".
-- - `vuln.version_key_rev(scheme)`: the revision of the key function of a scheme. A migration that fixes a key
--   function raises the revision of its scheme and calls `vuln.refresh_version_keys()`, which computes the keys of
--   older rows again.
--
-- No screen and no API yet: the SBOM upload (step 2) is the first writer. Who reads (ADR 0017, docs/data-access.md
-- rule 13): both tables have row level security and no grant to `cairn_scoped` yet, so a scoped caller reads nothing.
-- A row of `vuln.package_version` means "somebody has this version": step 2 decides which packages a scoped caller
-- may see, with the software lists. No function here is SECURITY DEFINER, and none reads a table of another module.
-- No new extension. The key functions are plain PL/pgSQL; they do not set a search_path (so they stay cheap to
-- call) and name every object with its schema.
--
-- Undo: `drop schema vuln cascade;` (every package and version is lost; nothing else refers to them yet).

create schema vuln;
grant usage on schema vuln to cairn_scoped;

-- 1. Small helpers ----------------------------------------------------------------------------------------------------

-- A number as a key part: its length in one byte, then its digits without leading zeros. So a longer number is a
-- greater number, and two numbers of the same length compare digit by digit. Zero is the empty digit string (length
-- 0). Null when the number has more than 255 digits (the key of the whole version is then null too).
create function vuln.key_num(p_digits text) returns bytea
language sql immutable strict parallel safe as $$
    select case when length(ltrim(p_digits, '0')) > 255 then null
                else set_byte('\x00'::bytea, 0, length(ltrim(p_digits, '0')))
                     || convert_to(ltrim(p_digits, '0'), 'UTF8') end
$$;

-- A text as a key part: its UTF-8 bytes, then a zero byte. A text that is the start of a longer one is smaller
-- ("alpha" < "alphab"): the zero byte is smaller than every byte of a text.
create function vuln.key_text(p_text text) returns bytea
language sql immutable strict parallel safe as $$
    select convert_to(p_text, 'UTF8') || '\x00'::bytea
$$;

-- Decodes the %XX escapes of a part of a purl (UTF-8). Null when an escape is broken or the bytes are not UTF-8.
create function vuln.percent_decode(p_text text) returns text
language plpgsql immutable strict parallel safe as $$
declare
    bytes bytea := '';
    i     int := 1;
    n     int := length(p_text);
    c     text;
begin
    if strpos(p_text, '%') = 0 then
        return p_text;
    end if;
    while i <= n loop
        c := substr(p_text, i, 1);
        if c = '%' then
            if substr(p_text, i + 1, 2) !~ '^[0-9A-Fa-f]{2}$' then
                return null;
            end if;
            bytes := bytes || decode(substr(p_text, i + 1, 2), 'hex');
            i := i + 3;
        else
            bytes := bytes || convert_to(c, 'UTF8');
            i := i + 1;
        end if;
    end loop;
    begin
        return convert_from(bytes, 'UTF8');
    exception when character_not_in_repertoire or untranslatable_character or invalid_parameter_value then
        return null;
    end;
end $$;

-- Writes a part of a purl with %XX escapes for every byte that is not a letter, a digit or one of `.-_~:`.
create function vuln.percent_encode(p_text text) returns text
language plpgsql immutable strict parallel safe as $$
declare
    result text := '';
    c      text;
begin
    if p_text ~ '^[A-Za-z0-9._~:-]*$' then
        return p_text;
    end if;
    foreach c in array regexp_split_to_array(p_text, '') loop
        if c ~ '^[A-Za-z0-9._~:-]$' then
            result := result || c;
        else
            result := result || upper(regexp_replace(encode(convert_to(c, 'UTF8'), 'hex'), '(..)', '%\1', 'g'));
        end if;
    end loop;
    return result;
end $$;

-- 2. Version keys -----------------------------------------------------------------------------------------------------
--
-- Each scheme has its own function. They share these rules: a key is built from parts, each part starts with a tag
-- byte, and the tags are chosen so that byte order is version order, also when one version ends before the other.
-- PostgreSQL compares two `bytea` byte by byte, and a key that is the start of a longer key is the smaller one.
-- Every function is immutable and strict, never raises an error, and gives null for a text it cannot read.
-- No key and no purl depends on the collation or the locale of the database: case is folded with `collate "C"`
-- (ASCII only), and character classes are written as explicit ASCII sets.

-- Semantic Versioning 2.0.0 (npm, Go, Cargo; OSV ranges of type SEMVER). `MAJOR.MINOR.PATCH`, an optional
-- pre-release after `-`, an optional build after `+`. A leading `v` (Go) or `=` (npm) is accepted. A pre-release is
-- lower than its release; its identifiers compare one by one: numbers as numbers, numbers lower than text, text in
-- ASCII order, and more identifiers is higher when all before are equal. The build is ignored (`1.0.0+a` = `1.0.0+b`).
-- Null for anything else: a missing part (`1.2`), a leading zero (`01.2.3`, `1.2.3-01`), an empty identifier.
-- Key: major, minor, patch as numbers; then 0x02 for a release, or 0x01 and the identifiers (0x01 and a number, or
-- 0x02 and a text).
create function vuln.version_key_semver(p_version text) returns bytea
language plpgsql immutable strict parallel safe as $$
declare
    m   text[];
    k   bytea;
    id  text;
begin
    m := regexp_match(btrim(p_version),
        '^[vV=]?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)'
        '(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$');
    if m is null then
        return null;
    end if;
    k := vuln.key_num(m[1]) || vuln.key_num(m[2]) || vuln.key_num(m[3]);
    if m[4] is null then
        return k || '\x02'::bytea;
    end if;
    k := k || '\x01'::bytea;
    foreach id in array string_to_array(m[4], '.') loop
        if id ~ '^[0-9]+$' then
            if id ~ '^0.' then
                return null;
            end if;
            k := k || '\x01'::bytea || vuln.key_num(id);
        else
            k := k || '\x02'::bytea || vuln.key_text(id);
        end if;
    end loop;
    return k;
end $$;

-- PEP 440 (PyPI), with the normal forms of the specification: case does not count, a leading `v`, `alpha`/`beta`/
-- `c`/`pre`/`preview` for `a`/`b`/`rc`, `rev`/`r` and `-N` for `post`, implicit numbers (`1.0a` = `1.0a0`), and the
-- separators `.`, `-`, `_`. Order (as the `packaging` library): epoch; release with trailing zeros removed
-- (`1.0` = `1.0.0`); `1.0.dev1 < 1.0a1 < 1.0b1 < 1.0rc1 < 1.0 < 1.0.post1`; dev releases before their release or
-- post release; a local version (`+ubuntu1`) after the same version without one, its parts compared one by one,
-- numbers higher than text. Null for a text that is not a PEP 440 version (`1.0-foo`, `latest`).
-- Key: epoch; each release number (0x02 and the number), then 0x01; the pre-release (0x01 for a dev release with no
-- pre or post release, 0x02/0x03/0x04 and its number for a/b/rc, else 0x05); the post release (0x01 for none, else 0x02
-- and its number); the dev release (0x01 and its number, else 0x02); the local version (0x01, then each part:
-- 0x01 and a text, or 0x02 and a number), or nothing.
create function vuln.version_key_pep440(p_version text) returns bytea
language plpgsql immutable strict parallel safe as $$
declare
    m       text[];
    rel     text[];
    k       bytea;
    part    text;
begin
    m := regexp_match(lower(btrim(p_version, E' \t\n\r\f\x0b') collate "C"),
        '^v?(?:([0-9]+)!)?([0-9]+(?:\.[0-9]+)*)'
        '(?:[-_.]?(alpha|a|beta|b|preview|pre|c|rc)[-_.]?([0-9]+)?)?'
        '(?:-([0-9]+)|[-_.]?(post|rev|r)[-_.]?([0-9]+)?)?'
        '(?:[-_.]?(dev)[-_.]?([0-9]+)?)?'
        '(?:\+([a-z0-9]+(?:[-_.][a-z0-9]+)*))?$');
    if m is null then
        return null;
    end if;
    -- 1. Epoch, and the release without its trailing zeros.
    k := vuln.key_num(coalesce(m[1], '0'));
    rel := string_to_array(m[2], '.');
    while cardinality(rel) > 0 and rel[cardinality(rel)] ~ '^0+$' loop
        rel := rel[1:cardinality(rel) - 1];
    end loop;
    foreach part in array rel loop
        k := k || '\x02'::bytea || vuln.key_num(part);
    end loop;
    k := k || '\x01'::bytea;
    -- 2. Pre-release. A dev release with no pre or post release comes before every pre-release (1.0.dev1 < 1.0a1).
    if m[3] is null then
        k := k || case when m[5] is null and m[6] is null and m[8] is not null then '\x01'::bytea
                       else '\x05'::bytea end;
    else
        k := k || case when m[3] in ('a', 'alpha') then '\x02'::bytea
                       when m[3] in ('b', 'beta') then '\x03'::bytea
                       else '\x04'::bytea end
               || vuln.key_num(coalesce(m[4], '0'));
    end if;
    -- 3. Post release: none is lowest.
    if m[5] is null and m[6] is null then
        k := k || '\x01'::bytea;
    else
        k := k || '\x02'::bytea || vuln.key_num(coalesce(m[5], m[7], '0'));
    end if;
    -- 4. Dev release: none is highest.
    if m[8] is null then
        k := k || '\x02'::bytea;
    else
        k := k || '\x01'::bytea || vuln.key_num(coalesce(m[9], '0'));
    end if;
    -- 5. Local version: none is lowest.
    if m[10] is not null then
        k := k || '\x01'::bytea;
        foreach part in array regexp_split_to_array(m[10], '[-_.]') loop
            if part ~ '^[0-9]+$' then
                k := k || '\x02'::bytea || vuln.key_num(part);
            else
                k := k || '\x01'::bytea || vuln.key_text(part);
            end if;
        end loop;
    end if;
    return k;
end $$;

-- Maven (`ComparableVersion` of Maven 3.9). Maven cuts a version at `.`, at `-` and where digits and letters meet;
-- a `-`, and a change between digits and letters, opens a sub-list that holds the rest of the version. Each list
-- loses its trailing null items (0, the release qualifier "" = `ga` = `final` = `release`, an empty sub-list). Items
-- compare by kind: a qualifier < a sub-list < a number. Qualifiers: `alpha` < `beta` < `milestone` < `rc` (= `cr`) <
-- `snapshot` < "" < `sp` < any other word (in ASCII order, case does not count); `a1`, `b1`, `m1` mean `alpha-1`,
-- `beta-1`, `milestone-1`. When one version ends first, the rest of the other decides by its first item that is not
-- null: a number or a high qualifier makes it greater (`1-1 > 1`, `1-sp > 1`), a low one makes it smaller
-- (`1-rc1 < 1`). So `1` = `1.0` = `1.0.0` = `1-ga` = `1.Final`.
-- Key: one part per item, in order, then 0x30 for the end. Numbers: 0x80 and the number. Qualifiers: 0x10 + rank for
-- alpha to snapshot, 0x56 for sp, 0x57 and the word for other words. A null item kept between other items (a 0, a
-- release qualifier, a sub-list) takes the sign of the first item after it that is not null: below the end (0x20,
-- 0x21, 0x22) when that item is smaller than nothing, above it (0x40, 0x60, 0x70) when greater. Null items at the end
-- are left out.
-- Maven's order is not a total order for a few odd shapes (for example `1-alpha`, `1` and `1.foo-1`: each is lower
-- than the next one, and the last one is lower than the first). The key follows Maven for every version where the
-- order is total and keeps the order of the end for the others; tests/test_vuln_packages.py lists such cases.
-- Null for an empty text, a text with a space, a control or a non-ASCII character, or a number of more than 255
-- digits.
create function vuln.version_key_maven(p_version text) returns bytea
language plpgsql immutable strict parallel safe as $$
declare
    v        text := lower(btrim(p_version) collate "C");
    n        int := length(v);
    kinds    text[] := '{}';  -- 'n' a number, 'q' a qualifier, 'l' the start of a sub-list
    vals     text[] := '{}';
    cnt      int := 0;        -- items in the list being read
    start    int := 1;
    is_digit boolean := false;
    c        text;
    buf      text;
    i        int;
    -- normalized items, from the end
    nk       text[] := '{}';
    nv       text[] := '{}';
    kept     int := 0;        -- items kept in the list being normalized
    stop     boolean := false;
    sgn      int := 0;
    k        bytea := '';
    tag      bytea;
begin
    if n = 0 or v !~ '^[!-~]+$' then
        return null;
    end if;
    -- 1. Read the items, as ComparableVersion.parseVersion does.
    for i in 1 .. n loop
        c := substr(v, i, 1);
        if c in ('.', '-') then
            if i = start then
                kinds := kinds || 'n'::text; vals := vals || '0'::text;
            else
                buf := substr(v, start, i - start);
                kinds := kinds || case when is_digit then 'n' else 'q' end; vals := vals || buf;
            end if;
            cnt := cnt + 1;
            start := i + 1;
            if c = '-' then
                kinds := kinds || 'l'::text; vals := vals || null::text; cnt := 0;
            end if;
        elsif c ~ '^[0-9]$' then
            if not is_digit and i > start then
                -- A word followed by a digit: `.X1` reads as `-X-1` (Maven 3.9); `a1`, `b1`, `m1` are alpha, beta and
                -- milestone.
                if cnt > 0 then
                    kinds := kinds || 'l'::text; vals := vals || null::text;
                end if;
                buf := substr(v, start, i - start);
                buf := case buf when 'a' then 'alpha' when 'b' then 'beta' when 'm' then 'milestone' else buf end;
                kinds := kinds || 'q'::text || 'l'::text; vals := vals || buf || null::text;
                cnt := 0;
                start := i;
            end if;
            is_digit := true;
        else
            if is_digit and i > start then
                kinds := kinds || 'n'::text || 'l'::text; vals := vals || substr(v, start, i - start) || null::text;
                cnt := 0;
                start := i;
            end if;
            is_digit := false;
        end if;
    end loop;
    if n >= start then
        -- A word at the end: `.X` reads as `-X` (Maven 3.9).
        if not is_digit and cnt > 0 then
            kinds := kinds || 'l'::text; vals := vals || null::text;
        end if;
        kinds := kinds || case when is_digit then 'n' else 'q' end; vals := vals || substr(v, start);
    end if;
    -- 2. Normal form of the items: numbers without leading zeros, qualifiers with their aliases.
    for i in 1 .. cardinality(kinds) loop
        if kinds[i] = 'n' then
            vals[i] := ltrim(vals[i], '0');
            if length(vals[i]) > 255 then
                return null;
            end if;
        elsif kinds[i] = 'q' then
            vals[i] := case vals[i] when 'ga' then '' when 'final' then '' when 'release' then '' when 'cr' then 'rc'
                                    else vals[i] end;
        end if;
    end loop;
    -- 3. Remove the trailing null items of each list, the innermost list first (ListItem.normalize). Read from the
    -- end: the items after the last `l` are the innermost list; an `l` is the last item of the list before it.
    for i in reverse cardinality(kinds) .. 1 loop
        if kinds[i] = 'l' then
            -- The sub-list after this `l` is complete. Empty: a null item at the end of its parent, removed. Else kept,
            -- and the parent goes on removing null items before it.
            if kept > 0 then
                nk := nk || 'l'::text; nv := nv || null::text;
                kept := 1;
            else
                kept := 0;
            end if;
            stop := false;
        elsif stop then
            nk := nk || kinds[i]; nv := nv || vals[i]; kept := kept + 1;
        elsif vals[i] = '' then
            null;  -- a trailing 0 or release qualifier: removed
        else
            nk := nk || kinds[i]; nv := nv || vals[i]; kept := kept + 1;
            stop := true;
        end if;
    end loop;
    -- nk and nv now hold the items from the last to the first. 4. Build the key from the first item: walk from the
    -- end and put each part in front, so the sign of "the first item after it that is not null" is known.
    for i in 1 .. cardinality(nk) loop
        if nk[i] = 'n' and nv[i] <> '' then
            tag := '\x80'::bytea || vuln.key_num(nv[i]);
            sgn := 1;
        elsif nk[i] = 'q' and nv[i] in ('alpha', 'beta', 'milestone', 'rc', 'snapshot') then
            tag := set_byte('\x10'::bytea, 0, 16 + array_position(array['alpha', 'beta', 'milestone', 'rc', 'snapshot'],
                                                                   nv[i]) - 1);
            sgn := -1;
        elsif nk[i] = 'q' and nv[i] = 'sp' then
            tag := '\x56'::bytea;
            sgn := 1;
        elsif nk[i] = 'q' and nv[i] <> '' then
            tag := '\x57'::bytea || vuln.key_text(nv[i]);
            sgn := 1;
        elsif sgn = 0 then
            continue;  -- a null item with only null items after it: left out
        else
            -- A null item between others: a release qualifier, a sub-list, a 0, below or above the end.
            tag := case nk[i] || sgn::text when 'q-1' then '\x20' when 'l-1' then '\x21' when 'n-1' then '\x22'
                                           when 'q1' then '\x40' when 'l1' then '\x60' else '\x70' end::bytea;
        end if;
        k := tag || k;
    end loop;
    return k || '\x30'::bytea;
end $$;

-- RPM (`rpmvercmp` of rpm 4.15 and later), for `[epoch:]version-release`. Epoch first (none is 0), then the version,
-- then the release. Each is cut into runs of digits and runs of ASCII letters; every other character only separates
-- (`1.0` = `1_0`). `~` sorts before everything, even the end (`1.0~rc1 < 1.0`); `^` sorts after the end but before
-- any other run (`1.0 < 1.0^git1 < 1.0.1`); a number is greater than letters; numbers compare as numbers, letters in
-- ASCII order. Null for a text without a release (`3.0.7`): rpm does not order it against a full version.
-- Key: epoch; then for the version and for the release: each run (0x01 for `~`, 0x03 for `^`, 0x04 and the letters,
-- 0x05 and the number), then 0x02 for the end.
create function vuln.version_key_rpm(p_version text) returns bytea
language plpgsql immutable strict parallel safe as $$
declare
    m    text[];
    k    bytea;
    j    int;
    part text;
begin
    m := regexp_match(btrim(p_version), '^(?:([0-9]+):)?([^: \t\n\r\f\v-]+)-([^: \t\n\r\f\v-]+)$');
    if m is null then
        return null;
    end if;
    k := vuln.key_num(coalesce(m[1], '0'));
    for j in 2 .. 3 loop
        for part in select r.t[1] from regexp_matches(m[j], '(~|\^|[0-9]+|[A-Za-z]+)', 'g') with ordinality r(t, o)
                    order by r.o loop
            k := k || case when part = '~' then '\x01'::bytea
                           when part = '^' then '\x03'::bytea
                           when part ~ '^[0-9]' then '\x05'::bytea || vuln.key_num(part)
                           else '\x04'::bytea || vuln.key_text(part) end;
        end loop;
        k := k || '\x02'::bytea;
    end loop;
    return k;
end $$;

-- Generic: CPE versions of NVD and ecosystems with no scheme of their own. Matches made with it are "less exact"
-- (step 6). The text is cut into runs of digits and runs of letters (case does not count); `.`, `-`, `_` and `+` only
-- separate. Numbers compare as numbers; zeros right before a word or the end do not count (`2.4` = `2.4.0`,
-- `2.0.0-rc1` = `2-rc1`). A known pre-release word (`dev` = `snapshot` < `alpha` < `beta` < `milestone` < `pre` =
-- `preview` < `rc` = `cr`) is lower than the end (`2.0.0-rc1 < 2.0.0`); `final`, `ga` and `release` do not count; any
-- other word is higher than the end and lower than a number (`1.0.2 < 1.0.2k < 1.0.3`, as OpenSSL). A leading `v`
-- before a digit is ignored. Null for a text with no digit (`*`, `-`, `latest`), or with another character, such as
-- the epoch `:` or the tilde `~` of Debian versions, which this scheme cannot order.
-- Key: each run (0x10 + rank for a pre-release word, 0x30 and the word, 0x40 and the number), then 0x20 for the end.
create function vuln.version_key_generic(p_version text) returns bytea
language plpgsql immutable strict parallel safe as $$
declare
    v     text := lower(btrim(p_version) collate "C");
    parts text[];
    part  text;
    k     bytea := '';
    rank  int;
    i     int;
begin
    if v !~ '^[a-z0-9._+-]+$' or v !~ '[0-9]' then
        return null;
    end if;
    v := regexp_replace(v, '^v(?=[0-9])', '');
    select coalesce(array_agg(r.t[1] order by r.o), '{}') into parts
    from regexp_matches(v, '([0-9]+|[a-z]+)', 'g') with ordinality r(t, o)
    where r.t[1] not in ('final', 'ga', 'release');
    -- Zeros right before a word or the end do not count: `2.0.0-rc1` = `2-rc1`, below `2.0.0` = `2`.
    parts := parts || '{}'::text[];
    for i in reverse cardinality(parts) .. 1 loop
        if parts[i] ~ '^0+$' and (i = cardinality(parts) or parts[i + 1] !~ '^[0-9]') then
            parts := parts[1:i - 1] || parts[i + 1:cardinality(parts)];
        end if;
    end loop;
    foreach part in array parts loop
        if part ~ '^[0-9]' then
            k := k || '\x40'::bytea || vuln.key_num(part);
        else
            rank := case part when 'dev' then 0 when 'snapshot' then 0 when 'alpha' then 1 when 'beta' then 2
                              when 'milestone' then 3 when 'pre' then 4 when 'preview' then 4 when 'rc' then 5
                              when 'cr' then 5 end;
            k := k || case when rank is null then '\x30'::bytea || vuln.key_text(part)
                           else set_byte('\x10'::bytea, 0, 16 + rank) end;
        end if;
    end loop;
    return k || '\x20'::bytea;
end $$;

-- The sort key of a version in a scheme. Null when the scheme is unknown, when the text is longer than 256
-- characters, or when the scheme cannot read it. Two keys of the same scheme compare as their versions do.
create function vuln.version_key(p_scheme text, p_version text) returns bytea
language sql immutable strict parallel safe as $$
    select case when length(p_version) > 256 then null
                when p_scheme = 'semver' then vuln.version_key_semver(p_version)
                when p_scheme = 'maven' then vuln.version_key_maven(p_version)
                when p_scheme = 'pep440' then vuln.version_key_pep440(p_version)
                when p_scheme = 'rpm' then vuln.version_key_rpm(p_version)
                when p_scheme = 'generic' then vuln.version_key_generic(p_version) end
$$;

-- The revision of the key function of a scheme. A migration that changes the key function of a scheme gives it a
-- higher revision here, then calls vuln.refresh_version_keys().
create function vuln.version_key_rev(p_scheme text) returns smallint
language sql immutable strict parallel safe as $$
    select case when p_scheme in ('semver', 'maven', 'pep440', 'rpm', 'generic') then 1::smallint end
$$;

-- How the versions of a purl type compare. Types with no scheme of their own use `generic`.
create function vuln.ecosystem_scheme(p_ecosystem text) returns text
language sql immutable strict parallel safe as $$
    select case when p_ecosystem = 'maven' then 'maven'
                when p_ecosystem = 'pypi' then 'pep440'
                when p_ecosystem in ('npm', 'golang', 'cargo') then 'semver'
                when p_ecosystem = 'rpm' then 'rpm'
                else 'generic' end
$$;

-- 3. Package URL and CPE ----------------------------------------------------------------------------------------------

-- Reads a package URL (purl, `pkg:type/namespace/name@version?qualifiers#subpath`, ECMA-427) and gives its parts in
-- the normal form of Cairn, so that the SBOM loader (step 2) and the feed loaders (step 3) build the same identity:
-- - the type is lower case; `ecosystem` is the type;
-- - the namespace and the name are percent-decoded; the namespace loses its empty segments;
-- - `pypi`: the name in lower case, every run of `-`, `_` and `.` as one `-` (PEP 503, as PyPI itself);
-- - `npm`, `golang`, `github`, `bitbucket`, `composer`, `hex`, `pub`, `nuget`: namespace and name in lower case;
-- - `rpm`, `deb`, `apk`: the namespace (the vendor) in lower case; `distro` is the qualifier `distro` in lower case;
-- - `maven` and the other types: as given;
-- - `purl_base`: the purl without version, qualifiers and subpath, written again from the parts (plus `?distro=`
--   when there is one); this is the identity of the package;
-- - `scheme`: how its versions compare (vuln.ecosystem_scheme).
-- `version` is percent-decoded, as given; for `rpm` the qualifier `epoch` goes in front of it (`1:3.0.7-27.el9`).
-- `qualifiers` is an object of the qualifiers with a value (keys in lower case). Every output is null when the text
-- is not a purl (no `pkg:` scheme, no type, no name, a broken escape, a space or a control character, more than 4,000
-- characters).
create function vuln.parse_purl(
    p_purl text,
    out ecosystem text, out namespace text, out name text, out version text, out qualifiers jsonb,
    out subpath text, out distro text, out purl_base text, out scheme text)
language plpgsql immutable strict parallel safe as $$
declare
    s     text := p_purl;
    m     text[];
    rest  text;
    segs  text[];
    seg   text;
    kv    text;
    q     jsonb := '{}';
    ns    text[] := '{}';
begin
    if length(s) > 4000 or s ~ '[ \x01-\x1f\x7f]' then
        return;
    end if;
    -- Subpath after the first `#`, qualifiers after the first `?`, then the scheme `pkg:`.
    m := regexp_match(s, '^([^#?]*)(?:\?([^#]*))?(?:#(.*))?$');
    if m is null or lower(left(m[1], 4) collate "C") <> 'pkg:' then
        return;
    end if;
    if m[2] is not null then
        foreach kv in array string_to_array(m[2], '&') loop
            if strpos(kv, '=') > 1 and substr(kv, strpos(kv, '=') + 1) <> '' then
                q := q || jsonb_build_object(lower(split_part(kv, '=', 1) collate "C"),
                                             vuln.percent_decode(substr(kv, strpos(kv, '=') + 1)));
            end if;
        end loop;
        if exists (select 1 from jsonb_each(q) e where e.value = 'null'::jsonb) then
            return;
        end if;
    end if;
    if m[3] is not null then
        select string_agg(vuln.percent_decode(x.p), '/' order by x.o) into subpath
        from unnest(string_to_array(m[3], '/')) with ordinality x(p, o)
        where x.p not in ('', '.', '..');
    end if;
    -- `pkg:` may be followed by slashes (`pkg://maven/...`); trailing slashes do not count.
    rest := btrim(substr(m[1], 5), '/');
    ecosystem := lower(split_part(rest, '/', 1) collate "C");
    if ecosystem !~ '^[a-z][a-z0-9.+-]{0,49}$' or strpos(rest, '/') = 0 then
        ecosystem := null; subpath := null;
        return;
    end if;
    rest := substr(rest, strpos(rest, '/') + 1);
    -- The version after the last `@` (an npm scope written `@angular` instead of `%40angular` stays in the namespace).
    if rest ~ '@[^/]*$' then
        version := substring(rest from '@([^@/]*)$');
        rest := substring(rest from '^(.*)@[^@/]*$');
        if version = '' then
            version := null;
        elsif vuln.percent_decode(version) is null then
            ecosystem := null; version := null; subpath := null;
            return;
        else
            version := vuln.percent_decode(version);
        end if;
    end if;
    segs := string_to_array(rtrim(rest, '/'), '/');
    name := vuln.percent_decode(segs[cardinality(segs)]);
    foreach seg in array segs[1:cardinality(segs) - 1] loop
        if seg <> '' then
            ns := ns || vuln.percent_decode(seg);
        end if;
    end loop;
    namespace := array_to_string(ns, '/');
    if name is null or name = '' or namespace is null or cardinality(ns) <> cardinality(array_remove(ns, null)) then
        ecosystem := null; namespace := null; name := null; version := null; subpath := null;
        return;
    end if;
    -- Normal form per type.
    if ecosystem = 'pypi' then
        name := lower(regexp_replace(name, '[-_.]+', '-', 'g') collate "C");
    elsif ecosystem in ('npm', 'golang', 'github', 'bitbucket', 'composer', 'hex', 'pub', 'nuget') then
        namespace := lower(namespace collate "C");
        name := lower(name collate "C");
    elsif ecosystem in ('rpm', 'deb', 'apk') then
        namespace := lower(namespace collate "C");
    end if;
    -- rpm: the purl gives the epoch as the qualifier `epoch` (`pkg:rpm/redhat/openssl@3.0.7-27.el9?epoch=1`); the
    -- version takes it back (`1:3.0.7-27.el9`), so that its key is ordered with the versions of the feeds.
    if ecosystem = 'rpm' and version is not null and strpos(version, ':') = 0 and q ->> 'epoch' ~ '^[0-9]+$' then
        version := (q ->> 'epoch') || ':' || version;
    end if;
    distro := case when ecosystem in ('rpm', 'deb', 'apk') then coalesce(lower((q ->> 'distro') collate "C"), '')
                   else '' end;
    qualifiers := q;
    scheme := vuln.ecosystem_scheme(ecosystem);
    select 'pkg:' || ecosystem || '/'
           || coalesce((select string_agg(vuln.percent_encode(x.p), '/' order by x.o) || '/'
                        from unnest(string_to_array(namespace, '/')) with ordinality x(p, o)), '')
           || vuln.percent_encode(name)
           || case when distro <> '' then '?distro=' || vuln.percent_encode(distro) else '' end
    into purl_base;
    -- Too long for the columns of vuln.package: not read.
    if length(purl_base) > 4000 or length(namespace) > 1000 or length(name) > 1000 or length(distro) > 100 then
        ecosystem := null; namespace := null; name := null; version := null; qualifiers := null; subpath := null;
        distro := null; purl_base := null; scheme := null;
    end if;
end $$;

-- Reads a CPE name, in the formatted string of CPE 2.3 (`cpe:2.3:a:apache:log4j:2.14.1:*:*:*:*:*:*:*`, with `\`
-- escapes) or the URI of CPE 2.2 (`cpe:/a:apache:log4j:2.14.1`, with %XX escapes). Gives the part (`a`, `o`, `h`),
-- the vendor, the product, the version and the update, in lower case and without escapes. `*` (any) and `-` (not
-- applicable) give null. Every output is null when the text is not a CPE name or has no vendor or product.
create function vuln.parse_cpe(
    p_cpe text, out part text, out vendor text, out product text, out version text, out update text)
language plpgsql immutable strict parallel safe as $$
declare
    s      text := btrim(p_cpe);
    f      text[] := '{}';
    cur    text := '';
    esc    boolean := false;
    c      text;
    i      int;
begin
    if length(s) > 1000 or s ~ '[ \x01-\x1f\x7f]' then
        return;
    end if;
    if lower(left(s, 8) collate "C") = 'cpe:2.3:' then
        -- Fields are separated by `:`; `\x` is the character x.
        foreach c in array regexp_split_to_array(substr(s, 9), '') loop
            if esc then
                cur := cur || c; esc := false;
            elsif c = '\' then
                esc := true;
            elsif c = ':' then
                f := f || cur; cur := '';
            else
                cur := cur || c;
            end if;
        end loop;
        if esc then
            return;
        end if;
        f := f || cur;
        if cardinality(f) <> 11 then
            return;
        end if;
    elsif lower(left(s, 5) collate "C") = 'cpe:/' then
        f := string_to_array(substr(s, 6), ':');
        if cardinality(f) > 7 then
            return;
        end if;
        for i in 1 .. cardinality(f) loop
            f[i] := vuln.percent_decode(f[i]);
            if f[i] is null then
                return;
            end if;
        end loop;
    else
        return;
    end if;
    for i in 1 .. least(cardinality(f), 5) loop
        f[i] := case when f[i] in ('*', '-', '') then null else lower(f[i] collate "C") end;
    end loop;
    if f[1] not in ('a', 'o', 'h') or f[2] is null or f[3] is null then
        return;
    end if;
    part := f[1]; vendor := f[2]; product := f[3]; version := f[4]; update := f[5];
end $$;

-- 4. Packages and versions --------------------------------------------------------------------------------------------

create table vuln.package (
    id               bigint generated always as identity primary key,
    ecosystem        text not null check (ecosystem ~ '^[a-z][a-z0-9.+-]{0,49}$'),
    namespace        text not null default '' check (length(namespace) <= 1000),
    name             text not null check (name <> '' and length(name) <= 1000),
    distro           text not null default '' check (length(distro) <= 100),
    purl_base        text not null unique check (purl_base like 'pkg:%' and length(purl_base) <= 4000),
    scheme           text not null check (scheme in ('semver', 'maven', 'pep440', 'rpm', 'generic')),
    cpe_vendor       text check (cpe_vendor <> '' and length(cpe_vendor) <= 200),
    cpe_product      text check (cpe_product <> '' and length(cpe_product) <= 200),
    product_model_id uuid,  -- a catalog.product_model of kind software; no foreign key across modules (ADR 0003)
    first_seen_at    timestamptz not null default now(),
    unique (ecosystem, namespace, name, distro),
    check ((cpe_vendor is null) = (cpe_product is null))
);
comment on table vuln.package is
    'A software product that the estate has, keyed by its purl without version (ADR 0037). Not a CI';
comment on column vuln.package.distro is 'For rpm, deb and apk: the product stream (qualifier distro); else empty';
comment on column vuln.package.scheme is 'How the versions of the package compare (vuln.version_key)';

create table vuln.package_version (
    id            bigint generated always as identity primary key,
    package_id    bigint not null references vuln.package on delete cascade,
    version       text not null check (version <> '' and length(version) <= 256),
    version_key   bytea,
    key_rev       smallint not null,
    first_seen_at timestamptz not null default now(),
    unique (package_id, version)
);
comment on table vuln.package_version is 'A version of a package that the estate has';
comment on column vuln.package_version.version is 'As given: 2.14.1, 1:3.0.7-27.el9';
comment on column vuln.package_version.version_key is
    'The sort key of the version in the scheme of the package (vuln.version_key); null when it cannot be read: '
    'matching then says "to check", never "safe"';
comment on column vuln.package_version.key_rev is 'The revision of the key function that made the key';

-- Matching (step 4) looks up the versions of a package by key.
create index package_version_key on vuln.package_version (package_id, version_key);

-- The key is always computed here, from the scheme of the package: a writer cannot store a key of its own, and any
-- update of a row (vuln.refresh_version_keys) computes it again.
create function vuln.trg_package_version_key() returns trigger
language plpgsql as $$
declare
    s text;
begin
    select p.scheme into s from vuln.package p where p.id = new.package_id;
    new.version_key := vuln.version_key(s, new.version);
    new.key_rev := vuln.version_key_rev(s);
    return new;
end $$;

create trigger package_version_key before insert or update on vuln.package_version
for each row execute function vuln.trg_package_version_key();

-- The scheme of a package follows its type, and its identity never changes: versions keep keys of the right scheme.
create function vuln.trg_package_identity() returns trigger
language plpgsql as $$
begin
    if new.ecosystem is distinct from old.ecosystem or new.namespace is distinct from old.namespace
       or new.name is distinct from old.name or new.distro is distinct from old.distro
       or new.purl_base is distinct from old.purl_base or new.scheme is distinct from old.scheme then
        raise exception 'the identity of a package never changes' using errcode = 'CMD01';
    end if;
    return new;
end $$;

create trigger package_identity before update on vuln.package
for each row execute function vuln.trg_package_identity();

-- Adds the packages and versions of a list of purls that are not there yet, and gives for each purl its package and
-- version (null for a purl with no version). A purl that cannot be read is left out of the answer. The same package
-- written two ways (`pkg:pypi/Django` and `pkg:pypi/django`) gives one package. Safe to call twice and at the same
-- time as another call: each step is its own statement, so the second one sees the rows another transaction added.
-- Runs as the caller: in this step only the owner may write (step 2 gives the SBOM loader its rights).
create function vuln.add_packages(p_purls text[])
returns table (purl text, package_id bigint, package_version_id bigint)
language plpgsql as $$
#variable_conflict use_column
begin
    insert into vuln.package (ecosystem, namespace, name, distro, purl_base, scheme)
    select distinct on (x.purl_base) x.ecosystem, x.namespace, x.name, x.distro, x.purl_base, x.scheme
    from unnest(p_purls) u(p)
    cross join lateral vuln.parse_purl(u.p) x
    where x.purl_base is not null
    order by x.purl_base
    on conflict do nothing;

    insert into vuln.package_version (package_id, version, key_rev)
    select distinct p.id, x.version, 0::smallint
    from unnest(p_purls) u(p)
    cross join lateral vuln.parse_purl(u.p) x
    join vuln.package p on p.purl_base = x.purl_base
    where x.version is not null and length(x.version) <= 256
    on conflict (package_id, version) do nothing;

    return query
    select u.p, p.id, v.id
    from (select distinct p from unnest(p_purls) p) u
    cross join lateral vuln.parse_purl(u.p) x
    join vuln.package p on p.purl_base = x.purl_base
    left join vuln.package_version v on v.package_id = p.id and v.version = x.version;
end $$;

-- Computes again the keys made by an older revision of a key function (vuln.version_key_rev). Gives the number of
-- versions changed. The trigger package_version_key does the work.
create function vuln.refresh_version_keys() returns bigint
language sql as $$
    with stale as (
        update vuln.package_version v set key_rev = v.key_rev
        from vuln.package p
        where p.id = v.package_id and v.key_rev is distinct from vuln.version_key_rev(p.scheme)
        returning 1
    )
    select count(*) from stale
$$;

-- 5. Who reads --------------------------------------------------------------------------------------------------------

-- Row level security with no policy and no grant for cairn_scoped: a scoped caller reads nothing until step 2 says
-- which packages it may see. The owner (the worker, migrations, a caller who reads every organization) is not bound.
alter table vuln.package enable row level security;
alter table vuln.package_version enable row level security;
