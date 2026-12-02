-- Product owners declare applications: owner and business criticality, environments, servers and SBOM
-- components. The model stays data (classes, attributes, rules exist since 0003 and 0005); this migration adds
-- the few attributes, one integrity guard, and the set-based functions the API calls (AGENTS.md: SQL first).
set local search_path = cmdb, public;

-- 1. Attributes ---------------------------------------------------------------------------------

insert into attr_def (class_id, code, label, data_type, enum_values, is_required, is_indexed)
select c.id, v.code, v.label, v.data_type, null, false, v.is_indexed
from (values
    ('application', 'owner', 'Owner', 'string', false),
    ('application', 'business_criticality', 'Business criticality (1 highest to 4 lowest)', 'int', false),
    ('business_service', 'owner', 'Owner', 'string', false),
    ('business_service', 'business_criticality', 'Business criticality (1 highest to 4 lowest)', 'int', false),
    ('software', 'purl', 'Package URL (purl)', 'string', true)
) as v(class_code, code, label, data_type, is_indexed)
join ci_class c on c.code = v.class_code;

-- One live software CI per package URL: the same component in two applications is one CI.
create unique index ci_software_purl on ci ((attrs ->> 'purl')) where deleted_at is null and attrs ? 'purl';

-- 2. Integrity: criticality is 1 to 4 ----------------------------------------------------------------

create function trg_ci_criticality() returns trigger language plpgsql set search_path = cmdb, public as $$
begin
    -- runs after trg_ci_validate, so the value is already known to be a JSON integer
    if new.attrs ? 'business_criticality' and (new.attrs ->> 'business_criticality')::numeric not between 1 and 4 then
        raise exception 'business_criticality must be between 1 and 4' using errcode = 'CMD01';
    end if;
    return new;
end $$;
create trigger ci_3_criticality before insert or update on ci
    for each row execute function trg_ci_criticality();

-- 3. Functions -----------------------------------------------------------------------------------

-- The application with its environments, instances, servers and components; null if it does not exist.
create function application_detail(p_app uuid) returns jsonb language sql stable set search_path = cmdb, public as $$
    select jsonb_build_object(
        'id', a.id, 'name', a.name, 'owner', a.attrs -> 'owner',
        'business_criticality', a.attrs -> 'business_criticality',
        'business_services', coalesce((
            select jsonb_agg(jsonb_build_object('id', s.id, 'name', s.name) order by s.name, s.id)
            from ci_rel r join rel_type t on t.id = r.rel_type_id and t.code = 'depends_on'
            join ci s on s.id = r.source_ci_id and s.deleted_at is null
            join ci_class sk on sk.id = s.class_id and sk.code = 'business_service'
            where r.target_ci_id = a.id and r.deleted_at is null), '[]'),
        'environments', coalesce((
            select jsonb_agg(jsonb_build_object(
                'environment', i.attrs ->> 'environment',
                'instance', jsonb_build_object('id', i.id, 'name', i.name),
                'servers', coalesce((
                    select jsonb_agg(jsonb_build_object('id', h.id, 'name', h.name, 'class', hk.code)
                                     order by h.name, h.id)
                    from ci_rel r join rel_type t on t.id = r.rel_type_id and t.code = 'runs_on'
                    join ci h on h.id = r.target_ci_id and h.deleted_at is null
                    join ci_class hk on hk.id = h.class_id
                    where r.source_ci_id = i.id and r.deleted_at is null), '[]'),
                'components', coalesce((
                    select jsonb_agg(jsonb_build_object('id', w.id, 'name', w.name, 'purl', w.attrs -> 'purl',
                                                        'version', w.attrs -> 'version')
                                     order by w.attrs ->> 'purl', w.id)
                    from ci_rel r join rel_type t on t.id = r.rel_type_id and t.code = 'depends_on'
                    join ci w on w.id = r.target_ci_id and w.deleted_at is null
                    join ci_class wk on wk.id = w.class_id and wk.code = 'software'
                    where r.source_ci_id = i.id and r.deleted_at is null), '[]'))
                order by i.attrs ->> 'environment', i.id)
            from ci_rel r join rel_type t on t.id = r.rel_type_id and t.code = 'contains'
            join ci i on i.id = r.target_ci_id and i.deleted_at is null
            join ci_class ik on ik.id = i.class_id and ik.code = 'application_instance'
            where r.source_ci_id = a.id and r.deleted_at is null), '[]'))
    from ci a join ci_class k on k.id = a.class_id and k.code = 'application'
    where a.id = p_app and a.deleted_at is null
$$;

-- Create the application, its business service (which depends on it) and one instance per environment.
create function declare_application(p_name text, p_owner text, p_criticality int, p_envs text[])
returns uuid language plpgsql set search_path = cmdb, public as $$
declare
    app uuid;
    svc uuid;
    env text;
    inst uuid;
    v_attrs jsonb := jsonb_build_object('owner', p_owner, 'business_criticality', p_criticality);
begin
    if coalesce(cardinality(p_envs), 0) = 0 or exists (select 1 from unnest(p_envs) e where btrim(e) = '') then
        raise exception 'an application needs at least one named environment' using errcode = 'CMD01';
    end if;
    if (select count(distinct e) from unnest(p_envs) e) <> cardinality(p_envs) then
        raise exception 'environment names must be unique' using errcode = 'CMD01';
    end if;
    insert into ci (class_id, name, lifecycle, attrs)
    select id, p_name, 'active', v_attrs from ci_class where code = 'application' returning id into app;
    insert into ci (class_id, name, lifecycle, attrs)
    select id, p_name, 'active', v_attrs from ci_class where code = 'business_service' returning id into svc;
    insert into ci_rel (rel_type_id, source_ci_id, target_ci_id)
    select id, svc, app from rel_type where code = 'depends_on';
    foreach env in array p_envs loop
        insert into ci (class_id, name, lifecycle, attrs)
        select id, p_name || ' (' || env || ')', 'active', jsonb_build_object('environment', env)
        from ci_class where code = 'application_instance' returning id into inst;
        insert into ci_rel (rel_type_id, source_ci_id, target_ci_id)
        select id, app, inst from rel_type where code = 'contains';
    end loop;
    return app;
end $$;

-- The application that owns an instance; null if p_instance is not a live application instance.
create function instance_application(p_instance uuid) returns uuid language sql stable
set search_path = cmdb, public as $$
    select r.source_ci_id
    from ci i join ci_class k on k.id = i.class_id and k.code = 'application_instance'
    join ci_rel r on r.target_ci_id = i.id and r.deleted_at is null
    join rel_type t on t.id = r.rel_type_id and t.code = 'contains'
    where i.id = p_instance and i.deleted_at is null
    limit 1
$$;

-- Run an instance on existing hosts. Returns how many links are new; an unknown, deleted or non-host id
-- fails the whole call. Servers already linked are left alone.
create function attach_servers(p_instance uuid, p_servers uuid[]) returns int
language plpgsql set search_path = cmdb, public as $$
declare
    bad uuid[];
    added int;
begin
    select array_agg(x order by x) into bad
    from (select distinct x from unnest(p_servers) x) s
    where not exists (select 1 from ci c where c.id = s.x and c.deleted_at is null and class_under(c.class_id, 'host'));
    if bad is not null then
        raise exception 'unknown server(s): %', bad using errcode = 'CMD01';
    end if;
    insert into ci_rel (rel_type_id, source_ci_id, target_ci_id)
    select t.id, p_instance, s.x from rel_type t, (select distinct x from unnest(p_servers) x) s
    where t.code = 'runs_on'
      and not exists (select 1 from ci_rel r where r.rel_type_id = t.id and r.source_ci_id = p_instance
                      and r.target_ci_id = s.x and r.deleted_at is null);
    get diagnostics added = row_count;
    return added;
end $$;

-- Make the software of an instance equal to the components of a CycloneDX document (already checked by the
-- API): create the software CIs that do not exist (one per purl), link the new ones, end the links to
-- components that are gone. Running it twice with the same document changes nothing. History keeps ended links.
create function apply_sbom(p_instance uuid, p_bom jsonb) returns jsonb
language plpgsql set search_path = cmdb, public as $$
declare
    total int;
    skipped int;
    created int;
    linked int;
    ended int;
begin
    create temporary table sbom_component on commit drop as
    with recursive walk(c) as (
        select e from jsonb_array_elements(coalesce(p_bom -> 'components', '[]')) e
        union all
        select e from walk w, jsonb_array_elements(coalesce(w.c -> 'components', '[]')) e)
    select distinct on (c ->> 'purl') c ->> 'purl' as purl,
           coalesce(nullif(c ->> 'group', '') || '/', '') || coalesce(nullif(c ->> 'name', ''), c ->> 'purl') as name,
           nullif(c ->> 'version', '') as version
    from walk where nullif(c ->> 'purl', '') is not null
    order by c ->> 'purl';
    select count(*) into total from sbom_component;
    select count(*) into skipped from (
        with recursive walk(c) as (
            select e from jsonb_array_elements(coalesce(p_bom -> 'components', '[]')) e
            union all
            select e from walk w, jsonb_array_elements(coalesce(w.c -> 'components', '[]')) e)
        select 1 from walk where nullif(c ->> 'purl', '') is null) s;

    insert into ci (class_id, name, lifecycle, attrs)
    select k.id, s.name, 'active',
           jsonb_build_object('purl', s.purl) || case when s.version is null then '{}'
                                                      else jsonb_build_object('version', s.version) end
    from sbom_component s cross join ci_class k
    where k.code = 'software'
      and not exists (select 1 from ci x where x.attrs ->> 'purl' = s.purl and x.deleted_at is null)
    on conflict do nothing;
    get diagnostics created = row_count;

    insert into ci_rel (rel_type_id, source_ci_id, target_ci_id)
    select t.id, p_instance, w.id
    from sbom_component s join ci w on w.attrs ->> 'purl' = s.purl and w.deleted_at is null
    cross join rel_type t
    where t.code = 'depends_on'
      and not exists (select 1 from ci_rel r where r.rel_type_id = t.id and r.source_ci_id = p_instance
                      and r.target_ci_id = w.id and r.deleted_at is null);
    get diagnostics linked = row_count;

    update ci_rel r set deleted_at = now()
    from rel_type t, ci w
    where t.code = 'depends_on' and r.rel_type_id = t.id and r.source_ci_id = p_instance and r.deleted_at is null
      and w.id = r.target_ci_id and w.attrs ? 'purl' and class_under(w.class_id, 'software')
      and not exists (select 1 from sbom_component s where s.purl = w.attrs ->> 'purl');
    get diagnostics ended = row_count;

    drop table sbom_component;
    return jsonb_build_object('components', total, 'software_created', created, 'linked', linked,
                              'unlinked', ended, 'unchanged', total - linked, 'skipped_without_purl', skipped);
end $$;
