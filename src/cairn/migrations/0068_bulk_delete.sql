-- Phase 6, step 13: delete preview and bulk delete (roadmap 6.7, part 1; design
-- docs/design/phase6-search-quality-reporting.md, section 3.6; ADR 0060), in the schema `cmdb`, with a count published
-- by each of the modules `party`, `recon` and `vuln`.
--
-- A set of items to delete is named in one of two ways: a list of ids (at most 2,000), or a query of the filter engine
-- (ADR 0052) whose items are taken as the caller, at most 2,000 (cmdb.search_ids). A query with a date (`at`) is
-- refused: a change applies to the items of today.
--
-- - cmdb.delete_preview(ids, query): what deleting the set will do, written nowhere (STABLE, as the caller):
--   - the number of items and a token of the set (md5 of its sorted ids), the ids asked that are not live items the
--     caller may read, the items by class, the first 50 items by name;
--   - the items the caller may not delete, with the reason: no `delete` right on the class (rights.may), or no write
--     access to the organization (rights.may_write_org). The triggers check the same rules on apply: the preview
--     only names them first;
--   - the relationships deleted with the items (the cascade ci_3_delete_cascade of migration 0004), by type and
--     direction, with the first 10 other ends by name. A scoped caller sees a relationship only when they may read
--     both ends (migration 0016): relationships to items they may not read are deleted too, but not counted here
--     (that count would need a new SECURITY DEFINER function); `read_isolated` tells the screen to say so;
--   - what depends on the items: the items their failure impacts (the reviewed walk cmdb.impacted_by_set_full of
--     migration 0016, as the impact view does), the number the caller may read with their highest criticality, and the
--     number of the others;
--   - what else goes away with the items, a count per kind: each module publishes its own function under one name,
--     `<schema>.ci_delete_effects(uuid[])` (SECURITY INVOKER, STABLE, a JSON array of {code, label, count}), so `cmdb`
--     reads no table of another module and depends on none of them. cmdb.delete_effects_json finds these functions in
--     pg_proc (owned by the owner of the tables of Cairn) and calls each by the name it read there, never from the
--     input.
-- - cmdb.bulk_delete(ids, query, expected_count, expected_token): soft-deletes the set in one statement, in the change
--   set of the request, all or nothing. The live items of the set are locked first; when their number is not
--   expected_count, or their token is not expected_token (when given), nothing is written and the answer is
--   {"conflict": true}: the set changed since the preview (the API answers 409). The change set must have a reason
--   (CMD01). The triggers that exist check the `delete` right and the write scope of every row: one refusal (CMD03)
--   cancels the whole call. Each item gets its version in the history, and its relationships are deleted with it; each
--   can be restored from "Deleted items" (migration 0031).
--
-- No new SECURITY DEFINER function, no new table.
--
-- Undo: drop the functions cmdb.bulk_delete, cmdb.delete_preview, cmdb.delete_items_json, cmdb.delete_effects_json,
-- cmdb.delete_impact_json, cmdb.delete_relationships_json, cmdb.delete_token, cmdb.delete_targets, cmdb.search_ids,
-- cmdb.ci_delete_effects, party.ci_delete_effects, recon.ci_delete_effects and vuln.ci_delete_effects. Items deleted in
-- bulk stay deleted; restore them one by one from "Deleted items".

set local search_path = cmdb, public;

-- 1. The counts of the modules ---------------------------------------------------------------------------------------

-- The identifiers of the items (ADR 0024): they stay with the deleted item, but no longer hold their values under the
-- uniqueness rules (migration 0022). As the caller.
create function cmdb.ci_delete_effects(p_ids uuid[]) returns jsonb
language sql stable set search_path = cmdb, public as $$
    select jsonb_build_array(jsonb_build_object(
        'code', 'identifiers', 'label', 'Identifiers',
        'count', (select count(*) from ci_identifier i where i.ci_id = any (p_ids))))
$$;

-- The contacts of the items (ADR 0015) that are not removed: they stay, but are no longer shown. As the caller.
create function party.ci_delete_effects(p_ids uuid[]) returns jsonb
language sql stable set search_path = party, public as $$
    select jsonb_build_array(jsonb_build_object(
        'code', 'contacts', 'label', 'Contacts',
        'count', (select count(*) from ci_contact k where k.ci_id = any (p_ids) and k.deleted_at is null)))
$$;

-- The records of the delivery tools linked to the items by hand or by a rule (ADR 0050). As the caller.
create function recon.ci_delete_effects(p_ids uuid[]) returns jsonb
language sql stable set search_path = recon, public as $$
    select jsonb_build_array(jsonb_build_object(
        'code', 'record_links', 'label', 'Linked records',
        'count', (select count(*) from record_link l where l.ci_id = any (p_ids))))
$$;

-- The software lists that apply to the items (ADR 0038), and their open vulnerabilities (ADR 0042): the next match
-- closes those with the reason `item_gone`. As the caller.
create function vuln.ci_delete_effects(p_ids uuid[]) returns jsonb
language sql stable set search_path = vuln, public as $$
    select jsonb_build_array(
        jsonb_build_object(
            'code', 'software_lists', 'label', 'Software lists',
            'count', (select count(distinct l.list_id) from list_ci l where l.ci_id = any (p_ids))),
        jsonb_build_object(
            'code', 'open_vulnerabilities', 'label', 'Open vulnerabilities',
            'count', (select count(*) from exposure e where e.ci_id = any (p_ids) and e.closed_at is null)))
$$;

-- 2. The set of items ------------------------------------------------------------------------------------------------

-- The ids of the live items of a query, as the caller, at most p_max (1 to 2,000): a query that finds more is
-- refused (CMD01), so a bulk change never takes a part of a search without a word. A query with a date is refused:
-- a change applies to the items of today. Runs the statement of cmdb.filter_sql (mode `ids`) with the query as $1.
create function cmdb.search_ids(p_query jsonb, p_max int) returns uuid[]
language plpgsql stable set search_path = cmdb, public set jit = off as $$
declare
    v_ids uuid[];
begin
    if p_max is null or p_max not between 1 and 2000 then
        perform filter_error('{}', 'a change takes 1 to 2,000 items');
    end if;
    if filter_past(p_query) then
        perform filter_error('{at}', 'a change applies to the items of today: remove the date');
    end if;
    execute 'select array(select x.id from (' || filter_sql(p_query, 'ids') || E'\n) x limit $2)'
        into v_ids using p_query, p_max + 1;
    if cardinality(v_ids) > p_max then
        perform filter_error('{}', format('the search finds more than %s items: add a condition',
                                          to_char(p_max, 'FM999,999')));
    end if;
    return v_ids;
end $$;

-- The ids a bulk call names: the list (each id once, at most 2,000), or the items of the query (cmdb.search_ids).
-- Exactly one of the two (CMD01).
create function cmdb.delete_targets(p_ids uuid[], p_query jsonb) returns uuid[]
language plpgsql stable set search_path = cmdb, public as $$
begin
    if (p_ids is null) = (p_query is null) then
        perform filter_error('{}', 'name the items: a list of ids or a query, not both');
    end if;
    if p_ids is not null then
        if cardinality(p_ids) > 2000 then
            perform filter_error('{ids}', 'a change takes 2,000 items at most');
        end if;
        return array(select distinct x from unnest(p_ids) x where x is not null);
    end if;
    return search_ids(p_query, 2000);
end $$;

-- A token of a set of item ids: the md5 of the sorted ids. The preview gives it; the apply compares it, so a set that
-- changed (another item, not only another number) is refused.
create function cmdb.delete_token(p_ids uuid[]) returns text
language sql immutable as $$
    select md5(coalesce(string_agg(x::text, ',' order by x), '')) from unnest(p_ids) x
$$;

-- 3. The parts of the preview ----------------------------------------------------------------------------------------

-- The live relationships of the items p_ids that the caller may read (both ends, migration 0016), which the cascade of
-- migration 0004 deletes with them: the total, those between two items of the set (`within`), and the others by type
-- and direction (seen from the item of the set), each with its count and its first 10 other ends by name.
create function cmdb.delete_relationships_json(p_ids uuid[]) returns jsonb
language sql stable set search_path = cmdb, public as $$
    with rels as (
        select r.rel_type_id,
               case when r.source_ci_id = any (p_ids) then 'outgoing' else 'incoming' end as direction,
               case when r.source_ci_id = any (p_ids) then r.target_ci_id else r.source_ci_id end as other,
               r.source_ci_id = any (p_ids) and r.target_ci_id = any (p_ids) as within
        from ci_rel r
        where r.deleted_at is null and (r.source_ci_id = any (p_ids) or r.target_ci_id = any (p_ids))),
    named as (
        select x.rel_type_id, x.direction, o.id, o.name, k.code as class,
               row_number() over (partition by x.rel_type_id, x.direction order by lower(o.name), o.id) as n
        from rels x
        join ci o on o.id = x.other
        join ci_class k on k.id = o.class_id
        where not x.within),
    grouped as (
        select g.rel_type_id, g.direction, count(*) as total,
               jsonb_agg(jsonb_build_object('id', g.id, 'name', g.name, 'class', g.class) order by g.n)
                   filter (where g.n <= 10) as first
        from named g
        group by g.rel_type_id, g.direction)
    select jsonb_build_object(
        'total', (select count(*) from rels),
        'within', (select count(*) from rels where within),
        'groups', coalesce((
            select jsonb_agg(jsonb_build_object(
                       'rel_type', t.code, 'direction', g.direction,
                       'label', case g.direction when 'outgoing' then t.forward_label else t.reverse_label end,
                       'count', g.total, 'items', coalesce(g.first, '[]'::jsonb))
                   order by g.total desc, t.code, g.direction)
            from grouped g join rel_type t on t.id = g.rel_type_id), '[]'::jsonb))
$$;

-- What depends on the items p_ids: the live items their failure impacts, outside the set, from the reviewed walk on
-- the full graph (cmdb.impacted_by_set_full, as GET /cis/{ci_id}/impact), joined to cmdb.ci as the caller: the number
-- the caller may read and their highest criticality, and the number of the others (`hidden`), never their names.
create function cmdb.delete_impact_json(p_ids uuid[]) returns jsonb
language sql stable set search_path = cmdb, public as $$
    with walk as materialized (
        select distinct i.ci_id from impacted_by_set_full(p_ids, 10) i where i.ci_id <> all (p_ids)),
    shown as (
        select c.id, c.criticality from walk w join ci c on c.id = w.ci_id and c.deleted_at is null)
    select jsonb_build_object(
        'items', (select count(*) from shown),
        'hidden', (select count(*) from walk) - (select count(*) from shown),
        'highest_criticality', (select s.criticality from shown s where s.criticality is not null
                                order by criticality_rank(s.criticality) desc limit 1))
$$;

-- What else goes away with the items p_ids: the counts of every function `<schema>.ci_delete_effects(uuid[])` that
-- the owner of the tables of Cairn owns (the modules publish them in their migrations), cmdb first, then by schema.
-- The name of each function is read from pg_proc, never from input; a function of another owner (a role that could
-- create one in some schema), a SECURITY DEFINER one or a VOLATILE one is never called.
create function cmdb.delete_effects_json(p_ids uuid[]) returns jsonb
language plpgsql stable set search_path = cmdb, public as $$
declare
    f record;
    v_part jsonb;
    v_all jsonb := '[]'::jsonb;
begin
    for f in
        select n.nspname, p.proname
        from pg_catalog.pg_proc p
        join pg_catalog.pg_namespace n on n.oid = p.pronamespace
        where p.proname = 'ci_delete_effects'
          and p.pronargs = 1 and p.proargtypes[0] = 'uuid[]'::regtype
          and p.prorettype = 'jsonb'::regtype and not p.prosecdef and p.provolatile in ('s', 'i')
          and p.proowner = (select c.relowner from pg_catalog.pg_class c where c.oid = 'cmdb.ci'::regclass)
        order by n.nspname <> 'cmdb', n.nspname
    loop
        execute format('select %I.%I($1)', f.nspname, f.proname) into v_part using p_ids;
        if jsonb_typeof(v_part) = 'array' then
            v_all := v_all || v_part;
        end if;
    end loop;
    return v_all;
end $$;

-- The items of the set p_ids (live, readable), as the caller: by class, the first 50 by name, and those the caller
-- may not delete with the reason (no `delete` right on the class; no write access to the organization), first 50.
-- The rights are computed once per class and per organization of the set.
create function cmdb.delete_items_json(p_ids uuid[]) returns jsonb
language sql stable set search_path = cmdb, public as $$
    with live as (
        select c.id, c.name, c.class_id, c.org_id, k.code as class, k.label as class_label
        from ci c join ci_class k on k.id = c.class_id
        where c.id = any (p_ids) and c.deleted_at is null),
    class_ok as (
        select x.class_id, rights.may(x.class_id, 'delete') as ok from (select distinct class_id from live) x),
    org_ok as (
        select x.org_id, rights.may_write_org(x.org_id) as ok from (select distinct org_id from live) x),
    refused as (
        select l.id, l.name, l.class,
               case when not k.ok then format('your roles do not allow deleting items of class %s', l.class_label)
                    else 'you have no write access to the organization of this item' end as reason
        from live l
        join class_ok k on k.class_id = l.class_id
        join org_ok o on o.org_id = l.org_id
        where not (k.ok and o.ok)),
    by_class as (
        select l.class, l.class_label, count(*) as n from live l group by l.class, l.class_label)
    select jsonb_build_object(
        'classes', coalesce((select jsonb_agg(jsonb_build_object('class', b.class, 'label', b.class_label, 'count', b.n)
                                              order by b.n desc, b.class) from by_class b), '[]'::jsonb),
        'items', coalesce((select jsonb_agg(jsonb_build_object('id', x.id, 'name', x.name, 'class', x.class)
                                            order by lower(x.name), x.id)
                           from (select l.* from live l order by lower(l.name), l.id limit 50) x), '[]'::jsonb),
        'refused_count', (select count(*) from refused),
        'refused', coalesce((select jsonb_agg(jsonb_build_object('id', x.id, 'name', x.name, 'class', x.class,
                                                                 'reason', x.reason) order by lower(x.name), x.id)
                             from (select r.* from refused r order by lower(r.name), r.id limit 50) x), '[]'::jsonb))
$$;

-- 4. What the API calls ----------------------------------------------------------------------------------------------

-- What deleting the items will do (see the head of this file), as the caller. Writes nothing: STABLE, so PostgreSQL
-- refuses a write in its statements and in those of the STABLE functions it calls; cmdb.delete_effects_json calls only
-- STABLE functions of the owner (a VOLATILE function called from them could still write: the modules publish none
-- that does). JIT is off, as in cmdb.search_json.
create function cmdb.delete_preview(p_ids uuid[], p_query jsonb) returns jsonb
language plpgsql stable set search_path = cmdb, public set jit = off as $$
declare
    v_asked uuid[] := delete_targets(p_ids, p_query);
    v_ids uuid[];
begin
    v_ids := array(select c.id from ci c where c.id = any (v_asked) and c.deleted_at is null order by c.id);
    return jsonb_build_object(
        'count', cardinality(v_ids),
        'token', delete_token(v_ids),
        'missing_count', (select count(*) from unnest(v_asked) a where a <> all (v_ids)),
        'missing', coalesce((select jsonb_agg(m.a order by m.a)
                             from (select a from unnest(v_asked) a where a <> all (v_ids) order by a limit 50) m),
                            '[]'::jsonb),
        'relationships', delete_relationships_json(v_ids),
        'impact', delete_impact_json(v_ids),
        'effects', delete_effects_json(v_ids),
        'read_isolated', coalesce(current_setting('cairn.read_isolated', true), '') = 'on')
        || delete_items_json(v_ids);
end $$;

-- Soft-delete the items in the change set of the request, all or nothing (see the head of this file). Null never:
-- {"conflict": true, "count"} when the set changed since the preview, else {"deleted", "change_set_id"}.
create function cmdb.bulk_delete(p_ids uuid[], p_query jsonb, p_expected_count int, p_expected_token text)
returns jsonb
language plpgsql set search_path = cmdb, public as $$
declare
    v_asked uuid[];
    v_ids uuid[];
    v_change bigint := nullif(current_setting('cmdb.change_set_id', true), '')::bigint;
    v_deleted int;
begin
    if v_change is null then
        raise exception 'no change set: call cmdb.begin_change first' using errcode = 'CMD01';
    end if;
    if (select nullif(btrim(s.reason), '') from change_set s where s.id = v_change) is null then
        raise exception 'a bulk delete needs a reason' using errcode = 'CMD01';
    end if;
    if p_expected_count is null then
        perform filter_error('{expected_count}', 'give the number of items of the preview');
    end if;
    v_asked := delete_targets(p_ids, p_query);
    -- The live items of the set, locked: the set cannot change between the check and the delete.
    v_ids := array(select x.id
                   from (select c.id from ci c where c.id = any (v_asked) and c.deleted_at is null
                         order by c.id for update) x
                   order by x.id);
    if cardinality(v_ids) <> p_expected_count
       or (p_expected_token is not null and delete_token(v_ids) <> p_expected_token) then
        return jsonb_build_object('conflict', true, 'count', cardinality(v_ids));
    end if;
    -- One statement: the row triggers check the right and the write scope of each item, write its version and delete
    -- its relationships; the first refusal stops it all.
    update ci set deleted_at = now() where id = any (v_ids) and deleted_at is null;
    get diagnostics v_deleted = row_count;
    return jsonb_build_object('deleted', v_deleted, 'change_set_id', v_change);
end $$;
