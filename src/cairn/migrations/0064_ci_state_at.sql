-- Phase 6, step 9: an item at a past date (roadmap 6.5, part 1; design docs/design/phase6-search-quality-reporting.md,
-- section 5; ADR 0057), in the schema `cmdb`.
--
-- Every change of an item writes a version in cmdb.ci_history: the full row (`snapshot`) and the period in which it
-- was the current one (`valid_from` to `valid_to`, `infinity` for the current version). cmdb.ci_rel_history does the
-- same for relationships, and cmdb.ci_identifier_history keeps each version of an identifier with its time (`at`).
-- So the state at a time T needs no new data:
--
-- - the item: its version whose period holds T (the range `[valid_from, valid_to)`);
-- - its relationships: the versions of relationships that touch it, whose period holds T and that are not deleted,
--   when the item itself is not deleted at T; each with the other item as it was at T (its name then; a relationship
--   to an item that was deleted at T, or that the caller may not read at T, is left out);
-- - its identifiers: for each identifier, its last version written at or before T, unless that version removed it.
--   The time of an identifier version is the one the history of the item shows (cmdb HISTORY of the API): the latest
--   of its own time and of the version of the item written by the same change set, so that "the item at the time of
--   this line of its history" shows that line.
--
-- `cmdb.ci_state_at(item, T)` gives that state as one JSON document, or null when the item has no version at T: it
-- did not exist yet, it was removed for good, or the caller may not read the version of that time. It runs as the
-- caller (SECURITY INVOKER, like every reader of migration 0016): the policies of the three history tables decide.
-- A version of an item is visible when the item belonged to one of the caller's organizations when the version was
-- written (cmdb.ci_history.org_id); a version of a relationship when both ends did (source_org_id, target_org_id);
-- a version of an identifier when its item did (cmdb.ci_identifier_history.org_id). A move to another organization
-- writes a new version of the item, so a scoped caller sees the item exactly in the periods when it was theirs. The
-- other end of a relationship must also be visible at T through its own version: a relationship written while both
-- ends were in the caller's units, whose other end moved away later, shows nothing of that item after the move.
--
-- Two GiST indexes on the period, `ci_history_period` and `ci_rel_history_period` (range types are built in: no
-- extension). One item at T reads the primary key of cmdb.ci_history and the indexes on the two ends of
-- cmdb.ci_rel_history (a few versions each; see below), or the period index when few versions are valid at T; the
-- period indexes serve "every version valid at T", the list and search of step 10. Each costs one more index entry per version, and closing a version (`valid_to`) is no longer a
-- HOT update; tests/test_item_at_date.py measures it on the large seed.
--
-- Not as of a date (design section 5.4): contacts, software, exposures, claims, impact and graphs, the location path
-- (they read the live tables), and `last_seen_at` (a heartbeat writes no version). Names of classes, relationship
-- types, organizations, product models and identifier kinds are those of today.
--
-- New: the indexes cmdb.ci_history_period and cmdb.ci_rel_history_period, the generated columns source_ci_id and
-- target_ci_id of cmdb.ci_rel_history (their indexes replace ci_rel_history_source and ci_rel_history_target of
-- migration 0002, same names), the function cmdb.ci_state_at. No table, no policy, no SECURITY DEFINER function, no
-- new extension.
--
-- Undo: drop function cmdb.ci_state_at(uuid, timestamptz); drop index cmdb.ci_history_period,
-- cmdb.ci_rel_history_period; alter table cmdb.ci_rel_history drop column source_ci_id, drop column target_ci_id (this
-- drops their indexes); create index ci_rel_history_source on cmdb.ci_rel_history ((snapshot ->> 'source_ci_id')) and
-- ci_rel_history_target on ((snapshot ->> 'target_ci_id')) again; put back the condition of store.HISTORY. The two
-- columns are computed from the snapshot: no data is lost.
set local search_path = cmdb, public;

create index ci_history_period on ci_history using gist (tstzrange(valid_from, valid_to));
create index ci_rel_history_period on ci_rel_history using gist (tstzrange(valid_from, valid_to));

-- The two ends of a relationship version as columns, each with its index, in place of the indexes on the expressions
-- `snapshot ->> 'source_ci_id'` and `snapshot ->> 'target_ci_id'` (migration 0002). Under row level security
-- PostgreSQL uses an index only for a condition whose functions are LEAKPROOF: `=` on uuid is, `->>` on jsonb is not.
-- With the expressions, a scoped caller read every version of every relationship for one item (a scan that grows
-- with the whole history); with the columns, a few rows through the index. The history of an item (store.HISTORY)
-- reads the same columns.
alter table ci_rel_history
    add column source_ci_id uuid generated always as ((snapshot ->> 'source_ci_id')::uuid) stored,
    add column target_ci_id uuid generated always as ((snapshot ->> 'target_ci_id')::uuid) stored;
comment on column ci_rel_history.source_ci_id is 'The source item of this version (from the snapshot)';
comment on column ci_rel_history.target_ci_id is 'The target item of this version (from the snapshot)';
drop index ci_rel_history_source;
drop index ci_rel_history_target;
create index ci_rel_history_source on ci_rel_history (source_ci_id);
create index ci_rel_history_target on ci_rel_history (target_ci_id);

-- The state of item p_ci at time p_at, read from history (see above), as the caller. Null when the caller reads no
-- version of the item valid at p_at. The answer: `at`, the version (`version`, `valid_from`, `valid_to`: null while
-- it is the current one, `change_set`: who wrote it and why), `ci` (the fields of the item then, with the names of
-- today), `relationships` (as GET /cis/{ci_id}/relationships gives them, with the other item as it was then) and
-- `identifiers` (as cmdb.ci_identifier_list gives them).
create function ci_state_at(p_ci uuid, p_at timestamptz) returns jsonb
language sql stable set search_path = cmdb, public as $$
    with item_version as (
        select h.row_version, h.valid_from, h.valid_to, h.change_set_id, c
        from ci_history h
        cross join lateral jsonb_populate_record(null::ci, h.snapshot) c
        where h.ci_id = p_ci and tstzrange(h.valid_from, h.valid_to) @> p_at
    ),
    rel_versions as (
        select r.rel_id, r.snapshot, 'outgoing' as direction, r.target_ci_id as other
        from ci_rel_history r
        where r.source_ci_id = p_ci and tstzrange(r.valid_from, r.valid_to) @> p_at
        union all
        select r.rel_id, r.snapshot, 'incoming', r.source_ci_id
        from ci_rel_history r
        where r.target_ci_id = p_ci and tstzrange(r.valid_from, r.valid_to) @> p_at
    ),
    relationships_then as (
        select x.rel_id, x.direction, x.snapshot, t.code, o.id as other_id, o.name as other_name,
               ok.code as other_class,
               case x.direction when 'outgoing' then t.forward_label else t.reverse_label end as label
        from rel_versions x
        join rel_type t on t.id = (x.snapshot ->> 'rel_type_id')::smallint
        -- The other item as it was at p_at, through the policy of ci_history.
        join lateral (
            select (oh.snapshot ->> 'id')::uuid as id, oh.snapshot ->> 'name' as name,
                   (oh.snapshot ->> 'class_id')::smallint as class_id
            from ci_history oh
            where oh.ci_id = x.other and tstzrange(oh.valid_from, oh.valid_to) @> p_at
              and oh.snapshot ->> 'deleted_at' is null) o on true
        join ci_class ok on ok.id = o.class_id
        where x.snapshot ->> 'deleted_at' is null
          and exists (select 1 from item_version i where (i.c).deleted_at is null)
    ),
    -- The last version of each identifier at or before p_at, at the time the history of the item shows it.
    identifier_versions as (
        select distinct on (h.identifier_id) h.identifier_id, h.op, h.snapshot
        from ci_identifier_history h
        cross join lateral (
            select greatest(h.at, (select max(v.valid_from) from ci_history v
                                   where v.ci_id = h.ci_id and v.change_set_id = h.change_set_id)) as at) t
        where h.ci_id = p_ci and t.at <= p_at
        order by h.identifier_id, h.id desc
    )
    select jsonb_build_object(
        'at', p_at,
        'version', i.row_version,
        'valid_from', i.valid_from,
        'valid_to', nullif(i.valid_to, 'infinity'),
        'change_set', (select jsonb_build_object('id', cs.id, 'actor', cs.actor, 'actor_subject', cs.actor_subject,
                                                 'origin', cs.origin, 'reason', cs.reason,
                                                 'ticket_ref', cs.ticket_ref, 'request_id', cs.request_id)
                       from change_set cs where cs.id = i.change_set_id),
        'ci', jsonb_build_object(
            'id', (i.c).id, 'class', k.code, 'name', (i.c).name, 'lifecycle', (i.c).lifecycle, 'attrs', (i.c).attrs,
            'row_version', (i.c).row_version, 'created_at', (i.c).created_at, 'updated_at', (i.c).updated_at,
            'deleted_at', (i.c).deleted_at, 'organization_id', (i.c).org_id,
            'organization_name', party.organization_name((i.c).org_id), 'criticality', (i.c).criticality,
            'product_model', product_model_ref((i.c).product_model_id),
            'os_model', product_model_ref((i.c).os_model_id)),
        'relationships', (
            select coalesce(jsonb_agg(jsonb_build_object(
                       'id', r.rel_id, 'rel_type', r.code, 'direction', r.direction, 'label', r.label,
                       'ci', jsonb_build_object('id', r.other_id, 'class', r.other_class, 'name', r.other_name),
                       'attrs', coalesce(r.snapshot -> 'attrs', '{}'::jsonb),
                       'row_version', (r.snapshot ->> 'row_version')::int)
                   order by r.code, r.direction, lower(r.other_name), r.other_id), '[]'::jsonb)
            from relationships_then r),
        'identifiers', (
            select coalesce(jsonb_agg(jsonb_build_object(
                       'id', v.identifier_id, 'kind', v.snapshot ->> 'kind', 'kind_label', ik.label,
                       'value', v.snapshot ->> 'value', 'normalized', v.snapshot ->> 'normalized',
                       'source', v.snapshot ->> 'source', 'row_version', (v.snapshot ->> 'row_version')::int,
                       'created_at', v.snapshot -> 'created_at', 'updated_at', v.snapshot -> 'updated_at')
                   order by ik.sort_order, ik.code, v.snapshot ->> 'normalized'), '[]'::jsonb)
            from identifier_versions v join identifier_kind ik on ik.code = v.snapshot ->> 'kind'
            where v.op <> 'D'))
    from item_version i
    join ci_class k on k.id = (i.c).class_id
$$;
comment on function ci_state_at(uuid, timestamptz) is
    'The state of an item at a past time, read from history as the caller (ADR 0057); null when not visible then';
