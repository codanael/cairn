-- Reconciliation, step 5: the explain panel of the item page (roadmap 4.2, part 2, ADR 0030), in the schema `recon`.
--
-- The page shows the records of the sources linked to an item, and their raw payload. A raw record may hold data the
-- item does not show (a field no mapping reads, the name of a person, a folder path). Design section 3.4: only a
-- caller who may see the records of the source reads them, that is a caller who may write in the organization of the
-- source (`rights.may_write_org`, as the policy source_record_scoped of migration 0032). A role that only reads (its
-- `rights.user_role.can_write` is false, ADR 0011) may write nowhere, also while the check of writes is off: it sees
-- the records (source, key, status, how they matched) but not their payload.
--
-- - `recon.may_read_payload(org)`: may the caller read the raw records of a source of organization `org`? Always for
--   a trusted caller (no roles: sign-in off, the worker).
-- - `recon.ci_sources_json`: the payload of a record is null when the caller may not read it. Replaces
--   recon.ci_sources_json of migration 0034. recon.unlock_claim (migration 0034) returns this answer too.
--
-- Read as the caller; no function here is SECURITY DEFINER.
--
-- Undo: create recon.ci_sources_json of migration 0034 again and drop recon.may_read_payload.

set local search_path = recon, public;

-- May the caller read the raw records of a source whose owner organization is p_org? A trusted caller (no roles set)
-- always; else a caller with a role that may write, who may write in p_org (with the check of writes off: every
-- organization).
create function may_read_payload(p_org uuid)
returns boolean language sql stable set search_path = recon, public as $$
    select rights.current_roles() is null
        or (exists (select 1 from rights.user_role r where r.code = any (rights.current_roles()) and r.can_write)
            and rights.may_write_org(p_org))
$$;

-- What the sources say about item p_ci, as the caller sees it (the explain panel): for each field, the value of the
-- item, the winning claim, the other claims and why they lost, and who set it by hand; the records of the sources
-- linked to the item that the caller may read (row level security of recon.source_record), with their payload when
-- the caller may read it (may_read_payload), else null. Null when the caller may not read the item, or it does not
-- exist. Replaces recon.ci_sources_json of migration 0034.
create or replace function ci_sources_json(p_ci uuid)
returns jsonb language sql stable set search_path = recon, public as $$
    with item as (
        select c.id, c.class_id, c.org_id, c.name, to_jsonb(c) as j from cmdb.ci c where c.id = p_ci),
    claims as (
        select r from claim_ranked r where r.ci_id = p_ci),
    fields as (
        select f.field
        from item i
        cross join lateral (
            select x.field from unnest(array['name', 'lifecycle', 'organization', 'criticality', 'product_model',
                                             'os_model']) x(field)
            union
            select 'attr:' || k from jsonb_object_keys(i.j -> 'attrs') k
            union
            select (c.r).attr from claims c) f),
    per_field as (
        select f.field, field_value(i.j, f.field) as value,
               (select c.r from claims c where (c.r).attr = f.field and (c.r).place = 1) as w
        from fields f cross join item i)
    select jsonb_build_object(
        'ci_id', i.id, 'name', i.name,
        'may_unlock', rights.may(i.class_id, 'update') and rights.may_write_org(i.org_id),
        'fields', coalesce((
            select jsonb_agg(jsonb_build_object(
                'field', p.field, 'label', field_label(i.class_id, p.field), 'value', p.value,
                'claimed', (p.w).ci_id is not null,
                'winner', case when (p.w).ci_id is not null then claim_json(p.w, p.w) end,
                'differs', (p.w).ci_id is not null and claim_shown((p.w).org_id) and (p.w).value <> p.value,
                'set_by_hand', (select jsonb_build_object(
                                    'actor', case when claim_shown((c.r).org_id) then (c.r).actor end,
                                    'at', case when claim_shown((c.r).org_id) then (c.r).observed_at end,
                                    'wins', (c.r).place = 1)
                                from claims c where (c.r).attr = p.field and (c.r).source_kind = 'manual'),
                'claims', (select coalesce(jsonb_agg(claim_json(c.r, p.w) order by (c.r).place), '[]')
                           from claims c where (c.r).attr = p.field))
                order by case p.field when 'name' then 1 when 'lifecycle' then 2 when 'organization' then 3
                                      when 'criticality' then 4 when 'product_model' then 5 when 'os_model' then 6
                                      else 7 end, p.field)
            from per_field p
            where p.value <> 'null'::jsonb or (p.w).ci_id is not null), '[]'),
        'records', coalesce((
            select jsonb_agg(jsonb_build_object(
                'id', x.id, 'source', s.code, 'source_label', s.label, 'record_type', x.record_type,
                'key', x.external_key, 'status', x.status, 'matched_by', x.matched_by,
                'first_seen_run', x.first_seen_run, 'last_seen_run', x.last_seen_run, 'last_seen_at', x.last_seen_at,
                'payload', case when may_read_payload(s.org_id) then x.payload end)
                order by s.code, x.record_type, x.external_key)
            from source_record x join source s on s.id = x.source_id
            where x.ci_id = i.id), '[]'))
    from item i
$$;
