-- Software inventory and CVEs, step 7: decisions on a vulnerability (VEX) and exposure over time (roadmap 5.3, part 3,
-- ADR 0045), in the schema `vuln`. And, from the review of step 6: matching by CPE no longer uses the CPE product of
-- the global package catalogue.
--
-- - `vuln.decision`: a person says how a vulnerability applies to an item: `not_affected` (with a justification of the
--   CycloneDX VEX list), `false_positive`, `mitigated`, `risk_accepted` (both with an end date, at most one year
--   away), `confirmed`. A note is required. A decision is never changed or deleted: it is revoked (who and when), and a
--   new one is made (a trigger refuses anything else).
-- - The effective status of an exposure is computed on read (`vuln.current_decision`): the newest decision of the
--   item and vulnerability that is not revoked and not expired, made while the item was in its organization of now.
--   The lists and counts leave out the exposures decided `not_affected` or `false_positive` (a filter shows them);
--   `risk_accepted` and `mitigated` stay, lower. The exposure period itself does not change.
-- - `vuln.decide`, `vuln.revoke_decisions`: the writes, as the caller. Who may: a person who may update the item (the
--   class right `update` and write access to the organization of the item, CMD03 otherwise), owner question 3.
-- - `vuln.decisions_json`: the decisions and their history; `vuln.trend_json`: the open exposures per day, by
--   severity, from `vuln.exposure_daily` (written by the daily job `vuln.snapshot`, which now leaves out the pairs
--   decided `not_affected` or `false_positive` at the end of the day, counted apart in the new column `dismissed`).
-- - Matching by CPE (review of step 6): the CPE product of a package (`vuln.package.cpe_vendor`, `cpe_product`) was
--   set by the first SBOM that gave one, for every organization, so one unit could change the CPE matches of the
--   others. Now a package of the ecosystem `cpe` (`pkg:cpe/<vendor>/<product>`, whose identity is its CPE product) is
--   the only one matched by CPE. The CPE name of an SBOM component with a purl gives the item of the list a second
--   package, the one of its CPE product (`software_item.cpe_package_id`, `cpe_package_version_id`), so the CPE of a
--   list is matched for the items of that list only. An item's own `cpe` identifier was already such a package
--   (`vuln.ci_package`). The CPE product kept on a package with a purl is no longer read to match.
--
-- Replaces (each from its latest definition): vuln.trg_package_cpe (a scoped caller adds only a package that is what
-- its purl_base says, with no CPE product of its own) and the policy package_cpe (never on the ecosystem `cpe`),
-- vuln.package_statements, vuln.trg_dirty_statements,
-- vuln.trg_dirty_ranges, vuln.match_versions, vuln.update_exposures, vuln.exposure_json, vuln.run_match,
-- vuln.load_list, vuln.ci_vulnerabilities_json, vuln.vulnerabilities_json and vuln.vulnerability_exposed_json of
-- migration 0048; vuln.vulnerability_detail_json of migration 0047; vuln.snapshot of migration 0046. The three read
-- functions with a new last parameter (`p_decision`, default `open`) are dropped and created again.
-- Drops the trigger package_cpe_dirty and its function vuln.trg_dirty_package_cpe of migration 0048: a CPE product
-- set on a package with a purl no longer changes a match.
--
-- Who reads (ADR 0017, docs/data-access.md rule 13): `decision` holds data of an organization: row level security
-- with a policy for `cairn_scoped` on `rights.read_orgs()` to read, and on `rights.write_orgs()` to add and to revoke;
-- a scoped caller may only update the columns of the revocation. The triggers decision_add and decision_frozen apply
-- the rules of vuln.decide and vuln.revoke_decisions to any write (who, when, the item and its organization, the
-- right to update it), so a direct insert or update cannot name another person or bypass them. The view `current_decision` has
-- `security_invoker = true` and joins `cmdb.ci` as the caller. No function here is SECURITY DEFINER. No new extension.
--
-- Undo: drop the functions vuln.decide, vuln.revoke_decisions, vuln.decisions_json, vuln.decision_list_json,
-- vuln.decision_json, vuln.trend_json, vuln.trg_decision_frozen, vuln.trg_decision_add; drop the view vuln.current_decision and the table
-- vuln.decision (the decisions are lost: export them first); drop the column exposure_daily.dismissed; drop the
-- columns software_item.cpe_package_id and cpe_package_version_id and the trigger software_item_dirty_change; create
-- the replaced functions, the policy package_cpe and the trigger package_cpe_dirty again from the migrations named above (the three read
-- functions with their old parameters), then run a full match (`{"full": true}`).

set local search_path = vuln, public;

-- 1. Matching by CPE from the lists ------------------------------------------------------------------------------------

alter table software_item add column cpe_package_id bigint references package;
alter table software_item add column cpe_package_version_id bigint references package_version;
alter table software_item add constraint software_item_cpe_version_check
    check (cpe_package_version_id is null or cpe_package_id is not null);
comment on column software_item.cpe_package_id is
    'The package of the CPE product of the component (ecosystem cpe), when the component has a purl and a CPE name: '
    'the list is matched by CPE too';
comment on column software_item.cpe_package_version_id is
    'The version of that package: the version of the CPE name, else of the component';
create index software_item_cpe_package on software_item (cpe_package_id, cpe_package_version_id)
    where cpe_package_id is not null;
create index software_item_cpe_version on software_item (cpe_package_version_id) where cpe_package_version_id is not null;

comment on column package.cpe_vendor is
    'For the ecosystem cpe: the vendor of its identity, matched by CPE. For a package with a purl: the first CPE name '
    'an SBOM gave, kept for people, never matched (ADR 0045)';

-- Replaces vuln.trg_package_cpe of migration 0048: a package that a scoped caller adds must be what its purl_base says
-- (vuln.parse_purl), and gets no CPE product but the one of its identity. The package catalogue is global: a row whose
-- identity does not match its purl_base (`pkg:cpe/apache/log4j` with the product `x`), or with a CPE product of its
-- own, would change the matches of every organization that later lists the same purl or CPE name. Otherwise the same.
-- A package of the ecosystem `cpe` is a CPE product: its namespace is the vendor, its name the product.
create or replace function vuln.trg_package_cpe() returns trigger
language plpgsql as $$
declare
    x record;
begin
    if current_user = 'cairn_scoped' then
        select p.ecosystem, p.namespace, p.name, p.distro, p.purl_base, p.scheme into x
        from vuln.parse_purl(new.purl_base) p;
        if x.purl_base is null
           or (x.ecosystem, x.namespace, x.name, x.distro, x.purl_base, x.scheme)
              is distinct from (new.ecosystem, new.namespace, new.name, new.distro, new.purl_base, new.scheme) then
            raise exception 'a package is the one its package URL names' using errcode = 'CMD01';
        end if;
        new.cpe_vendor := null;
        new.cpe_product := null;
    end if;
    if new.ecosystem = 'cpe' and new.namespace <> '' and strpos(new.namespace, '/') = 0
       and length(new.namespace) <= 200 and length(new.name) <= 200 then
        new.cpe_vendor := lower(new.namespace collate "C");
        new.cpe_product := lower(new.name collate "C");
    end if;
    return new;
end $$;

-- A scoped caller gives a CPE product (for people, ADR 0045) only to a package with a purl, never to one of the
-- ecosystem `cpe`, whose CPE product is its identity (one without a vendor has none and is never matched by CPE).
drop policy package_cpe on package;
create policy package_cpe on package for update to cairn_scoped
    using (cpe_vendor is null and cpe_product is null and ecosystem <> 'cpe')
    with check (cpe_vendor is not null and cpe_product is not null and ecosystem <> 'cpe');

-- The items of a list changed (now also the package of their CPE name): the list.
create trigger software_item_dirty_change after update on software_item
referencing new table as changed for each statement execute function trg_dirty_list_items();

drop trigger package_cpe_dirty on package;
drop function trg_dirty_package_cpe();

-- Replaces vuln.package_statements of migration 0048: only a package of the ecosystem `cpe` is matched by its CPE
-- product. Otherwise the same.
-- The statements of the feeds that name package p_package: by its identity (ecosystem, namespace, name and distro),
-- and, for a package of the ecosystem `cpe`, by its CPE product (the statements of NVD, whose `name` is null).
create or replace function vuln.package_statements(p_package bigint) returns setof vuln.affected
language sql stable parallel safe as $$
    select a.*
    from vuln.package p
    join vuln.affected a on a.ecosystem = p.ecosystem and a.namespace = p.namespace and a.name = p.name
                        and a.distro = p.distro
    where p.id = p_package
    union all
    select a.*
    from vuln.package p
    join vuln.affected a on a.cpe_vendor = p.cpe_vendor and a.cpe_product = p.cpe_product and a.name is null
    where p.id = p_package and p.ecosystem = 'cpe' and p.cpe_product is not null
$$;

-- Replaces vuln.trg_dirty_statements of migration 0048: only the packages of the ecosystem `cpe` for a CPE product.
-- Statements of a feed added or removed: the packages of the estate they name.
create or replace function trg_dirty_statements() returns trigger
language plpgsql set search_path = vuln, public as $$
begin
    insert into vuln.dirty (package_id)
    select distinct p.id
    from changed a
    join vuln.package p on p.ecosystem = a.ecosystem and p.namespace = a.namespace and p.name = a.name
                       and p.distro = a.distro
    where a.name is not null
    union
    select p.id
    from (select distinct a.cpe_vendor, a.cpe_product from changed a where a.cpe_product is not null) a
    join vuln.package p on p.cpe_vendor = a.cpe_vendor and p.cpe_product = a.cpe_product and p.ecosystem = 'cpe';
    return null;
end $$;

-- Replaces vuln.trg_dirty_ranges of migration 0048: only the packages of the ecosystem `cpe` for a CPE product.
-- Ranges whose keys were computed again (vuln.refresh_range_keys): the packages of their statements.
create or replace function trg_dirty_ranges() returns trigger
language plpgsql set search_path = vuln, public as $$
begin
    insert into vuln.dirty (package_id)
    select p.id
    from (select distinct r.affected_id from changed r) r
    join vuln.affected a on a.id = r.affected_id
    join vuln.package p on p.ecosystem = a.ecosystem and p.namespace = a.namespace and p.name = a.name
                       and p.distro = a.distro
    union
    select p.id
    from (select distinct r.affected_id from changed r) r
    join vuln.affected a on a.id = r.affected_id and a.name is null
    join vuln.package p on p.cpe_vendor = a.cpe_vendor and p.cpe_product = a.cpe_product and p.ecosystem = 'cpe';
    return null;
end $$;

-- Replaces vuln.match_versions of migration 0048: only a package of the ecosystem `cpe` is matched with the
-- statements of its CPE product. Otherwise the same.
-- Matches every version of the packages in the work table vuln_todo_package with the statements of the feeds that
-- name the package (same ecosystem, namespace, name and distro; for the ecosystem `cpe`, the same CPE product), and
-- replaces their rows in version_match. For each version, statement and range: the key of the version in the scheme
-- of the range (the stored key when it is the scheme of the package); the version is in the range when its key is at
-- or above `introduced` (above it when it is excluded), below `fixed` and at or below `last_affected`. Per version,
-- vulnerability and feed:
-- - `affected` when a range of an `affected` statement holds it;
-- - else `to_check` when an `affected` statement cannot say: the version has no key in the scheme of a range, a
--   range cannot be read, or the statement has no range at all. Never "safe";
-- - else `not_affected` when a `not_affected` statement holds it (or has no range: the whole package);
-- - else no row: the feed does not name this version.
-- A match by CPE or in the scheme generic is less exact (`exact` false). `fixed_version` is the lowest `fixed` of the
-- ranges that hold (or may hold) the version, in the scheme of the package. Puts the versions whose answer changed in
-- the work table vuln_changed_version. Returns how many.
create or replace function match_versions()
returns int language plpgsql set search_path = vuln, public as $$
declare
    n int;
begin
    truncate vuln_new_match;
    insert into vuln_new_match (package_version_id, vuln_id, feed, affected_id, result, exact, fixed_version,
                                fixed_key)
    with statement as (
        select p.id as package_id, p.scheme as pscheme, a.id as affected_id, a.vuln_id, a.feed, a.status,
               false as by_cpe
        from vuln_todo_package t
        join package p on p.id = t.package_id
        join affected a on a.ecosystem = p.ecosystem and a.namespace = p.namespace and a.name = p.name
                       and a.distro = p.distro
        union all
        select p.id, p.scheme, a.id, a.vuln_id, a.feed, a.status, true
        from vuln_todo_package t
        join package p on p.id = t.package_id and p.ecosystem = 'cpe' and p.cpe_product is not null
        join affected a on a.cpe_vendor = p.cpe_vendor and a.cpe_product = p.cpe_product and a.name is null),
    per_range as (
        select v.id as package_version_id, s.vuln_id, s.feed, s.status, s.affected_id, s.pscheme, s.by_cpe,
               r.id as range_id,
               r.scheme, r.fixed, r.fixed_key,
               case when r.id is null or not r.readable or k.vk is null then null
                    else (r.introduced_key is null or k.vk > r.introduced_key
                          or (k.vk = r.introduced_key and not r.introduced_excluded))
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
               bool_and(g.pscheme <> 'generic' and not g.by_cpe) as exact,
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

-- Replaces vuln.update_exposures of migration 0048: an item of a list is also exposed through the package of the CPE
-- name of its component (software_item.cpe_package_id and cpe_package_version_id). Otherwise the same.
-- Opens and closes the exposures of the items in the work table vuln_todo_ci (`inventory`: the software of the item
-- changed in this run). An item has a vulnerability when a list that reaches it (list_ci) holds a version (of the
-- package of a component, or of the package of its CPE name) that a feed says is `affected` or `to_check`
-- (version_match), or holds such a package with no version while a feed names the package (`to_check`); or when the
-- package of its own purl or cpe identifier (ci_package) is in the same case. Retired, disposed and deleted items
-- have none. Then:
-- - an open exposure that is no longer wanted is closed, with its reason: `item_gone` (the item is retired, disposed
--   or deleted); `feed` (the software of the item did not change: the feed did); `fixed` (the item still has a
--   package the vulnerability names, in another version); `list_gone` (no list reaches the item any more, and it has
--   no purl or cpe identifier); else `removed`;
-- - an open exposure that stays gets the flags and the organization of now;
-- - a wanted pair with no open exposure opens a new period.
-- Returns `{opened, closed, updated}`.
create or replace function update_exposures()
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
    -- The package versions that reach each live item: of its lists (the package of the component and of its CPE
    -- name), and of its own identifiers.
    held as (
        select l.ci_id, i.package_version_id
        from live l
        join list_ci x on x.ci_id = l.ci_id
        join software_item i on i.list_id = x.list_id
        where i.package_version_id is not null
        union all
        select l.ci_id, i.cpe_package_version_id
        from live l
        join list_ci x on x.ci_id = l.ci_id
        join software_item i on i.list_id = x.list_id
        where i.cpe_package_version_id is not null
        union all
        select l.ci_id, x.package_version_id
        from live l
        join ci_package x on x.ci_id = l.ci_id
        where x.package_version_id is not null),
    -- The packages with no version that reach each live item.
    no_version as (
        select x.ci_id, i.package_id
        from list_ci x
        join software_item i on i.list_id = x.list_id and i.package_version_id is null and i.package_id is not null
        union all
        select x.ci_id, i.cpe_package_id
        from list_ci x
        join software_item i on i.list_id = x.list_id and i.cpe_package_version_id is null
                             and i.cpe_package_id is not null
        union all
        select x.ci_id, x.package_id from ci_package x where x.package_version_id is null),
    reason as (
        select h.ci_id, m.vuln_id, m.result = 'to_check' as to_check, m.exact
        from held h
        join version_match m on m.package_version_id = h.package_version_id
        where m.result in ('affected', 'to_check')
        union all
        select l.ci_id, a.vuln_id, true, p.scheme <> 'generic' and a.name is not null
        from live l
        join no_version z on z.ci_id = l.ci_id
        join package p on p.id = z.package_id
        cross join lateral package_statements(p.id) a
        where a.status = 'affected')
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
                                 from (select i.package_id
                                       from list_ci x
                                       join software_item i on i.list_id = x.list_id
                                       where x.ci_id = e.ci_id and i.package_id is not null
                                       union
                                       select i.cpe_package_id
                                       from list_ci x
                                       join software_item i on i.list_id = x.list_id
                                       where x.ci_id = e.ci_id and i.cpe_package_id is not null
                                       union
                                       select x.package_id from ci_package x where x.ci_id = e.ci_id) k
                                 cross join lateral package_statements(k.package_id) a
                                 where a.vuln_id = e.vuln_id) then 'fixed'
                    when not exists (select 1 from list_ci x where x.ci_id = e.ci_id)
                         and not exists (select 1 from ci_package x where x.ci_id = e.ci_id) then 'list_gone'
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

-- Replaces vuln.run_match of migration 0048: the items of a list are also taken when the package of the CPE name of a
-- component changed (its version's answer, or a dirty package with no version). Otherwise the same.
-- The matcher (job vuln.match, run by the worker as the owner, in one transaction). One runs at a time (an advisory
-- lock of the transaction). It first puts the packages of the purl and cpe identifiers of items in ci_package
-- (vuln.sync_ci_packages), takes the rows of vuln.dirty, then:
-- 1. matches the versions of the dirty packages (vuln.match_versions); with p_full, of every package;
-- 2. updates the exposures (vuln.update_exposures) of the items whose software changed (dirty items, the items of
--    dirty lists), of the items that hold a version whose answer changed or a dirty package with no version, of the
--    items with an open exposure that are gone or moved to another organization, of the items with a list whose row
--    changed since the last run; with p_full, of every item with a list or an open exposure.
-- With p_full this is the weekly check: on tables that are right, every count but `packages` and `items` is 0.
-- Returns `{packages, versions_changed, items, opened, closed, updated}`.
create or replace function run_match(p_full boolean)
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    n_versions int;
    n_packages int;
    n_items int;
    since timestamptz;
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

    perform sync_ci_packages();  -- its changes go to dirty, taken now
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
    -- The items that hold a version whose answer changed, or a dirty package with no version (of a component, of the
    -- CPE name of a component, or of an identifier of the item).
    insert into vuln_todo_ci (ci_id, inventory)
    select distinct x.ci_id, false
    from vuln_changed_version v
    join software_item i on i.package_version_id = v.package_version_id
    join list_ci x on x.list_id = i.list_id
    union
    select distinct x.ci_id, false
    from vuln_changed_version v
    join software_item i on i.cpe_package_version_id = v.package_version_id
    join list_ci x on x.list_id = i.list_id
    union
    select distinct x.ci_id, false
    from vuln_todo_package t
    join software_item i on i.package_id = t.package_id and i.package_version_id is null
    join list_ci x on x.list_id = i.list_id
    union
    select distinct x.ci_id, false
    from vuln_todo_package t
    join software_item i on i.cpe_package_id = t.package_id and i.cpe_package_version_id is null
    join list_ci x on x.list_id = i.list_id
    union
    select x.ci_id, false
    from vuln_changed_version v
    join ci_package x on x.package_version_id = v.package_version_id
    union
    select x.ci_id, false
    from vuln_todo_package t
    join ci_package x on x.package_id = t.package_id and x.package_version_id is null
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
        insert into vuln_todo_ci (ci_id, inventory)
        select x.ci_id, false from list_ci x
        union
        select x.ci_id, false from ci_package x
        on conflict do nothing;
    else
        -- The items with a list whose row changed since the last run (with the margin): an item that comes back.
        select m.items_seen_at - interval '15 minutes' into since from match_mark m where m.id;
        insert into vuln_todo_ci (ci_id, inventory)
        select x.ci_id, false
        from (select l.ci_id from list_ci l union select p.ci_id from ci_package p) x
        join cmdb.ci c on c.id = x.ci_id
        where since is null or c.updated_at >= since
        on conflict do nothing;
    end if;
    update match_mark set items_seen_at = now() where id;
    select count(*) into n_items from vuln_todo_ci;
    analyze vuln_todo_ci;

    done := update_exposures();
    return jsonb_build_object('packages', n_packages, 'versions_changed', n_versions, 'items', n_items) || done;
end $$;

-- Replaces vuln.load_list of migration 0048: the CPE name of a component that has a purl gives its item the package
-- of its CPE product (software_item.cpe_package_id and cpe_package_version_id), so the list is matched by CPE; the
-- CPE product given to the package itself (the first one seen) is kept for people only. Otherwise the same.
-- Load document p_doc (kind `sbom` or `packages`) as the list of source p_source for one subject: the item p_ci, or the
-- artifact with the hash p_hash of kind p_hash_kind. p_record and p_run are the record of recon that holds the
-- document and its run; p_org the owner of the list. Runs as the caller (row level security, the grants of
-- cairn_scoped).
-- - The same document as the list holds (sha256 of the JSON value): nothing changes but the items the list reaches.
-- - Else every component of the SBOM (also nested ones, under `components`, `metadata.component.components`, at most
--   32 levels and 50,000 components) is read: its purl (vuln.parse_purl; the version of the component when the purl
--   has none), name, version, CPE, scope, `bom-ref` and first location. A component whose purl can be read is
--   identified: its package and version are added when the estate does not have them yet. A component without a purl
--   but with a CPE name is the package of its CPE product. A component with neither is kept by name and version,
--   counted as not identified, and never matched. A component with a purl and a CPE name also gets the package of
--   its CPE product (`pkg:cpe/<vendor>/<product>`), in the version of the CPE name, else of the component. The same
--   package version twice in a document is one item. `direct`: the main component (`metadata.component`) depends on
--   it in `dependencies`.
-- - The items of the list are replaced: what the new document no longer has goes, what is new comes, the rest stays.
-- Raises CMD01 with a plain message for a document that cannot be loaded. Returns `{list_id, result}` (result:
-- created, replaced or unchanged).
create or replace function load_list(p_source smallint, p_record bigint, p_run bigint, p_kind text, p_doc jsonb, p_ci uuid,
                          p_hash_kind text, p_hash text, p_org uuid)
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    l software_list;
    v_hash bytea := sha256(convert_to(p_doc::text, 'UTF8'));
    problem text := document_problem(p_kind, p_doc);
    total int;
    unknown int;
    deepest int;
    main_ref text;
    has_deps boolean := false;
    direct_refs text[] := '{}';
    v_result text;
begin
    if problem is not null then
        raise exception '%', problem using errcode = 'CMD01';
    end if;
    select * into l from software_list x
    where x.source_id = p_source
      and (x.subject_ci_id = p_ci or (x.subject_hash_kind = p_hash_kind and x.subject_hash = p_hash))
    for update;
    if l.id is not null and l.doc_hash = v_hash and l.kind = p_kind then
        perform refresh_list_ci(l.id);
        return jsonb_build_object('list_id', l.id, 'result', 'unchanged');
    end if;

    -- 1. The components (or package URLs) of the document.
    if to_regclass('pg_temp.vuln_load') is null then
        create temp table vuln_load (
            n                      bigint primary key,
            depth                  int not null,
            purl                   text,
            name                   text,
            version                text,
            cpe                    text,
            ref                    text,
            scope                  text,
            location               text,
            ecosystem              text,
            namespace              text,
            pname                  text,
            distro                 text,
            purl_base              text,
            scheme                 text,
            pversion               text,
            package_id             bigint,
            package_version_id     bigint,
            item_key               text,
            c_ecosystem            text,
            c_namespace            text,
            c_name                 text,
            c_distro               text,
            c_purl_base            text,
            c_scheme               text,
            c_version              text,
            cpe_package_id         bigint,
            cpe_package_version_id bigint
        ) on commit drop;
    end if;
    delete from vuln_load;
    if p_kind = 'sbom' then
        insert into vuln_load (n, depth, purl, name, version, cpe, ref, scope, location)
        with recursive comp(c, depth) as (
            select e.value, 1
            from jsonb_array_elements(vuln.array_or_empty(p_doc -> 'components')
                                      || vuln.array_or_empty(p_doc #> '{metadata,component,components}')) e
            union all
            select e.value, comp.depth + 1
            from comp
            cross join lateral jsonb_array_elements(vuln.array_or_empty(comp.c -> 'components')) e
            where comp.depth <= 32 and jsonb_typeof(comp.c) = 'object')
        select row_number() over (), comp.depth, vuln.text_or_null(comp.c -> 'purl'),
               left(nullif(btrim(vuln.text_or_null(comp.c -> 'name')), ''), 1000),
               case when length(btrim(vuln.text_or_null(comp.c -> 'version'))) between 1 and 256
                    then btrim(vuln.text_or_null(comp.c -> 'version')) end,
               case when length(vuln.text_or_null(comp.c -> 'cpe')) <= 1000 then vuln.text_or_null(comp.c -> 'cpe') end,
               left(vuln.text_or_null(comp.c -> 'bom-ref'), 1000),
               case when vuln.text_or_null(comp.c -> 'scope') in ('required', 'optional', 'excluded')
                    then vuln.text_or_null(comp.c -> 'scope') end,
               left(vuln.text_or_null(comp.c #> '{evidence,occurrences,0,location}'), 1000)
        from comp
        where jsonb_typeof(comp.c) = 'object';
    else
        insert into vuln_load (n, depth, purl)
        select e.ordinality, 1, vuln.text_or_null(e.value)
        from jsonb_array_elements(p_doc -> 'packages') with ordinality e;
    end if;
    select count(*), coalesce(max(depth), 0) into total, deepest from vuln_load;
    if deepest > 32 then
        raise exception 'the components of the SBOM are nested more than 32 levels deep' using errcode = 'CMD01';
    end if;
    if total > 50000 then
        raise exception 'the SBOM has more than 50,000 components' using errcode = 'CMD01';
    end if;

    -- 2. Package URLs, in the normal form of vuln.parse_purl. A version longer than 256 characters is not kept.
    update vuln_load t set (ecosystem, namespace, pname, distro, purl_base, scheme, pversion) = (
        select x.ecosystem, x.namespace, x.name, x.distro, x.purl_base, x.scheme,
               case when length(coalesce(x.version, t.version)) <= 256 then coalesce(x.version, t.version) end
        from parse_purl(t.purl) x)
    where t.purl is not null;
    -- A component with a CPE name and no purl that can be read: the package of its CPE product, in the version of the
    -- CPE, else of the component.
    update vuln_load t set (ecosystem, namespace, pname, distro, purl_base, scheme, pversion) = (
        select x.ecosystem, x.namespace, x.name, x.distro, x.purl_base, x.scheme,
               case when length(coalesce(x.version, t.version)) <= 256 then coalesce(x.version, t.version) end
        from parse_purl(cpe_purl(t.cpe)) x)
    where t.purl_base is null and t.cpe is not null and cpe_purl(t.cpe) is not null;
    select count(*) into unknown from vuln_load where purl_base is null;
    -- A component with a purl and a CPE name: the package of its CPE product too, in the version of the CPE name, else
    -- of the component.
    update vuln_load t set (c_ecosystem, c_namespace, c_name, c_distro, c_purl_base, c_scheme, c_version) = (
        select x.ecosystem, x.namespace, x.name, x.distro, x.purl_base, x.scheme,
               case when length(coalesce(x.version, t.pversion)) <= 256 then coalesce(x.version, t.pversion) end
        from parse_purl(cpe_purl(t.cpe)) x)
    where t.purl_base is not null and t.ecosystem <> 'cpe' and t.cpe is not null and cpe_purl(t.cpe) is not null;

    -- 3. Packages and versions the estate does not have yet (as vuln.add_packages). Each step is its own statement: the
    --    second one sees the rows another transaction added in between.
    insert into package (ecosystem, namespace, name, distro, purl_base, scheme)
    select distinct on (u.purl_base) u.ecosystem, u.namespace, u.pname, u.distro, u.purl_base, u.scheme
    from (select t.ecosystem, t.namespace, t.pname, t.distro, t.purl_base, t.scheme
          from vuln_load t
          where t.purl_base is not null
          union all
          select t.c_ecosystem, t.c_namespace, t.c_name, t.c_distro, t.c_purl_base, t.c_scheme
          from vuln_load t
          where t.c_purl_base is not null) u
    order by u.purl_base
    on conflict do nothing;
    update vuln_load t set package_id = p.id from package p where p.purl_base = t.purl_base;
    update vuln_load t set cpe_package_id = p.id from package p where p.purl_base = t.c_purl_base;
    insert into package_version (package_id, version, key_rev)
    select distinct u.package_id, u.version, 0::smallint
    from (select t.package_id, t.pversion as version from vuln_load t
          where t.package_id is not null and t.pversion is not null
          union all
          select t.cpe_package_id, t.c_version from vuln_load t
          where t.cpe_package_id is not null and t.c_version is not null) u
    on conflict (package_id, version) do nothing;
    update vuln_load t set package_version_id = v.id
    from package_version v
    where v.package_id = t.package_id and v.version = t.pversion;
    update vuln_load t set cpe_package_version_id = v.id
    from package_version v
    where v.package_id = t.cpe_package_id and v.version = t.c_version;
    -- A package that has no CPE product gets the one of the first component with a purl and a CPE name, for people
    -- only: it is never matched (ADR 0045). Never changed after (the policy package_cpe).
    update package p set cpe_vendor = c.vendor, cpe_product = c.product
    from (select distinct on (t.package_id) t.package_id, x.vendor, x.product
          from vuln_load t
          cross join lateral parse_cpe(t.cpe) x
          where t.package_id is not null and t.purl is not null and t.cpe is not null and x.product is not null
            and length(x.vendor) <= 200 and length(x.product) <= 200
          order by t.package_id, t.n) c
    where p.id = c.package_id and p.cpe_vendor is null;
    update vuln_load set item_key = case
        when package_version_id is not null then 'v' || package_version_id
        when package_id is not null then 'p' || package_id
        when name is not null then 'n' || md5(jsonb_build_array(name, version)::text) end;

    -- 4. Direct dependencies: what the main component depends on, when the SBOM says.
    main_ref := vuln.text_or_null(p_doc #> '{metadata,component,bom-ref}');
    if p_kind = 'sbom' and main_ref is not null then
        select count(*) > 0, coalesce(array_agg(distinct vuln.text_or_null(d.value))
            filter (where vuln.text_or_null(d.value) is not null),
                                      '{}')
        into has_deps, direct_refs
        from jsonb_array_elements(vuln.array_or_empty(p_doc -> 'dependencies')) e
        left join lateral jsonb_array_elements(vuln.array_or_empty(e.value -> 'dependsOn')) d on true
        where jsonb_typeof(e.value) = 'object' and vuln.text_or_null(e.value -> 'ref') = main_ref;
    end if;

    -- 5. The list, then its items.
    if l.id is null then
        insert into software_list (source_id, record_id, run_id, kind, subject_ci_id, subject_hash_kind, subject_hash,
                                   org_id, subject_name, subject_version, format, spec_version, serial, doc_hash,
                                   item_count, unidentified_count, received_by, change_set_id)
        values (p_source, p_record, p_run, p_kind, p_ci, p_hash_kind, p_hash, p_org,
                left(vuln.text_or_null(p_doc #> '{metadata,component,name}'), 1000),
                case when length(vuln.text_or_null(p_doc #> '{metadata,component,version}')) <= 256
                     then vuln.text_or_null(p_doc #> '{metadata,component,version}') end,
                case when p_kind = 'sbom' then 'CycloneDX' end,
                case when p_kind = 'sbom' then vuln.text_or_null(p_doc -> 'specVersion') end,
                case when length(vuln.text_or_null(p_doc -> 'serialNumber')) <= 200
                    then vuln.text_or_null(p_doc -> 'serialNumber') end,
                v_hash, total, unknown, current_actor(),
                nullif(current_setting('cmdb.change_set_id', true), '')::bigint)
        returning * into l;
        v_result := 'created';
    else
        update software_list set
            record_id = p_record, run_id = p_run, kind = p_kind, org_id = p_org,
            subject_name = left(vuln.text_or_null(p_doc #> '{metadata,component,name}'), 1000),
            subject_version = case when length(vuln.text_or_null(p_doc #> '{metadata,component,version}')) <= 256
                                   then vuln.text_or_null(p_doc #> '{metadata,component,version}') end,
            format = case when p_kind = 'sbom' then 'CycloneDX' end,
            spec_version = case when p_kind = 'sbom' then vuln.text_or_null(p_doc -> 'specVersion') end,
            serial = case when length(vuln.text_or_null(p_doc -> 'serialNumber')) <= 200
                          then vuln.text_or_null(p_doc -> 'serialNumber') end,
            doc_hash = v_hash, item_count = total, unidentified_count = unknown, received_at = now(),
            received_by = current_actor(),
            change_set_id = nullif(current_setting('cmdb.change_set_id', true), '')::bigint
        where id = l.id;
        v_result := 'replaced';
    end if;
    delete from software_item i
    where i.list_id = l.id and not exists (select 1 from vuln_load t where t.item_key = i.item_key);
    -- The package of the CPE name: of the first component of the item that has one (package and version together).
    insert into software_item (list_id, item_key, package_id, package_version_id, name, version, cpe, direct, scope,
                               location, cpe_package_id, cpe_package_version_id)
    select l.id, t.item_key, min(t.package_id), min(t.package_version_id),
           case when min(t.package_id) is null then min(t.name) end,
           case when min(t.package_id) is null then min(t.version) end,
           min(t.cpe),
           case when has_deps then bool_or(coalesce(t.ref = any (direct_refs), false)) end,
           case when bool_or(t.scope = 'required') then 'required'
                when bool_or(t.scope = 'optional') then 'optional'
                when bool_or(t.scope = 'excluded') then 'excluded' end,
           min(t.location),
           (array_agg(t.cpe_package_id order by t.n) filter (where t.cpe_package_id is not null))[1],
           (array_agg(t.cpe_package_version_id order by t.n) filter (where t.cpe_package_id is not null))[1]
    from vuln_load t
    where t.item_key is not null
    group by t.item_key
    on conflict (list_id, item_key) do update set
        cpe = excluded.cpe, direct = excluded.direct, scope = excluded.scope, location = excluded.location,
        cpe_package_id = excluded.cpe_package_id, cpe_package_version_id = excluded.cpe_package_version_id
    where (software_item.cpe, software_item.direct, software_item.scope, software_item.location,
           software_item.cpe_package_id, software_item.cpe_package_version_id)
          is distinct from (excluded.cpe, excluded.direct, excluded.scope, excluded.location,
                            excluded.cpe_package_id, excluded.cpe_package_version_id);
    perform refresh_list_ci(l.id);
    return jsonb_build_object('list_id', l.id, 'result', v_result);
end $$;

-- The items of the lists already loaded: the package of the CPE name of each component with a purl. The packages with
-- a purl that were matched by the CPE product an SBOM gave them are matched again, without it. The triggers note the
-- lists and the new versions in vuln.dirty; the next run of the matcher (queued here) does the rest.
create temp table vuln_cpe_twin on commit drop as
select i.list_id, i.item_key, x.ecosystem, x.namespace, x.name, x.distro, x.purl_base, x.scheme,
       case when length(coalesce(x.version, pv.version)) <= 256 then coalesce(x.version, pv.version) end as version,
       null::bigint as package_id, null::bigint as package_version_id
from software_item i
join package p on p.id = i.package_id and p.ecosystem <> 'cpe'
left join package_version pv on pv.id = i.package_version_id
cross join lateral parse_purl(cpe_purl(i.cpe)) x
where i.cpe is not null and x.purl_base is not null;

insert into package (ecosystem, namespace, name, distro, purl_base, scheme)
select distinct on (t.purl_base) t.ecosystem, t.namespace, t.name, t.distro, t.purl_base, t.scheme
from vuln_cpe_twin t
order by t.purl_base
on conflict do nothing;
update vuln_cpe_twin t set package_id = p.id from package p where p.purl_base = t.purl_base;
insert into package_version (package_id, version, key_rev)
select distinct t.package_id, t.version, 0::smallint from vuln_cpe_twin t where t.version is not null
on conflict (package_id, version) do nothing;
update vuln_cpe_twin t set package_version_id = v.id
from package_version v
where v.package_id = t.package_id and v.version = t.version;
update software_item i set cpe_package_id = t.package_id, cpe_package_version_id = t.package_version_id
from vuln_cpe_twin t
where i.list_id = t.list_id and i.item_key = t.item_key;

insert into dirty (package_id)
select p.id from package p where p.ecosystem <> 'cpe' and p.cpe_product is not null;

-- 2. Decisions ----------------------------------------------------------------------------------------------------------

create table decision (
    id                   bigint generated always as identity primary key,
    vuln_id              bigint not null references vulnerability on delete cascade,
    ci_id                uuid not null references cmdb.ci on delete cascade,
    org_id               uuid not null,  -- the organization of the item when decided; a party.organization_info
    status               text not null
        check (status in ('not_affected', 'false_positive', 'mitigated', 'risk_accepted', 'confirmed')),
    justification        text check (justification in (
        'code_not_present', 'code_not_reachable', 'requires_configuration', 'requires_dependency',
        'requires_environment', 'protected_by_compiler', 'protected_at_runtime', 'protected_at_perimeter',
        'protected_by_mitigating_control')),
    note                 text not null check (btrim(note) <> '' and length(note) <= 4000),
    expires_at           timestamptz,
    decided_by           text not null,
    decided_at           timestamptz not null default now(),
    change_set_id        bigint,
    revoked_by           text,
    revoked_at           timestamptz,
    revoke_change_set_id bigint,
    source_id            smallint references recon.source,  -- null: a person, by hand; later a VEX file
    check ((status = 'not_affected') = (justification is not null)),
    check (status not in ('risk_accepted', 'mitigated') or expires_at is not null),
    check (expires_at is null or (expires_at > decided_at and expires_at <= decided_at + interval '1 year')),
    check ((revoked_at is null) = (revoked_by is null)),
    check (revoked_at is null or revoked_at >= decided_at)
);
comment on table decision is
    'What a person says about a vulnerability on an item (VEX). Never changed or deleted: revoked, then made again';
comment on column decision.status is
    'not_affected, false_positive: the exposure leaves the open lists; mitigated, risk_accepted: it stays, lower, '
    'until expires_at; confirmed: the item is affected';
comment on column decision.justification is 'For not_affected: why, from the CycloneDX VEX list';
comment on column decision.expires_at is
    'After it the decision no longer applies and the exposure counts as open again. Required for mitigated and '
    'risk_accepted; at most one year after the decision';
create index decision_pair on decision (ci_id, vuln_id, decided_at desc);
create index decision_vuln on decision (vuln_id, decided_at desc);
create index decision_recent on decision (decided_at desc);

-- A decision is never changed or deleted: it is revoked once (who, when, the change set), and that is all. It goes
-- only with its item or its vulnerability (a delete that cascades).
create function trg_decision_frozen() returns trigger
language plpgsql set search_path = vuln, public as $$
declare
    v_class smallint;
begin
    if tg_op = 'DELETE' then
        if exists (select 1 from cmdb.ci c where c.id = old.ci_id)
           and exists (select 1 from vuln.vulnerability v where v.id = old.vuln_id) then
            raise exception 'a decision is never deleted: revoke it' using errcode = 'CMD01';
        end if;
        return old;
    end if;
    if old.revoked_at is not null then
        raise exception 'the decision is already revoked' using errcode = 'CMD01';
    end if;
    if new.revoked_at is null
       or (new.id, new.vuln_id, new.ci_id, new.org_id, new.status, new.justification, new.note, new.expires_at,
           new.decided_by, new.decided_at, new.change_set_id, new.source_id)
          is distinct from (old.id, old.vuln_id, old.ci_id, old.org_id, old.status, old.justification, old.note,
                            old.expires_at, old.decided_by, old.decided_at, old.change_set_id, old.source_id) then
        raise exception 'a decision is never changed: revoke it and make a new one' using errcode = 'CMD01';
    end if;
    -- A revocation by a request (vuln.revoke_decisions, or a scoped caller's own update): the right to update the
    -- item and write access to the organization of the decision; who and when are the caller and now.
    if rights.current_roles() is not null or current_user = 'cairn_scoped' then
        select c.class_id into v_class from cmdb.ci c where c.id = old.ci_id;
        if v_class is null then
            raise exception 'no such item' using errcode = 'CMD01';
        end if;
        perform rights.check_right(v_class, 'update');
        if not rights.may_write_org(old.org_id) then
            raise exception 'you have no write access to the organization of the item' using errcode = 'CMD03';
        end if;
        new.revoked_by := current_actor();
        new.revoked_at := greatest(now(), old.decided_at);
        new.revoke_change_set_id := nullif(current_setting('cmdb.change_set_id', true), '')::bigint;
    end if;
    return new;
end $$;

create trigger decision_frozen before update or delete on decision
for each row execute function trg_decision_frozen();

-- A new decision, also one a scoped caller inserts without vuln.decide: the same rules as vuln.decide. The item is one
-- the caller reads, not deleted, and the decision names its organization of now; the class right `update` and write
-- access to that organization (CMD03). For a request (a caller with roles, or the role cairn_scoped), who and when are
-- the caller, now and the change set, and the decision is not revoked, has no source and needs an open exposure; the
-- owner (the worker, a later VEX source) writes what it says.
create function trg_decision_add() returns trigger
language plpgsql set search_path = vuln, public as $$
declare
    item record;
begin
    select c.org_id, c.class_id, c.deleted_at into item from cmdb.ci c where c.id = new.ci_id;
    if item.class_id is null or item.deleted_at is not null or item.org_id is distinct from new.org_id then
        raise exception 'a decision names an item, not deleted, in its organization of now' using errcode = 'CMD01';
    end if;
    perform rights.check_right(item.class_id, 'update');
    if not rights.may_write_org(item.org_id) then
        raise exception 'you have no write access to the organization of the item' using errcode = 'CMD03';
    end if;
    if rights.current_roles() is not null or current_user = 'cairn_scoped' then
        new.decided_by := current_actor();
        new.decided_at := now();
        new.change_set_id := nullif(current_setting('cmdb.change_set_id', true), '')::bigint;
        new.revoked_by := null;
        new.revoked_at := null;
        new.revoke_change_set_id := null;
        new.source_id := null;
        if not exists (select 1 from exposure e
                       where e.ci_id = new.ci_id and e.vuln_id = new.vuln_id and e.closed_at is null) then
            raise exception 'the item has no open exposure to this vulnerability' using errcode = 'CMD01';
        end if;
    end if;
    return new;
end $$;

create trigger decision_add before insert on decision
for each row execute function trg_decision_add();

-- The decision that applies to each item and vulnerability now: the newest one that is not revoked and not expired,
-- made while the item was in its organization of now (a decision of another unit does not follow a moved item). Read
-- as the caller: the policies of decision and cmdb.ci apply.
create view current_decision with (security_invoker = true) as
select distinct on (d.ci_id, d.vuln_id) d.*
from vuln.decision d
join cmdb.ci c on c.id = d.ci_id and c.org_id = d.org_id
where d.revoked_at is null and (d.expires_at is null or d.expires_at > now())
order by d.ci_id, d.vuln_id, d.decided_at desc, d.id desc;
comment on view current_decision is
    'The decision in force per item and vulnerability: the newest one not revoked, not expired, of the organization '
    'of the item';

alter table decision enable row level security;
grant select, insert on decision to cairn_scoped;
grant update (revoked_by, revoked_at, revoke_change_set_id) on decision to cairn_scoped;
grant usage on sequence decision_id_seq to cairn_scoped;
grant select on current_decision to cairn_scoped;
create policy decision_read on decision for select to cairn_scoped
    using (org_id = any ((select rights.read_orgs())::uuid[]));
create policy decision_add on decision for insert to cairn_scoped
    with check (org_id = any ((select rights.write_orgs())::uuid[]));
create policy decision_revoke on decision for update to cairn_scoped
    using (org_id = any ((select rights.write_orgs())::uuid[]))
    with check (org_id = any ((select rights.write_orgs())::uuid[]));

-- A decision as JSON: what it says, who made it and when, and its revocation.
create function decision_json(d decision)
returns jsonb language sql stable set search_path = vuln, public as $$
    select jsonb_build_object(
        'id', d.id, 'status', d.status, 'justification', d.justification, 'note', d.note, 'expires_at', d.expires_at,
        'decided_by', d.decided_by, 'decided_at', d.decided_at, 'revoked_by', d.revoked_by, 'revoked_at', d.revoked_at)
$$;

-- The decisions p_ids that the caller reads, as a JSON array, newest first: each with its vulnerability, its item
-- (read as the caller: a decision on an item the caller may not read is left out), its state (`in_force`: it applies
-- now; `replaced`: a newer one applies, or the item moved to another organization; `expired`; `revoked`), and
-- whether the caller may revoke it (the class right `update` on the item and write access to its organization).
create function decision_list_json(p_ids bigint[])
returns jsonb language sql stable set search_path = vuln, public as $$
    select coalesce(jsonb_agg(decision_json(d) || jsonb_build_object(
               'code', v.code,
               'ci', jsonb_build_object('id', c.id, 'name', c.name, 'class_label', k.label,
                                        'organization_id', d.org_id,
                                        'organization_name', party.organization_name(d.org_id)),
               'state', case when d.revoked_at is not null then 'revoked'
                             when d.expires_at <= now() then 'expired'
                             when x.id is not null then 'in_force'
                             else 'replaced' end,
               'may_revoke', d.revoked_at is null and rights.may(c.class_id, 'update')
                             and rights.may_write_org(d.org_id))
               order by d.decided_at desc, d.id desc), '[]')
    from decision d
    join cmdb.ci c on c.id = d.ci_id
    join cmdb.ci_class k on k.id = c.class_id
    join vulnerability v on v.id = d.vuln_id
    left join current_decision x on x.id = d.id
    where d.id = any (p_ids)
$$;

-- Records decision p_status on vulnerability p_code (its code or an alias) for the items p_cis (1 to 500), as the
-- caller (owner question 3: a person who may update the item). Each item is checked on its own, and nothing is
-- written unless every one passes:
-- - the caller reads it (else the answer is null: 404, as for an unknown vulnerability);
-- - the class right `update` and write access to its organization (CMD03);
-- - it is not deleted and has an open exposure to the vulnerability (CMD01).
-- The input (CMD01): `not_affected` needs a justification of the VEX list, and only it takes one; a note is
-- required; `risk_accepted` and `mitigated` need an end date; an end date is in the future, at most one year away.
-- Returns the new decisions (vuln.decision_list_json).
create function decide(p_code text, p_cis uuid[], p_status text, p_justification text, p_note text,
                       p_expires timestamptz)
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    v_id bigint := vuln_by_code(p_code);
    v_cis uuid[] := array(select distinct u.id from unnest(p_cis) u(id) where u.id is not null);
    item record;
    ids bigint[];
begin
    if p_status is null
       or p_status not in ('not_affected', 'false_positive', 'mitigated', 'risk_accepted', 'confirmed') then
        raise exception 'unknown decision' using errcode = 'CMD01';
    end if;
    if p_status = 'not_affected' and p_justification is null then
        raise exception 'say why the item is not affected (a justification)' using errcode = 'CMD01';
    end if;
    if p_status <> 'not_affected' and p_justification is not null then
        raise exception 'only a decision "not affected" takes a justification' using errcode = 'CMD01';
    end if;
    if p_note is null or btrim(p_note) = '' then
        raise exception 'a note is required' using errcode = 'CMD01';
    end if;
    if length(p_note) > 4000 then
        raise exception 'the note is longer than 4,000 characters' using errcode = 'CMD01';
    end if;
    if p_status in ('risk_accepted', 'mitigated') and p_expires is null then
        raise exception 'an accepted risk or a mitigation needs an end date' using errcode = 'CMD01';
    end if;
    if p_expires is not null and p_expires <= now() then
        raise exception 'the end date must be in the future' using errcode = 'CMD01';
    end if;
    if p_expires > now() + interval '1 year' then
        raise exception 'the end date is at most one year away' using errcode = 'CMD01';
    end if;
    if cardinality(v_cis) not between 1 and 500 then
        raise exception 'name 1 to 500 items' using errcode = 'CMD01';
    end if;
    if v_id is null or (select count(*) from cmdb.ci c where c.id = any (v_cis)) < cardinality(v_cis) then
        return null;
    end if;
    for item in
        select c.id, c.name, c.class_id, c.org_id, c.deleted_at from cmdb.ci c where c.id = any (v_cis) order by c.id
    loop
        perform rights.check_right(item.class_id, 'update');
        if not rights.may_write_org(item.org_id) then
            raise exception 'you have no write access to the organization of the item %', item.name
                using errcode = 'CMD03';
        end if;
        if item.deleted_at is not null then
            raise exception 'the item % is deleted', item.name using errcode = 'CMD01';
        end if;
        if not exists (select 1 from exposure e where e.ci_id = item.id and e.vuln_id = v_id and e.closed_at is null)
        then
            raise exception 'the item % has no open exposure to this vulnerability', item.name using errcode = 'CMD01';
        end if;
    end loop;
    with added as (
        insert into decision (vuln_id, ci_id, org_id, status, justification, note, expires_at, decided_by,
                              change_set_id)
        select v_id, c.id, c.org_id, p_status, p_justification, btrim(p_note), p_expires, current_actor(),
               nullif(current_setting('cmdb.change_set_id', true), '')::bigint
        from cmdb.ci c
        where c.id = any (v_cis)
        returning decision.id)
    select array_agg(a.id) into ids from added a;
    return decision_list_json(ids);
end $$;

-- Revokes the decisions p_ids (1 to 500), as the caller. Each is checked on its own, and nothing is written unless
-- every one passes: the caller reads it and its item (else the answer is null: 404); the class right `update` on the
-- item and write access to the organization of the decision (CMD03); it is not revoked yet (CMD01). Returns them
-- (vuln.decision_list_json).
create function revoke_decisions(p_ids bigint[])
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    v_ids bigint[] := array(select distinct u.id from unnest(p_ids) u(id) where u.id is not null);
    d record;
begin
    if cardinality(v_ids) not between 1 and 500 then
        raise exception 'name 1 to 500 decisions' using errcode = 'CMD01';
    end if;
    if (select count(*) from decision x join cmdb.ci c on c.id = x.ci_id where x.id = any (v_ids))
       < cardinality(v_ids) then
        return null;
    end if;
    for d in
        select x.id, x.org_id, x.revoked_at, c.class_id, c.name
        from decision x join cmdb.ci c on c.id = x.ci_id
        where x.id = any (v_ids)
        order by x.id
    loop
        perform rights.check_right(d.class_id, 'update');
        if not rights.may_write_org(d.org_id) then
            raise exception 'you have no write access to the organization of the item %', d.name
                using errcode = 'CMD03';
        end if;
        if d.revoked_at is not null then
            raise exception 'the decision on the item % is already revoked', d.name using errcode = 'CMD01';
        end if;
    end loop;
    update decision set revoked_by = current_actor(), revoked_at = now(),
                        revoke_change_set_id = nullif(current_setting('cmdb.change_set_id', true), '')::bigint
    where id = any (v_ids);
    return decision_list_json(v_ids);
end $$;

-- The decisions the caller reads, newest first, a page of them (vuln.decision_list_json), with their total. Filters
-- (null for none): p_code (a vulnerability, by its code or an alias: null when there is none, 404), p_ci (an item),
-- p_orgs (the organizations of the decisions, already with their subtree). Revoked, expired and replaced decisions
-- are in it: this is the history.
create function decisions_json(p_code text, p_ci uuid, p_orgs uuid[], p_limit int, p_offset int)
returns jsonb language sql stable set search_path = vuln, public set jit = off as $$
    with target as (
        select vuln_by_code(p_code) as id),
    found as materialized (
        select d.id, d.decided_at
        from decision d
        join cmdb.ci c on c.id = d.ci_id
        where (p_code is null or d.vuln_id = (select t.id from target t))
          and (p_ci is null or d.ci_id = p_ci)
          and (p_orgs is null or d.org_id = any (p_orgs)))
    select case when p_code is null or (select t.id from target t) is not null then jsonb_build_object(
        'total', (select count(*) from found), 'limit', p_limit, 'offset', p_offset,
        'items', decision_list_json(array(select f.id from found f order by f.decided_at desc, f.id desc
                                          limit p_limit offset p_offset))) end
$$;

-- 3. Reading, with the decisions ------------------------------------------------------------------------------------------

-- Replaces vuln.exposure_json of migration 0048: the decision that applies to the exposure (`decision`, null for
-- none), and the reasons also name the package of the CPE name of a component. Otherwise the same.
-- An exposure as JSON, read as the caller: the vulnerability (with its EPSS score), the period, the decision in force
-- (vuln.current_decision), and, while it is open, why: each version (or package with no version) of a list that
-- reaches the item (the package of a component or of its CPE name), or of a purl or cpe identifier of the item, that
-- a feed names, with the feed, the result and the first fixed version.
create or replace function exposure_json(e exposure)
returns jsonb language sql stable set search_path = vuln, public as $$
    select jsonb_build_object(
        'id', e.id, 'opened_at', e.opened_at, 'closed_at', e.closed_at, 'close_reason', e.close_reason,
        'to_check', e.to_check, 'exact', e.exact,
        'decision', (select jsonb_build_object('id', d.id, 'status', d.status, 'justification', d.justification,
                                               'note', d.note, 'expires_at', d.expires_at, 'decided_by', d.decided_by,
                                               'decided_at', d.decided_at)
                     from current_decision d where d.ci_id = e.ci_id and d.vuln_id = e.vuln_id),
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
                cross join lateral (values (i.package_version_id), (i.cpe_package_version_id)) h(package_version_id)
                join package_version pv on pv.id = h.package_version_id
                join package p on p.id = pv.package_id
                join version_match m on m.package_version_id = pv.id and m.vuln_id = e.vuln_id
                join software_list l on l.id = x.list_id
                join recon.source s on s.id = l.source_id
                where x.ci_id = e.ci_id and m.result in ('affected', 'to_check')
                union all
                select p.purl_base, pv.version, pv.version_key, m.result, m.feed, m.fixed_version, m.exact, null,
                       'identifier', case x.kind when 'cpe' then 'CPE identifier of the item'
                                                 else 'Package URL identifier of the item' end
                from ci_package x
                join package_version pv on pv.id = x.package_version_id
                join package p on p.id = pv.package_id
                join version_match m on m.package_version_id = pv.id and m.vuln_id = e.vuln_id
                where x.ci_id = e.ci_id and m.result in ('affected', 'to_check')
                union all
                select distinct on (z.list_id, p.id, a.feed) p.purl_base, null, null, 'to_check', a.feed, null,
                       p.scheme <> 'generic' and a.name is not null, z.list_id, z.source, z.source_label
                from (select x.list_id, i.package_id, s.code as source, s.label as source_label
                      from list_ci x
                      join software_item i on i.list_id = x.list_id and i.package_version_id is null
                      join software_list l on l.id = x.list_id
                      join recon.source s on s.id = l.source_id
                      where x.ci_id = e.ci_id
                      union all
                      select x.list_id, i.cpe_package_id, s.code, s.label
                      from list_ci x
                      join software_item i on i.list_id = x.list_id and i.cpe_package_id is not null
                                           and i.cpe_package_version_id is null
                      join software_list l on l.id = x.list_id
                      join recon.source s on s.id = l.source_id
                      where x.ci_id = e.ci_id
                      union all
                      select null, x.package_id, 'identifier',
                             case x.kind when 'cpe' then 'CPE identifier of the item'
                                         else 'Package URL identifier of the item' end
                      from ci_package x
                      where x.ci_id = e.ci_id and x.package_version_id is null) z
                join package p on p.id = z.package_id
                cross join lateral package_statements(p.id) a
                where a.status = 'affected' and a.vuln_id = e.vuln_id) r) else '[]'::jsonb end)
$$;

-- Replaces vuln.ci_vulnerabilities_json of migration 0048 (dropped: a new last parameter): the decisions. Otherwise
-- the same.
drop function ci_vulnerabilities_json(uuid, boolean, text, int, int);

-- The vulnerabilities of item p_ci, as the caller reads them: its exposures (p_state: `open`, `closed` or `all`) and,
-- with p_dependencies, those of every item it depends on (cmdb.depends_on_set_full, the reviewed walk of the full
-- graph, joined to cmdb.ci as the caller: an item of another organization is only counted in `hidden_dependencies`,
-- never named, and its exposures are not read). p_decision: `open` (the default) leaves out the exposures decided
-- `not_affected` or `false_positive` (vuln.current_decision), `dismissed` keeps only those, `all` keeps every one.
-- Known exploited first, then by EPSS, CVSS, nearest item and id; an accepted risk or a mitigation after the others,
-- and the dismissed ones last. With the counts of open exposures, of those to check and of those dismissed (not in
-- the filter), each exposure with its decision and whether the caller may decide on its item (the class right
-- `update` and write access to its organization), and the date of the data of each feed. Null when the caller may
-- not read the item.
-- No JIT: the walk is estimated at 1,000 items, which made the planner compile this small read (0.5 s).
create function ci_vulnerabilities_json(p_ci uuid, p_dependencies boolean, p_state text, p_limit int, p_offset int,
                                        p_decision text default 'open')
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
    every_row as materialized (
        select x.e, s.depth, x.kev_added, x.epss, x.cvss_score, x.status,
               coalesce(x.status in ('not_affected', 'false_positive'), false) as dismissed,
               coalesce(x.status in ('risk_accepted', 'mitigated'), false) as accepted
        from shown s
        cross join lateral (
            select e, v.kev_added, p.score as epss, v.cvss_score, d.status
            from exposure e
            join vulnerability v on v.id = e.vuln_id
            left join epss p on p.code = v.code
            left join current_decision d on d.ci_id = e.ci_id and d.vuln_id = e.vuln_id
            where e.ci_id = s.ci_id and (p_state = 'all' or (p_state = 'open') = (e.closed_at is null))
            offset 0) x),
    rows as (
        select r.* from every_row r
        where coalesce(p_decision, 'open') = 'all' or r.dismissed = (p_decision = 'dismissed')),
    page as (
        select r.* from rows r
        order by (r.e).closed_at is not null, r.dismissed, r.accepted, r.kev_added is null, r.epss desc nulls last,
                 r.cvss_score desc nulls last, r.depth, (r.e).closed_at desc, (r.e).id
        limit p_limit offset p_offset)
    select case when exists (select 1 from item) then jsonb_build_object(
        'ci_id', p_ci, 'dependencies', p_dependencies, 'state', p_state, 'decision', coalesce(p_decision, 'open'),
        'hidden_dependencies', case when p_dependencies
                                    then (select count(*) from walk) - (select count(*) from shown where depth > 0)
                                    else 0 end,
        'open', (select count(*) from rows r where (r.e).closed_at is null),
        'to_check', (select count(*) from rows r where (r.e).closed_at is null and (r.e).to_check),
        'dismissed', (select count(*) from every_row r where (r.e).closed_at is null and r.dismissed),
        'total', (select count(*) from rows), 'limit', p_limit, 'offset', p_offset,
        'feeds', (select coalesce(jsonb_agg(jsonb_build_object('code', f.code, 'label', f.label,
                                                               'data_date', f.data_date)
                                            order by f.sort_order, f.code), '[]')
                  from feed f where f.enabled and f.kind in ('osv', 'nvd')),
        'items', (select coalesce(jsonb_agg(exposure_json(g.e) || jsonb_build_object(
                      'depth', g.depth,
                      'ci', (select jsonb_build_object('id', c.id, 'name', c.name, 'class_code', k.code,
                                                       'class_label', k.label, 'organization_id', c.org_id,
                                                       'organization_name', party.organization_name(c.org_id),
                                                       'criticality', c.criticality)
                             from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id where c.id = (g.e).ci_id),
                      'may_decide', (select rights.may(c.class_id, 'update') and rights.may_write_org(c.org_id)
                                     from cmdb.ci c where c.id = (g.e).ci_id))
                      order by (g.e).closed_at is not null, g.dismissed, g.accepted, g.kev_added is null,
                               g.epss desc nulls last, g.cvss_score desc nulls last, g.depth, (g.e).closed_at desc,
                               (g.e).id), '[]')
                  from page g)) end
$$;

-- Replaces vuln.vulnerabilities_json of migration 0048 (dropped: a new last parameter): the decisions. Otherwise the
-- same.
drop function vulnerabilities_json(uuid[], text, boolean, text, text, text, text, int, int);

-- The vulnerabilities with an open exposure that the caller reads, ranked (ADR 0043, owner question 2):
-- 0. a vulnerability whose every exposure is an accepted risk or a mitigation (vuln.current_decision) after the
--    others (ADR 0045);
-- 1. known exploited (in the CISA KEV list) first;
-- 2. then the highest business criticality reached: for each exposed item, the highest criticality among the items
--    its failure impacts, in the organizations the caller reads (ci_reach, through its policy), and the item itself;
-- 3. then the EPSS score, 4. the CVSS score, 5. the number of exposed items; then the code.
-- Each row has what explains its place (`kev_added`, `reach_criticality`, `service_criticality`, `epss_score`,
-- `cvss_score`, `items`, `accepted`), never a computed score.
-- Filters (each null for none): p_orgs, the organizations of the exposed items (already with their subtree);
-- p_severity; p_kev (only known exploited); p_criticality (a reach of at least this level); p_class (the class of the
-- exposed item, with its subclasses); p_status (`all`, `affected`: not to check, `to_check`, `exact`: not less
-- exact); p_q (a part of the code, of an alias or of the summary); p_decision (`open`, the default: without the
-- exposures decided `not_affected` or `false_positive`; `dismissed`: only those; `all`). The counts follow every
-- filter. Exposures and items are read as the caller: an item the caller may not read is not there, and its reach is
-- not counted. No JIT: the plan is a few joins and one aggregate, and compiling it took longer than running it.
create function vulnerabilities_json(p_orgs uuid[], p_severity text, p_kev boolean, p_criticality text, p_class text,
                                     p_status text, p_q text, p_limit int, p_offset int, p_decision text default 'open')
returns jsonb language sql stable set search_path = vuln, public set jit = off as $$
    with decided as materialized (
        select d.ci_id, d.vuln_id, d.status from current_decision d),
    open_exposure as materialized (
        select e.ci_id, e.vuln_id, e.to_check, c.criticality,
               coalesce(d.status in ('risk_accepted', 'mitigated'), false) as accepted
        from exposure e
        join cmdb.ci c on c.id = e.ci_id and c.deleted_at is null
        left join decided d on d.ci_id = e.ci_id and d.vuln_id = e.vuln_id
        where e.closed_at is null
          and (p_orgs is null or c.org_id = any (p_orgs))
          and (p_class is null or cmdb.class_under(c.class_id, p_class))
          and (coalesce(p_status, 'all') = 'all' or (p_status = 'exact' and e.exact)
               or (p_status in ('affected', 'to_check') and e.to_check = (p_status = 'to_check')))
          and (coalesce(p_decision, 'open') = 'all'
               or coalesce(d.status in ('not_affected', 'false_positive'), false) = (p_decision = 'dismissed'))),
    -- The reach of each exposed item, in the organizations the caller reads (the policy of ci_reach), and the item
    -- itself (also before the worker computed its rows).
    item_reach as materialized (
        select i.ci_id,
               greatest(coalesce(max(r.crit_rank), 0), coalesce(cmdb.criticality_rank(i.criticality), 0)) as crit,
               coalesce(max(r.service_rank), 0) as service, min(r.computed_at) as computed_at
        from (select distinct o.ci_id, o.criticality from open_exposure o) i
        left join ci_reach r on r.ci_id = i.ci_id
        group by i.ci_id, i.criticality),
    by_vuln as (
        select o.vuln_id, count(*) as items, count(*) filter (where o.to_check) as to_check,
               count(*) filter (where o.accepted) as accepted, max(i.crit) as crit, max(i.service) as service
        from open_exposure o
        join item_reach i on i.ci_id = o.ci_id
        group by o.vuln_id),
    ranked as materialized (
        select b.vuln_id, b.items, b.to_check, b.accepted, b.crit, b.service, v.code, v.summary, v.severity,
               v.cvss_score, v.published, v.withdrawn, v.kev_added, v.kev_due, v.kev_ransomware, p.score as epss,
               p.percentile as epss_percentile
        from by_vuln b
        join vulnerability v on v.id = b.vuln_id
        left join epss p on p.code = v.code
        where (p_severity is null or v.severity = p_severity)
          and (not coalesce(p_kev, false) or v.kev_added is not null)
          and (p_criticality is null or b.crit >= cmdb.criticality_rank(p_criticality))
          and (p_q is null or strpos(lower(v.code), lower(p_q)) > 0
               or strpos(lower(coalesce(v.summary, '')), lower(p_q)) > 0
               or exists (select 1 from vuln_alias a
                          where a.vuln_id = v.id and strpos(lower(a.alias), lower(p_q)) > 0))),
    page as (
        select r.* from ranked r
        order by r.accepted = r.items, r.kev_added is null, r.crit desc, r.epss desc nulls last,
                 r.cvss_score desc nulls last, r.items desc, r.code
        limit p_limit offset p_offset)
    select jsonb_build_object(
        'total', (select count(*) from ranked),
        'items_exposed', (select count(distinct o.ci_id) from open_exposure o
                          where o.vuln_id in (select r.vuln_id from ranked r)),
        'limit', p_limit, 'offset', p_offset, 'decision', coalesce(p_decision, 'open'),
        'reach_computed_at', (select min(i.computed_at) from item_reach i),
        'feeds', (select coalesce(jsonb_agg(jsonb_build_object('code', f.code, 'label', f.label,
                                                               'data_date', f.data_date)
                                            order by f.sort_order, f.code), '[]')
                  from feed f where f.enabled),
        'items', (select coalesce(jsonb_agg(jsonb_build_object(
                      'code', g.code, 'summary', g.summary, 'severity', g.severity, 'cvss_score', g.cvss_score,
                      'published', g.published, 'withdrawn', g.withdrawn, 'kev_added', g.kev_added,
                      'kev_due', g.kev_due, 'kev_ransomware', g.kev_ransomware, 'epss_score', g.epss,
                      'epss_percentile', g.epss_percentile, 'items', g.items, 'to_check', g.to_check,
                      'accepted', g.accepted,
                      'reach_criticality', reach_level(g.crit), 'service_criticality', reach_level(g.service))
                      order by g.accepted = g.items, g.kev_added is null, g.crit desc, g.epss desc nulls last,
                               g.cvss_score desc nulls last, g.items desc, g.code), '[]')
                  from page g))
$$;

-- Replaces vuln.vulnerability_detail_json of migration 0047: the exposures decided `not_affected` or
-- `false_positive` are left out of the counts, the criticality and the business services at risk, and counted apart
-- (`dismissed`); `accepted` counts the accepted risks and mitigations. Otherwise the same.
-- One vulnerability (named by its code or an alias), for the CVE page, as the caller reads it: the record (with its
-- EPSS score and aliases), what each feed says (its statements and ranges, with the date of the data of the feed),
-- the counts of the open exposures the caller reads (p_orgs: only of these organizations, null for all), per
-- organization, and the business services at risk: one call of the reviewed walk cmdb.impacted_by_set_full from the
-- exposed items, joined to cmdb.ci as the caller. Impacted items of organizations the caller may not read are only
-- counted (`hidden`), never named. `reach_criticality` is the highest criticality among the exposed items and the
-- impacted items the caller reads: live and exact, like the impact page. Null when there is no such vulnerability.
-- No JIT: the walk is estimated at 1,000 rows, which made the planner compile this small read.
create or replace function vulnerability_detail_json(p_code text, p_orgs uuid[])
returns jsonb language sql stable set search_path = vuln, public set jit = off as $$
    with target as (
        select v.* from vulnerability v where v.id = vuln_by_code(p_code)),
    every_exposed as materialized (
        select e.ci_id, e.to_check, c.org_id, c.criticality, c.class_id, d.status
        from target t
        join exposure e on e.vuln_id = t.id and e.closed_at is null
        join cmdb.ci c on c.id = e.ci_id and c.deleted_at is null
        left join current_decision d on d.ci_id = e.ci_id and d.vuln_id = e.vuln_id
        where p_orgs is null or c.org_id = any (p_orgs)),
    exposed as materialized (
        select x.* from every_exposed x
        where x.status is null or x.status not in ('not_affected', 'false_positive')),
    walk as materialized (
        select w.ci_id, w.depth
        from cmdb.impacted_by_set_full(array(select x.ci_id from exposed x), 50) w
        where exists (select 1 from exposed)),
    shown as materialized (
        select w.ci_id, w.depth, c.name, c.criticality, c.org_id, c.class_id
        from walk w join cmdb.ci c on c.id = w.ci_id),
    services as (
        select s.* from shown s where cmdb.class_under(s.class_id, 'business_service')
        union all
        select x.ci_id, 0, c.name, c.criticality, c.org_id, c.class_id
        from exposed x join cmdb.ci c on c.id = x.ci_id
        where cmdb.class_under(x.class_id, 'business_service'))
    select jsonb_build_object(
        'code', t.code, 'summary', t.summary, 'severity', t.severity, 'cvss_score', t.cvss_score,
        'cvss_vector', t.cvss_vector, 'published', t.published, 'modified', t.modified, 'withdrawn', t.withdrawn,
        'kev_added', t.kev_added, 'kev_due', t.kev_due, 'kev_ransomware', t.kev_ransomware,
        'epss_score', p.score, 'epss_percentile', p.percentile, 'epss_as_of', p.as_of, 'links', t.links,
        'aliases', (select coalesce(jsonb_agg(distinct a.alias), '[]') from vuln_alias a where a.vuln_id = t.id),
        'statements', (
            select coalesce(jsonb_agg(jsonb_build_object(
                       'feed', a.feed, 'feed_label', f.label, 'data_date', f.data_date, 'doc_key', a.doc_key,
                       'ecosystem', a.ecosystem, 'namespace', a.namespace, 'name', a.name, 'distro', a.distro,
                       'cpe_vendor', a.cpe_vendor, 'cpe_product', a.cpe_product, 'status', a.status,
                       'ranges', (select coalesce(jsonb_agg(jsonb_build_object(
                                                     'introduced', r.introduced, 'fixed', r.fixed,
                                                     'last_affected', r.last_affected) order by r.id), '[]')
                                  from affected_range r where r.affected_id = a.id))
                       order by f.sort_order, a.feed, a.doc_key, a.entry_no), '[]')
            from (select a.* from affected a where a.vuln_id = t.id
                  order by a.feed, a.doc_key, a.entry_no limit 100) a
            left join feed f on f.code = a.feed),
        'feeds', (select coalesce(jsonb_agg(jsonb_build_object('code', f.code, 'label', f.label,
                                                               'data_date', f.data_date)
                                            order by f.sort_order, f.code), '[]')
                  from feed f where f.enabled),
        'exposed_items', (select count(*) from exposed),
        'to_check', (select count(*) from exposed x where x.to_check),
        'accepted', (select count(*) from exposed x where x.status in ('risk_accepted', 'mitigated')),
        'dismissed', (select count(*) from every_exposed x where x.status in ('not_affected', 'false_positive')),
        'organizations', (
            select coalesce(jsonb_agg(jsonb_build_object('id', o.org_id, 'name', party.organization_name(o.org_id),
                                                         'items', o.n)
                                      order by party.organization_name(o.org_id), o.org_id), '[]')
            from (select x.org_id, count(*) as n from exposed x group by x.org_id) o),
        'reach_criticality', reach_level((
            select max(cmdb.criticality_rank(z.criticality))
            from (select x.criticality from exposed x union all select s.criticality from shown s) z)),
        'impacted', (select count(*) from shown),
        'hidden', (select count(*) from walk) - (select count(*) from shown),
        'services', (
            select coalesce(jsonb_agg(jsonb_build_object(
                       'id', s.ci_id, 'name', s.name, 'criticality', s.criticality, 'depth', s.depth,
                       'organization_id', s.org_id, 'organization_name', party.organization_name(s.org_id))
                       order by cmdb.criticality_rank(s.criticality) desc nulls last, lower(s.name), s.ci_id), '[]')
            from (select * from services order by cmdb.criticality_rank(criticality) desc nulls last, lower(name), ci_id
                  limit 200) s),
        'services_total', (select count(*) from services))
    from target t
    left join epss p on p.code = t.code
$$;

-- Replaces vuln.vulnerability_exposed_json of migration 0048 (dropped: a new last parameter): the decisions.
-- Otherwise the same.
drop function vulnerability_exposed_json(text, uuid[], text, text, int, int);

-- The exposed items of one vulnerability (named by its code or an alias) that the caller reads, a page of them: each
-- open exposure with its item (class, organization, criticality, its first contact by role order: the owner when it
-- has one), the business criticality its failure reaches in the organizations the caller reads (ci_reach, and the item
-- itself), why (vuln.exposure_json: the package, the version, the fixed version, the source, the decision in force),
-- and whether the caller may decide on it (the class right `update` and write access to its organization). The
-- dismissed ones last, then the accepted risks and mitigations, then highest reach first, the criticality of the
-- item, the ones to check last, the name. Filters as vulnerabilities_json (null for none; p_decision `open` by
-- default). Null when there is no such vulnerability.
create function vulnerability_exposed_json(p_code text, p_orgs uuid[], p_class text, p_status text, p_limit int,
                                           p_offset int, p_decision text default 'open')
returns jsonb language sql stable set search_path = vuln, public set jit = off as $$
    with target as (
        select v.id, v.code from vulnerability v where v.id = vuln_by_code(p_code)),
    found as materialized (
        select e, c.id as ci_id, c.name, c.org_id, c.criticality, c.class_id, k.code as class_code,
               k.label as class_label,
               greatest((select max(r.crit_rank) from ci_reach r where r.ci_id = c.id),
                        coalesce(cmdb.criticality_rank(c.criticality), 0)) as crit,
               (select max(r.service_rank) from ci_reach r where r.ci_id = c.id) as service,
               coalesce(d.status in ('not_affected', 'false_positive'), false) as dismissed,
               coalesce(d.status in ('risk_accepted', 'mitigated'), false) as accepted
        from target t
        join exposure e on e.vuln_id = t.id and e.closed_at is null
        join cmdb.ci c on c.id = e.ci_id and c.deleted_at is null
        join cmdb.ci_class k on k.id = c.class_id
        left join current_decision d on d.ci_id = e.ci_id and d.vuln_id = e.vuln_id
        where (p_orgs is null or c.org_id = any (p_orgs))
          and (p_class is null or cmdb.class_under(c.class_id, p_class))
          and (coalesce(p_status, 'all') = 'all' or (p_status = 'exact' and e.exact)
               or (p_status in ('affected', 'to_check') and e.to_check = (p_status = 'to_check')))
          and (coalesce(p_decision, 'open') = 'all'
               or coalesce(d.status in ('not_affected', 'false_positive'), false) = (p_decision = 'dismissed'))),
    page as (
        select f.* from found f
        order by f.dismissed, f.accepted, f.crit desc, cmdb.criticality_rank(f.criticality) desc nulls last,
                 (f.e).to_check, lower(f.name), f.ci_id
        limit p_limit offset p_offset)
    select jsonb_build_object(
        'code', t.code, 'total', (select count(*) from found), 'limit', p_limit, 'offset', p_offset,
        'decision', coalesce(p_decision, 'open'),
        'items', (select coalesce(jsonb_agg(
                      (exposure_json(g.e) - 'vulnerability') || jsonb_build_object(
                          'ci', jsonb_build_object(
                              'id', g.ci_id, 'name', g.name, 'class_code', g.class_code, 'class_label', g.class_label,
                              'organization_id', g.org_id, 'organization_name', party.organization_name(g.org_id),
                              'criticality', g.criticality),
                          'contact', (select jsonb_build_object('name', k.party_name, 'kind', k.party_kind,
                                                                'role', k.role, 'role_label', k.role_label)
                                      from party.ci_contact_info k
                                      where k.ci_id = g.ci_id
                                      order by k.sort_order, k.role, lower(k.party_name), k.party_id
                                      limit 1),
                          'reach_criticality', reach_level(g.crit),
                          'service_criticality', reach_level(g.service),
                          'may_decide', rights.may(g.class_id, 'update') and rights.may_write_org(g.org_id))
                      order by g.dismissed, g.accepted, g.crit desc, cmdb.criticality_rank(g.criticality) desc nulls last,
                               (g.e).to_check, lower(g.name), g.ci_id), '[]')
                  from page g))
    from target t
$$;

-- 4. Exposure over time --------------------------------------------------------------------------------------------------

alter table exposure_daily add column dismissed int not null default 0 check (dismissed >= 0);
comment on column exposure_daily.dismissed is
    'Pairs open at the end of the day that a decision in force then said not affected or false positive: not in '
    'open_pairs and open_items';

-- Replaces vuln.snapshot of migration 0046: the pairs that a decision in force at the end of the day said
-- `not_affected` or `false_positive` are counted in `dismissed`, not in `open_pairs` and `open_items`. Otherwise the
-- same.
-- The daily counts of day p_day (UTC) (job vuln.snapshot): per organization, severity (of the vulnerability now;
-- `unknown` when it has none) and KEV flag, the exposures open at the end of the day (pairs and items, without the
-- dismissed ones), those dismissed, and those opened and closed that day. A decision is in force at the end of the
-- day when it was made before, not revoked nor expired by then, and of the organization of the exposure; the newest
-- one counts. Replaces the rows of that day. Returns how many rows.
create or replace function snapshot(p_day date)
returns int language plpgsql set search_path = vuln, public as $$
declare
    day_start timestamptz := p_day::timestamp at time zone 'UTC';
    day_end timestamptz := (p_day + 1)::timestamp at time zone 'UTC';
    n int;
begin
    delete from exposure_daily where day = p_day;
    insert into exposure_daily (day, org_id, severity, kev, open_pairs, open_items, dismissed, opened, closed)
    with in_force as (
        select distinct on (d.ci_id, d.vuln_id) d.ci_id, d.vuln_id, d.org_id, d.status
        from decision d
        where d.decided_at < day_end and (d.revoked_at is null or d.revoked_at >= day_end)
          and (d.expires_at is null or d.expires_at >= day_end)
        order by d.ci_id, d.vuln_id, d.decided_at desc, d.id desc),
    periods as (
        select e.ci_id, e.org_id, e.opened_at, e.closed_at, coalesce(v.severity, 'unknown') as severity,
               v.kev_added is not null as kev,
               e.opened_at < day_end and (e.closed_at is null or e.closed_at >= day_end) as open_at_end,
               coalesce(f.status in ('not_affected', 'false_positive'), false) as dismissed
        from exposure e
        join vulnerability v on v.id = e.vuln_id
        left join in_force f on f.ci_id = e.ci_id and f.vuln_id = e.vuln_id and f.org_id = e.org_id
        where e.opened_at < day_end and (e.closed_at is null or e.closed_at >= day_start))
    select p_day, p.org_id, p.severity, p.kev,
           count(*) filter (where p.open_at_end and not p.dismissed),
           count(distinct p.ci_id) filter (where p.open_at_end and not p.dismissed),
           count(*) filter (where p.open_at_end and p.dismissed),
           count(*) filter (where p.opened_at >= day_start and p.opened_at < day_end),
           count(*) filter (where p.closed_at >= day_start and p.closed_at < day_end)
    from periods p
    group by p.org_id, p.severity, p.kev;
    get diagnostics n = row_count;
    return n;
end $$;

-- The open exposures per day (UTC) of the organizations the caller reads (exposure_daily through its policy; p_orgs:
-- only these, already with their subtree, null for all), for the p_days days up to the last day written (at least
-- up to yesterday): per day the open pairs of item and vulnerability (without the dismissed ones), of them the known
-- exploited ones, per severity, and the pairs dismissed, opened and closed that day. The days before the first day
-- written for these organizations are left out (`first_day`); a day after it with no row has no open exposure.
create function trend_json(p_orgs uuid[], p_days int)
returns jsonb language sql stable set search_path = vuln, public as $$
    with chosen as materialized (
        select d.* from exposure_daily d where p_orgs is null or d.org_id = any (p_orgs)),
    bounds as (
        select greatest((now() at time zone 'UTC')::date - 1, (select max(c.day) from chosen c)) as last_day,
               (select min(c.day) from chosen c) as first_day),
    days as (
        select g.day::date as day
        from bounds b
        cross join lateral generate_series(greatest(b.last_day - (p_days - 1), b.first_day), b.last_day,
                                           interval '1 day') g(day)
        where b.first_day is not null),
    per_day as (
        select y.day,
               coalesce(sum(c.open_pairs), 0) as open,
               coalesce(sum(c.open_pairs) filter (where c.kev), 0) as kev,
               coalesce(sum(c.dismissed), 0) as dismissed,
               coalesce(sum(c.opened), 0) as opened,
               coalesce(sum(c.closed), 0) as closed,
               jsonb_build_object(
                   'critical', coalesce(sum(c.open_pairs) filter (where c.severity = 'critical'), 0),
                   'high', coalesce(sum(c.open_pairs) filter (where c.severity = 'high'), 0),
                   'medium', coalesce(sum(c.open_pairs) filter (where c.severity = 'medium'), 0),
                   'low', coalesce(sum(c.open_pairs) filter (where c.severity = 'low'), 0),
                   'none', coalesce(sum(c.open_pairs) filter (where c.severity = 'none'), 0),
                   'unknown', coalesce(sum(c.open_pairs) filter (where c.severity = 'unknown'), 0)) as severity
        from days y
        left join chosen c on c.day = y.day
        group by y.day)
    select jsonb_build_object(
        'first_day', (select b.first_day from bounds b),
        'last_day', (select case when b.first_day is not null then b.last_day end from bounds b),
        'days', (select coalesce(jsonb_agg(jsonb_build_object(
                     'day', p.day, 'open', p.open, 'kev', p.kev, 'dismissed', p.dismissed, 'opened', p.opened,
                     'closed', p.closed, 'severity', p.severity) order by p.day), '[]')
                 from per_day p))
$$;
