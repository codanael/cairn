-- Metamodel, configuration items, typed relationships and system-time history.
-- Follows docs/data-model.md principles 1, 2, 4 and 7 and the reference schema in
-- docs/research/schema/starter_schema.sql. Domain rule violations raise SQLSTATE 'CMD01'
-- (the API answers 422).
--
-- Deployment: the first statement below, `create extension ltree`, needs the CREATE privilege on the database
-- (ltree is a trusted extension since PostgreSQL 13, so the database owner can create it; no superuser needed).
-- On an external PostgreSQL where the migration role lacks that privilege, the DBA runs
-- `create extension ltree;` in the Cairn database beforehand: `if not exists` then skips it.
create extension if not exists ltree;
create schema cmdb;
set local search_path = cmdb, public;

-- 1. METAMODEL ------------------------------------------------------------------------------

create table ci_class (
    id          smallint generated always as identity primary key,
    code        text not null unique check (code ~ '^[a-z][a-z0-9_]*$'),
    label       text not null,
    parent_id   smallint references ci_class,
    path        ltree not null,
    is_abstract boolean not null default false,
    description text
);
create index ci_class_path_gist on ci_class using gist (path);

create function trg_ci_class_path() returns trigger language plpgsql set search_path = cmdb, public as $$
begin
    if tg_op = 'UPDATE' and (new.parent_id is distinct from old.parent_id or new.code <> old.code) then
        raise exception 'the class tree is immutable once created: class %', old.code using errcode = 'CMD01';
    end if;
    if tg_op = 'INSERT' then
        if new.parent_id is null then
            new.path := text2ltree(new.code);
        else
            select p.path || new.code into new.path from ci_class p where p.id = new.parent_id;
        end if;
    end if;
    return new;
end $$;
create trigger ci_class_path before insert or update on ci_class
    for each row execute function trg_ci_class_path();

create table attr_def (
    class_id     smallint not null references ci_class,
    code         text not null check (code ~ '^[a-z][a-z0-9_]*$'),
    label        text not null,
    data_type    text not null check (data_type in
                 ('string', 'text', 'int', 'decimal', 'bool', 'date', 'timestamp',
                  'enum', 'ip', 'cidr', 'mac', 'ci_ref', 'json')),
    enum_values  text[],
    ref_class_id smallint references ci_class,
    is_required  boolean not null default false,
    is_indexed   boolean not null default false,
    primary key (class_id, code),
    check ((data_type = 'enum') = (enum_values is not null))
);

create table lifecycle_state (
    code           text primary key,
    label          text not null,
    is_operational boolean not null,
    sort_order     smallint not null
);

-- Attribute definitions of a class: its own and those inherited down the tree.
create view class_attr_effective as
select c.id as class_id, c.code as class_code, a.code, a.label, a.data_type, a.enum_values,
       a.ref_class_id, a.is_required, a.class_id as defined_on
from ci_class c
join ci_class anc on anc.path @> c.path
join attr_def a on a.class_id = anc.id;

-- 2. CONFIGURATION ITEMS --------------------------------------------------------------------

create table ci (
    id           uuid primary key default uuidv7(),
    class_id     smallint not null references ci_class,
    name         text not null check (name <> ''),
    lifecycle    text not null default 'planned' references lifecycle_state,
    attrs        jsonb not null default '{}' check (jsonb_typeof(attrs) = 'object'),
    row_version  int not null default 1,
    created_at   timestamptz not null default now(),
    updated_at   timestamptz not null default now(),
    last_seen_at timestamptz,
    deleted_at   timestamptz
);
create index ci_class_idx on ci (class_id) where deleted_at is null;
create index ci_name_idx on ci (lower(name)) where deleted_at is null;
create index ci_attrs_gin on ci using gin (attrs jsonb_path_ops);

-- Does a JSON value fit an attribute definition?
create function attr_value_ok(p_type text, p_enum text[], p_ref smallint, p_value jsonb)
returns boolean language plpgsql stable set search_path = cmdb, public as $$
declare
    kind text := jsonb_typeof(p_value);
    txt  text := p_value #>> '{}';
begin
    case p_type
        when 'string', 'text' then return kind = 'string';
        when 'int' then return kind = 'number' and (txt::numeric) = trunc(txt::numeric);
        when 'decimal' then return kind = 'number';
        when 'bool' then return kind = 'boolean';
        when 'json' then return kind <> 'null';
        when 'enum' then return kind = 'string' and txt = any (p_enum);
        when 'date' then return kind = 'string' and txt ~ '^\d{4}-\d{2}-\d{2}$' and txt::date is not null;
        when 'timestamp' then return kind = 'string' and txt ~ '^\d{4}-\d{2}-\d{2}[T ]' and txt::timestamptz is not null;
        when 'ip' then return kind = 'string' and txt !~ '/' and txt::inet is not null;
        when 'cidr' then return kind = 'string' and txt::cidr is not null;
        when 'mac' then return kind = 'string' and txt::macaddr is not null;
        when 'ci_ref' then
            return kind = 'string' and exists (
                select 1 from ci t join ci_class tc on tc.id = t.class_id
                where t.id = txt::uuid and t.deleted_at is null
                  and (p_ref is null or tc.path <@ (select path from ci_class where id = p_ref)));
        else return false;
    end case;
exception when others then
    return false;
end $$;

-- Integrity guard of CIs: concrete class, known lifecycle, attributes defined by the class and
-- well typed, required attributes present; then versioning (heartbeats do not bump the version).
create function trg_ci_validate() returns trigger language plpgsql set search_path = cmdb, public as $$
declare
    cls ci_class;
    bad text;
begin
    select * into cls from ci_class where id = new.class_id;
    if cls.is_abstract then
        raise exception 'class % is abstract and cannot be instantiated', cls.code using errcode = 'CMD01';
    end if;
    if tg_op = 'UPDATE' and new.class_id <> old.class_id then
        raise exception 'the class of a CI cannot change' using errcode = 'CMD01';
    end if;
    select string_agg(k, ', ' order by k) into bad
    from jsonb_object_keys(new.attrs) k
    where not exists (select 1 from class_attr_effective e where e.class_id = new.class_id and e.code = k);
    if bad is not null then
        raise exception 'class % does not define attribute(s): %', cls.code, bad using errcode = 'CMD01';
    end if;
    select string_agg(e.code || ' (expected ' || e.data_type || ')', ', ' order by e.code) into bad
    from class_attr_effective e
    join jsonb_each(new.attrs) a on a.key = e.code
    where e.class_id = new.class_id and not attr_value_ok(e.data_type, e.enum_values, e.ref_class_id, a.value);
    if bad is not null then
        raise exception 'wrong value type for attribute(s): %', bad using errcode = 'CMD01';
    end if;
    select string_agg(e.code, ', ' order by e.code) into bad
    from class_attr_effective e
    where e.class_id = new.class_id and e.is_required and not new.attrs ? e.code;
    if bad is not null then
        raise exception 'class % requires attribute(s): %', cls.code, bad using errcode = 'CMD01';
    end if;
    return new;
end $$;

-- 3. HISTORY HELPERS ------------------------------------------------------------------------

create table change_set (
    id         bigint generated always as identity primary key,
    at         timestamptz not null default now(),
    actor      text not null check (actor <> ''),
    request_id uuid,
    reason     text,
    ticket_ref text
);

-- Open the change set of the current transaction; every write to ci or ci_rel must follow it.
create function begin_change(p_actor text, p_reason text default null, p_request uuid default null,
                             p_ticket text default null)
returns bigint language plpgsql set search_path = cmdb, public as $$
declare
    cs bigint;
begin
    insert into change_set (actor, reason, request_id, ticket_ref)
    values (p_actor, p_reason, p_request, p_ticket) returning id into cs;
    perform set_config('cmdb.change_set_id', cs::text, true);
    return cs;
end $$;

create function current_change_set() returns bigint language plpgsql stable set search_path = cmdb, public as $$
declare
    cs bigint := nullif(current_setting('cmdb.change_set_id', true), '')::bigint;
begin
    if cs is null then
        raise exception 'no change set: call cmdb.begin_change() first' using errcode = 'CMD01';
    end if;
    return cs;
end $$;

-- A row as flat JSON: attrs keys appear as "attrs.<key>".
create function flat_row(r jsonb) returns jsonb language sql immutable set search_path = cmdb, public as $$
    select (r - 'attrs') || coalesce(
        (select jsonb_object_agg('attrs.' || e.key, e.value) from jsonb_each(coalesce(r -> 'attrs', '{}')) e), '{}')
$$;

-- {"field": [old, new]} for what changed; bookkeeping columns do not count.
create function row_diff(o jsonb, n jsonb) returns jsonb language sql immutable set search_path = cmdb, public as $$
    select coalesce(jsonb_object_agg(k, jsonb_build_array(f_o -> k, f_n -> k)), '{}')
    from (select flat_row(coalesce(o, '{}')) f_o, flat_row(coalesce(n, '{}')) f_n) rows,
         lateral (select jsonb_object_keys(f_o || f_n) k) keys
    where (f_o -> k) is distinct from (f_n -> k)
      and k not in ('updated_at', 'row_version', 'last_seen_at')
$$;

create function trg_ci_version() returns trigger language plpgsql set search_path = cmdb, public as $$
begin
    if tg_op = 'UPDATE' then
        if row_diff(to_jsonb(old), to_jsonb(new)) = '{}' then
            return new;  -- heartbeat: only last_seen_at changed
        end if;
        new.row_version := old.row_version + 1;
        new.updated_at := now();
    end if;
    return new;
end $$;

create trigger ci_1_validate before insert or update on ci
    for each row execute function trg_ci_validate();
create trigger ci_2_version before insert or update on ci
    for each row execute function trg_ci_version();

create table ci_history (
    ci_id         uuid not null,
    row_version   int not null,
    valid_from    timestamptz not null,
    valid_to      timestamptz not null default 'infinity',
    op            char(1) not null check (op in ('I', 'U', 'D')),
    change_set_id bigint not null references change_set,
    snapshot      jsonb not null,
    diff          jsonb not null,
    primary key (ci_id, row_version)
);
create index ci_history_time on ci_history using brin (valid_from);

create function trg_ci_history() returns trigger language plpgsql set search_path = cmdb, public as $$
declare
    cs bigint := current_change_set();
    ts timestamptz := clock_timestamp();
begin
    if tg_op = 'INSERT' then
        insert into ci_history values (new.id, new.row_version, ts, 'infinity', 'I', cs, to_jsonb(new),
                                       row_diff(null, to_jsonb(new)));
    elsif tg_op = 'UPDATE' then
        if new.row_version = old.row_version then
            return null;  -- heartbeat: no version
        end if;
        update ci_history set valid_to = ts where ci_id = old.id and valid_to = 'infinity';
        insert into ci_history values (new.id, new.row_version, ts, 'infinity',
                                       case when old.deleted_at is null and new.deleted_at is not null
                                            then 'D' else 'U' end,
                                       cs, to_jsonb(new), row_diff(to_jsonb(old), to_jsonb(new)));
    else
        update ci_history set valid_to = ts where ci_id = old.id and valid_to = 'infinity';
        insert into ci_history values (old.id, old.row_version + 1, ts, ts, 'D', cs, to_jsonb(old),
                                       row_diff(to_jsonb(old), null));
    end if;
    return null;
end $$;
create trigger ci_history after insert or update or delete on ci
    for each row execute function trg_ci_history();

-- 4. RELATIONSHIPS --------------------------------------------------------------------------

create table rel_type (
    id             smallint generated always as identity primary key,
    code           text not null unique check (code ~ '^[a-z][a-z0-9_]*$'),
    forward_label  text not null,
    reverse_label  text not null,
    is_containment boolean not null default false,
    is_symmetric   boolean not null default false,
    -- to_source: if the target fails, the source is impacted (A depends_on B)
    -- to_target: if the source fails, the target is impacted (A contains B)
    impact_flows   text not null default 'to_source' check (impact_flows in ('none', 'to_source', 'to_target', 'both'))
);

-- Which classes a relationship type may link; the rule covers the subclasses of both classes.
create table rel_rule (
    rel_type_id     smallint not null references rel_type,
    source_class_id smallint not null references ci_class,
    target_class_id smallint not null references ci_class,
    max_targets     int check (max_targets > 0),  -- null = unbounded
    primary key (rel_type_id, source_class_id, target_class_id)
);

create table ci_rel (
    id           uuid primary key default uuidv7(),
    rel_type_id  smallint not null references rel_type,
    source_ci_id uuid not null references ci,
    target_ci_id uuid not null references ci,
    attrs        jsonb not null default '{}' check (jsonb_typeof(attrs) = 'object'),
    row_version  int not null default 1,
    created_at   timestamptz not null default now(),
    last_seen_at timestamptz,
    deleted_at   timestamptz,
    check (source_ci_id <> target_ci_id)
);
create unique index ci_rel_uniq on ci_rel (rel_type_id, source_ci_id, target_ci_id) where deleted_at is null;
create index ci_rel_out on ci_rel (source_ci_id, rel_type_id) where deleted_at is null;
create index ci_rel_in on ci_rel (target_ci_id, rel_type_id) where deleted_at is null;

create function trg_ci_rel_validate() returns trigger language plpgsql set search_path = cmdb, public as $$
declare
    src ci_class;
    tgt ci_class;
    rt text;
    cap int;
begin
    select c.* into src from ci join ci_class c on c.id = ci.class_id where ci.id = new.source_ci_id;
    select c.* into tgt from ci join ci_class c on c.id = ci.class_id where ci.id = new.target_ci_id;
    select code into rt from rel_type where id = new.rel_type_id;
    if src.id is null or tgt.id is null then
        raise exception 'the source or the target CI does not exist' using errcode = 'CMD01';
    end if;
    if new.deleted_at is null then
        if exists (select 1 from ci where id in (new.source_ci_id, new.target_ci_id) and deleted_at is not null) then
            raise exception 'a relationship cannot link a deleted CI' using errcode = 'CMD01';
        end if;
        select min(coalesce(r.max_targets, 2147483647)) into cap
        from rel_rule r
        join ci_class rs on rs.id = r.source_class_id and rs.path @> src.path
        join ci_class rtg on rtg.id = r.target_class_id and rtg.path @> tgt.path
        where r.rel_type_id = new.rel_type_id;
        if cap is null then
            raise exception 'no rule allows % between classes % and %', rt, src.code, tgt.code using errcode = 'CMD01';
        end if;
        if tg_op = 'INSERT' or new.deleted_at is distinct from old.deleted_at
           or new.target_ci_id <> old.target_ci_id or new.source_ci_id <> old.source_ci_id then
            if (select count(*) from ci_rel x
                where x.source_ci_id = new.source_ci_id and x.rel_type_id = new.rel_type_id
                  and x.target_ci_id <> new.target_ci_id and x.deleted_at is null and x.id <> new.id) >= cap then
                raise exception '% allows at most % target(s) per % CI', rt, cap, src.code using errcode = 'CMD01';
            end if;
        end if;
    end if;
    if tg_op = 'UPDATE' then
        if row_diff(to_jsonb(old), to_jsonb(new)) = '{}' then
            return new;
        end if;
        new.row_version := old.row_version + 1;
    end if;
    return new;
end $$;

create trigger ci_rel_validate before insert or update on ci_rel
    for each row execute function trg_ci_rel_validate();

create table ci_rel_history (
    rel_id        uuid not null,
    row_version   int not null,
    valid_from    timestamptz not null,
    valid_to      timestamptz not null default 'infinity',
    op            char(1) not null check (op in ('I', 'U', 'D')),
    change_set_id bigint not null references change_set,
    snapshot      jsonb not null,
    diff          jsonb not null,
    primary key (rel_id, row_version)
);
create index ci_rel_history_time on ci_rel_history using brin (valid_from);
create index ci_rel_history_source on ci_rel_history ((snapshot ->> 'source_ci_id'));
create index ci_rel_history_target on ci_rel_history ((snapshot ->> 'target_ci_id'));

create function trg_ci_rel_history() returns trigger language plpgsql set search_path = cmdb, public as $$
declare
    cs bigint := current_change_set();
    ts timestamptz := clock_timestamp();
begin
    if tg_op = 'INSERT' then
        insert into ci_rel_history values (new.id, new.row_version, ts, 'infinity', 'I', cs, to_jsonb(new),
                                           row_diff(null, to_jsonb(new)));
    elsif tg_op = 'UPDATE' then
        if new.row_version = old.row_version then
            return null;
        end if;
        update ci_rel_history set valid_to = ts where rel_id = old.id and valid_to = 'infinity';
        insert into ci_rel_history values (new.id, new.row_version, ts, 'infinity',
                                           case when old.deleted_at is null and new.deleted_at is not null
                                                then 'D' else 'U' end,
                                           cs, to_jsonb(new), row_diff(to_jsonb(old), to_jsonb(new)));
    else
        update ci_rel_history set valid_to = ts where rel_id = old.id and valid_to = 'infinity';
        insert into ci_rel_history values (old.id, old.row_version + 1, ts, ts, 'D', cs, to_jsonb(old),
                                           row_diff(to_jsonb(old), null));
    end if;
    return null;
end $$;
create trigger ci_rel_history after insert or update or delete on ci_rel
    for each row execute function trg_ci_rel_history();

-- 5. IMPACT ANALYSIS ------------------------------------------------------------------------

-- Every CI impacted if p_ci fails, one row per CI at its shallowest depth. `path` lists the CIs from
-- p_ci to the impacted one, `via` the relationship types crossed. Edges are followed in the direction
-- impact flows (rel_type.impact_flows); a CI already on the path is not followed again, so cycles end.
-- Deleted and non-operational CIs neither carry nor receive impact.
create function impacted_by(p_ci uuid, p_max_depth int default 10)
returns table (ci_id uuid, depth int, path uuid[], via text[])
language sql stable set search_path = cmdb, public as $$
    with recursive walk(ci_id, depth, path, via) as (
        select p_ci, 0, array[p_ci], array[]::text[]
        union all
        select e.next_id, w.depth + 1, w.path || e.next_id, w.via || e.code
        from walk w
        cross join lateral (
            select r.source_ci_id as next_id, t.code
            from ci_rel r join rel_type t on t.id = r.rel_type_id
            where r.target_ci_id = w.ci_id and r.deleted_at is null and t.impact_flows in ('to_source', 'both')
            union all
            select r.target_ci_id, t.code
            from ci_rel r join rel_type t on t.id = r.rel_type_id
            where r.source_ci_id = w.ci_id and r.deleted_at is null and t.impact_flows in ('to_target', 'both')
        ) e
        join ci c on c.id = e.next_id and c.deleted_at is null
        join lifecycle_state ls on ls.code = c.lifecycle and ls.is_operational
        where w.depth < p_max_depth and e.next_id <> all (w.path)
    )
    select distinct on (w.ci_id) w.ci_id, w.depth, w.path, w.via
    from walk w
    where w.depth > 0
    order by w.ci_id, w.depth, w.path
$$;
