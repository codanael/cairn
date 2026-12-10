-- Software inventory and CVEs, step 3: the feed framework, and the OSV, CISA KEV and FIRST EPSS feeds (roadmap 5.2,
-- part 1, ADR 0039, which completes ADR 0006), in the schema `vuln`.
--
-- - `vuln.feed`: one row per feed (`osv-maven`, `osv-pypi`, `osv-npm`, `osv-go`, `kev`, `epss`): its kind, its folder
--   in the mirror, on or off, the last successful import and the date of its data. An administrator turns a feed on
--   or off (`vuln.set_feed`).
-- - `vuln.feed_import`: one import run of a feed (job `vuln.feed_import`), with its counts and the first problems.
--   At most one runs per feed. `vuln.feed_file`: the mirror files already applied. An import reads the manifest of the
--   feed and applies only the files it has not applied yet: a stopped import goes on from the next file.
-- - `vuln.feed_doc`: one row per document of a feed (an OSV advisory, a KEV entry): its modified time and the sha256 of
--   its JSON value, no payload (the mirror keeps the files). A document whose hash did not change is skipped.
-- - `vuln.vulnerability` (one row per CVE, or per advisory with no CVE), `vuln.vuln_alias` (GHSA-... is CVE-...),
--   `vuln.epss` (one score per CVE), `vuln.affected` (what one feed says one vulnerability affects: a package in the
--   purl normal form of `vuln.parse_purl`) and `vuln.affected_range` (one interval of versions, with the sort keys of
--   `vuln.version_key`, computed by a trigger as for package versions).
-- - Loaders, one statement per batch of documents: `vuln.load_osv` (OSV JSON), `vuln.load_kev` (the CISA KEV JSON
--   file), `vuln.load_epss` (rows of the EPSS CSV file, read by Python). They never trust a document: a field of the
--   wrong type is ignored, a document that cannot be read is counted as failed and noted with a reason, and the others
--   load. Each batch is one transaction and is safe to run twice.
-- - Read functions for the API (`GET /feeds`, `GET /feeds/imports`) and `vuln.set_feed` (`PATCH /feeds/{code}`).
-- - Jobs: `vuln_feed_import` (every 2 hours, all feeds that are on) and `vuln_check_feeds` (daily: notes the feeds
--   with no successful import for 48 hours).
--
-- An OSV advisory with CVE aliases joins the CVE rows: its statements are written for each CVE it names (at most 10),
-- else for its own id. A withdrawn advisory loses its statements; a vulnerability that only withdrawn documents name is
-- marked withdrawn. KEV sets the dates of a CVE; an entry that leaves the KEV list clears them. EPSS writes a score
-- only when it changed.
--
-- Who reads (ADR 0017): every table here is global public knowledge, as catalog.product_model. Row level security
-- with an open read policy for `cairn_scoped`; only the worker (the owner) writes, and an administrator (the owner
-- role too, since an administrator reads every organization) turns feeds on and off. No function here is SECURITY
-- DEFINER. No new extension.
--
-- Undo: drop the functions of this migration; drop the tables vuln.affected_range, vuln.affected, vuln.epss,
-- vuln.vuln_alias, vuln.feed_doc, vuln.vulnerability, vuln.feed_file, vuln.feed_import and vuln.feed; delete the rows
-- `vuln_feed_import` and `vuln_check_feeds` of jobs.job_schedule. No item and no software list refers to them.

set local search_path = vuln, public;

-- 1. Feeds and imports ------------------------------------------------------------------------------------------------

create table feed (
    code            text primary key check (code ~ '^[a-z][a-z0-9-]{1,49}$'),
    label           text not null check (label <> '' and length(label) <= 200),
    kind            text not null check (kind in ('osv', 'kev', 'epss')),
    path            text not null check (path ~ '^[a-z0-9][a-z0-9._-]{0,99}$'),
    enabled         boolean not null default true,
    options         jsonb not null default '{}' check (jsonb_typeof(options) = 'object'),
    sort_order      int not null default 0,
    last_success_at timestamptz,
    data_date       timestamptz,
    stale_since     timestamptz,
    updated_by      text,
    updated_at      timestamptz not null default now()
);
comment on table feed is 'A vulnerability feed, read from the mirror (ADR 0006, ADR 0039)';
comment on column feed.path is 'The folder of the feed in the mirror; it holds manifest.json and the files it lists';
comment on column feed.data_date is 'The date of the data of the last successful import (from the manifest)';
comment on column feed.stale_since is 'Set by the daily check when the feed is on and had no successful import for 48 h';

insert into feed (code, label, kind, path, enabled, sort_order) values
    ('osv-maven', 'OSV, Maven', 'osv', 'osv-maven', true, 10),
    ('osv-pypi', 'OSV, PyPI', 'osv', 'osv-pypi', true, 20),
    ('osv-npm', 'OSV, npm', 'osv', 'osv-npm', true, 30),
    ('osv-go', 'OSV, Go', 'osv', 'osv-go', false, 40),
    ('kev', 'CISA known exploited vulnerabilities', 'kev', 'kev', true, 50),
    ('epss', 'FIRST EPSS scores', 'epss', 'epss', true, 60);

create table feed_import (
    id             bigint generated always as identity primary key,
    feed           text not null references feed on delete cascade,
    state          text not null default 'running' check (state in ('running', 'done', 'failed')),
    job_id         bigint,  -- a jobs.job; no foreign key across modules (ADR 0003)
    started_at     timestamptz not null default now(),
    heartbeat_at   timestamptz not null default now(),
    finished_at    timestamptz,
    data_date      timestamptz,
    files_listed   int not null default 0,
    files_applied  int not null default 0,
    docs_new       int not null default 0,
    docs_changed   int not null default 0,
    docs_unchanged int not null default 0,
    docs_withdrawn int not null default 0,
    docs_failed    int not null default 0,
    problems       jsonb not null default '[]' check (jsonb_typeof(problems) = 'array'),
    error          text check (length(error) <= 2000),
    check ((state = 'running') = (finished_at is null))
);
comment on table feed_import is 'One import of a feed from the mirror, with its counts';
comment on column feed_import.problems is 'The first 50 documents that could not be read: [{key, problem}]';
comment on column feed_import.error is 'Why the import failed (the mirror, a file); null when it ended well';

create index feed_import_feed on feed_import (feed, id desc);
-- At most one import of a feed runs at a time.
create unique index feed_import_running on feed_import (feed) where state = 'running';

create table feed_file (
    feed       text not null references feed on delete cascade,
    path       text not null check (path <> '' and length(path) <= 200),
    sha256     text not null check (sha256 ~ '^[0-9a-f]{64}$'),
    applied_at timestamptz not null default now(),
    import_id  bigint references feed_import on delete set null,
    primary key (feed, path, sha256)
);
comment on table feed_file is 'A file of the mirror already applied: an import does not read it again';

create table vulnerability (
    id             bigint generated always as identity primary key,
    code           text not null unique check (code ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$'),
    summary        text check (length(summary) <= 4000),
    published      timestamptz,
    modified       timestamptz,
    cvss_score     numeric(3, 1) check (cvss_score between 0 and 10),
    cvss_vector    text check (length(cvss_vector) <= 200),
    severity       text check (severity in ('critical', 'high', 'medium', 'low', 'none')),
    record_feed    text references feed on delete set null,
    kev_added      date,
    kev_due        date,
    kev_ransomware boolean,
    withdrawn      boolean not null default false,
    links          jsonb not null default '[]' check (jsonb_typeof(links) = 'array'),
    first_seen_at  timestamptz not null default now()
);
comment on table vulnerability is 'One CVE, or one advisory that has no CVE number (its own id)';
comment on column vulnerability.record_feed is 'The feed that wrote the summary, the severity and the CVSS data';
comment on column vulnerability.kev_added is 'Added to the CISA KEV list on this day; null when not in the list';
comment on column vulnerability.withdrawn is 'Every feed document that names it was taken back by its feed';

create table feed_doc (
    feed      text not null references feed on delete cascade,
    doc_key   text not null check (doc_key <> '' and length(doc_key) <= 200),
    modified  timestamptz,
    hash      bytea not null,
    withdrawn boolean not null default false,
    vuln_ids  bigint[] not null default '{}',
    import_id bigint,  -- the import that wrote this version; kept when old imports are removed
    seen_at   timestamptz not null default now(),
    primary key (feed, doc_key)
);
comment on table feed_doc is
    'One document of a feed (an OSV advisory, a KEV entry): no payload, only what tells whether it changed';
comment on column feed_doc.hash is 'sha256 of the JSON value of the document';
comment on column feed_doc.vuln_ids is 'The vulnerabilities the document names';
create index feed_doc_vulns on feed_doc using gin (vuln_ids);

create table vuln_alias (
    alias   text not null check (alias ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$'),
    vuln_id bigint not null references vulnerability on delete cascade,
    feed    text not null,
    doc_key text not null,
    primary key (feed, doc_key, alias, vuln_id),
    foreign key (feed, doc_key) references feed_doc on delete cascade
);
comment on table vuln_alias is 'Another id of a vulnerability (GHSA-jfh8-c2jp-5v3q is CVE-2021-44228), per document';
create index vuln_alias_alias on vuln_alias (alias);
create index vuln_alias_vuln on vuln_alias (vuln_id);

create table epss (
    code       text primary key check (code ~ '^CVE-[0-9]{4}-[0-9]{4,19}$'),
    score      double precision not null check (score between 0 and 1),
    percentile double precision not null check (percentile between 0 and 1),
    as_of      date not null
);
comment on table epss is
    'The EPSS score of a CVE (FIRST), keyed by the CVE id: scores come before the CVE is known here (ADR 0039)';
comment on column epss.as_of is 'The day of the file that gave this score; a row is written only when the score changed';

create table affected (
    id          bigint generated always as identity primary key,
    vuln_id     bigint not null references vulnerability on delete cascade,
    feed        text not null,
    doc_key     text not null,
    entry_no    int not null check (entry_no >= 1),
    ecosystem   text check (ecosystem ~ '^[a-z][a-z0-9.+-]{0,49}$'),
    namespace   text not null default '' check (length(namespace) <= 1000),
    name        text check (name <> '' and length(name) <= 1000),
    distro      text not null default '' check (length(distro) <= 100),
    scheme      text not null check (scheme in ('semver', 'maven', 'pep440', 'rpm', 'generic')),
    cpe_vendor  text check (length(cpe_vendor) <= 200),
    cpe_product text check (length(cpe_product) <= 200),
    status      text not null default 'affected' check (status in ('affected', 'not_affected')),
    foreign key (feed, doc_key) references feed_doc on delete cascade,
    check ((ecosystem is null) = (name is null)),
    check (name is not null or cpe_product is not null)
);
comment on table affected is
    'What one feed document says one vulnerability affects: a package (purl normal form) or a CPE product';
comment on column affected.entry_no is 'The place of the statement in its document (OSV: the entry of `affected`)';
create index affected_package on affected (ecosystem, namespace, name, distro) where name is not null;
create index affected_cpe on affected (cpe_vendor, cpe_product) where cpe_product is not null;
create index affected_doc on affected (feed, doc_key);
create index affected_vuln on affected (vuln_id);

create table affected_range (
    id             bigint generated always as identity primary key,
    affected_id    bigint not null references affected on delete cascade,
    scheme         text not null check (scheme in ('semver', 'maven', 'pep440', 'rpm', 'generic')),
    introduced     text check (introduced <> '' and length(introduced) <= 256),
    fixed          text check (fixed <> '' and length(fixed) <= 256),
    last_affected  text check (last_affected <> '' and length(last_affected) <= 256),
    introduced_key bytea,
    fixed_key      bytea,
    last_key       bytea,
    key_rev        smallint not null,
    readable       boolean not null,
    check (fixed is null or last_affected is null)
);
comment on table affected_range is
    'An interval of affected versions: from `introduced` (null: from the start) to before `fixed`, or up to and with '
    '`last_affected` (both null: no end). The keys are for the join, the texts for people';
comment on column affected_range.readable is
    'Every bound given has a key: false means the versions cannot be compared with it (matching says "to check")';
create index affected_range_affected on affected_range (affected_id);

-- The keys are always computed here, from the scheme of the range (as vuln.trg_package_version_key).
create function trg_range_keys() returns trigger
language plpgsql set search_path = vuln, public as $$
begin
    new.introduced_key := vuln.version_key(new.scheme, new.introduced);
    new.fixed_key := vuln.version_key(new.scheme, new.fixed);
    new.last_key := vuln.version_key(new.scheme, new.last_affected);
    new.key_rev := vuln.version_key_rev(new.scheme);
    new.readable := (new.introduced is null or new.introduced_key is not null)
                    and (new.fixed is null or new.fixed_key is not null)
                    and (new.last_affected is null or new.last_key is not null);
    return new;
end $$;

create trigger range_keys before insert or update on affected_range
for each row execute function trg_range_keys();

-- Computes again the keys of the ranges made by an older revision of a key function (as
-- vuln.refresh_version_keys). Gives the number of ranges changed.
create function refresh_range_keys() returns bigint
language sql set search_path = vuln, public as $$
    with stale as (
        update affected_range r set key_rev = r.key_rev
        where r.key_rev is distinct from vuln.version_key_rev(r.scheme)
        returning 1
    )
    select count(*) from stale
$$;

-- 2. Reading untrusted values -----------------------------------------------------------------------------------------
--
-- These helpers never raise an error: a value they cannot read gives null. They do not set a search_path (they are
-- called once per document or per entry) and name every object with its schema.

-- A time with its zone (RFC 3339, `2021-12-10T00:40:56Z`), null for anything else.
create function vuln.ts_or_null(p text) returns timestamptz
language sql stable strict parallel safe as $$
    select case when p ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt ][0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]{1,9})?)?([Zz]|[+-][0-9]{2}(:?[0-9]{2})?)$'
                     and pg_input_is_valid(p, 'timestamptz')
                then p::timestamptz end
$$;

-- A day (`2021-12-10`), null for anything else.
create function vuln.date_or_null(p text) returns date
language sql stable strict parallel safe as $$
    select case when p ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' and pg_input_is_valid(p, 'date') then p::date end
$$;

-- An id of a vulnerability or advisory (`CVE-2021-44228`, `GHSA-jfh8-c2jp-5v3q`); a CVE id in upper case. Null for a
-- text that is not one.
create function vuln.vuln_code(p text) returns text
language sql immutable strict parallel safe as $$
    select case when p ~* '^cve-[0-9]{4}-[0-9]{4,19}$' then upper(p collate "C")
                when p ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$' then p end
$$;

-- 3. OSV --------------------------------------------------------------------------------------------------------------

-- The head of an OSV document: its id, its modified time, whether its feed withdrew it, and the sha256 of its JSON
-- value. `problem` says in words why it cannot be loaded (then the other outputs may be null).
create function vuln.osv_head(
    d jsonb, out doc_key text, out modified timestamptz, out withdrawn boolean, out hash bytea, out problem text)
language plpgsql stable parallel safe as $$
begin
    if jsonb_typeof(d) is distinct from 'object' then
        problem := 'the document is not a JSON object';
        return;
    end if;
    doc_key := vuln.vuln_code(vuln.text_or_null(d -> 'id'));
    if doc_key is null then
        problem := 'the document has no id that can be read';
        return;
    end if;
    modified := vuln.ts_or_null(vuln.text_or_null(d -> 'modified'));
    if modified is null then
        problem := 'the document has no modified time that can be read';
        return;
    end if;
    withdrawn := vuln.ts_or_null(vuln.text_or_null(d -> 'withdrawn')) is not null;
    hash := sha256(convert_to(d::text, 'UTF8'));
end $$;

-- Every id of an OSV document that can be read: its id and its aliases (at most 50).
create function vuln.osv_ids(d jsonb) returns text[]
language sql immutable parallel safe as $$
    select coalesce(array_agg(distinct x.code) filter (where x.code is not null), '{}')
    from (select vuln.vuln_code(vuln.text_or_null(d -> 'id')) code
          union all
          select vuln.vuln_code(vuln.text_or_null(a.v))
          from jsonb_array_elements(vuln.array_or_empty(d -> 'aliases')) with ordinality a(v, o)
          where a.o <= 50) x
$$;

-- The vulnerabilities an OSV document speaks for: the CVE ids among its ids (at most 10, in order), else its own id.
create function vuln.osv_targets(d jsonb) returns text[]
language sql immutable parallel safe as $$
    select coalesce(
        (select array_agg(c order by c)
         from (select c from unnest(vuln.osv_ids(d)) c where c like 'CVE-%' order by c limit 10) t),
        (select array[c] from vuln.vuln_code(vuln.text_or_null(d -> 'id')) c where c is not null),
        '{}')
$$;

-- The summary of an OSV document (else the start of its details), at most 4,000 characters.
create function vuln.osv_summary(d jsonb) returns text
language sql immutable parallel safe as $$
    select left(coalesce(nullif(btrim(vuln.text_or_null(d -> 'summary')), ''),
                         nullif(btrim(vuln.text_or_null(d -> 'details')), '')), 4000)
$$;

-- The CVSS vector of an OSV document (CVSS_V3 first, else CVSS_V4), when it looks like one.
create function vuln.osv_vector(d jsonb) returns text
language sql immutable parallel safe as $$
    select s.v
    from (select vuln.text_or_null(x.e -> 'score') v, vuln.text_or_null(x.e -> 'type') t, x.o
          from jsonb_array_elements(vuln.array_or_empty(d -> 'severity')) with ordinality x(e, o)
          where x.o <= 20) s
    where s.t in ('CVSS_V3', 'CVSS_V4') and s.v ~ '^CVSS:[0-9.]+/[A-Za-z0-9:/.]+$' and length(s.v) <= 200
    order by s.t = 'CVSS_V3' desc, s.o
    limit 1
$$;

-- The severity an OSV document gives in words (`database_specific.severity` of GitHub advisories).
create function vuln.osv_severity(d jsonb) returns text
language sql immutable parallel safe as $$
    select case upper(vuln.text_or_null(d -> 'database_specific' -> 'severity') collate "C")
               when 'CRITICAL' then 'critical' when 'HIGH' then 'high' when 'MODERATE' then 'medium'
               when 'MEDIUM' then 'medium' when 'LOW' then 'low' end
$$;

-- The reference links of an OSV document: at most 20, http or https, at most 2,000 characters each.
create function vuln.osv_links(d jsonb) returns jsonb
language sql immutable parallel safe as $$
    select coalesce(jsonb_agg(jsonb_build_object('type', l.t, 'url', l.u) order by l.o), '[]')
    from (select x.o, left(vuln.text_or_null(x.e -> 'type'), 50) t, vuln.text_or_null(x.e -> 'url') u
          from jsonb_array_elements(vuln.array_or_empty(d -> 'references')) with ordinality x(e, o)
          where x.o <= 1000 and vuln.text_or_null(x.e -> 'url') ~ '^https?://[^ ]+$'
            and length(vuln.text_or_null(x.e -> 'url')) <= 2000
          order by x.o
          limit 20) l
$$;

-- The package of an entry of `affected` in an OSV document, in the normal form of vuln.parse_purl: from its `purl`,
-- else from its ecosystem and name (Maven `group:artifact`, PyPI, npm with its scope, Go, crates.io, NuGet,
-- RubyGems, Packagist, Hex, Pub). Every output is null for an ecosystem Cairn does not know (`Debian:12`).
create function vuln.osv_package(
    a jsonb, out ecosystem text, out namespace text, out name text, out distro text, out scheme text)
language plpgsql immutable parallel safe as $$
declare
    p    jsonb := case when jsonb_typeof(a) = 'object' then a -> 'package' end;
    eco  text;
    nm   text;
    purl text;
    segs text;
    x    record;
begin
    if jsonb_typeof(p) is distinct from 'object' then
        return;
    end if;
    eco := vuln.text_or_null(p -> 'ecosystem');
    nm := vuln.text_or_null(p -> 'name');
    purl := vuln.text_or_null(p -> 'purl');
    if (purl is null or (vuln.parse_purl(purl)).purl_base is null) and nm is not null and length(nm) <= 1000
       and nm !~ '[ \x01-\x1f\x7f]' then
        select string_agg(vuln.percent_encode(s.v), '/' order by s.o) into segs
        from unnest(string_to_array(nm, '/')) with ordinality s(v, o);
        purl := case eco
            when 'Maven' then case when nm ~ '^[^:/]+:[^:/]+$'
                                   then 'pkg:maven/' || vuln.percent_encode(split_part(nm, ':', 1)) || '/'
                                        || vuln.percent_encode(split_part(nm, ':', 2)) end
            when 'PyPI' then 'pkg:pypi/' || vuln.percent_encode(nm)
            when 'npm' then 'pkg:npm/' || segs
            when 'Go' then 'pkg:golang/' || segs
            when 'crates.io' then 'pkg:cargo/' || vuln.percent_encode(nm)
            when 'NuGet' then 'pkg:nuget/' || vuln.percent_encode(nm)
            when 'RubyGems' then 'pkg:gem/' || vuln.percent_encode(nm)
            when 'Packagist' then 'pkg:composer/' || segs
            when 'Hex' then 'pkg:hex/' || vuln.percent_encode(nm)
            when 'Pub' then 'pkg:pub/' || vuln.percent_encode(nm)
        end;
    end if;
    if purl is null then
        return;
    end if;
    select * into x from vuln.parse_purl(purl);
    ecosystem := x.ecosystem;
    namespace := x.namespace;
    name := x.name;
    distro := x.distro;
    scheme := x.scheme;
end $$;

-- The intervals of affected versions of an entry of `affected` in an OSV document. Ranges of type ECOSYSTEM use the
-- scheme of the package (p_scheme), ranges of type SEMVER the scheme `semver`; GIT ranges are left out. The events of
-- a range (at most 500, `introduced`, `fixed`, `last_affected`, `limit`) are read in version order when every one has
-- a key, else in the order given: an `introduced` opens an interval (`0`: from the start), the next `fixed` or
-- `last_affected` closes it; an interval still open at the end has no end. A `limit` (other than `*`) ends the range:
-- it closes an open interval as a `fixed` would, and the events after it are left out. An entry with no range of these
-- types gives one interval per version of its `versions` list (at most 10,000). Values longer than 256 characters
-- are left out. At most 200 ranges.
create function vuln.osv_ranges(a jsonb, p_scheme text)
returns table (scheme text, introduced text, fixed text, last_affected text)
language plpgsql immutable parallel safe as $$
#variable_conflict use_column
declare
    r       jsonb;
    s       text;
    ev      record;
    opened  boolean;
    lo      text;
    usable  int := 0;
    v       text;
begin
    if jsonb_typeof(a) is distinct from 'object' then
        return;
    end if;
    for r in select x.e from jsonb_array_elements(vuln.array_or_empty(a -> 'ranges')) with ordinality x(e, o)
             where x.o <= 200 order by x.o loop
        s := case vuln.text_or_null(case when jsonb_typeof(r) = 'object' then r -> 'type' end)
                 when 'ECOSYSTEM' then p_scheme when 'SEMVER' then 'semver' end;
        continue when s is null;
        usable := usable + 1;
        opened := false;
        lo := null;
        for ev in
            with e as (
                select x.o, kv.k, vuln.text_or_null(kv.j) val
                from jsonb_array_elements(vuln.array_or_empty(r -> 'events')) with ordinality x(e, o)
                cross join lateral (values (1, 'introduced', x.e -> 'introduced'), (2, 'fixed', x.e -> 'fixed'),
                                           (3, 'last_affected', x.e -> 'last_affected'),
                                           (4, 'limit', x.e -> 'limit')) kv(n, k, j)
                where x.o <= 500 and jsonb_typeof(x.e) = 'object' and kv.j is not null
            ), keyed as (
                select e.o, e.k, e.val,
                       case when e.k = 'introduced' and e.val = '0' then '\x'::bytea
                            else vuln.version_key(s, e.val) end vk
                from e
                where e.val is not null and e.val <> '' and length(e.val) <= 256
                  and not (e.k = 'limit' and e.val = '*')
            )
            select keyed.k, keyed.val
            from keyed
            order by case when bool_and(keyed.vk is not null) over () then keyed.vk end, keyed.o
        loop
            if ev.k = 'introduced' then
                if not opened then
                    opened := true;
                    lo := nullif(ev.val, '0');
                end if;
            elsif ev.k = 'limit' then
                if opened then
                    scheme := s;
                    introduced := lo;
                    fixed := ev.val;
                    last_affected := null;
                    return next;
                    opened := false;
                end if;
                exit;
            elsif opened then
                scheme := s;
                introduced := lo;
                fixed := case when ev.k = 'fixed' then ev.val end;
                last_affected := case when ev.k = 'last_affected' then ev.val end;
                return next;
                opened := false;
            end if;
        end loop;
        if opened then
            scheme := s;
            introduced := lo;
            fixed := null;
            last_affected := null;
            return next;
        end if;
    end loop;
    if usable = 0 then
        for v in select vuln.text_or_null(x.e)
                 from jsonb_array_elements(vuln.array_or_empty(a -> 'versions')) with ordinality x(e, o)
                 where x.o <= 10000 order by x.o loop
            if v is not null and v <> '' and length(v) <= 256 then
                scheme := p_scheme;
                introduced := v;
                fixed := null;
                last_affected := v;
                return next;
            end if;
        end loop;
    end if;
end $$;

-- 4. Imports ----------------------------------------------------------------------------------------------------------

-- Adds the counts of one batch to import p_import, and the first problems (at most 50 in all, each `{key, problem}`).
create function note_batch(p_import bigint, p_new int, p_changed int, p_same int, p_withdrawn int, p_bad jsonb)
returns void language sql set search_path = vuln, public as $$
    update feed_import i set
        docs_new = i.docs_new + p_new,
        docs_changed = i.docs_changed + p_changed,
        docs_unchanged = i.docs_unchanged + p_same,
        docs_withdrawn = i.docs_withdrawn + p_withdrawn,
        docs_failed = i.docs_failed + jsonb_array_length(p_bad),
        problems = i.problems
                   || coalesce((select jsonb_agg(jsonb_build_object('key', left(vuln.text_or_null(b.v -> 'key'), 200),
                                                                    'problem', left(vuln.text_or_null(b.v -> 'problem'),
                                                                                    300))
                                                 order by b.o)
                                from jsonb_array_elements(p_bad) with ordinality b(v, o)
                                where b.o <= 50 - jsonb_array_length(i.problems)), '[]'),
        heartbeat_at = now()
    where i.id = p_import
$$;

-- The running import p_import, locked for this batch. CMD01 when it is not running (it ended, or another import of the
-- feed took over after it stopped).
create function running_import(p_import bigint)
returns feed_import language plpgsql set search_path = vuln, public as $$
declare
    imp feed_import;
begin
    select * into imp from feed_import where id = p_import for update;
    if not found or imp.state <> 'running' then
        raise exception 'the import % is not running', p_import using errcode = 'CMD01';
    end if;
    return imp;
end $$;

-- Starts an import of feed p_feed for job p_job. Returns `{state}`: `running` (with `import_id`, `kind` and `path`),
-- `off` (the feed is off), `busy` (another import of the feed runs) or `unknown`. An import that stopped without an
-- end (its job is taken back after its worker stopped, or it gave no sign for 30 minutes) is closed as failed: this one
-- goes on from the next file it had not applied.
create function start_import(p_feed text, p_job bigint)
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    f       feed;
    running feed_import;
    new_id  bigint;
begin
    select * into f from feed where code = p_feed for update;
    if not found then
        return jsonb_build_object('state', 'unknown');
    end if;
    if not f.enabled then
        return jsonb_build_object('state', 'off');
    end if;
    select * into running from feed_import where feed = p_feed and state = 'running';
    if found then
        if running.job_id is not distinct from p_job or running.heartbeat_at < now() - interval '30 minutes' then
            update feed_import set state = 'failed', finished_at = now(),
                error = 'stopped before the end; the next import went on from the next file'
            where id = running.id;
        else
            return jsonb_build_object('state', 'busy', 'import_id', running.id);
        end if;
    end if;
    insert into feed_import (feed, job_id) values (p_feed, p_job) returning id into new_id;
    return jsonb_build_object('state', 'running', 'import_id', new_id, 'kind', f.kind, 'path', f.path);
end $$;

-- Notes the manifest of import p_import (its data date and its files, `[{path, sha256}]` in order) and returns the
-- files not applied yet, in the same order.
create function files_to_apply(p_import bigint, p_data_date timestamptz, p_files jsonb)
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    imp feed_import := running_import(p_import);
begin
    update feed_import set data_date = p_data_date, files_listed = jsonb_array_length(p_files), heartbeat_at = now()
    where id = p_import;
    return (select coalesce(jsonb_agg(jsonb_build_object('path', f.x ->> 'path', 'sha256', f.x ->> 'sha256')
                                      order by f.o), '[]')
            from jsonb_array_elements(p_files) with ordinality f(x, o)
            where not exists (select 1 from feed_file ff
                              where ff.feed = imp.feed and ff.path = f.x ->> 'path'
                                and ff.sha256 = f.x ->> 'sha256'));
end $$;

-- Notes that import p_import applied the file p_path (sha256 p_sha): no later import reads it again.
create function file_applied(p_import bigint, p_path text, p_sha text)
returns void language plpgsql set search_path = vuln, public as $$
declare
    imp feed_import := running_import(p_import);
begin
    insert into feed_file (feed, path, sha256, import_id) values (imp.feed, p_path, p_sha, p_import)
    on conflict do nothing;
    update feed_import set files_applied = files_applied + 1, heartbeat_at = now() where id = p_import;
end $$;

-- The JSON of an import, as the API gives it.
create function import_json(i feed_import)
returns jsonb language sql stable set search_path = vuln, public as $$
    select jsonb_build_object(
        'id', i.id, 'feed', i.feed, 'state', i.state, 'job_id', i.job_id, 'started_at', i.started_at,
        'finished_at', i.finished_at, 'data_date', i.data_date, 'files_listed', i.files_listed,
        'files_applied', i.files_applied, 'new', i.docs_new, 'changed', i.docs_changed,
        'unchanged', i.docs_unchanged, 'withdrawn', i.docs_withdrawn, 'failed', i.docs_failed,
        'problems', i.problems, 'error', i.error)
$$;

-- Ends import p_import: `done`, or `failed` with the message p_error. A feed whose import is done has a new last
-- success and the data date of the import. Returns the import (import_json), null when it was not running.
create function finish_import(p_import bigint, p_error text)
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    imp feed_import;
begin
    update feed_import set state = case when p_error is null then 'done' else 'failed' end, finished_at = now(),
        heartbeat_at = now(), error = left(p_error, 2000)
    where id = p_import and state = 'running'
    returning * into imp;
    if not found then
        return null;
    end if;
    if p_error is null then
        update feed set last_success_at = imp.finished_at, data_date = coalesce(imp.data_date, data_date),
            stale_since = null
        where code = imp.feed;
    end if;
    return import_json(imp);
end $$;

-- The daily check (job `vuln.check_feeds`): a feed that is on and has had no successful import for p_hours hours is
-- noted as stale (since now, kept while it stays stale); a feed that imported again, or is off, is no longer stale.
-- Only a note for people: nothing else changes. Returns `{stale, feeds}`.
create function check_feeds(p_hours int)
returns jsonb language plpgsql set search_path = vuln, public as $$
begin
    update feed set stale_since = now()
    where enabled and stale_since is null
      and (last_success_at is null or last_success_at < now() - make_interval(hours => p_hours));
    update feed set stale_since = null
    where stale_since is not null and (not enabled or last_success_at >= now() - make_interval(hours => p_hours));
    return (select jsonb_build_object('stale', count(*), 'feeds', coalesce(jsonb_agg(code order by code), '[]'))
            from feed where stale_since is not null);
end $$;

-- 5. Loaders ----------------------------------------------------------------------------------------------------------

-- Loads a batch of OSV documents (a JSON array, at most a few thousand) for import p_import, as one statement:
-- - a document that cannot be read (not an object, no id, no modified time) is counted as failed and noted;
-- - the same id twice in the batch: the last one counts;
-- - a document with the same hash as before, or older than the one loaded, is unchanged and writes nothing;
-- - else its vulnerabilities (vuln.osv_targets) get the summary, dates, severity, CVSS vector and links of the
--   document (unless another kind of feed wrote them: NVD, later), its aliases and its statements (`affected`, with
--   the intervals of vuln.osv_ranges) are replaced;
-- - a withdrawn document loses its aliases and statements; a vulnerability that only withdrawn documents name is
--   marked withdrawn (and no longer when a document names it again).
-- Fields Cairn does not read are ignored. Returns the counts `{new, changed, unchanged, withdrawn, failed}`.
create function load_osv(p_import bigint, p_docs jsonb)
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    imp         feed_import := running_import(p_import);
    v_todo      jsonb;
    v_bad       jsonb;
    v_old       bigint[];
    n_same      int;
    n_new       int;
    n_changed   int;
    n_withdrawn int;
begin
    if jsonb_typeof(p_docs) is distinct from 'array' then
        raise exception 'a batch of documents is a JSON array' using errcode = 'CMD01';
    end if;

    -- 1. The head of each document, and what changed.
    with h as (
        select o.ord, o.d, x.doc_key, x.modified, x.withdrawn, x.hash, x.problem
        from jsonb_array_elements(p_docs) with ordinality o(d, ord)
        cross join lateral vuln.osv_head(o.d) x
    ), good as (
        select distinct on (h.doc_key) h.* from h where h.problem is null order by h.doc_key, h.ord desc
    ), cls as (
        select g.*, f.doc_key is null as is_new, coalesce(f.withdrawn, false) as was_withdrawn,
               coalesce(f.hash = g.hash or f.modified > g.modified, false) as same
        from good g
        left join feed_doc f on f.feed = imp.feed and f.doc_key = g.doc_key
    )
    select (select coalesce(jsonb_agg(jsonb_build_object('key', h.doc_key, 'problem', h.problem) order by h.ord), '[]')
            from h where h.problem is not null),
           (select coalesce(jsonb_agg(jsonb_build_object(
                       'doc_key', c.doc_key, 'doc', c.d, 'modified', c.modified, 'withdrawn', c.withdrawn,
                       'hash', encode(c.hash, 'hex'), 'is_new', c.is_new, 'was_withdrawn', c.was_withdrawn)), '[]')
            from cls c where not c.same),
           (select count(*) from cls where cls.same)
    into v_bad, v_todo, n_same;

    if jsonb_array_length(v_todo) > 0 then
        -- 2. The vulnerabilities these documents named before.
        select coalesce(array_agg(distinct u.id), '{}') into v_old
        from jsonb_to_recordset(v_todo) t(doc_key text)
        join feed_doc f on f.feed = imp.feed and f.doc_key = t.doc_key
        cross join lateral unnest(f.vuln_ids) u(id);

        -- 3. The vulnerabilities live documents name. The record fields are written when no other kind of feed wrote
        -- them; a field the document does not give keeps its value.
        insert into vulnerability as v (code, summary, published, modified, cvss_vector, severity, links, record_feed)
        select distinct on (c.code) c.code, vuln.osv_summary(t.doc),
               vuln.ts_or_null(vuln.text_or_null(t.doc -> 'published')), t.modified, vuln.osv_vector(t.doc),
               vuln.osv_severity(t.doc), vuln.osv_links(t.doc), imp.feed
        from jsonb_to_recordset(v_todo) t(doc_key text, doc jsonb, modified timestamptz, withdrawn boolean)
        cross join lateral unnest(vuln.osv_targets(t.doc)) c(code)
        where not t.withdrawn
        order by c.code, t.modified desc, t.doc_key
        on conflict (code) do update set
            summary = coalesce(excluded.summary, v.summary),
            published = coalesce(excluded.published, v.published),
            modified = excluded.modified,
            cvss_vector = coalesce(excluded.cvss_vector, v.cvss_vector),
            severity = coalesce(excluded.severity, v.severity),
            links = case when excluded.links = '[]' then v.links else excluded.links end,
            record_feed = excluded.record_feed
        where (v.record_feed is null or v.record_feed in (select k.code from feed k where k.kind = 'osv'))
          and (v.summary, v.published, v.modified, v.cvss_vector, v.severity, v.links, v.record_feed)
              is distinct from (coalesce(excluded.summary, v.summary), coalesce(excluded.published, v.published),
                                excluded.modified, coalesce(excluded.cvss_vector, v.cvss_vector),
                                coalesce(excluded.severity, v.severity),
                                case when excluded.links = '[]' then v.links else excluded.links end,
                                excluded.record_feed);

        -- 4. The documents. A withdrawn one keeps the vulnerabilities it named, so that they can be marked.
        insert into feed_doc as f (feed, doc_key, modified, hash, withdrawn, vuln_ids, import_id, seen_at)
        select imp.feed, t.doc_key, t.modified, decode(t.hash, 'hex'), t.withdrawn,
               array(select distinct u.id
                     from unnest(case when t.withdrawn then coalesce(o.vuln_ids, '{}') else '{}' end
                                 || coalesce((select array_agg(v.id) from vulnerability v
                                              where v.code = any (vuln.osv_targets(t.doc))), '{}')) u(id)
                     order by u.id),
               p_import, now()
        from jsonb_to_recordset(v_todo) t(doc_key text, doc jsonb, modified timestamptz, withdrawn boolean, hash text)
        left join feed_doc o on o.feed = imp.feed and o.doc_key = t.doc_key
        on conflict (feed, doc_key) do update set
            modified = excluded.modified, hash = excluded.hash, withdrawn = excluded.withdrawn,
            vuln_ids = excluded.vuln_ids, import_id = excluded.import_id, seen_at = excluded.seen_at;

        -- 5. The aliases and statements of these documents are replaced.
        delete from affected a
        using jsonb_to_recordset(v_todo) t(doc_key text)
        where a.feed = imp.feed and a.doc_key = t.doc_key;
        delete from vuln_alias a
        using jsonb_to_recordset(v_todo) t(doc_key text)
        where a.feed = imp.feed and a.doc_key = t.doc_key;

        insert into vuln_alias (alias, vuln_id, feed, doc_key)
        select distinct i.alias, v.id, imp.feed, t.doc_key
        from jsonb_to_recordset(v_todo) t(doc_key text, doc jsonb, withdrawn boolean)
        cross join lateral unnest(vuln.osv_ids(t.doc)) i(alias)
        join vulnerability v on v.code = any (vuln.osv_targets(t.doc))
        where not t.withdrawn and i.alias <> v.code;

        with ins as (
            insert into affected (vuln_id, feed, doc_key, entry_no, ecosystem, namespace, name, distro, scheme)
            select v.id, imp.feed, t.doc_key, e.ord::int, p.ecosystem, p.namespace, p.name, p.distro, p.scheme
            from jsonb_to_recordset(v_todo) t(doc_key text, doc jsonb, withdrawn boolean)
            join vulnerability v on v.code = any (vuln.osv_targets(t.doc))
            cross join lateral jsonb_array_elements(vuln.array_or_empty(t.doc -> 'affected')) with ordinality e(a, ord)
            cross join lateral vuln.osv_package(e.a) p
            where not t.withdrawn and e.ord <= 1000 and p.name is not null
            returning affected.id, affected.doc_key, affected.entry_no, affected.scheme
        )
        insert into affected_range (affected_id, scheme, introduced, fixed, last_affected, key_rev, readable)
        select i.id, r.scheme, r.introduced, r.fixed, r.last_affected, 0, false
        from ins i
        join jsonb_to_recordset(v_todo) t(doc_key text, doc jsonb) on t.doc_key = i.doc_key
        cross join lateral vuln.osv_ranges(t.doc -> 'affected' -> (i.entry_no - 1), i.scheme) r;

        -- 6. Withdrawn: named by withdrawn documents only.
        update vulnerability v set withdrawn = w.flag
        from (select u.id,
                     exists (select 1 from feed_doc f where f.vuln_ids @> array[u.id] and f.withdrawn)
                     and not exists (select 1 from feed_doc f where f.vuln_ids @> array[u.id] and not f.withdrawn) flag
              from (select unnest(v_old) id
                    union
                    select unnest(f.vuln_ids)
                    from feed_doc f
                    join jsonb_to_recordset(v_todo) t(doc_key text) on f.feed = imp.feed and f.doc_key = t.doc_key) u
             ) w
        where v.id = w.id and v.withdrawn is distinct from w.flag;
    end if;

    select count(*) filter (where t.withdrawn and not t.was_withdrawn),
           count(*) filter (where t.is_new and not t.withdrawn),
           count(*) filter (where not t.is_new and not (t.withdrawn and not t.was_withdrawn))
    into n_withdrawn, n_new, n_changed
    from jsonb_to_recordset(v_todo) t(is_new boolean, withdrawn boolean, was_withdrawn boolean);

    perform note_batch(p_import, n_new, n_changed, n_same, n_withdrawn, v_bad);
    return jsonb_build_object('new', n_new, 'changed', n_changed, 'unchanged', n_same, 'withdrawn', n_withdrawn,
                              'failed', jsonb_array_length(v_bad));
end $$;

-- Loads the CISA KEV file (its JSON value, `{"vulnerabilities": [...]}`, at most 100,000 entries) for import p_import,
-- as one statement. An entry needs a CVE id (`cveID`) and the day it was added (`dateAdded`); else it is counted as
-- failed and noted. Each CVE gets its KEV dates (`dateAdded`, `dueDate`) and whether it is known to be used by
-- ransomware (`knownRansomwareCampaignUse`: `Known` or `Unknown`); a CVE Cairn did not know is added, with the short
-- description of the entry as its summary. An entry with the same hash as before writes nothing. A CVE that left the
-- list loses its KEV dates (counted as withdrawn); only when the file has at least one entry that can be read.
-- Returns the counts.
create function load_kev(p_import bigint, p_doc jsonb)
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    imp       feed_import := running_import(p_import);
    v_good    jsonb;
    v_bad     jsonb;
    n_same    int;
    n_new     int;
    n_changed int;
    n_gone    int := 0;
begin
    if jsonb_typeof(p_doc) is distinct from 'object' or jsonb_typeof(p_doc -> 'vulnerabilities') is distinct from 'array'
    then
        perform note_batch(p_import, 0, 0, 0, 0, jsonb_build_array(jsonb_build_object(
            'key', null, 'problem', 'the file is not a list of known exploited vulnerabilities')));
        return jsonb_build_object('new', 0, 'changed', 0, 'unchanged', 0, 'withdrawn', 0, 'failed', 1);
    end if;

    with e as (
        select o.ord, o.e,
               case when jsonb_typeof(o.e) = 'object' then vuln.vuln_code(vuln.text_or_null(o.e -> 'cveID')) end code,
               case when jsonb_typeof(o.e) = 'object' then vuln.date_or_null(vuln.text_or_null(o.e -> 'dateAdded')) end
                   added
        from jsonb_array_elements(p_doc -> 'vulnerabilities') with ordinality o(e, ord)
        where o.ord <= 100000
    ), chk as (
        select e.*,
               case when jsonb_typeof(e.e) is distinct from 'object' then 'the entry is not a JSON object'
                    when e.code is null or e.code not like 'CVE-%' then 'the entry has no CVE id that can be read'
                    when e.added is null then 'the entry has no date added that can be read' end problem
        from e
    ), good as (
        select distinct on (c.code) c.code, c.added,
               vuln.date_or_null(vuln.text_or_null(c.e -> 'dueDate')) due,
               case vuln.text_or_null(c.e -> 'knownRansomwareCampaignUse') when 'Known' then true
                                                                           when 'Unknown' then false end ransomware,
               left(coalesce(nullif(btrim(vuln.text_or_null(c.e -> 'shortDescription')), ''),
                             nullif(btrim(vuln.text_or_null(c.e -> 'vulnerabilityName')), '')), 4000) summary,
               encode(sha256(convert_to(c.e::text, 'UTF8')), 'hex') hash
        from chk c
        where c.problem is null
        order by c.code, c.ord desc
    )
    select (select coalesce(jsonb_agg(jsonb_build_object('key', coalesce(c.code, 'entry ' || c.ord),
                                                         'problem', c.problem) order by c.ord), '[]')
            from chk c where c.problem is not null),
           (select coalesce(jsonb_agg(to_jsonb(g)), '[]') from good g)
    into v_bad, v_good;

    select count(*) filter (where f.doc_key is null),
           count(*) filter (where f.doc_key is not null and f.hash <> decode(g.hash, 'hex')),
           count(*) filter (where f.hash = decode(g.hash, 'hex'))
    into n_new, n_changed, n_same
    from jsonb_to_recordset(v_good) g(code text, hash text)
    left join feed_doc f on f.feed = imp.feed and f.doc_key = g.code;

    insert into vulnerability as v (code, summary, kev_added, kev_due, kev_ransomware)
    select g.code, g.summary, g.added, g.due, g.ransomware
    from jsonb_to_recordset(v_good) g(code text, summary text, added date, due date, ransomware boolean)
    on conflict (code) do update set
        kev_added = excluded.kev_added, kev_due = excluded.kev_due, kev_ransomware = excluded.kev_ransomware,
        summary = coalesce(v.summary, excluded.summary)
    where (v.kev_added, v.kev_due, v.kev_ransomware) is distinct from
              (excluded.kev_added, excluded.kev_due, excluded.kev_ransomware)
       or (v.summary is null and excluded.summary is not null);

    insert into feed_doc as f (feed, doc_key, hash, vuln_ids, import_id)
    select imp.feed, g.code, decode(g.hash, 'hex'), array[v.id], p_import
    from jsonb_to_recordset(v_good) g(code text, hash text)
    join vulnerability v on v.code = g.code
    on conflict (feed, doc_key) do update set
        hash = excluded.hash, vuln_ids = excluded.vuln_ids, import_id = excluded.import_id, seen_at = now()
    where f.hash <> excluded.hash or f.vuln_ids <> excluded.vuln_ids;

    -- CVEs that left the list (a KEV entry is only removed by the next file, never "withdrawn" as an advisory).
    if jsonb_array_length(v_good) > 0 then
        with gone as (
            delete from feed_doc f
            where f.feed = imp.feed
              and not exists (select 1 from jsonb_to_recordset(v_good) g(code text) where g.code = f.doc_key)
            returning f.vuln_ids
        ), cleared as (
            update vulnerability v set kev_added = null, kev_due = null, kev_ransomware = null
            from gone
            where v.id = any (gone.vuln_ids) and v.kev_added is not null
              and not exists (select 1 from jsonb_to_recordset(v_good) g(code text) where g.code = v.code)
            returning 1
        )
        select count(*) into n_gone from gone;
    end if;

    perform note_batch(p_import, n_new, n_changed, n_same, n_gone, v_bad);
    return jsonb_build_object('new', n_new, 'changed', n_changed, 'unchanged', n_same, 'withdrawn', n_gone,
                              'failed', jsonb_array_length(v_bad));
end $$;

-- Loads a batch of EPSS scores for import p_import: the CVE ids, scores and percentiles of the rows of one file (read
-- by Python from the CSV file), of the day p_as_of. A row needs a CVE id and a score and a percentile from 0 to 1;
-- else it is counted as failed and noted. A score is written only when it changed (and never by an older file than
-- the one that wrote it). Returns the counts: `new` and `changed` scores, `unchanged`.
create function load_epss(p_import bigint, p_as_of date, p_codes text[], p_scores double precision[],
                          p_percentiles double precision[])
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    imp       feed_import := running_import(p_import);
    v_bad     jsonb;
    n_good    int;
    n_new     int;
    n_changed int;
begin
    if p_as_of is null then
        raise exception 'the day of the EPSS scores is missing' using errcode = 'CMD01';
    end if;
    with r as (
        select u.ord, vuln.vuln_code(u.code) code, u.score, u.pct
        from unnest(p_codes, p_scores, p_percentiles) with ordinality u(code, score, pct, ord)
    ), chk as (
        select r.*,
               case when r.code is null or r.code not like 'CVE-%' then 'the row has no CVE id that can be read'
                    when r.score is null or not (r.score between 0 and 1) then 'the score is not a number from 0 to 1'
                    when r.pct is null or not (r.pct between 0 and 1) then 'the percentile is not a number from 0 to 1'
               end problem
        from r
    ), good as (
        select distinct on (c.code) c.code, c.score, c.pct from chk c where c.problem is null order by c.code, c.ord desc
    ), up as (
        insert into epss as x (code, score, percentile, as_of)
        select g.code, g.score, g.pct, p_as_of from good g
        on conflict (code) do update set score = excluded.score, percentile = excluded.percentile, as_of = excluded.as_of
        where (x.score, x.percentile) is distinct from (excluded.score, excluded.percentile)
          and x.as_of <= excluded.as_of
        returning (x.xmax = 0) as inserted
    )
    select (select coalesce(jsonb_agg(jsonb_build_object('key', coalesce(c.code, 'row ' || c.ord), 'problem', c.problem)
                                      order by c.ord), '[]')
            from chk c where c.problem is not null),
           (select count(*) from good),
           (select count(*) from up where up.inserted),
           (select count(*) from up where not up.inserted)
    into v_bad, n_good, n_new, n_changed;

    perform note_batch(p_import, n_new, n_changed, n_good - n_new - n_changed, 0, v_bad);
    return jsonb_build_object('new', n_new, 'changed', n_changed, 'unchanged', n_good - n_new - n_changed,
                              'withdrawn', 0, 'failed', jsonb_array_length(v_bad));
end $$;

-- 6. Reads and the administrator's switch -------------------------------------------------------------------------

-- The JSON of a feed, as the API gives it: with its last import and the number of its documents (EPSS: of its scores).
create function feed_json(f feed)
returns jsonb language sql stable set search_path = vuln, public as $$
    select jsonb_build_object(
        'code', f.code, 'label', f.label, 'kind', f.kind, 'path', f.path, 'enabled', f.enabled,
        'last_success_at', f.last_success_at, 'data_date', f.data_date, 'stale_since', f.stale_since,
        'updated_by', f.updated_by, 'updated_at', f.updated_at,
        'documents', case when f.kind = 'epss' then (select count(*) from epss)
                          else (select count(*) from feed_doc d where d.feed = f.code and not d.withdrawn) end,
        'last_import', (select import_json(i) from feed_import i where i.feed = f.code order by i.id desc limit 1))
$$;

-- Every feed, in the order of the page.
create function feeds_json()
returns jsonb language sql stable set search_path = vuln, public as $$
    select coalesce(jsonb_agg(feed_json(f) order by f.sort_order, f.code), '[]') from feed f
$$;

-- The imports, newest first: of every feed, or of feed p_feed.
create function imports_json(p_feed text, p_limit int)
returns jsonb language sql stable set search_path = vuln, public as $$
    select coalesce(jsonb_agg(import_json(i) order by i.id desc), '[]')
    from (select x.id from feed_import x where p_feed is null or x.feed = p_feed order by x.id desc limit p_limit) s
    join feed_import i on i.id = s.id
$$;

-- Raise CMD03 (403) unless the caller is an administrator. Callers without roles (sign-in off, the worker, migrations)
-- are trusted, as for the sources (recon.check_admin).
create function check_admin()
returns void language plpgsql stable set search_path = vuln, public as $$
declare
    roles text[] := rights.current_roles();
begin
    if roles is not null and not 'admin' = any (roles) then
        raise exception 'only an administrator can turn a feed on or off' using errcode = 'CMD03';
    end if;
end $$;

-- Turns feed p_code on or off (administrators only). Nothing changes when it already is. Returns the feed (feed_json),
-- null when there is no such feed.
create function set_feed(p_code text, p_enabled boolean)
returns jsonb language plpgsql set search_path = vuln, public as $$
begin
    perform check_admin();
    update feed set enabled = p_enabled, updated_by = current_actor(), updated_at = now(),
        stale_since = case when p_enabled then stale_since end
    where code = p_code and enabled is distinct from p_enabled;
    return (select feed_json(f) from feed f where f.code = p_code);
end $$;

-- 7. Jobs -------------------------------------------------------------------------------------------------------------

insert into jobs.job_schedule (name, kind, description, payload, cron)
values ('vuln_feed_import', 'vuln.feed_import',
        'Import the vulnerability feeds that are on from the mirror (only the files not applied yet)', '{}',
        '20 */2 * * *'),
       ('vuln_check_feeds', 'vuln.check_feeds',
        'Note the vulnerability feeds with no successful import for 48 hours', '{"hours": 48}', '40 6 * * *');

-- 8. Who reads --------------------------------------------------------------------------------------------------------

-- Public knowledge, the same for every organization: every role reads it (as catalog.product_model). Only the worker
-- and an administrator (both the owner role) write.
alter table feed enable row level security;
alter table feed_import enable row level security;
alter table feed_file enable row level security;
alter table feed_doc enable row level security;
alter table vulnerability enable row level security;
alter table vuln_alias enable row level security;
alter table epss enable row level security;
alter table affected enable row level security;
alter table affected_range enable row level security;

grant select on feed, feed_import, feed_file, feed_doc, vulnerability, vuln_alias, epss, affected, affected_range
    to cairn_scoped;
create policy feed_read on feed for select to cairn_scoped using (true);
create policy feed_import_read on feed_import for select to cairn_scoped using (true);
create policy feed_file_read on feed_file for select to cairn_scoped using (true);
create policy feed_doc_read on feed_doc for select to cairn_scoped using (true);
create policy vulnerability_read on vulnerability for select to cairn_scoped using (true);
create policy vuln_alias_read on vuln_alias for select to cairn_scoped using (true);
create policy epss_read on epss for select to cairn_scoped using (true);
create policy affected_read on affected for select to cairn_scoped using (true);
create policy affected_range_read on affected_range for select to cairn_scoped using (true);
