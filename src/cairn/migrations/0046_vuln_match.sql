-- Software inventory and CVEs, step 4: matching and exposures (roadmap 5.3, part 1, ADR 0042), in the schema `vuln`.
--
-- - `vuln.version_match`: which versions of the estate the feeds name, per feed: `affected`, `to_check` (the version
--   or a range cannot be compared: never "safe") or `not_affected` (a vendor statement), with the statement that
--   decided and the first fixed version. Global, like the packages: it names no item and no organization.
-- - `vuln.exposure`: one row per period in which an item has a vulnerability (open, then closed with a reason). At most
--   one open row per item and vulnerability (a partial unique index). The reasons (which package, version, list and
--   feed) are not stored again: they are read with a join of `list_ci`, `software_item` and `version_match`.
-- - `vuln.exposure_daily`: one row per day, organization, severity and KEV flag (job `vuln.snapshot`).
-- - `vuln.dirty`: what changed since the last match (a package, an item or a list). Triggers fill it: new versions,
--   statements of feeds added or removed, lists and their items changed. `vuln.match_queue` (one row) says that a job
--   `vuln.match` is queued, so at most one waits at a time.
-- - `vuln.run_match(full)`: the matcher (job `vuln.match`, as the owner): matches the versions of the dirty packages,
--   then opens and closes the exposures of the items touched. With `full`, everything again (the weekly check: its
--   counts should be zero). `vuln.snapshot(day)`: the daily counts.
-- - `vuln.cvss3_base_score(vector)`: the CVSS 3.0 and 3.1 base score of a vector, exact per the FIRST specification
--   (including its Roundup function). `vuln.load_osv` now stores it. CVSS 4.0 vectors keep no score.
-- - Read function for `GET /cis/{ci_id}/vulnerabilities`, with the exposures of what the item depends on.
--
-- Replaces (each from its latest definition): vuln.load_osv of migration 0044 (it stores the CVSS score, and the
-- severity from the score when the advisory gives no word); the policies software_list_scoped, software_item_scoped
-- and list_ci_scoped of migration 0043 (split into a read policy and write policies: a scoped caller writes only the
-- lists of its own organizations, or of an item it may write now).
--
-- Who reads (ADR 0017, docs/data-access.md rule 13): `version_match` is global (every role reads it, as the package
-- versions). `exposure` and `exposure_daily` are data of an organization: row level security with a policy for
-- `cairn_scoped` on `rights.read_orgs()`; readers join `cmdb.ci` as the caller. Only the worker (the owner) writes
-- them. `dirty` and `match_queue` hold no data of an organization; a scoped caller only adds to `dirty` and turns the
-- flag on (through the triggers of the lists it writes), and may add a job `vuln.match` with an empty payload.
-- No function here is SECURITY DEFINER. No new extension.
--
-- Undo: drop the functions of this migration (vuln.cvss_*, vuln.request_match, vuln.trg_dirty_*, vuln.match_versions,
-- vuln.update_exposures, vuln.run_match, vuln.snapshot, vuln.exposure_json, vuln.ci_vulnerabilities_json) and their
-- triggers; drop the tables vuln.exposure_daily, vuln.exposure, vuln.version_match, vuln.dirty and vuln.match_queue;
-- delete the schedules vuln_match_sweep, vuln_match_full and vuln_snapshot; drop the policy job_scoped_insert_match
-- of jobs.job; create load_osv again from migration 0044 and the three policies from migration 0043 (dropping the
-- split ones). The CVSS scores written here can stay (or `update vuln.vulnerability set cvss_score = null`).

set local search_path = vuln, public;

-- 1. CVSS 3.x base score ----------------------------------------------------------------------------------------------
--
-- The base score of the CVSS 3.0 and 3.1 specifications of FIRST (section 7.1 of each), computed in double precision
-- in the order of the reference calculator, so the scores are the ones FIRST publishes. They never raise an error: a
-- vector they cannot read gives null.

-- Roundup of CVSS 3.1 (Appendix A): the smallest number with one decimal that is equal to or higher than the input,
-- taken on a whole number first, so that floating point noise (4.000000000000001) does not add 0.1.
create function vuln.cvss31_roundup(p double precision) returns double precision
language sql immutable strict parallel safe as $$
    select case when x.i % 10000 = 0 then x.i / 100000.0::float8 else (x.i / 10000 + 1) / 10.0::float8 end
    from (select floor(p * 100000 + 0.5)::bigint as i) x
$$;

-- Roundup of CVSS 3.0 (section 7.4): the smallest number with one decimal that is equal to or higher than the input.
create function vuln.cvss30_roundup(p double precision) returns double precision
language sql immutable strict parallel safe as $$
    select ceil(p * 10) / 10.0::float8
$$;

-- The base score of a CVSS 3.0 or 3.1 vector (`CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H` gives 10.0). Every base
-- metric must be there once, with a value of the specification; temporal and environmental metrics may follow (each
-- once) and do not change the base score. Null for anything else: another version (CVSS 4.0, whose score is not
-- computed here), a metric twice, an unknown metric or value.
create function vuln.cvss3_base_score(p_vector text) returns numeric
language plpgsql immutable strict parallel safe as $$
declare
    ver    text;
    part   text;
    k      text;
    seen   text[] := '{}';
    m_av   text; m_ac text; m_pr text; m_ui text; m_s text; m_c text; m_i text; m_a text;
    av     double precision;
    ac     double precision;
    pr     double precision;
    ui     double precision;
    c      double precision;
    i      double precision;
    a      double precision;
    iss    double precision;
    impact double precision;
    expl   double precision;
    score  double precision;
begin
    if length(p_vector) > 200 or p_vector !~ '^CVSS:3\.[01](/[A-Z]{1,3}:[A-Z])+$' then
        return null;
    end if;
    ver := substr(p_vector, 6, 3);
    foreach part in array string_to_array(substr(p_vector, 10), '/') loop
        k := split_part(part, ':', 1);
        if k = any (seen) or k not in ('AV', 'AC', 'PR', 'UI', 'S', 'C', 'I', 'A', 'E', 'RL', 'RC', 'CR', 'IR', 'AR',
                                       'MAV', 'MAC', 'MPR', 'MUI', 'MS', 'MC', 'MI', 'MA') then
            return null;
        end if;
        seen := seen || k;
        case k
            when 'AV' then m_av := split_part(part, ':', 2);
            when 'AC' then m_ac := split_part(part, ':', 2);
            when 'PR' then m_pr := split_part(part, ':', 2);
            when 'UI' then m_ui := split_part(part, ':', 2);
            when 'S' then m_s := split_part(part, ':', 2);
            when 'C' then m_c := split_part(part, ':', 2);
            when 'I' then m_i := split_part(part, ':', 2);
            when 'A' then m_a := split_part(part, ':', 2);
            else null;
        end case;
    end loop;
    av := case m_av when 'N' then 0.85 when 'A' then 0.62 when 'L' then 0.55 when 'P' then 0.2 end;
    ac := case m_ac when 'L' then 0.77 when 'H' then 0.44 end;
    pr := case m_pr when 'N' then 0.85
                    when 'L' then case m_s when 'C' then 0.68 when 'U' then 0.62 end
                    when 'H' then case m_s when 'C' then 0.5 when 'U' then 0.27 end end;
    ui := case m_ui when 'N' then 0.85 when 'R' then 0.62 end;
    c := case m_c when 'H' then 0.56 when 'L' then 0.22 when 'N' then 0 end;
    i := case m_i when 'H' then 0.56 when 'L' then 0.22 when 'N' then 0 end;
    a := case m_a when 'H' then 0.56 when 'L' then 0.22 when 'N' then 0 end;
    if av is null or ac is null or pr is null or ui is null or c is null or i is null or a is null then
        return null;
    end if;
    iss := 1 - ((1 - c) * (1 - i) * (1 - a));
    if m_s = 'U' then
        impact := 6.42 * iss;
    else
        impact := 7.52 * (iss - 0.029) - 3.25 * power(iss - 0.02, 15);
    end if;
    expl := 8.22 * av * ac * pr * ui;
    if impact <= 0 then
        score := 0;
    elsif m_s = 'U' then
        score := least(impact + expl, 10);
    else
        score := least(1.08 * (impact + expl), 10);
    end if;
    score := case ver when '3.1' then vuln.cvss31_roundup(score) else vuln.cvss30_roundup(score) end;
    return round(score::numeric, 1);
end $$;

-- The qualitative rating of a CVSS score (section 5 of the specification): none, low, medium, high, critical.
create function vuln.cvss_severity(p_score numeric) returns text
language sql immutable strict parallel safe as $$
    select case when p_score = 0 then 'none' when p_score < 4 then 'low' when p_score < 7 then 'medium'
                when p_score < 9 then 'high' when p_score <= 10 then 'critical' end
$$;

-- 2. OSV: the CVSS score --------------------------------------------------------------------------------------------

-- Replaces vuln.load_osv of migration 0044: a vulnerability gets the base score of its CVSS 3.x vector
-- (vuln.cvss3_base_score; null for a CVSS 4.0 vector), and, when the advisory gives no severity in words, the rating of
-- that score. The score always follows the vector that is kept. Otherwise the same.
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
create or replace function load_osv(p_import bigint, p_docs jsonb)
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
        -- them; a field the document does not give keeps its value. The CVSS score is the base score of the vector
        -- kept; the severity in words of the advisory, else the rating of that score.
        insert into vulnerability as v (code, summary, published, modified, cvss_vector, cvss_score, severity, links,
                                        record_feed)
        select distinct on (c.code) c.code, vuln.osv_summary(t.doc),
               vuln.ts_or_null(vuln.text_or_null(t.doc -> 'published')), t.modified, s.vector, s.score,
               coalesce(vuln.osv_severity(t.doc), vuln.cvss_severity(s.score)), vuln.osv_links(t.doc), imp.feed
        from jsonb_to_recordset(v_todo) t(doc_key text, doc jsonb, modified timestamptz, withdrawn boolean)
        cross join lateral (select vuln.osv_vector(t.doc) as vector,
                                   vuln.cvss3_base_score(vuln.osv_vector(t.doc)) as score) s
        cross join lateral unnest(vuln.osv_targets(t.doc)) c(code)
        where not t.withdrawn
        order by c.code, t.modified desc, t.doc_key
        on conflict (code) do update set
            summary = coalesce(excluded.summary, v.summary),
            published = coalesce(excluded.published, v.published),
            modified = excluded.modified,
            cvss_vector = coalesce(excluded.cvss_vector, v.cvss_vector),
            cvss_score = vuln.cvss3_base_score(coalesce(excluded.cvss_vector, v.cvss_vector)),
            severity = coalesce(excluded.severity, v.severity),
            links = case when excluded.links = '[]' then v.links else excluded.links end,
            record_feed = excluded.record_feed
        where (v.record_feed is null or v.record_feed in (select k.code from feed k where k.kind = 'osv'))
          and (v.summary, v.published, v.modified, v.cvss_vector, v.cvss_score, v.severity, v.links, v.record_feed)
              is distinct from (coalesce(excluded.summary, v.summary), coalesce(excluded.published, v.published),
                                excluded.modified, coalesce(excluded.cvss_vector, v.cvss_vector),
                                vuln.cvss3_base_score(coalesce(excluded.cvss_vector, v.cvss_vector)),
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

-- The vulnerabilities loaded before this migration get their score (and a severity from it when they have none).
update vulnerability set cvss_score = vuln.cvss3_base_score(cvss_vector),
                         severity = coalesce(severity, vuln.cvss_severity(vuln.cvss3_base_score(cvss_vector)))
where cvss_vector is not null and cvss_score is distinct from vuln.cvss3_base_score(cvss_vector);

-- 3. Who writes software lists ---------------------------------------------------------------------------------------
--
-- Replaces the policies software_list_scoped, software_item_scoped and list_ci_scoped of migration 0043. Each was one
-- policy for every command, and its `using` also let a scoped caller reach a list of another unit through a list_ci
-- row of an item it reads (an image SBOM): it could then change or delete that list and its items. Reading stays as it
-- was. Writing a list needs write access to the organization of the list, or to the organization the subject item has
-- now (an item that moved to the caller's unit brings its list, and the next upload replaces it, ADR 0038). The items
-- of a list and its list_ci rows are written only with the list. The owner role (an administrator, the worker) is not
-- bound by policies.

drop policy software_list_scoped on software_list;
drop policy software_item_scoped on software_item;
drop policy list_ci_scoped on list_ci;

-- May the caller write a list of organization p_org whose subject item is p_subject: write access to p_org, or to the
-- organization the subject item has now?
-- Runs as the caller (rights.write_orgs and cmdb.ci under row level security).
create function list_writable(p_org uuid, p_subject uuid)
returns boolean language sql stable set search_path = vuln, public as $$
    select p_org = any ((select rights.write_orgs())::uuid[])
        or (p_subject is not null
            and exists (select 1 from cmdb.ci c
                        where c.id = p_subject and c.org_id = any ((select rights.write_orgs())::uuid[])))
$$;

-- Is list p_list of an organization the caller may write? A function, not a sub-query of the policies of list_ci:
-- the read policy of software_list reads list_ci, and PostgreSQL refuses policies that refer to each other. It has a
-- search_path, so it is never inlined into a policy.
create function list_in_write_scope(p_list bigint)
returns boolean language sql stable set search_path = vuln, public as $$
    select exists (select 1 from vuln.software_list l
                   where l.id = p_list and l.org_id = any ((select rights.write_orgs())::uuid[]))
$$;

create policy software_list_read on software_list for select to cairn_scoped
    using (org_id = any ((select rights.read_orgs())::uuid[])
           or exists (select 1 from list_ci x where x.list_id = software_list.id));
create policy software_list_add on software_list for insert to cairn_scoped
    with check (org_id = any ((select rights.write_orgs())::uuid[]));
create policy software_list_change on software_list for update to cairn_scoped
    using (vuln.list_writable(org_id, subject_ci_id))
    with check (org_id = any ((select rights.write_orgs())::uuid[]));
create policy software_list_remove on software_list for delete to cairn_scoped
    using (vuln.list_writable(org_id, subject_ci_id));

create policy software_item_read on software_item for select to cairn_scoped
    using (exists (select 1 from software_list l where l.id = software_item.list_id));
create policy software_item_add on software_item for insert to cairn_scoped
    with check (exists (select 1 from software_list l
                        where l.id = software_item.list_id
                          and l.org_id = any ((select rights.write_orgs())::uuid[])));
create policy software_item_change on software_item for update to cairn_scoped
    using (exists (select 1 from software_list l
                   where l.id = software_item.list_id and l.org_id = any ((select rights.write_orgs())::uuid[])))
    with check (exists (select 1 from software_list l
                        where l.id = software_item.list_id
                          and l.org_id = any ((select rights.write_orgs())::uuid[])));
create policy software_item_remove on software_item for delete to cairn_scoped
    using (exists (select 1 from software_list l
                   where l.id = software_item.list_id and l.org_id = any ((select rights.write_orgs())::uuid[])));

create policy list_ci_read on list_ci for select to cairn_scoped
    using (org_id = any ((select rights.read_orgs())::uuid[])
           or exists (select 1 from cmdb.ci c where c.id = list_ci.ci_id));
create policy list_ci_add on list_ci for insert to cairn_scoped
    with check (org_id = any ((select rights.read_orgs())::uuid[]) and vuln.list_in_write_scope(list_id));
create policy list_ci_change on list_ci for update to cairn_scoped
    using (vuln.list_in_write_scope(list_id))
    with check (org_id = any ((select rights.read_orgs())::uuid[]) and vuln.list_in_write_scope(list_id));
create policy list_ci_remove on list_ci for delete to cairn_scoped
    using (vuln.list_in_write_scope(list_id));

-- 4. Matches, exposures, daily counts ---------------------------------------------------------------------------------

create table version_match (
    package_version_id bigint not null references package_version on delete cascade,
    vuln_id            bigint not null references vulnerability on delete cascade,
    feed               text not null,
    affected_id        bigint not null,  -- the statement that decided; replaced with its document, then matched again
    result             text not null check (result in ('affected', 'to_check', 'not_affected')),
    exact              boolean not null,
    fixed_version      text check (length(fixed_version) <= 256),
    fixed_key          bytea,
    matched_at         timestamptz not null default now(),
    primary key (package_version_id, vuln_id, feed)
);
comment on table version_match is
    'Which versions of the estate a feed names for a vulnerability. Global: it names no item and no organization';
comment on column version_match.result is
    'affected: the version is in a range; to_check: the version or a range cannot be compared (never safe); '
    'not_affected: a vendor says so';
comment on column version_match.exact is 'False when the scheme is generic (CPE versions, unknown ecosystems)';
comment on column version_match.fixed_version is 'The first fixed version of the range that holds this version';
create index version_match_vuln on version_match (vuln_id);

create table exposure (
    id           bigint generated always as identity primary key,
    ci_id        uuid not null references cmdb.ci on delete cascade,
    vuln_id      bigint not null references vulnerability on delete cascade,
    org_id       uuid not null,  -- the organization of the item; a party.organization_info, no key across modules
    opened_at    timestamptz not null default now(),
    closed_at    timestamptz,
    close_reason text check (close_reason in ('fixed', 'removed', 'item_gone', 'feed', 'list_gone')),
    to_check     boolean not null,
    exact        boolean not null,
    check ((closed_at is null) = (close_reason is null)),
    check (closed_at is null or closed_at >= opened_at)
);
comment on table exposure is
    'A period in which an item has a vulnerability. The reasons are read from list_ci, software_item and version_match';
comment on column exposure.close_reason is
    'fixed: the version changed; removed: the software is gone; item_gone: retired, disposed or deleted; feed: the '
    'feed changed or withdrew it; list_gone: no source sends a list for the item any more';
comment on column exposure.to_check is 'Every reason is a version that cannot be compared: check it, it is not safe';
comment on column exposure.exact is 'False when every reason is a less exact match (generic scheme)';
-- One open period per item and vulnerability.
create unique index exposure_open on exposure (ci_id, vuln_id) where closed_at is null;
create index exposure_ci on exposure (ci_id, opened_at desc);
create index exposure_vuln_open on exposure (vuln_id) where closed_at is null;
create index exposure_day on exposure (closed_at) where closed_at is not null;

create table exposure_daily (
    day        date not null,
    org_id     uuid not null,
    severity   text not null check (severity in ('critical', 'high', 'medium', 'low', 'none', 'unknown')),
    kev        boolean not null,
    open_pairs int not null check (open_pairs >= 0),
    open_items int not null check (open_items >= 0),
    opened     int not null check (opened >= 0),
    closed     int not null check (closed >= 0),
    primary key (day, org_id, severity, kev)
);
comment on table exposure_daily is
    'Exposures per day, organization, severity and KEV flag: open at the end of the day (pairs of item and '
    'vulnerability, items), opened and closed that day';

create table dirty (
    id         bigint generated always as identity primary key,
    package_id bigint,
    ci_id      uuid,
    list_id    bigint,
    added_at   timestamptz not null default now(),
    check (num_nonnulls(package_id, ci_id, list_id) = 1)
);
comment on table dirty is
    'What changed since the last match: a package (versions or statements), an item or a list (its software)';

create table match_queue (
    id           boolean primary key default true check (id),
    queued       boolean not null default false,
    requested_at timestamptz,
    started_at   timestamptz
);
comment on table match_queue is 'One row: true while a job vuln.match is queued and not started, so one waits at most';
insert into match_queue (queued) values (false);

-- 5. What changed -----------------------------------------------------------------------------------------------------
--
-- Triggers write vuln.dirty as the caller, in the transaction of the change; a statement that adds a row of dirty
-- queues the job vuln.match when none waits (vuln.request_match). The matcher reads and deletes the rows.

-- Queues the job vuln.match (empty payload) when none is queued: the row of match_queue is turned on in the same
-- statement, so two transactions never queue two jobs; the job turns it off when it starts (vuln.start_match).
-- When a job waits already, the caller keeps a share lock on the row until it commits: the waiting job cannot turn the
-- flag off, and so start, before the rows of dirty of this transaction are committed (else it would not see them, and
-- they would wait for the hourly sweep). If the flag went off just before the lock, one more job is queued.
create function request_match()
returns void language plpgsql set search_path = vuln, public as $$
declare
    waiting boolean;
begin
    with flip as (
        update vuln.match_queue set queued = true, requested_at = now() where id and not queued returning 1)
    insert into jobs.job (kind, payload, created_by)
    select 'vuln.match', '{}'::jsonb, vuln.current_actor() from flip;
    if not found then
        select q.queued into waiting from vuln.match_queue q where q.id for share;
        if not waiting then
            insert into jobs.job (kind, payload, created_by) values ('vuln.match', '{}'::jsonb, vuln.current_actor());
        end if;
    end if;
end $$;

create function trg_dirty_request() returns trigger
language plpgsql set search_path = vuln, public as $$
begin
    if exists (select 1 from added) then
        perform vuln.request_match();
    end if;
    return null;
end $$;

create trigger dirty_request after insert on dirty
referencing new table as added for each statement execute function trg_dirty_request();

-- New versions, and versions whose key was computed again: their package.
create function trg_dirty_versions() returns trigger
language plpgsql set search_path = vuln, public as $$
begin
    insert into vuln.dirty (package_id) select distinct c.package_id from changed c;
    return null;
end $$;

create trigger package_version_dirty_add after insert on package_version
referencing new table as changed for each statement execute function trg_dirty_versions();
create trigger package_version_dirty_key after update on package_version
referencing new table as changed for each statement execute function trg_dirty_versions();

-- Statements of a feed added or removed: the packages of the estate they name.
create function trg_dirty_statements() returns trigger
language plpgsql set search_path = vuln, public as $$
begin
    insert into vuln.dirty (package_id)
    select distinct p.id
    from changed a
    join vuln.package p on p.ecosystem = a.ecosystem and p.namespace = a.namespace and p.name = a.name
                       and p.distro = a.distro
    where a.name is not null;
    return null;
end $$;

create trigger affected_dirty_add after insert on affected
referencing new table as changed for each statement execute function trg_dirty_statements();
create trigger affected_dirty_remove after delete on affected
referencing old table as changed for each statement execute function trg_dirty_statements();

-- Ranges whose keys were computed again (vuln.refresh_range_keys): the packages of their statements.
create function trg_dirty_ranges() returns trigger
language plpgsql set search_path = vuln, public as $$
begin
    insert into vuln.dirty (package_id)
    select distinct p.id
    from (select distinct r.affected_id from changed r) r
    join vuln.affected a on a.id = r.affected_id
    join vuln.package p on p.ecosystem = a.ecosystem and p.namespace = a.namespace and p.name = a.name
                       and p.distro = a.distro;
    return null;
end $$;

create trigger affected_range_dirty_key after update on affected_range
referencing new table as changed for each statement execute function trg_dirty_ranges();

-- The items of a list changed: the list (the matcher finds its items in list_ci).
create function trg_dirty_list_items() returns trigger
language plpgsql set search_path = vuln, public as $$
begin
    insert into vuln.dirty (list_id) select distinct c.list_id from changed c;
    return null;
end $$;

create trigger software_item_dirty_add after insert on software_item
referencing new table as changed for each statement execute function trg_dirty_list_items();
create trigger software_item_dirty_remove after delete on software_item
referencing old table as changed for each statement execute function trg_dirty_list_items();

-- A list reaches an item, or no longer does (also when the list or the item is deleted): the item.
create function trg_dirty_list_ci() returns trigger
language plpgsql set search_path = vuln, public as $$
begin
    if tg_op in ('INSERT', 'UPDATE') then
        insert into vuln.dirty (ci_id) values (new.ci_id);
    end if;
    if tg_op in ('DELETE', 'UPDATE') then
        insert into vuln.dirty (ci_id) values (old.ci_id);
    end if;
    return null;
end $$;

create trigger list_ci_dirty after insert or update or delete on list_ci
for each row execute function trg_dirty_list_ci();

-- 6. The matcher --------------------------------------------------------------------------------------------------

-- Matches every version of the packages in the work table vuln_todo_package with the statements of the feeds that
-- name the package (same ecosystem, namespace, name and distro), and replaces their rows in version_match. For each
-- version, statement and range: the key of the version in the scheme of the range (the stored key when it is the
-- scheme of the package); the version is in the range when its key is at or above `introduced`, below `fixed` and at
-- or below `last_affected`. Per version, vulnerability and feed:
-- - `affected` when a range of an `affected` statement holds it;
-- - else `to_check` when an `affected` statement cannot say: the version has no key in the scheme of a range, a
--   range cannot be read, or the statement has no range at all. Never "safe";
-- - else `not_affected` when a `not_affected` statement holds it (or has no range: the whole package);
-- - else no row: the feed does not name this version.
-- `fixed_version` is the lowest `fixed` of the ranges that hold (or may hold) the version, in the scheme of the
-- package. Puts the versions whose answer changed in the work table vuln_changed_version. Returns how many.
create function match_versions()
returns int language plpgsql set search_path = vuln, public as $$
declare
    n int;
begin
    truncate vuln_new_match;
    insert into vuln_new_match (package_version_id, vuln_id, feed, affected_id, result, exact, fixed_version,
                                fixed_key)
    with statement as (
        select p.id as package_id, p.scheme as pscheme, a.id as affected_id, a.vuln_id, a.feed, a.status
        from vuln_todo_package t
        join package p on p.id = t.package_id
        join affected a on a.ecosystem = p.ecosystem and a.namespace = p.namespace and a.name = p.name
                       and a.distro = p.distro),
    per_range as (
        select v.id as package_version_id, s.vuln_id, s.feed, s.status, s.affected_id, s.pscheme, r.id as range_id,
               r.scheme, r.fixed, r.fixed_key,
               case when r.id is null or not r.readable or k.vk is null then null
                    else (r.introduced_key is null or k.vk >= r.introduced_key)
                         and (r.fixed_key is null or k.vk < r.fixed_key)
                         and (r.last_key is null or k.vk <= r.last_key) end as hit
        from statement s
        join package_version v on v.package_id = s.package_id
        left join affected_range r on r.affected_id = s.affected_id
        cross join lateral (
            select case when r.scheme = s.pscheme then v.version_key else vuln.version_key(r.scheme, v.version) end
                       as vk) k),
    decided as (
        select g.package_version_id, g.vuln_id, g.feed,
               case when bool_or(g.status = 'affected' and g.hit) then 'affected'
                    when bool_or(g.status = 'affected' and g.hit is null) then 'to_check'
                    when bool_or(g.status = 'not_affected' and (g.hit or g.range_id is null)) then 'not_affected'
               end as result,
               coalesce(min(g.affected_id) filter (where g.status = 'affected' and g.hit),
                        min(g.affected_id) filter (where g.status = 'affected' and g.hit is null),
                        min(g.affected_id) filter (where g.status = 'not_affected')) as affected_id,
               bool_and(g.pscheme <> 'generic') as exact,
               (array_agg(g.fixed order by g.fixed_key)
                    filter (where g.status = 'affected' and g.hit is not false and g.fixed_key is not null
                              and g.scheme = g.pscheme))[1] as fixed_version,
               (array_agg(g.fixed_key order by g.fixed_key)
                    filter (where g.status = 'affected' and g.hit is not false and g.fixed_key is not null
                              and g.scheme = g.pscheme))[1] as fixed_key
        from per_range g
        group by g.package_version_id, g.vuln_id, g.feed)
    select d.package_version_id, d.vuln_id, d.feed, d.affected_id, d.result, d.exact, d.fixed_version, d.fixed_key
    from decided d
    where d.result is not null;

    -- The versions whose answer changes (a row added, removed, or another result, flag or fixed version).
    truncate vuln_changed_version;
    insert into vuln_changed_version (package_version_id)
    with old_rows as (
        select m.package_version_id, m.vuln_id, m.feed, m.result, m.exact, m.fixed_version
        from vuln_todo_package t
        join package_version v on v.package_id = t.package_id
        join version_match m on m.package_version_id = v.id),
    new_rows as (
        select n.package_version_id, n.vuln_id, n.feed, n.result, n.exact, n.fixed_version from vuln_new_match n),
    diff as (
        (select * from old_rows except select * from new_rows)
        union all
        (select * from new_rows except select * from old_rows))
    select distinct d.package_version_id from diff d;
    get diagnostics n = row_count;

    delete from version_match m
    using vuln_todo_package t, package_version v
    where v.package_id = t.package_id and m.package_version_id = v.id
      and not exists (select 1 from vuln_new_match n
                      where n.package_version_id = m.package_version_id and n.vuln_id = m.vuln_id
                        and n.feed = m.feed);
    insert into version_match as m (package_version_id, vuln_id, feed, affected_id, result, exact, fixed_version,
                                    fixed_key)
    select n.package_version_id, n.vuln_id, n.feed, n.affected_id, n.result, n.exact, n.fixed_version, n.fixed_key
    from vuln_new_match n
    on conflict (package_version_id, vuln_id, feed) do update set
        affected_id = excluded.affected_id, result = excluded.result, exact = excluded.exact,
        fixed_version = excluded.fixed_version, fixed_key = excluded.fixed_key, matched_at = now()
    where (m.affected_id, m.result, m.exact, m.fixed_version, m.fixed_key)
          is distinct from (excluded.affected_id, excluded.result, excluded.exact, excluded.fixed_version,
                            excluded.fixed_key);
    return n;
end $$;

-- Opens and closes the exposures of the items in the work table vuln_todo_ci (`inventory`: the software of the item
-- changed in this run). An item has a vulnerability when a list that reaches it (list_ci) holds a version that a feed
-- says is `affected` or `to_check` (version_match), or holds the package with no version while a feed names the
-- package (`to_check`). Retired, disposed and deleted items have none. Then:
-- - an open exposure that is no longer wanted is closed, with its reason: `item_gone` (the item is retired, disposed
--   or deleted); `feed` (the software of the item did not change: the feed did); `fixed` (the item still has a
--   package the vulnerability names, in another version); `list_gone` (no list reaches the item any more); else
--   `removed`;
-- - an open exposure that stays gets the flags and the organization of now;
-- - a wanted pair with no open exposure opens a new period.
-- Returns `{opened, closed, updated}`.
create function update_exposures()
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    n_open int;
    n_closed int;
    n_updated int;
begin
    truncate vuln_want;
    insert into vuln_want (ci_id, vuln_id, org_id, to_check, exact)
    with live as (
        select t.ci_id, c.org_id
        from vuln_todo_ci t
        join cmdb.ci c on c.id = t.ci_id and c.deleted_at is null
        join cmdb.lifecycle_state s on s.code = c.lifecycle and not s.is_obsolete),
    reason as (
        select l.ci_id, m.vuln_id, m.result = 'to_check' as to_check, m.exact
        from live l
        join list_ci x on x.ci_id = l.ci_id
        join software_item i on i.list_id = x.list_id
        join version_match m on m.package_version_id = i.package_version_id
        where m.result in ('affected', 'to_check')
        union all
        select l.ci_id, a.vuln_id, true, p.scheme <> 'generic'
        from live l
        join list_ci x on x.ci_id = l.ci_id
        join software_item i on i.list_id = x.list_id and i.package_version_id is null and i.package_id is not null
        join package p on p.id = i.package_id
        join affected a on a.ecosystem = p.ecosystem and a.namespace = p.namespace and a.name = p.name
                       and a.distro = p.distro and a.status = 'affected')
    select r.ci_id, r.vuln_id, l.org_id, bool_and(r.to_check), bool_or(r.exact)
    from reason r
    join live l on l.ci_id = r.ci_id
    group by r.ci_id, r.vuln_id, l.org_id;
    analyze vuln_want;

    with closing as (
        select e.id,
               case when c.id is null or c.deleted_at is not null or s.is_obsolete then 'item_gone'
                    when not t.inventory then 'feed'
                    when exists (select 1
                                 from list_ci x
                                 join software_item i on i.list_id = x.list_id
                                 join package p on p.id = i.package_id
                                 join affected a on a.ecosystem = p.ecosystem and a.namespace = p.namespace
                                                and a.name = p.name and a.distro = p.distro
                                 where x.ci_id = e.ci_id and a.vuln_id = e.vuln_id) then 'fixed'
                    when not exists (select 1 from list_ci x where x.ci_id = e.ci_id) then 'list_gone'
                    else 'removed' end as reason
        from vuln_todo_ci t
        join exposure e on e.ci_id = t.ci_id and e.closed_at is null
        left join cmdb.ci c on c.id = e.ci_id
        left join cmdb.lifecycle_state s on s.code = c.lifecycle
        where not exists (select 1 from vuln_want w where w.ci_id = e.ci_id and w.vuln_id = e.vuln_id))
    update exposure e set closed_at = greatest(now(), e.opened_at), close_reason = k.reason
    from closing k
    where e.id = k.id;
    get diagnostics n_closed = row_count;

    update exposure e set to_check = w.to_check, exact = w.exact, org_id = w.org_id
    from vuln_want w
    where e.ci_id = w.ci_id and e.vuln_id = w.vuln_id and e.closed_at is null
      and (e.to_check, e.exact, e.org_id) is distinct from (w.to_check, w.exact, w.org_id);
    get diagnostics n_updated = row_count;

    insert into exposure (ci_id, vuln_id, org_id, to_check, exact)
    select w.ci_id, w.vuln_id, w.org_id, w.to_check, w.exact
    from vuln_want w
    on conflict (ci_id, vuln_id) where closed_at is null do nothing;  -- the open ones (partial unique index)
    get diagnostics n_open = row_count;
    return jsonb_build_object('opened', n_open, 'closed', n_closed, 'updated', n_updated);
end $$;

-- The matcher (job vuln.match, run by the worker as the owner, in one transaction). One runs at a time (an advisory
-- lock of the transaction). It takes the rows of vuln.dirty, then:
-- 1. matches the versions of the dirty packages (vuln.match_versions); with p_full, of every package;
-- 2. updates the exposures (vuln.update_exposures) of the items whose software changed (dirty items, the items of
--    dirty lists), of the items that hold a version whose answer changed or a dirty package with no version, of the
--    items with an open exposure that are gone or moved to another organization; with p_full, of every item with a
--    list or an open exposure.
-- With p_full this is the weekly check: on tables that are right, every count but `packages` and `items` is 0.
-- Returns `{packages, versions_changed, items, opened, closed, updated}`.
create function run_match(p_full boolean)
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    n_versions int;
    n_packages int;
    n_items int;
    done jsonb;
begin
    perform pg_advisory_xact_lock(7466340466911453186);  -- one matcher at a time ("vuln.match")
    create temp table if not exists vuln_taken (package_id bigint, ci_id uuid, list_id bigint) on commit drop;
    create temp table if not exists vuln_todo_package (package_id bigint primary key) on commit drop;
    create temp table if not exists vuln_todo_ci (ci_id uuid primary key, inventory boolean not null) on commit drop;
    create temp table if not exists vuln_new_match (
        package_version_id bigint, vuln_id bigint, feed text, affected_id bigint, result text, exact boolean,
        fixed_version text, fixed_key bytea) on commit drop;
    create temp table if not exists vuln_changed_version (package_version_id bigint primary key) on commit drop;
    create temp table if not exists vuln_want (
        ci_id uuid, vuln_id bigint, org_id uuid, to_check boolean, exact boolean, primary key (ci_id, vuln_id))
        on commit drop;
    truncate vuln_taken, vuln_todo_package, vuln_todo_ci;

    with taken as (delete from dirty returning package_id, ci_id, list_id)
    insert into vuln_taken select * from taken;

    insert into vuln_todo_package (package_id)
    select p.id from package p
    where p_full or p.id in (select t.package_id from vuln_taken t where t.package_id is not null)
    on conflict do nothing;
    get diagnostics n_packages = row_count;
    analyze vuln_todo_package;
    n_versions := match_versions();

    -- The items whose software changed.
    insert into vuln_todo_ci (ci_id, inventory)
    select t.ci_id, true from vuln_taken t where t.ci_id is not null
    union
    select x.ci_id, true from vuln_taken t join list_ci x on x.list_id = t.list_id
    on conflict do nothing;
    -- The items that hold a version whose answer changed, or a dirty package with no version.
    insert into vuln_todo_ci (ci_id, inventory)
    select distinct x.ci_id, false
    from vuln_changed_version v
    join software_item i on i.package_version_id = v.package_version_id
    join list_ci x on x.list_id = i.list_id
    union
    select distinct x.ci_id, false
    from vuln_todo_package t
    join software_item i on i.package_id = t.package_id and i.package_version_id is null
    join list_ci x on x.list_id = i.list_id
    on conflict do nothing;
    -- The items with an open exposure that are gone or moved; with p_full, every item with a list or an exposure.
    insert into vuln_todo_ci (ci_id, inventory)
    select distinct e.ci_id, false
    from exposure e
    left join cmdb.ci c on c.id = e.ci_id
    left join cmdb.lifecycle_state s on s.code = c.lifecycle
    where e.closed_at is null
      and (p_full or c.id is null or c.deleted_at is not null or s.is_obsolete or c.org_id <> e.org_id)
    on conflict do nothing;
    if p_full then
        insert into vuln_todo_ci (ci_id, inventory) select distinct x.ci_id, false from list_ci x on conflict do nothing;
    end if;
    select count(*) into n_items from vuln_todo_ci;
    analyze vuln_todo_ci;

    done := update_exposures();
    return jsonb_build_object('packages', n_packages, 'versions_changed', n_versions, 'items', n_items) || done;
end $$;

-- Turns the flag of match_queue off when a job vuln.match starts (in its own transaction, before the match): a change
-- after this point queues the next job.
create function start_match()
returns void language sql set search_path = vuln, public as $$
    update vuln.match_queue set queued = false, started_at = now() where id
$$;

-- The daily counts of day p_day (UTC) (job vuln.snapshot): per organization, severity (of the vulnerability now;
-- `unknown` when it has none) and KEV flag, the exposures open at the end of the day (pairs and items), and those
-- opened and closed that day. Replaces the rows of that day. Returns how many rows.
create function snapshot(p_day date)
returns int language plpgsql set search_path = vuln, public as $$
declare
    day_start timestamptz := p_day::timestamp at time zone 'UTC';
    day_end timestamptz := (p_day + 1)::timestamp at time zone 'UTC';
    n int;
begin
    delete from exposure_daily where day = p_day;
    insert into exposure_daily (day, org_id, severity, kev, open_pairs, open_items, opened, closed)
    select p_day, e.org_id, coalesce(v.severity, 'unknown'), v.kev_added is not null,
           count(*) filter (where e.opened_at < day_end and (e.closed_at is null or e.closed_at >= day_end)),
           count(distinct e.ci_id) filter (where e.opened_at < day_end
                                             and (e.closed_at is null or e.closed_at >= day_end)),
           count(*) filter (where e.opened_at >= day_start and e.opened_at < day_end),
           count(*) filter (where e.closed_at >= day_start and e.closed_at < day_end)
    from exposure e
    join vulnerability v on v.id = e.vuln_id
    where e.opened_at < day_end and (e.closed_at is null or e.closed_at >= day_start)
    group by e.org_id, coalesce(v.severity, 'unknown'), v.kev_added is not null;
    get diagnostics n = row_count;
    return n;
end $$;

-- 7. Reading ----------------------------------------------------------------------------------------------------------

-- An exposure as JSON, read as the caller: the vulnerability (with its EPSS score), the period, and, while it is open,
-- why: each version (or package with no version) of a list that reaches the item and that a feed names, with the
-- feed, the result and the first fixed version.
create function exposure_json(e exposure)
returns jsonb language sql stable set search_path = vuln, public as $$
    select jsonb_build_object(
        'id', e.id, 'opened_at', e.opened_at, 'closed_at', e.closed_at, 'close_reason', e.close_reason,
        'to_check', e.to_check, 'exact', e.exact,
        'vulnerability', (
            select jsonb_build_object(
                'code', v.code, 'summary', v.summary, 'severity', v.severity, 'cvss_score', v.cvss_score,
                'cvss_vector', v.cvss_vector, 'published', v.published, 'withdrawn', v.withdrawn,
                'kev_added', v.kev_added, 'kev_due', v.kev_due, 'kev_ransomware', v.kev_ransomware,
                'epss_score', p.score, 'epss_percentile', p.percentile)
            from vulnerability v
            left join epss p on p.code = v.code
            where v.id = e.vuln_id),
        'reasons', case when e.closed_at is null then (
            select coalesce(jsonb_agg(jsonb_build_object(
                       'purl', r.purl_base, 'version', r.version, 'result', r.result, 'feed', r.feed,
                       'fixed_version', r.fixed_version, 'exact', r.exact, 'list_id', r.list_id,
                       'source', r.source, 'source_label', r.source_label)
                       order by r.purl_base, r.version_key nulls first, r.version, r.feed, r.list_id), '[]')
            from (
                select p.purl_base, pv.version, pv.version_key, m.result, m.feed, m.fixed_version, m.exact, x.list_id,
                       s.code as source, s.label as source_label
                from list_ci x
                join software_item i on i.list_id = x.list_id
                join package_version pv on pv.id = i.package_version_id
                join package p on p.id = pv.package_id
                join version_match m on m.package_version_id = pv.id and m.vuln_id = e.vuln_id
                join software_list l on l.id = x.list_id
                join recon.source s on s.id = l.source_id
                where x.ci_id = e.ci_id and m.result in ('affected', 'to_check')
                union all
                select distinct on (x.list_id, p.id, a.feed) p.purl_base, null, null, 'to_check', a.feed, null,
                       p.scheme <> 'generic', x.list_id, s.code, s.label
                from list_ci x
                join software_item i on i.list_id = x.list_id and i.package_version_id is null
                join package p on p.id = i.package_id
                join affected a on a.ecosystem = p.ecosystem and a.namespace = p.namespace and a.name = p.name
                               and a.distro = p.distro and a.status = 'affected' and a.vuln_id = e.vuln_id
                join software_list l on l.id = x.list_id
                join recon.source s on s.id = l.source_id
                where x.ci_id = e.ci_id) r) else '[]'::jsonb end)
$$;

-- The vulnerabilities of item p_ci, as the caller reads them: its exposures (p_state: `open`, `closed` or `all`) and,
-- with p_dependencies, those of every item it depends on (cmdb.depends_on_set_full, the reviewed walk of the full
-- graph, joined to cmdb.ci as the caller: an item of another organization is only counted in `hidden_dependencies`,
-- never named, and its exposures are not read). Known exploited first, then by EPSS, CVSS, nearest item and id. With
-- the counts of open exposures and of those to check, and the date of the data of each feed. Null when the caller
-- may not read the item.
-- No JIT: the walk is estimated at 1,000 items, which made the planner compile this small read (0.5 s).
create function ci_vulnerabilities_json(p_ci uuid, p_dependencies boolean, p_state text, p_limit int, p_offset int)
returns jsonb language sql stable set search_path = vuln, public set jit = off as $$
    with item as (
        select c.id from cmdb.ci c where c.id = p_ci),
    walk as materialized (
        select d.ci_id, d.depth
        from cmdb.depends_on_set_full(array[p_ci], 10) d
        where p_dependencies and exists (select 1 from item)),
    shown as (
        select i.id as ci_id, 0 as depth from item i
        union all
        select w.ci_id, w.depth from walk w join cmdb.ci c on c.id = w.ci_id),
    -- Item by item (lateral, kept apart by `offset 0`): the index exposure_ci, whatever the number of exposures.
    rows as (
        select x.e, s.depth, x.kev_added, x.epss, x.cvss_score
        from shown s
        cross join lateral (
            select e, v.kev_added, p.score as epss, v.cvss_score
            from exposure e
            join vulnerability v on v.id = e.vuln_id
            left join epss p on p.code = v.code
            where e.ci_id = s.ci_id and (p_state = 'all' or (p_state = 'open') = (e.closed_at is null))
            offset 0) x),
    page as (
        select r.* from rows r
        order by (r.e).closed_at is not null, r.kev_added is null, r.epss desc nulls last, r.cvss_score desc nulls last,
                 r.depth, (r.e).closed_at desc, (r.e).id
        limit p_limit offset p_offset)
    select case when exists (select 1 from item) then jsonb_build_object(
        'ci_id', p_ci, 'dependencies', p_dependencies, 'state', p_state,
        'hidden_dependencies', case when p_dependencies
                                    then (select count(*) from walk) - (select count(*) from shown where depth > 0)
                                    else 0 end,
        'open', (select count(*) from rows r where (r.e).closed_at is null),
        'to_check', (select count(*) from rows r where (r.e).closed_at is null and (r.e).to_check),
        'total', (select count(*) from rows), 'limit', p_limit, 'offset', p_offset,
        'feeds', (select coalesce(jsonb_agg(jsonb_build_object('code', f.code, 'label', f.label,
                                                               'data_date', f.data_date)
                                            order by f.sort_order, f.code), '[]')
                  from feed f where f.enabled and f.kind = 'osv'),
        'items', (select coalesce(jsonb_agg(exposure_json(g.e) || jsonb_build_object(
                      'depth', g.depth,
                      'ci', (select jsonb_build_object('id', c.id, 'name', c.name, 'class_code', k.code,
                                                       'class_label', k.label, 'organization_id', c.org_id,
                                                       'organization_name', party.organization_name(c.org_id),
                                                       'criticality', c.criticality)
                             from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id where c.id = (g.e).ci_id))
                      order by (g.e).closed_at is not null, g.kev_added is null, g.epss desc nulls last,
                               g.cvss_score desc nulls last, g.depth, (g.e).closed_at desc, (g.e).id), '[]')
                  from page g)) end
$$;

-- 8. Jobs -------------------------------------------------------------------------------------------------------------

-- The job vuln.match is queued by the changes (request_match). An hourly sweep catches a change whose job failed, and
-- closes the exposures of items retired or moved since; the weekly full run is the check (its counts should be 0).
-- The daily snapshot writes the day that just ended.
insert into jobs.job_schedule (name, kind, description, payload, cron)
values ('vuln_match_sweep', 'vuln.match',
        'Match what changed and close the exposures of retired or moved items', '{}', '17 * * * *'),
       ('vuln_match_full', 'vuln.match',
        'Match every version and item again; any change it finds is reported', '{"full": true}', '30 4 * * 0'),
       ('vuln_snapshot', 'vuln.snapshot',
        'Write the daily counts of exposures of the day that just ended', '{}', '15 0 * * *');

-- A scoped caller (an upload, a sync run) queues the matcher through request_match: only this kind, with no payload.
create policy job_scoped_insert_match on jobs.job for insert to cairn_scoped
    with check (kind = 'vuln.match' and payload = '{}'::jsonb);

-- 9. Who reads and writes -------------------------------------------------------------------------------------------

-- version_match: global, as the package versions (ADR 0038). Only the worker writes it.
alter table version_match enable row level security;
grant select on version_match to cairn_scoped;
create policy version_match_read on version_match for select to cairn_scoped using (true);

-- Exposures and their daily counts: data of the organization of the item. Only the worker writes them.
alter table exposure enable row level security;
alter table exposure_daily enable row level security;
grant select on exposure, exposure_daily to cairn_scoped;
create policy exposure_read on exposure for select to cairn_scoped
    using (org_id = any ((select rights.read_orgs())::uuid[]));
create policy exposure_daily_read on exposure_daily for select to cairn_scoped
    using (org_id = any ((select rights.read_orgs())::uuid[]));

-- What changed and the flag of the queue: no data of an organization. A scoped caller adds rows to dirty (it never
-- reads them) and turns the flag on, through the triggers of what it writes.
alter table dirty enable row level security;
alter table match_queue enable row level security;
grant insert on dirty to cairn_scoped;
grant usage on sequence dirty_id_seq to cairn_scoped;
grant select, update on match_queue to cairn_scoped;
create policy dirty_add on dirty for insert to cairn_scoped with check (true);
create policy match_queue_read on match_queue for select to cairn_scoped using (true);
create policy match_queue_flag on match_queue for update to cairn_scoped using (true) with check (true);
