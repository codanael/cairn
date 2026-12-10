-- Reconciliation, step 2: mapping, identification and the plan (roadmap 4.1, part 2, ADR 0029), in the schema `recon`.
--
-- - `recon.source_mapping`: how a raw record of a source becomes the fields of an item (class, name, lifecycle,
--   organization, attributes, identifiers). A record type without rows, or with only an `identity` row, uses the
--   identity mapping: the record already uses Cairn's field names (`class`, `name`, `lifecycle`, `organization`,
--   `attrs`, `identifiers`). Without rows it creates no item: the `identity` row (or the `name` row of a mapping) with
--   may_create lets the source create items.
-- - `recon.org_rule`: owner rules of a source: a field of the record gives the owner organization of a new item
--   (equals, prefix, or the name or path of an organization). Without a rule, the source's own organization.
-- - `recon.ident_rule`: ordered identification rules per class (and its subclasses; the nearest class with rules
--   wins, as for lifecycle rules). Only the identifier kinds named in a rule are used to match. Seeded.
-- - `recon.run_item`: the work table of a run, one row per record the run acts on.
-- - Functions `prepare_run`, `match_run` and `plan_run`: the steps of the job `recon.run` (cairn.recon.jobs). Each is
--   one call in its own transaction, opened with the run's subject and roles (rights.set_caller), so the source only
--   sees the items it may read, and the plan checks its class rights and write scope. The run stops at `planned`:
--   nothing is written to items yet (step 4).
-- - `complete_run` adds the job; `abort_run` also cancels a run that is matching or planned.
-- - The review queue: a person decides about a record (link it to an item, create a new item, ignore it).
--
-- No function here is SECURITY DEFINER: everything runs as the caller. The rules and mappings hold no data of an
-- organization (an owner rule names an organization by id; the API shows its name only to who may read it).
--
-- Undo: drop the tables source_mapping, org_rule, ident_rule, run_item and the sequence mapping_version_seq; drop the
-- columns processed_run, processed_at, candidates, class_code, name of recon.source_record; drop the functions of
-- this file; put back complete_run and abort_run of migration 0032; delete the schedule `recon_cleanup_items`;
-- revoke usage on schema jobs and insert on jobs.job from cairn_scoped, drop the policies of jobs.job and disable
-- its row level security. The mappings and rules are lost.

set local search_path = recon, public;

-- 1. Mapping -----------------------------------------------------------------------------------------------------------

-- Each save of the mapping of a source takes the next number: a record mapped with another number is mapped again.
create sequence mapping_version_seq;

create table source_mapping (
    id            int generated always as identity primary key,
    source_id     smallint not null references source,
    record_type   text not null check (record_type ~ '^[a-z][a-z0-9_]{0,62}$'),
    target_kind   text not null default 'ci' check (target_kind = 'ci'),
    class_code    text check (class_code ~ '^[a-z][a-z0-9_]*$'),
    target        text not null
                  check (target ~ ('^(identity|class|name|lifecycle|organization|attr:[a-z][a-z0-9_]*'
                                   '|identifier:[a-z][a-z0-9_]*)$')),
    from_field    text check (from_field ~ '^[^.]+(\.[^.]+)*$' and length(from_field) <= 200),
    transform     text not null default 'none' check (transform in ('none', 'trim', 'lower', 'upper', 'map', 'const')),
    transform_arg jsonb,
    may_create    boolean not null default false,
    version       bigint not null,
    unique (source_id, record_type, target),
    check (target = 'identity' or (transform = 'const') = (from_field is null)),
    check (target <> 'identity' or (from_field is null and transform = 'none' and transform_arg is null
                                    and class_code is null)),
    check (transform <> 'const' or transform_arg is not null),
    check (transform <> 'map' or jsonb_typeof(transform_arg) = 'object'),
    check (not may_create or target in ('name', 'identity'))
);
comment on table source_mapping is 'How a record of a source becomes the fields of an item (ADR 0029)';
comment on column source_mapping.from_field is 'A key of the payload; a dot goes one level down (config.hardware.numCPU)';
comment on column source_mapping.transform_arg is 'For `map`: {"from": "to"} ("*" for any other value); for `const`: the value';
comment on column source_mapping.target is
    'A field of the item, or `identity`: the record type uses Cairn''s field names (the only row of its type)';
comment on column source_mapping.may_create is
    'On the `name` or `identity` row: the source may create items of this record type (default: it may not)';
comment on column source_mapping.version is 'The save that wrote the row (mapping_version_seq)';

-- 2. Owner rules -------------------------------------------------------------------------------------------------------

create table org_rule (
    id          int generated always as identity primary key,
    source_id   smallint not null references source,
    priority    int not null check (priority between 1 and 1000),
    from_field  text not null check (from_field ~ '^[^.]+(\.[^.]+)*$' and length(from_field) <= 200),
    match       text not null check (match in ('equals', 'prefix', 'org_path')),
    value       text check (length(value) between 1 and 500),
    org_id      uuid,  -- a party.organization_info; no foreign key across modules (ADR 0003)
    on_existing text not null default 'keep' check (on_existing in ('keep', 'move')),
    unique (source_id, priority),
    check ((match = 'org_path') = (value is null)),
    check ((match = 'org_path') = (org_id is null))
);
comment on table org_rule is 'Owner rules of a source: a field of the record gives the owner of a new item (ADR 0029)';
comment on column org_rule.match is
    '`equals` or `prefix`: the field is or starts with `value`, the owner is org_id; `org_path`: the field holds the name '
    'or path of the organization';
comment on column org_rule.on_existing is '`keep`: an item that exists keeps its owner; `move`: the source claims it (step 3)';

-- 3. Identification rules --------------------------------------------------------------------------------------------

create table ident_rule (
    id         int generated always as identity primary key,
    class_code text not null check (class_code ~ '^[a-z][a-z0-9_]*$'),
    priority   int not null check (priority between 1 and 1000),
    kinds      text[] not null check (cardinality(kinds) between 1 and 5),
    scope      text not null check (scope in ('organization', 'global')),
    unique (class_code, priority)
);
comment on table ident_rule is
    'Identification rules (ADR 0029): tried in order; all the kinds must match; `name` means class and name';
comment on column ident_rule.scope is '`organization`: only items of the owner organization of the record; `global`: all';

-- The seed: hosts by serial number, SMBIOS UUID, then host name in the organization; every other class by cloud
-- resource id, external key, then class and name in the organization. MAC addresses are not reliable: no rule.
insert into ident_rule (class_code, priority, kinds, scope) values
    ('host', 1, '{serial_number}', 'global'),
    ('host', 2, '{smbios_uuid}', 'global'),
    ('host', 3, '{hostname}', 'organization'),
    ('ci', 1, '{cloud_resource_id}', 'global'),
    ('ci', 2, '{external_key}', 'organization'),
    ('ci', 3, '{name}', 'organization');

-- 4. The work table of a run, and what the records keep -----------------------------------------------------------------

create table run_item (
    run_id          bigint not null references run,
    record_id       bigint not null references source_record,
    source_id       smallint not null references source,
    class_code      text,
    class_id        smallint,  -- a cmdb.ci_class; no foreign key across modules
    name            text,
    lifecycle       text,
    attrs           jsonb not null default '{}',
    identifiers     jsonb not null default '[]',  -- [{kind, value, normalized}]
    org_text        text,      -- the name or path of the owner organization the record gives
    org_id          uuid,      -- the owner organization of a new item
    org_from        text check (org_from in ('rule', 'record', 'default')),
    org_move        boolean not null default false,
    may_create      boolean not null default false,
    decision        text,      -- the decision of a person on the record, when the run started
    prev_ci_id      uuid,      -- the item the record was linked to before the run
    mapping_version bigint,
    ci_id           uuid,      -- the item it matches
    matched_by      text,
    candidates      uuid[] not null default '{}',
    status          text check (status in ('new', 'matched', 'ambiguous', 'conflict', 'suppressed', 'unmatched',
                                           'error')),
    action          text check (action in ('create', 'update', 'unchanged', 'link', 'retire', 'delete', 'review',
                                           'error', 'skip')),
    changes         jsonb,     -- {"field": [old, new]} for an update
    messages        text[] not null default '{}',  -- errors
    note            text,      -- a remark that is not an error
    batch           int,
    result          text,
    primary key (run_id, record_id)
);
comment on table run_item is 'The records a run acts on, mapped, matched and planned (ADR 0029); deleted 30 days after';
create index run_item_action on run_item (run_id, action);

alter table source_record add column processed_run bigint references run;
alter table source_record add column processed_at timestamptz;
alter table source_record add column candidates uuid[] not null default '{}';
alter table source_record add column class_code text;
alter table source_record add column name text;
comment on column source_record.processed_run is 'The last run that mapped, matched and planned the record';
comment on column source_record.candidates is 'The items it matched (several: ambiguous), for the review queue';
comment on column source_record.name is 'The name the mapping gave it, for people';
-- The review queue: the records that wait for a person.
create index source_record_review on source_record (source_id, id) where status in ('ambiguous', 'conflict', 'unmatched');

-- The history of the sources keeps the changes of mappings and rules too. Identification rules belong to no source.
alter table config_history alter column source_id drop not null;
alter table config_history drop constraint config_history_kind_check;
alter table config_history add constraint config_history_kind_check
    check (kind in ('source', 'config', 'mapping', 'owner_rules', 'ident_rules'));
alter table config_history add constraint config_history_source_check check ((source_id is null) = (kind = 'ident_rules'));

-- 5. Rules of the configuration ------------------------------------------------------------------------------------------

-- Only administrators change mappings and rules (CMD03); what they name must exist.
create function trg_mapping_rules()
returns trigger language plpgsql set search_path = recon, public as $$
declare
    v_kind text := split_part(new.target, ':', 1);
    v_code text := split_part(new.target, ':', 2);
begin
    perform check_admin();
    if exists (select 1 from source s where s.id = new.source_id and s.kind = 'manual') then
        raise exception 'the source of edits by hand has no mapping' using errcode = 'CMD01';
    end if;
    if new.class_code is not null and not exists (select 1 from cmdb.ci_class k where k.code = new.class_code) then
        raise exception 'unknown class "%"', new.class_code using errcode = 'CMD01';
    end if;
    if v_kind = 'attr' and not exists (
        select 1 from cmdb.class_attr_effective a
        where a.code = v_code and (new.class_code is null or a.class_code = new.class_code)) then
        raise exception 'unknown attribute "%"%', v_code,
            case when new.class_code is not null then format(' for class %s', new.class_code) else '' end
            using errcode = 'CMD01';
    end if;
    if v_kind = 'identifier' and not exists (select 1 from cmdb.identifier_kind k where k.code = v_code) then
        raise exception 'unknown identifier kind "%"', v_code using errcode = 'CMD01';
    end if;
    if new.transform = 'map' and exists (select 1 from jsonb_each(new.transform_arg) e
                                         where jsonb_typeof(e.value) in ('object', 'array')) then
        raise exception 'a value table maps values to plain values (text, number, true or false)' using errcode = 'CMD01';
    end if;
    return new;
end $$;
create trigger source_mapping_0_rules before insert or update on source_mapping
    for each row execute function trg_mapping_rules();

create function trg_org_rule_rules()
returns trigger language plpgsql set search_path = recon, public as $$
begin
    perform check_admin();
    if exists (select 1 from source s where s.id = new.source_id and s.kind = 'manual') then
        raise exception 'the source of edits by hand has no owner rules' using errcode = 'CMD01';
    end if;
    if new.org_id is not null
       and not exists (select 1 from party.organization_info o where o.id = new.org_id and o.active) then
        raise exception 'the organization of an owner rule must be an active organization' using errcode = 'CMD01';
    end if;
    return new;
end $$;
create trigger org_rule_0_rules before insert or update on org_rule
    for each row execute function trg_org_rule_rules();

create function trg_ident_rule_rules()
returns trigger language plpgsql set search_path = recon, public as $$
declare
    bad text;
begin
    perform check_admin();
    if not exists (select 1 from cmdb.ci_class k where k.code = new.class_code) then
        raise exception 'unknown class "%"', new.class_code using errcode = 'CMD01';
    end if;
    select k into bad from unnest(new.kinds) k
    where k <> 'name' and not exists (select 1 from cmdb.identifier_kind i where i.code = k)
    limit 1;
    if bad is not null then
        raise exception 'unknown identifier kind "%"', bad using errcode = 'CMD01';
    end if;
    if cardinality(new.kinds) <> (select count(distinct k) from unnest(new.kinds) k) then
        raise exception 'a rule names each kind once' using errcode = 'CMD01';
    end if;
    return new;
end $$;
create trigger ident_rule_0_rules before insert or update on ident_rule
    for each row execute function trg_ident_rule_rules();

-- 6. Reading and writing the configuration -----------------------------------------------------------------------------

-- The mapping rows of a source, in a stable order (the API's MappingRow).
create function mapping_rows(p_source smallint)
returns jsonb language sql stable set search_path = recon, public as $$
    select coalesce(jsonb_agg(jsonb_build_object(
        'record_type', m.record_type, 'target', m.target, 'from_field', m.from_field, 'transform', m.transform,
        'transform_arg', m.transform_arg, 'class_code', m.class_code, 'may_create', m.may_create)
        order by m.record_type, m.target), '[]')
    from source_mapping m
    where m.source_id = p_source
$$;

-- The mapping of source p_code: its rows and the number of its last save (null: never saved). Null for an unknown
-- source.
create function mapping_json(p_code text)
returns jsonb language sql stable set search_path = recon, public as $$
    select jsonb_build_object('source', s.code, 'version', (select max(m.version) from source_mapping m
                                                            where m.source_id = s.id),
                              'rows', mapping_rows(s.id))
    from source s
    where s.code = p_code
$$;

-- Replace the mapping of source p_code with p_rows (administrators only, checked by the trigger). With p_version,
-- only if the mapping is still at that version: else `{"conflict": true}`. Rows equal to the current ones change
-- nothing. A real change takes the next version and is kept in config_history. Null for an unknown source.
create function set_mapping(p_code text, p_rows jsonb, p_version bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    s source;
    current_version bigint;
    old_rows jsonb;
    new_rows jsonb;
    twice text;
    new_version bigint;
begin
    perform check_admin();
    select * into s from source where code = p_code for update;
    if not found then
        return null;
    end if;
    if s.kind = 'manual' then
        raise exception 'the source of edits by hand has no mapping' using errcode = 'CMD01';
    end if;
    select max(version) into current_version from source_mapping where source_id = s.id;
    if p_version is not null and p_version is distinct from current_version then
        return jsonb_build_object('conflict', true);
    end if;
    select format('%s of record type %s', x.target, x.record_type) into twice
    from jsonb_to_recordset(p_rows) as x(record_type text, target text)
    group by x.record_type, x.target having count(*) > 1
    limit 1;
    if twice is not null then
        raise exception 'the mapping has the target % twice', twice using errcode = 'CMD01';
    end if;
    select x.record_type into twice
    from jsonb_to_recordset(p_rows) as x(record_type text, class_code text)
    group by x.record_type having count(distinct x.class_code) > 1
    limit 1;
    if twice is not null then
        raise exception 'the mapping of record type % names more than one class', twice using errcode = 'CMD01';
    end if;
    select x.record_type into twice
    from jsonb_to_recordset(p_rows) as x(record_type text, target text)
    group by x.record_type having bool_or(x.target = 'identity') and count(*) > 1
    limit 1;
    if twice is not null then
        raise exception 'the row `identity` of record type % must be its only row', twice using errcode = 'CMD01';
    end if;
    old_rows := mapping_rows(s.id);
    select coalesce(jsonb_agg(jsonb_build_object(
        'record_type', x.record_type, 'target', x.target, 'from_field', x.from_field,
        'transform', coalesce(x.transform, 'none'), 'transform_arg', x.transform_arg, 'class_code', x.class_code,
        'may_create', coalesce(x.may_create, false))
        order by x.record_type, x.target), '[]')
    into new_rows
    from jsonb_to_recordset(p_rows) as x(record_type text, target text, from_field text, transform text,
                                          transform_arg jsonb, class_code text, may_create boolean);
    if new_rows = old_rows then
        return mapping_json(s.code);
    end if;
    delete from source_mapping where source_id = s.id;
    new_version := nextval('mapping_version_seq');
    insert into source_mapping (source_id, record_type, target, from_field, transform, transform_arg, class_code,
                                may_create, version)
    select s.id, x.record_type, x.target, x.from_field, x.transform, x.transform_arg, x.class_code, x.may_create,
           new_version
    from jsonb_to_recordset(new_rows) as x(record_type text, target text, from_field text, transform text,
                                            transform_arg jsonb, class_code text, may_create boolean);
    insert into config_history (change_set_id, source_id, kind, op, diff)
    values (nullif(current_setting('cmdb.change_set_id', true), '')::bigint, s.id, 'mapping', 'U',
            jsonb_build_object('mapping', jsonb_build_array(old_rows, new_rows)));
    return mapping_json(s.code);
end $$;

-- The owner rules of a source, in order; the name of an organization only when the caller may read it.
create function owner_rules_json(p_code text)
returns jsonb language sql stable set search_path = recon, public as $$
    select jsonb_build_object('source', s.code, 'rules', coalesce((
        select jsonb_agg(jsonb_build_object(
            'priority', r.priority, 'from_field', r.from_field, 'match', r.match, 'value', r.value,
            'organization_id', r.org_id, 'on_existing', r.on_existing,
            'organization', (select jsonb_build_object('id', o.id, 'name', o.name)
                             from party.organization_info o where o.id = r.org_id))
            order by r.priority)
        from org_rule r where r.source_id = s.id), '[]'))
    from source s
    where s.code = p_code
$$;

-- Replace the owner rules of source p_code (administrators only, checked by the trigger), in the order given. A real
-- change is kept in config_history. Null for an unknown source.
create function set_owner_rules(p_code text, p_rules jsonb)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    s source;
    old_rules jsonb;
    new_rules jsonb;
begin
    perform check_admin();
    select * into s from source where code = p_code for update;
    if not found then
        return null;
    end if;
    select coalesce(jsonb_agg(jsonb_build_object('from_field', r.from_field, 'match', r.match, 'value', r.value,
                                                 'org_id', r.org_id, 'on_existing', r.on_existing)
                              order by r.priority), '[]')
    into old_rules from org_rule r where r.source_id = s.id;
    select coalesce(jsonb_agg(jsonb_build_object('from_field', x.v ->> 'from_field', 'match', x.v ->> 'match',
                                                 'value', x.v ->> 'value', 'org_id', x.v ->> 'organization_id',
                                                 'on_existing', coalesce(x.v ->> 'on_existing', 'keep'))
                              order by x.n), '[]')
    into new_rules
    from jsonb_array_elements(p_rules) with ordinality as x(v, n);
    if new_rules = old_rules then
        return owner_rules_json(s.code);
    end if;
    delete from org_rule where source_id = s.id;
    insert into org_rule (source_id, priority, from_field, match, value, org_id, on_existing)
    select s.id, x.n, x.v ->> 'from_field', x.v ->> 'match', x.v ->> 'value', (x.v ->> 'org_id')::uuid,
           x.v ->> 'on_existing'
    from jsonb_array_elements(new_rules) with ordinality as x(v, n);
    insert into config_history (change_set_id, source_id, kind, op, diff)
    values (nullif(current_setting('cmdb.change_set_id', true), '')::bigint, s.id, 'owner_rules', 'U',
            jsonb_build_object('owner_rules', jsonb_build_array(old_rules, new_rules)));
    return owner_rules_json(s.code);
end $$;

-- Every identification rule, by class (from the root down) and priority.
create function ident_rules_json()
returns jsonb language sql stable set search_path = recon, public as $$
    select coalesce(jsonb_agg(jsonb_build_object(
        'class_code', r.class_code, 'class_label', k.label, 'priority', r.priority, 'kinds', to_jsonb(r.kinds),
        'scope', r.scope)
        order by k.path, r.priority), '[]')
    from ident_rule r
    join cmdb.ci_class k on k.code = r.class_code
$$;

-- Replace the identification rules of class p_class (administrators only, checked by the trigger), in the order
-- given: `[{kinds, scope}]`. An empty list removes them: the rules of the nearest class above hold. A real change is
-- kept in config_history. Null for an unknown class.
create function set_ident_rules(p_class text, p_rules jsonb)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    old_rules jsonb;
    new_rules jsonb;
begin
    perform check_admin();
    if not exists (select 1 from cmdb.ci_class k where k.code = p_class) then
        return null;
    end if;
    -- One change of the rules of a class at a time.
    perform pg_advisory_xact_lock(hashtext('recon.ident_rule'), hashtext(p_class));
    select coalesce(jsonb_agg(jsonb_build_object('kinds', to_jsonb(r.kinds), 'scope', r.scope) order by r.priority),
                    '[]')
    into old_rules from ident_rule r where r.class_code = p_class;
    select coalesce(jsonb_agg(jsonb_build_object('kinds', x.v -> 'kinds', 'scope', x.v ->> 'scope') order by x.n),
                    '[]')
    into new_rules
    from jsonb_array_elements(p_rules) with ordinality as x(v, n);
    if new_rules <> old_rules then
        delete from ident_rule where class_code = p_class;
        insert into ident_rule (class_code, priority, kinds, scope)
        select p_class, x.n, array(select jsonb_array_elements_text(x.v -> 'kinds')), x.v ->> 'scope'
        from jsonb_array_elements(new_rules) with ordinality as x(v, n);
        insert into config_history (change_set_id, source_id, kind, op, diff)
        values (nullif(current_setting('cmdb.change_set_id', true), '')::bigint, null, 'ident_rules', 'U',
                jsonb_build_object(p_class, jsonb_build_array(old_rules, new_rules)));
    end if;
    return ident_rules_json();
end $$;

-- 7. Mapping a record ----------------------------------------------------------------------------------------------------

-- A value of the payload after the transform of a mapping row; null for no value (missing, JSON null, empty text).
-- `map` gives the value of the table for the value, else the value of "*", else the value itself.
create function mapped_value(v jsonb, p_transform text, p_arg jsonb)
returns jsonb language sql immutable set search_path = recon, public as $$
    select case
        when p_transform = 'const' then p_arg
        when v is null or v = 'null'::jsonb or (jsonb_typeof(v) = 'string' and btrim(v #>> '{}') = '') then null
        when p_transform = 'map' then coalesce(p_arg -> (v #>> '{}'), p_arg -> '*', v)
        when jsonb_typeof(v) <> 'string' then v
        when p_transform = 'trim' then to_jsonb(btrim(v #>> '{}'))
        when p_transform = 'lower' then to_jsonb(lower(btrim(v #>> '{}')))
        when p_transform = 'upper' then to_jsonb(upper(btrim(v #>> '{}')))
        else v
    end
$$;

-- The current mapping version of each record type of a source that has rows (a type without rows: the identity
-- mapping, version null), whether it uses Cairn's field names (an `identity` row), and whether it may create items.
create function mapping_versions(p_source smallint)
returns table (record_type text, version bigint, class_code text, identity boolean, may_create boolean)
language sql stable set search_path = recon, public as $$
    select m.record_type, max(m.version), max(m.class_code), bool_or(m.target = 'identity'), bool_or(m.may_create)
    from source_mapping m
    where m.source_id = p_source
    group by m.record_type
$$;

-- The run p_run, locked, as its source sees it. CMD03 when the source cannot read it: its subject has no write access
-- to the source's organization (row level security, migration 0032).
create function job_run(p_run bigint)
returns run language plpgsql set search_path = recon, public as $$
declare
    r run;
begin
    select * into r from run where id = p_run for update;
    if not found then
        raise exception 'the source of run % cannot read it: give the client of the source write access to the '
                        'organization of the source', p_run using errcode = 'CMD03';
    end if;
    return r;
end $$;

-- Step 1 of the job `recon.run`: fill run_item with the records of the run that need work, mapped. A record that did
-- not change, keeps its mapping and is linked to a live item is left out: its item already holds what it says. Taken:
-- a record that is new or changed in this run, whose mapping changed, that is not settled (new, error, unmatched,
-- ambiguous, conflict), that has a new decision of a person, whose item is gone (or hidden from the source), or whose
-- last run was never applied (cancelled or failed after it planned the record: its plan is lost). Then
-- the owner organization of a new item: the first owner rule that fits, else the organization the record names, else
-- the source's own. Safe to run again: the run's items are made again. Runs as the run's source. Returns the state.
create function prepare_run(p_run bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := job_run(p_run);
    s source;
    n bigint;
begin
    if r.state not in ('loaded', 'matching') then
        return jsonb_build_object('run_id', r.id, 'state', r.state);
    end if;
    select * into s from source where id = r.source_id;
    delete from run_item where run_id = r.id;

    insert into run_item (run_id, record_id, source_id, class_code, class_id, name, lifecycle, attrs, identifiers,
                          org_text, org_id, org_from, may_create, decision, prev_ci_id, mapping_version, messages)
    with types as (select * from mapping_versions(s.id)),
    todo as (
        select x.id, x.record_type, x.payload, x.decision, x.ci_id, t.version, t.class_code,
               t.record_type is not null and not t.identity as mapped, coalesce(t.may_create, false) as may_create
        from source_record x
        left join types t on t.record_type = x.record_type
        left join run p on p.id = x.processed_run
        where x.source_id = s.id and x.last_seen_run = r.id
          and (x.last_changed_run = r.id
               or x.mapping_version is distinct from t.version
               or x.status in ('new', 'error', 'unmatched', 'ambiguous', 'conflict')
               or p.state in ('cancelled', 'failed')
               or (x.decided_at is not null and x.decided_at > coalesce(x.processed_at, '-infinity'))
               or (x.ci_id is not null
                   and not exists (select 1 from cmdb.ci c where c.id = x.ci_id and c.deleted_at is null)))),
    field as (
        select t.id, m.target,
               mapped_value(case when m.from_field is not null
                                 then t.payload #> string_to_array(m.from_field, '.') end,
                            m.transform, m.transform_arg) as v
        from todo t
        join source_mapping m on m.source_id = s.id and m.record_type = t.record_type
        where t.mapped),
    by_record as (
        select f.id,
               (array_agg(f.v) filter (where f.target = 'class' and f.v is not null))[1] as class_v,
               (array_agg(f.v) filter (where f.target = 'name' and f.v is not null))[1] as name_v,
               (array_agg(f.v) filter (where f.target = 'lifecycle' and f.v is not null))[1] as lifecycle_v,
               (array_agg(f.v) filter (where f.target = 'organization' and f.v is not null))[1] as org_v,
               coalesce(jsonb_object_agg(substr(f.target, 6), f.v)
                            filter (where f.target like 'attr:%' and f.v is not null), '{}') as attrs,
               coalesce(jsonb_object_agg(substr(f.target, 12), f.v)
                            filter (where f.target like 'identifier:%' and f.v is not null), '{}') as idents
        from field f
        group by f.id),
    -- The fields of each record: from its mapping, or from Cairn's own field names (the identity mapping). It may
    -- create items only when its `name` or `identity` row says so.
    rec as (
        select t.id, t.decision, t.ci_id, t.version, t.may_create,
               nullif(btrim(case when t.mapped then coalesce(b.class_v #>> '{}', t.class_code)
                                 else t.payload ->> 'class' end), '') as class_code,
               nullif(btrim(case when t.mapped then b.name_v #>> '{}' else t.payload ->> 'name' end), '') as name,
               nullif(btrim(case when t.mapped then b.lifecycle_v #>> '{}' else t.payload ->> 'lifecycle' end), '')
                   as lifecycle,
               nullif(btrim(case when t.mapped then b.org_v #>> '{}' else t.payload ->> 'organization' end), '')
                   as org_text,
               case when t.mapped then coalesce(b.attrs, '{}')
                    when jsonb_typeof(t.payload -> 'attrs') = 'object' then jsonb_strip_nulls(t.payload -> 'attrs')
                    else '{}' end as attrs,
               case when t.mapped then coalesce(b.idents, '{}')
                    when jsonb_typeof(t.payload -> 'identifiers') = 'object' then t.payload -> 'identifiers'
                    else '{}' end as idents
        from todo t
        left join by_record b on b.id = t.id)
    select r.id, x.id, s.id, x.class_code, k.id, x.name, x.lifecycle, av.attrs, idf.list, x.org_text,
           case when x.org_text is null then s.org_id end,
           case when x.org_text is null then 'default' else 'record' end,
           x.may_create, x.decision, x.ci_id, x.version,
           case when x.class_code is null then array['the record has no class']
                when k.id is null then array[format('unknown class "%s"', left(x.class_code, 100))]
                else '{}' end
           || case when x.lifecycle is not null and not exists (select 1 from cmdb.lifecycle_state l
                                                                where l.code = x.lifecycle)
                   then array[format('unknown lifecycle "%s"', left(x.lifecycle, 100))] else '{}' end
           || idf.errors || av.errors
    from rec x
    left join cmdb.ci_class k on k.code = x.class_code
    -- Identifiers: one value or a list of values per kind, normalized as cmdb.ci_identifier does.
    cross join lateral (
        select coalesce(jsonb_agg(jsonb_build_object('kind', e.kind, 'value', e.val,
                                                     'normalized', cmdb.normalize_identifier(ik.normalize, e.val))
                                  order by e.kind, e.val), '[]') as list,
               coalesce(array_agg(format('unknown identifier kind "%s"', left(e.kind, 100)))
                            filter (where ik.code is null), '{}')
               || coalesce(array_agg(format('%s "%s" is not valid', ik.label, left(e.val, 100)))
                               filter (where ik.code is not null
                                         and cmdb.normalize_identifier(ik.normalize, e.val) is null), '{}') as errors
        from (select i.key as kind, btrim(v.val) as val
              from jsonb_each(x.idents) i
              cross join lateral jsonb_array_elements_text(case jsonb_typeof(i.value) when 'array' then i.value
                                                                else jsonb_build_array(i.value) end) v(val)
              where btrim(v.val) <> '') e
        left join cmdb.identifier_kind ik on ik.code = e.kind) idf
    -- Attributes: text turned into the type of the attribute as in the CSV import, then checked as a write would.
    cross join lateral (
        select coalesce(jsonb_object_agg(a.key, coalesce(cv.v, a.value)), '{}') as attrs,
               coalesce(array_agg(format('class %s has no attribute "%s"', k.label, left(a.key, 100)))
                            filter (where k.id is not null and d.code is null), '{}')
               || coalesce(array_agg(format('the value of %s is not valid', d.label))
                               filter (where d.code is not null
                                         and not cmdb.attr_value_ok(d.data_type, d.enum_values, d.ref_class_id,
                                                                    coalesce(cv.v, a.value), d.lookup_list_id)),
                           '{}') as errors
        from jsonb_each(x.attrs) a
        left join cmdb.class_attr_effective d on d.class_id = k.id and d.code = a.key
        cross join lateral (
            select case when jsonb_typeof(a.value) = 'string' and d.data_type in ('int', 'decimal', 'bool', 'json')
                        then cmdb.csv_value(d.data_type, a.value #>> '{}') end as v) cv) av;
    get diagnostics n = row_count;

    -- Owner rules, first that fits by priority: equals and prefix give the organization, org_path a name or a path.
    if exists (select 1 from org_rule where source_id = s.id) then
        with hit as (
            select distinct on (i.record_id) i.record_id, o.match, o.org_id, o.on_existing,
                   nullif(btrim(x.payload #>> string_to_array(o.from_field, '.')), '') as field
            from run_item i
            join source_record x on x.id = i.record_id
            join org_rule o on o.source_id = s.id
             and case o.match
                     when 'equals' then (x.payload #>> string_to_array(o.from_field, '.')) = o.value
                     when 'prefix' then starts_with(x.payload #>> string_to_array(o.from_field, '.'), o.value)
                     else nullif(btrim(x.payload #>> string_to_array(o.from_field, '.')), '') is not null end
            where i.run_id = r.id
            order by i.record_id, o.priority)
        update run_item i set
            org_id = h.org_id,
            org_text = case when h.match = 'org_path' then h.field end,
            org_from = 'rule',
            org_move = h.on_existing = 'move'
        from hit h
        where i.run_id = r.id and i.record_id = h.record_id;
    end if;

    -- A name or a path of an organization, as the `organization` column of the CSV import, among the organizations
    -- the source may read.
    if exists (select 1 from run_item where run_id = r.id and org_text is not null) then
        with recursive tree(id, name, path, shown) as (
            select o.id, o.name, lower(o.name), o.name
            from party.organization_info o
            where o.active
              and (o.parent_id is null
                   or not exists (select 1 from party.organization_info x where x.id = o.parent_id))
            union all
            select o.id, o.name, t.path || '/' || lower(o.name), t.shown || '/' || o.name
            from party.organization_info o join tree t on o.parent_id = t.id where o.active),
        asked as (
            select distinct i.org_text,
                   lower(array_to_string(array(select btrim(p) from unnest(string_to_array(i.org_text, '/')) p),
                                         '/')) as path
            from run_item i where i.run_id = r.id and i.org_text is not null),
        found as (
            select a.org_text,
                   (select array_agg(t.id) from tree t where t.path = a.path) as by_path,
                   (select array_agg(t.id) from tree t where lower(t.name) = lower(a.org_text)) as by_name
            from asked a)
        update run_item i set
            org_id = case when cardinality(f.by_path) = 1 then f.by_path[1]
                          when cardinality(f.by_name) = 1 then f.by_name[1] end,
            messages = i.messages || case
                when cardinality(f.by_path) = 1 or cardinality(f.by_name) = 1 then '{}'::text[]
                when cardinality(f.by_name) > 1 then array[format(
                    'several active organizations are named "%s": give its path from the root', left(i.org_text, 200))]
                else array[format('unknown organization "%s"', left(i.org_text, 200))] end
        from found f
        where i.run_id = r.id and i.org_text = f.org_text;
    end if;

    -- Temporary row counts for the planner of the next steps; a scoped caller does not own the table: autovacuum
    -- does it later.
    if not rights.read_isolated() then
        analyze run_item;
    end if;
    update run set state = 'matching' where id = r.id and state = 'loaded';
    return jsonb_build_object('run_id', r.id, 'state', 'matching', 'items', n);
end $$;

-- 8. Matching ----------------------------------------------------------------------------------------------------------

-- Step 2 of the job: find the item of each record, as the source (it sees only the items it may read). In order:
-- 1. the decision of a person (ignore; create, while the record has no item yet; link to an item that is still
--    live);
-- 2. the item the record was linked to before (sticky), when it is still live;
-- 3. the identification rules of the nearest class with rules, by priority: the first rule for which the record has
--    every kind, and at least one item matches, decides: one item is a match, several are ambiguous. `name` is the
--    class and the name. Scope `organization`: only items of the owner organization the record gets.
-- Then a matched item of another class branch than the record is a conflict, and two records of the source on the same
-- item are ambiguous (unless a person linked it): two records of the run, or a record of the run and a record of an
-- earlier run that is linked to the item and still sent (seen in this run, matched, not taken again). The engine never merges items and never changes a class.
-- One statement per rule level. Safe to run again. Returns the counts by status.
create function match_run(p_run bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := job_run(p_run);
    levels int;
begin
    if r.state <> 'matching' then
        return jsonb_build_object('run_id', r.id, 'state', r.state);
    end if;
    update run_item set ci_id = null, matched_by = null, candidates = '{}', status = null, note = null
    where run_id = r.id and (ci_id is not null or status is not null or note is not null);

    -- 1. Decisions of a person.
    update run_item set status = 'suppressed', matched_by = 'decision'
    where run_id = r.id and decision = 'ignore';
    -- `create` holds until the new item exists: then the record is linked to it (sticky).
    update run_item set status = 'new', matched_by = 'decision'
    where run_id = r.id and decision = 'create' and prev_ci_id is null;
    update run_item i set ci_id = c.id, candidates = array[c.id], status = 'matched', matched_by = 'decision'
    from cmdb.ci c
    where i.run_id = r.id and i.decision = 'link' and c.id = i.prev_ci_id and c.deleted_at is null;

    -- 2. The link of the run before.
    update run_item i set ci_id = c.id, candidates = array[c.id], status = 'matched', matched_by = 'sticky'
    from cmdb.ci c
    where i.run_id = r.id and i.status is null and c.id = i.prev_ci_id and c.deleted_at is null;

    -- 3. The identification rules, one level at a time.
    select coalesce(max(n), 0) into levels from (select count(*) as n from ident_rule group by class_code) x;
    for lvl in 1 .. levels loop
        with ranked as (
            select x.class_code, x.kinds, x.scope,
                   array(select k from unnest(x.kinds) k where k <> 'name') as id_kinds,
                   'name' = any (x.kinds) as by_name,
                   row_number() over (partition by x.class_code order by x.priority) as rank
            from ident_rule x),
        -- The class whose rules hold for each class of the run: itself or the nearest class above with rules.
        rule_class as (
            select c.id as class_id,
                   (select k.code from cmdb.ci_class k
                    where k.path @> c.path and exists (select 1 from ident_rule x where x.class_code = k.code)
                    order by nlevel(k.path) desc limit 1) as code
            from cmdb.ci_class c
            where c.id in (select distinct i.class_id from run_item i where i.run_id = r.id and i.status is null)),
        todo as materialized (
            select i.record_id, i.class_id, i.name, i.org_id, i.identifiers, k.kinds, k.id_kinds, k.by_name, k.scope
            from run_item i
            join rule_class rc on rc.class_id = i.class_id
            join ranked k on k.class_code = rc.code and k.rank = lvl
            where i.run_id = r.id and i.status is null
              and (not k.by_name or i.name is not null)
              and (k.scope = 'global' or i.org_id is not null)
              and k.id_kinds <@ array(select e ->> 'kind' from jsonb_array_elements(i.identifiers) e
                                      where e ->> 'normalized' is not null)),
        -- Items that hold, for every kind of the rule, one of the values the record gives. The fields of the record
        -- go along, so that `todo` is read once (its row count is not known to the planner).
        by_ident as (
            select v.record_id, x.ci_id, v.scope, v.org_id, v.by_name, v.class_id, v.name, v.rule
            from (select t.record_id, t.scope, t.org_id, t.by_name, t.class_id, t.name,
                         array_to_string(t.kinds, '+') as rule, e.kind, e.normalized, cardinality(t.id_kinds) as n
                  from todo t
                  cross join lateral jsonb_to_recordset(t.identifiers) as e(kind text, normalized text)
                  where e.normalized is not null and e.kind = any (t.id_kinds)) v
            join cmdb.ci_identifier x on x.kind = v.kind and x.normalized = v.normalized
            group by v.record_id, x.ci_id, v.scope, v.org_id, v.by_name, v.class_id, v.name, v.rule, v.n
            having count(distinct x.kind) = v.n),
        found as (
            select b.record_id, b.rule, c.id as ci_id
            from by_ident b
            join cmdb.ci c on c.id = b.ci_id
            where c.deleted_at is null
              and (b.scope = 'global' or c.org_id = b.org_id)
              and (not b.by_name or (c.class_id = b.class_id and lower(c.name) = lower(b.name)))
            union all
            select t.record_id, array_to_string(t.kinds, '+'), c.id
            from todo t
            join cmdb.ci c on c.class_id = t.class_id and lower(c.name) = lower(t.name)
            where cardinality(t.id_kinds) = 0 and t.by_name and c.deleted_at is null
              and (t.scope = 'global' or c.org_id = t.org_id)),
        counted as (
            select f.record_id, min(f.rule) as rule, array_agg(distinct f.ci_id) as ids
            from found f
            group by f.record_id)
        update run_item i set
            ci_id = case when cardinality(c.ids) = 1 then c.ids[1] end,
            candidates = c.ids[1:20],
            status = case when cardinality(c.ids) = 1 then 'matched' else 'ambiguous' end,
            matched_by = c.rule,
            note = case when cardinality(c.ids) > 1
                        then format('%s items match by %s', cardinality(c.ids), replace(c.rule, '+', ', ')) end
        from counted c
        where i.run_id = r.id and i.record_id = c.record_id;
    end loop;

    -- An item of another class branch than the record: the engine does not change the class of an item.
    update run_item i set ci_id = null, status = 'conflict',
        note = format('the item found is of class %s, the record is of class %s', kc.label, kr.label)
    from cmdb.ci c, cmdb.ci_class kc, cmdb.ci_class kr
    where i.run_id = r.id and i.status = 'matched' and c.id = i.ci_id and kc.id = c.class_id and kr.id = i.class_id
      and not kr.path @> kc.path;

    -- Two records of the source on one item: those of the run wait for a person, unless a person linked them. The
    -- other record may be of the run, or linked to the item before and not taken again by this run.
    with mine as (
        select x.ci_id from run_item x where x.run_id = r.id and x.status = 'matched'),
    linked as (
        select y.ci_id
        from source_record y
        where y.source_id = r.source_id and y.last_seen_run = r.id and y.status = 'matched'
          and y.ci_id in (select m.ci_id from mine m)
          and not exists (select 1 from run_item z where z.run_id = r.id and z.record_id = y.id)),
    twice as (
        select a.ci_id from (select ci_id from mine union all select ci_id from linked) a
        group by a.ci_id having count(*) > 1)
    update run_item i set ci_id = null, status = 'ambiguous',
        note = 'another record of this source matches the same item'
    where i.run_id = r.id and i.status = 'matched' and i.matched_by <> 'decision'
      and i.ci_id in (select t.ci_id from twice t);

    return jsonb_build_object('run_id', r.id, 'state', r.state, 'status',
        (select coalesce(jsonb_object_agg(coalesce(x.status, 'none'), x.n), '{}')
         from (select status, count(*) as n from run_item where run_id = r.id group by status) x));
end $$;

-- 9. The plan --------------------------------------------------------------------------------------------------------

-- Step 3 of the job: the action of each record, without writing to items. A record with an error is `error`; an
-- ambiguous record or a conflict waits for a person (`review`); a matched record is `update` when a field it gives
-- differs from the item (an identifier the item does not have counts), else `unchanged`; a record with no item is
-- `create` when the mapping lets the source create items (or a person decided so), else `skip` (unmatched). Then,
-- once per class and organization, the class rights and the write scope of the source, as the CSV import does: a
-- refused record is an error before anything is written. An item keeps its owner unless an owner rule with
-- `move` gives another one. The records keep their status, their item (the link the next run starts from), the rule
-- that matched and their candidates. The run is `planned` with its counts. Safe to run again until it is planned.
create function plan_run(p_run bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := job_run(p_run);
    seen bigint;
    v_counts jsonb;
begin
    if r.state <> 'matching' then
        return jsonb_build_object('run_id', r.id, 'state', r.state);
    end if;

    update run_item set
        action = case when status = 'suppressed' then 'skip'
                      when cardinality(messages) > 0 then 'error'
                      when status in ('ambiguous', 'conflict') then 'review'
                      when status = 'matched' then 'unchanged'
                      when status = 'new' or may_create then 'create'
                      else 'skip' end,
        status = case when status = 'suppressed' then status
                      when cardinality(messages) > 0 then 'error'
                      when status is not null then status
                      when may_create then 'new'
                      else 'unmatched' end,
        note = case when status is null and cardinality(messages) = 0 and not may_create
                    then 'no item matches, and the mapping does not let this source create items'
                    else note end,
        changes = null
    where run_id = r.id;

    -- What a matched record would change on its item.
    with diff as (
        select i.record_id, c.org_id as item_org,
               jsonb_strip_nulls(jsonb_build_object(
                   'name', case when i.name is not null and i.name is distinct from c.name
                                then jsonb_build_array(c.name, i.name) end,
                   'lifecycle', case when i.lifecycle is not null and i.lifecycle is distinct from c.lifecycle
                                     then jsonb_build_array(c.lifecycle, i.lifecycle) end,
                   'organization', case when i.org_move and i.org_id is not null and i.org_id is distinct from c.org_id
                                        then jsonb_build_array(c.org_id, i.org_id) end))
               || coalesce((select jsonb_object_agg('attr:' || a.key, jsonb_build_array(c.attrs -> a.key, a.value))
                            from jsonb_each(i.attrs) a
                            where (c.attrs -> a.key) is distinct from a.value), '{}')
               || coalesce((select jsonb_object_agg('identifier:' || n.kind, jsonb_build_array(null, n.vals))
                            from (select e.kind, jsonb_agg(e.value order by e.value) as vals
                                  from jsonb_to_recordset(i.identifiers) as e(kind text, value text, normalized text)
                                  where e.normalized is not null
                                    and not exists (select 1 from cmdb.ci_identifier y
                                                    where y.ci_id = c.id and y.kind = e.kind
                                                      and y.normalized = e.normalized)
                                  group by e.kind) n), '{}') as changes
        from run_item i
        join cmdb.ci c on c.id = i.ci_id
        where i.run_id = r.id and i.action = 'unchanged')
    update run_item i set
        changes = d.changes,
        action = case when d.changes = '{}' then 'unchanged' else 'update' end,
        note = case when not i.org_move and i.org_from <> 'default' and i.org_id is not null
                         and i.org_id is distinct from d.item_org
                    then 'the item belongs to another organization than the one the record gives: it keeps its owner'
                    else i.note end
    from diff d
    where i.run_id = r.id and i.record_id = d.record_id;

    -- A new item needs a name, a class that holds items and an active owner the source may read.
    update run_item i set action = 'error', status = 'error', messages = i.messages || case
            when i.name is null then 'the record has no name: a new item needs one'
            when k.is_abstract then format('class %s groups other classes and cannot hold items', k.label)
            when exists (select 1 from cmdb.ci_class d where d.path @> k.path and d.deprecated)
                then format('class %s is deprecated: no new items can be created in it', k.label)
            else 'the owner organization of the new item is not active, or the source cannot see it' end
    from cmdb.ci_class k
    where i.run_id = r.id and i.action = 'create' and k.id = i.class_id
      and (i.name is null or k.is_abstract
           or exists (select 1 from cmdb.ci_class d where d.path @> k.path and d.deprecated)
           or not exists (select 1 from party.organization_info o where o.id = i.org_id and o.active));

    -- The class rights of the source's roles, once per class.
    update run_item i set action = 'error', status = 'error',
        messages = i.messages || format('the roles of the source do not allow %s items of class %s',
                                        case when i.action = 'create' then 'creating' else 'changing' end, k.label)
    from (select c.id, c.label, rights.may(c.id, 'create') as may_create, rights.may(c.id, 'update') as may_update
          from cmdb.ci_class c
          where c.id in (select x.class_id from run_item x where x.run_id = r.id and x.action in ('create', 'update')))
         k
    where i.run_id = r.id and i.class_id = k.id
      and ((i.action = 'create' and not k.may_create) or (i.action = 'update' and not k.may_update));

    -- The write scope of the source (ADR 0017): the organization of the new item, or of the item and its new owner.
    if not rights.scope_all() then
        update run_item i set action = 'error', status = 'error',
            messages = i.messages || 'the source has no write access to the organization of this item'::text
        from (select x.record_id, c.org_id
              from run_item x left join cmdb.ci c on c.id = x.ci_id
              where x.run_id = r.id and x.action in ('create', 'update')) o
        where i.run_id = r.id and i.record_id = o.record_id
          and ((i.action = 'create' and not rights.may_write_org(i.org_id))
               or (i.action = 'update' and (not rights.may_write_org(o.org_id)
                                            or (i.changes ? 'organization' and not rights.may_write_org(i.org_id)))));
    end if;

    -- The records keep what the run found: the next run starts from it.
    update source_record x set
        status = i.status,
        ci_id = case when i.status in ('matched', 'error', 'suppressed') then i.ci_id end,
        matched_by = case when i.matched_by = 'sticky' then x.matched_by else i.matched_by end,
        candidates = i.candidates,
        message = left(nullif(array_to_string(i.messages || i.note, '; '), ''), 2000),
        mapping_version = i.mapping_version,
        class_code = i.class_code,
        name = i.name,
        processed_run = r.id,
        processed_at = now()
    from run_item i
    where i.run_id = r.id and x.id = i.record_id;

    -- Counts: every record of the run; those not processed did not change and are linked to their item.
    select count(*) into seen from source_record where source_id = r.source_id and last_seen_run = r.id;
    select coalesce(jsonb_object_agg(x.action, x.n), '{}') into v_counts
    from (select action, count(*) as n from run_item where run_id = r.id group by action) x;
    v_counts := jsonb_build_object('create', 0, 'update', 0, 'unchanged', 0, 'review', 0, 'error', 0, 'skip', 0)
                || v_counts
                || jsonb_build_object('records', seen,
                                      'processed', (select count(*) from run_item where run_id = r.id));
    v_counts := v_counts || jsonb_build_object('unchanged', (v_counts ->> 'unchanged')::bigint + seen
                                                            - (v_counts ->> 'processed')::bigint);
    update run set state = 'planned', counts = v_counts where id = r.id;
    return jsonb_build_object('run_id', r.id, 'state', 'planned', 'counts', v_counts);
end $$;

-- The job gave up on a run (an error that a retry does not fix): the run fails with the message, which names nothing
-- of an organization. Run by the worker (no roles). Returns the state.
create function fail_run(p_run bigint, p_message text)
returns text language sql set search_path = recon, public as $$
    update run set state = 'failed', message = left(p_message, 2000), ended_at = now()
    where id = p_run and state in ('loaded', 'matching')
    returning state
$$;

-- 10. Reading a plan and the review queue ------------------------------------------------------------------------------

-- A short item as the caller sees it: null when the caller may not read it.
create function item_ref(p_ci uuid)
returns jsonb language sql stable set search_path = recon, public as $$
    select jsonb_build_object('id', c.id, 'name', c.name, 'class_code', k.code, 'class_label', k.label,
                              'deleted', c.deleted_at is not null)
    from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id
    where c.id = p_ci
$$;

-- A page of the items of run p_run, as the caller sees them: an item or an organization the caller may not read is
-- left out (null), and so are the changes of such an item. Null when the caller may not read the run.
create function run_items_json(p_run bigint, p_action text, p_limit int, p_offset int)
returns jsonb language sql stable set search_path = recon, public as $$
    with page as (
        select i.*
        from run_item i
        where i.run_id = p_run and (p_action is null or i.action = p_action)
        order by i.record_id
        limit p_limit + 1 offset p_offset)
    select jsonb_build_object(
        'run_id', r.id, 'limit', p_limit, 'offset', p_offset,
        'more', (select count(*) from page) > p_limit,
        'items', coalesce((
            select jsonb_agg(jsonb_build_object(
                'record_id', p.record_id, 'record_type', x.record_type, 'key', x.external_key,
                'action', p.action, 'status', p.status, 'class_code', p.class_code, 'name', p.name,
                'organization', (select jsonb_build_object('id', o.id, 'name', o.name)
                                 from party.organization_info o where o.id = p.org_id),
                'item', item_ref(p.ci_id),
                'matched_by', p.matched_by,
                'candidates', (select coalesce(jsonb_agg(item_ref(c) order by c), '[]')
                               from unnest(p.candidates) c where item_ref(c) is not null),
                'changes', case when p.ci_id is null or item_ref(p.ci_id) is not null then p.changes end,
                'messages', to_jsonb(p.messages), 'note', p.note)
                order by p.record_id)
            from (select * from page order by record_id limit p_limit) p
            join source_record x on x.id = p.record_id), '[]'))
    from run r
    where r.id = p_run
$$;

-- A record of the review queue as the caller sees it (its candidates only when the caller may read them).
create function review_json(p_record bigint)
returns jsonb language sql stable set search_path = recon, public as $$
    select jsonb_build_object(
        'id', x.id, 'source', s.code, 'source_label', s.label, 'record_type', x.record_type, 'key', x.external_key,
        'status', x.status, 'class_code', x.class_code, 'name', x.name, 'message', x.message, 'payload', x.payload,
        'item', item_ref(x.ci_id),
        'candidates', (select coalesce(jsonb_agg(item_ref(c) order by c), '[]')
                       from unnest(x.candidates) c where item_ref(c) is not null),
        'decision', x.decision, 'decided_by', x.decided_by, 'decided_at', x.decided_at,
        'last_seen_at', x.last_seen_at, 'processed_run', x.processed_run)
    from source_record x
    join source s on s.id = x.source_id
    where x.id = p_record
$$;

-- The records that wait for a person: ambiguous, in conflict or unmatched (or only p_status), of the sources whose
-- organization the caller may write (row level security), oldest first.
create function review_page(p_source text, p_status text, p_limit int, p_offset int)
returns jsonb language sql stable set search_path = recon, public as $$
    with hit as (
        select x.id
        from source_record x
        where x.status in ('ambiguous', 'conflict', 'unmatched')
          and (p_status is null or x.status = p_status)
          and (p_source is null or x.source_id = (select s.id from source s where s.code = p_source))
        order by x.id
        limit p_limit + 1 offset p_offset)
    select jsonb_build_object(
        'limit', p_limit, 'offset', p_offset, 'more', (select count(*) from hit) > p_limit,
        'items', (select coalesce(jsonb_agg(review_json(h.id) order by h.id), '[]')
                  from (select id from hit order by id limit p_limit) h))
$$;

-- A person decides about record p_record: `link` it to item p_ci, `create` a new item, `ignore` it, or `clear` the
-- decision. The next run of the source follows it. An administrator, or an importer who may write the organization
-- of the source (CMD03). The item to link must be live and readable by the caller, who must also have write access
-- to its organization (CMD03). `clear` or `ignore` after a `link` also drops the link to that item. Null for an
-- unknown record (or one the caller may not read).
create function decide(p_record bigint, p_decision text, p_ci uuid)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    x source_record;
    s source;
    item_org uuid;
    roles text[] := rights.current_roles();
begin
    select * into x from source_record where id = p_record for update;
    if not found then
        return null;
    end if;
    select * into s from source where id = x.source_id;
    if roles is not null and not 'admin' = any (roles) and not 'importer' = any (roles) then
        raise exception 'only an administrator or an importer decides about the records of a source'
            using errcode = 'CMD03';
    end if;
    if not rights.may_write_org(s.org_id) then
        raise exception 'you have no write access to the organization of this source' using errcode = 'CMD03';
    end if;
    if p_decision = 'link' then
        select c.org_id into item_org from cmdb.ci c where c.id = p_ci and c.deleted_at is null;
        if not found then
            raise exception 'the item to link does not exist' using errcode = 'CMD01';
        end if;
        if not rights.may_write_org(item_org) then
            raise exception 'you have no write access to the organization of the item to link' using errcode = 'CMD03';
        end if;
    end if;
    update source_record set
        decision = nullif(p_decision, 'clear'),
        decided_by = current_actor(),
        decided_at = now(),
        ci_id = case when p_decision = 'link' then p_ci
                     when p_decision = 'create' or x.decision = 'link' then null
                     else ci_id end
    where id = x.id;
    return review_json(x.id);
end $$;

-- 11. The push API starts the job ------------------------------------------------------------------------------------

-- Replaces recon.complete_run of migration 0032: when the counts match, the same statement adds the job `recon.run`
-- that maps, matches and plans the run; the same call again after the run moved on (matching, planned) also returns
-- the run. Otherwise the same.
-- Close an open run with the counts by type the source says it sent. Equal to what arrived: the records of the run
-- move from run_record to source_record (a new payload moves last_changed_run, every record moves last_seen_run) and
-- the run is `loaded` (it waits for the engine). Different: the run is `failed` and says why, its records are
-- dropped and source_record does not change, so a half-sent list never counts as a full one. A type with no record may
-- be left out. Returns the run, or null for an unknown run.
create or replace function complete_run(p_code text, p_run bigint, p_counts jsonb)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := sender_run(p_code, p_run);
    got jsonb;
    differs text;
begin
    if r.id is null then
        return null;
    end if;
    if r.state in ('loaded', 'matching', 'planned') and count_diff(p_counts, r.received) is null then
        return run_json(r.id);
    end if;
    perform check_open(r);
    select coalesce(jsonb_object_agg(x.record_type, x.n), '{}') into got
    from (select record_type, count(*) as n from run_record where run_id = r.id group by record_type) x;
    differs := count_diff(p_counts, got);
    if differs is null then
        insert into source_record as t (source_id, record_type, external_key, payload, links, payload_hash,
                                        first_seen_run, last_seen_run, last_changed_run)
        select g.source_id, g.record_type, g.external_key, g.payload, g.links, g.payload_hash, r.id, r.id, r.id
        from run_record g
        where g.run_id = r.id
        on conflict (source_id, record_type, external_key) do update
        set payload = excluded.payload, links = excluded.links, payload_hash = excluded.payload_hash,
            last_seen_run = excluded.last_seen_run, last_seen_at = now(),
            last_changed_run = case when t.payload_hash = excluded.payload_hash then t.last_changed_run
                                    else excluded.last_changed_run end;
        -- The job holds the run id only: jobs are read by every role (ADR 0017).
        insert into jobs.job (kind, payload, created_by)
        values ('recon.run', jsonb_build_object('run_id', r.id), current_actor());
    end if;
    delete from run_record where run_id = r.id;
    update run set
        expected = p_counts,
        received = got,
        state = case when differs is null then 'loaded' else 'failed' end,
        message = case when differs is not null
                       then format('the counts do not match (%s): nothing of this run is applied', differs) end,
        loaded_at = case when differs is null then now() end,
        ended_at = case when differs is not null then now() end
    where id = r.id;
    return run_json(r.id);
end $$;

-- Replaces recon.abort_run of migration 0032: a run that is matching or planned can be cancelled too (nothing of it is
-- applied before step 4); the job stops at its next step. Otherwise the same.
-- Give up a run: nothing of it is applied. The records of an open run are dropped; those of a later run stay in
-- source_record (they arrived complete). Returns the run, or null for an unknown run.
create or replace function abort_run(p_code text, p_run bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := sender_run(p_code, p_run);
begin
    if r.id is null then
        return null;
    end if;
    if r.state not in ('open', 'loaded', 'matching', 'planned') then
        raise exception 'the run is %: it cannot be cancelled', r.state using errcode = 'CMD01';
    end if;
    delete from run_record where run_id = r.id;
    update run set state = 'cancelled', message = 'cancelled by ' || current_actor(), ended_at = now()
    where id = r.id;
    return run_json(r.id);
end $$;

-- 12. Clean-up ---------------------------------------------------------------------------------------------------------

-- The items of runs that ended more than p_days days ago (done, failed, cancelled). Run by the worker. Returns how
-- many rows were deleted.
create function cleanup_run_items(p_days int)
returns bigint language sql set search_path = recon, public as $$
    with gone as (
        delete from run_item i
        using run r
        where r.id = i.run_id and r.state in ('done', 'failed', 'cancelled')
          and r.ended_at < now() - make_interval(days => p_days)
        returning 1)
    select count(*) from gone
$$;

insert into jobs.job_schedule (name, kind, description, payload, cron)
values ('recon_cleanup_items', 'recon.cleanup_items',
        'Delete the work rows of reconciliation runs that ended more than 30 days ago', '{"days": 30}', '40 3 * * *');

-- 13. What cairn_scoped may touch ------------------------------------------------------------------------------------

-- Mappings and rules: every row (configuration, no data of an organization); only administrators write them, and
-- they are never scoped. The items of a run: as its run (the sources whose organization the caller may write).
-- `complete_run` adds a job as the caller: insert only, on the columns it gives, and only of the kind `recon.run`
-- (row level security); jobs stay unreadable to cairn_scoped. The worker owns the table: no policy applies to it.
grant select on source_mapping, org_rule, ident_rule to cairn_scoped;
grant select, insert, update, delete on run_item to cairn_scoped;
grant usage on schema jobs to cairn_scoped;
grant insert (kind, payload, created_by) on jobs.job to cairn_scoped;
grant usage on sequence jobs.job_id_seq to cairn_scoped;
alter table jobs.job enable row level security;
create policy job_scoped_insert on jobs.job for insert to cairn_scoped with check (kind = 'recon.run');
create policy job_scoped_select on jobs.job for select to cairn_scoped using (false);

alter table source_mapping enable row level security;
create policy source_mapping_all on source_mapping for select to cairn_scoped using (true);
alter table org_rule enable row level security;
create policy org_rule_all on org_rule for select to cairn_scoped using (true);
alter table ident_rule enable row level security;
create policy ident_rule_all on ident_rule for select to cairn_scoped using (true);

alter table run_item enable row level security;
create policy run_item_scoped on run_item to cairn_scoped
    using (exists (select 1 from source s
                   where s.id = run_item.source_id and s.org_id = any ((select rights.write_orgs())::uuid[])))
    with check (exists (select 1 from source s
                        where s.id = run_item.source_id and s.org_id = any ((select rights.write_orgs())::uuid[])));
