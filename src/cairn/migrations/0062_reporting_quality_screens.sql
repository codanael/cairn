-- Phase 6, step 8: the data quality screens (roadmap 6.4, part 2; design docs/design/phase6-search-quality-reporting.md,
-- section 3.3; ADR 0058). Three read functions of the schema `reporting`, for the API:
--
-- - `reporting.quality_items_json`: the error list of a rule (its findings), a page at a time, with the item's name,
--   class, organization and since when it is wrong.
-- - `reporting.quality_finding_rows`: the same list as the rows of an export file (the header first), read in blocks
--   by `Session.stream` (ADR 0054).
-- - `reporting.ci_quality_json`: the rules one item breaks, for the item page.
--
-- All three run as the caller (SECURITY INVOKER, as every function of the module): the policy of quality_finding
-- keeps the findings of the organizations the caller reads, and the join to cmdb.ci (its policy) keeps the items the
-- caller may read now. So a unit sees only its own findings, on every screen and in the export. Nothing here writes.
--
-- Undo: drop function reporting.quality_items_json(text, uuid[], int, int), reporting.quality_finding_rows(text,
-- uuid[], int) and reporting.ci_quality_json(uuid). Nothing else refers to them.
set local search_path = reporting, public;

-- The error list of a rule: a page of its findings, among the items the caller reads (the policies of quality_finding
-- and cmdb.ci) and, with p_orgs, of these organizations (the organization of the finding, as the daily counts). By
-- name. Null when there is no such rule. Each item: id, name, class (code and label), lifecycle, organization (now)
-- and `since`.
create function reporting.quality_items_json(p_code text, p_orgs uuid[], p_limit int, p_offset int) returns jsonb
language sql stable as $$
    with rule as (select r.id, r.code, r.name from reporting.quality_rule r where r.code = p_code),
    hit as materialized (
        select f.ci_id, f.since, c.name, c.class_id, c.lifecycle, c.org_id
        from rule r
        join reporting.quality_finding f on f.rule_id = r.id
        join cmdb.ci c on c.id = f.ci_id and c.deleted_at is null
        where p_orgs is null or f.org_id = any (p_orgs)),
    page as (
        select h.* from hit h
        order by lower(h.name), h.name, h.ci_id
        limit p_limit offset p_offset)
    select jsonb_build_object(
        'code', r.code, 'name', r.name, 'total', (select count(*) from hit), 'limit', p_limit, 'offset', p_offset,
        'items', coalesce((
            select jsonb_agg(jsonb_build_object(
                       'id', p.ci_id, 'name', p.name, 'class', k.code, 'class_label', k.label,
                       'lifecycle', p.lifecycle,
                       'organization', jsonb_build_object('id', p.org_id,
                                                          'name', party.organization_name(p.org_id)),
                       'since', p.since)
                   order by lower(p.name), p.name, p.ci_id)
            from page p join cmdb.ci_class k on k.id = p.class_id), '[]'::jsonb))
    from rule r
$$;

-- The error list of a rule as the rows of an export (ADR 0054): first the header (`{"columns": [{field, label,
-- kind}]}`, as cmdb.search_rows gives it), then one JSON array of texts per finding, by name: the name, the class
-- code, the path of the organization (from the first organization the caller sees, as the CSV import reads it), the
-- lifecycle, `since` (ISO 8601, UTC) and the id of the item. Among the items the caller reads and, with p_orgs, of
-- these organizations. No row when there is no such rule; CMD01 past p_max findings.
create function reporting.quality_finding_rows(p_code text, p_orgs uuid[], p_max int) returns setof jsonb
language plpgsql stable set jit = off as $$
declare
    v_rule bigint;
    v_count bigint;
begin
    if p_max is null or p_max not between 1 and 100000 then
        raise exception 'an export has 1 to 100,000 rows' using errcode = 'CMD01';
    end if;
    select r.id into v_rule from reporting.quality_rule r where r.code = p_code;
    if v_rule is null then
        return;
    end if;
    return next jsonb_build_object('columns', jsonb_build_array(
        jsonb_build_object('field', 'name', 'label', 'Name', 'kind', 'text'),
        jsonb_build_object('field', 'class', 'label', 'Class', 'kind', 'class'),
        jsonb_build_object('field', 'organization', 'label', 'Organization', 'kind', 'org'),
        jsonb_build_object('field', 'lifecycle', 'label', 'Lifecycle', 'kind', 'choice'),
        jsonb_build_object('field', 'since', 'label', 'Wrong since', 'kind', 'timestamp'),
        jsonb_build_object('field', 'id', 'label', 'Id', 'kind', 'text')));
    return query
        with recursive org_path(id, path) as (
            select o.id, o.name from party.organization_info o
            where o.active
              and (o.parent_id is null
                   or not exists (select 1 from party.organization_info x where x.id = o.parent_id))
            union all
            select o.id, p.path || '/' || o.name from party.organization_info o join org_path p on o.parent_id = p.id
            where o.active)
        select jsonb_build_array(
                   c.name, k.code,
                   coalesce(op.path, (select o.name from party.organization_info o where o.id = c.org_id)),
                   c.lifecycle, to_char(f.since at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'), c.id::text)
        from reporting.quality_finding f
        join cmdb.ci c on c.id = f.ci_id and c.deleted_at is null
        join cmdb.ci_class k on k.id = c.class_id
        left join org_path op on op.id = c.org_id
        where f.rule_id = v_rule and (p_orgs is null or f.org_id = any (p_orgs))
        order by lower(c.name), c.name, c.id
        limit p_max + 1;
    get diagnostics v_count = row_count;
    if v_count > p_max then
        raise exception 'the rule finds more than % items: choose an organization to export them',
            to_char(p_max, 'FM999,999,999') using errcode = 'CMD01';
    end if;
end $$;

-- The rules an item breaks (its findings), the most severe first, among the findings the caller reads. Null when the
-- caller may not read the item (or it does not exist), as the other pages of an item; an empty list for a deleted
-- item (its findings go at the next run).
create function reporting.ci_quality_json(p_ci uuid) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'ci_id', c.id,
        'items', coalesce((
            select jsonb_agg(jsonb_build_object(
                       'code', r.code, 'name', r.name, 'description', r.description, 'category', r.category,
                       'severity', r.severity, 'state', r.state, 'since', f.since)
                   order by case r.severity when 'high' then 0 when 'medium' then 1 else 2 end, lower(r.name), r.code)
            from reporting.quality_finding f
            join reporting.quality_rule r on r.id = f.rule_id
            where f.ci_id = c.id and c.deleted_at is null), '[]'::jsonb))
    from cmdb.ci c
    where c.id = p_ci
$$;
