-- Lifecycle transitions, retired items hidden by default, and restore of deleted items (roadmap 3.6, ADR 0027).
--
-- 1. Allowed lifecycle transitions ("state machine"). An administrator gives a class the list of the changes of
--    lifecycle its items may make (`metamodel.lifecycle_transition`: from, to). The rules of a class hold for its
--    subclasses too, unless a subclass has rules of its own: the nearest class with rules wins, the root class `ci`
--    holds the rules for every class. A class without rules up its branch allows every change, as before, so nothing
--    changes until an administrator adds rules. A trigger on `cmdb.ci` refuses any other change of lifecycle (CMD01,
--    422) for every writer (the API, the CSV import, SQL); a new item may start in any state, and keeping the state is
--    always allowed. The rules are part of the metamodel: only administrators change them (CMD03), and every change is
--    kept in `metamodel.history` (kind `lifecycle_transition`), which raises the metamodel version. The changes of an
--    item's lifecycle are in its history already (`ci_history`). The table is in the schema `metamodel`, next to
--    `metamodel.history`: it holds rules of the data model, not items; the functions that read it stay in `cmdb`.
-- 2. Retired items hidden by default ("obsolescence flag"). A lifecycle state may be obsolete
--    (`lifecycle_state.is_obsolete`): Retired and Disposed are. The list of CIs, the search, the pickers that use it
--    and the duplicates report leave obsolete items out unless the client asks for them (`include_obsolete`); the
--    end-of-support report already left them out. An obsolete item stays live: it keeps its values under the
--    uniqueness rules (ADR 0024), its relationships and its history, and its page opens by its link.
-- 3. Deleted items and restore ("archive mode"). `cmdb.restore_ci` brings a deleted item back, as the caller:
--    - it needs the `delete` right on the class (rights.trg_ci_rights) and write access to the organization of the item
--      (migration 0015); the owner must be active (migration 0014);
--    - the item takes its values back under the uniqueness rules: a value another item holds now is refused with
--      CMD05 (409), and nothing is restored;
--    - the attributes are checked again (types, required ones), as on every write;
--    - the relationships deleted with the item (same `deleted_at`, ci_3_delete_cascade of migration 0004) whose other
--      end is live and readable are restored one by one, each through the relationship rules (classes, most targets,
--      symmetric pairs, subnets, racks) and the `link` right; one that a rule now refuses, or whose other end is
--      deleted, stays deleted and is listed with the reason. Relationships to items the caller may not read are not
--      touched and not named.
--    `cmdb.restore_rel` brings one deleted relationship back, through the same checks, when both ends are live: so a
--    relationship a restore left deleted can come back later (an administrator restores those to hidden items).
--    An index on deleted items serves the list of deleted items.
--
-- Replaces (each from its latest definition): rights.trg_ci_rights of migration 0011; cmdb.metamodel_row and
-- cmdb.trg_metamodel_history of migration 0023; cmdb.import_cis of migration 0022 (a check of the transitions in the
-- dry run, otherwise the same).
--
-- Undo: drop the trigger ci_1_transition and the functions cmdb.trg_ci_transition,
-- cmdb.lifecycle_transition_error, cmdb.lifecycle_rule_class, cmdb.lifecycle_transitions*,
-- cmdb.import_cis_transitions, cmdb.restore_ci and cmdb.restore_rel; drop the table metamodel.lifecycle_transition;
-- delete the rows of kind `lifecycle_transition` from metamodel.history and put back its check of kinds of migration
-- 0023; create the four functions above of migrations 0011, 0022 and 0023 again; drop the index cmdb.ci_deleted and
-- the column cmdb.lifecycle_state.is_obsolete. Restored items stay restored (their history shows it).
set local search_path = cmdb, public;

-- 1. Obsolete states, and the index of deleted items -----------------------------------------------------------------

-- A constant default: no row is rewritten.
alter table lifecycle_state add column is_obsolete boolean not null default false;
comment on column lifecycle_state.is_obsolete is
    'Items in this state are left out of lists, search, pickers and reports unless asked for (ADR 0027)';
update lifecycle_state set is_obsolete = true where code in ('retired', 'disposed');

-- The list of deleted items, newest first (GET /deleted-cis).
create index ci_deleted on ci (deleted_at desc, id) where deleted_at is not null;

-- 2. Allowed transitions ---------------------------------------------------------------------------------------------

create table metamodel.lifecycle_transition (
    class_id   smallint not null references cmdb.ci_class,
    from_state text not null references cmdb.lifecycle_state,
    to_state   text not null references cmdb.lifecycle_state,
    primary key (class_id, from_state, to_state),
    check (from_state <> to_state)
);
comment on table metamodel.lifecycle_transition is
    'The changes of lifecycle the items of a class (and of its subclasses without rules) may make (ADR 0027)';

-- The rules hold no data of an organization: every role reads them, also as cairn_scoped (the trigger below runs as
-- the caller). The policy lets every row through; it is there so that every table cairn_scoped reads has row level
-- security. Only administrators write them, and an administrator's request does not switch roles.
grant select on metamodel.lifecycle_transition to cairn_scoped;
alter table metamodel.lifecycle_transition enable row level security;
create policy lifecycle_transition_all on metamodel.lifecycle_transition for select to cairn_scoped using (true);

-- The class whose rules hold for the items of class p_class_id: itself, or the nearest class above it with rules.
-- Null when no class of its branch has rules: then every change is allowed.
create function lifecycle_rule_class(p_class_id smallint) returns smallint
language sql stable set search_path = cmdb, public as $$
    select k.id
    from ci_class c
    join ci_class k on k.path @> c.path
    where c.id = p_class_id and exists (select 1 from metamodel.lifecycle_transition t where t.class_id = k.id)
    order by nlevel(k.path) desc
    limit 1
$$;

-- Null when an item of class p_class_id may go from p_from to p_to; otherwise why not, in plain words, with the states
-- it may go to. Keeping the state is always allowed.
create function lifecycle_transition_error(p_class_id smallint, p_from text, p_to text) returns text
language sql stable set search_path = cmdb, public as $$
    with rule as (select lifecycle_rule_class(p_class_id) as class_id),
    allowed as (
        select string_agg(s.label, ', ' order by s.sort_order) as labels
        from rule r
        join metamodel.lifecycle_transition t on t.class_id = r.class_id and t.from_state = p_from
        join lifecycle_state s on s.code = t.to_state)
    select case
        when p_from is not distinct from p_to or r.class_id is null then null
        when exists (select 1 from metamodel.lifecycle_transition t
                     where t.class_id = r.class_id and t.from_state = p_from and t.to_state = p_to) then null
        else format('the lifecycle cannot go from %s to %s: %s',
                    coalesce((select label from lifecycle_state where code = p_from), p_from),
                    coalesce((select label from lifecycle_state where code = p_to), p_to),
                    case when a.labels is null
                         then format('items of class %s cannot leave %s',
                                     (select label from ci_class where id = r.class_id),
                                     coalesce((select label from lifecycle_state where code = p_from), p_from))
                         else format('from %s, items of class %s may go to %s',
                                     coalesce((select label from lifecycle_state where code = p_from), p_from),
                                     (select label from ci_class where id = r.class_id), a.labels) end)
    end
    from rule r cross join allowed a
$$;

-- Refuse a change of lifecycle the rules of the class do not allow (CMD01). Runs as the caller, for every writer.
create function trg_ci_transition() returns trigger language plpgsql set search_path = cmdb, public as $$
declare
    refused text := lifecycle_transition_error(new.class_id, old.lifecycle, new.lifecycle);
begin
    if refused is not null then
        raise exception '%', refused using errcode = 'CMD01';
    end if;
    return new;
end $$;
-- After ci_0_rights and ci_1_scope (a writer without the right gets 403 first), before ci_1_validate (name order).
create trigger ci_1_transition before update of lifecycle on ci
    for each row when (old.lifecycle is distinct from new.lifecycle)
    execute function trg_ci_transition();

-- 3. The rules are part of the metamodel -----------------------------------------------------------------------------

alter table metamodel.history drop constraint history_kind_check;
alter table metamodel.history add constraint history_kind_check
    check (kind in ('class', 'attribute', 'rel_type', 'rel_rule', 'rel_attribute', 'lifecycle_transition'));

-- Replaces cmdb.metamodel_row of migration 0023: a lifecycle transition names its class and its two states.
-- Otherwise the same. A row of a metamodel table as JSON, with the codes of the classes, types and lists it refers
-- to, for the history.
create or replace function metamodel_row(p_kind text, r jsonb) returns jsonb
language sql stable set search_path = cmdb, public as $$
    select case p_kind
        when 'class' then jsonb_build_object(
            'code', r -> 'code', 'label', r -> 'label',
            'parent', (select to_jsonb(p.code) from ci_class p where p.id = (r ->> 'parent_id')::smallint),
            'description', r -> 'description', 'is_abstract', r -> 'is_abstract', 'deprecated', r -> 'deprecated')
        when 'attribute' then jsonb_build_object(
            'class', (select to_jsonb(k.code) from ci_class k where k.id = (r ->> 'class_id')::smallint),
            'code', r -> 'code', 'label', r -> 'label', 'data_type', r -> 'data_type',
            'enum_values', r -> 'enum_values',
            'ref_class', (select to_jsonb(k.code) from ci_class k where k.id = (r ->> 'ref_class_id')::smallint),
            'is_required', r -> 'is_required', 'help_text', r -> 'help_text',
            'lookup_list', (select to_jsonb(l.code) from catalog.lookup_list l
                            where l.id = (r ->> 'lookup_list_id')::smallint))
        when 'rel_attribute' then jsonb_build_object(
            'rel_type', (select to_jsonb(t.code) from rel_type t where t.id = (r ->> 'rel_type_id')::smallint),
            'code', r -> 'code', 'label', r -> 'label', 'data_type', r -> 'data_type',
            'enum_values', r -> 'enum_values', 'is_required', r -> 'is_required', 'help_text', r -> 'help_text',
            'lookup_list', (select to_jsonb(l.code) from catalog.lookup_list l
                            where l.id = (r ->> 'lookup_list_id')::smallint))
        when 'lifecycle_transition' then jsonb_build_object(
            'class', (select to_jsonb(k.code) from ci_class k where k.id = (r ->> 'class_id')::smallint),
            'from_state', r -> 'from_state', 'to_state', r -> 'to_state')
        when 'rel_type' then r - 'id'
        else jsonb_build_object(
            'rel_type', (select to_jsonb(t.code) from rel_type t where t.id = (r ->> 'rel_type_id')::smallint),
            'source_class', (select to_jsonb(k.code) from ci_class k where k.id = (r ->> 'source_class_id')::smallint),
            'target_class', (select to_jsonb(k.code) from ci_class k where k.id = (r ->> 'target_class_id')::smallint),
            'max_targets', r -> 'max_targets', 'impact_flows', r -> 'impact_flows')
    end
$$;

-- Replaces cmdb.trg_metamodel_history of migration 0023: the table metamodel.lifecycle_transition is kind
-- `lifecycle_transition`, its item `<class>: <from> to <to>`. Otherwise the same.
-- Keep every change of ci_class, attr_def, rel_type, rel_rule, rel_attr_def and metamodel.lifecycle_transition in
-- metamodel.history, with the change set of the transaction when there is one. A change that changes nothing kept
-- (only `path`, `is_indexed`) is not written.
create or replace function trg_metamodel_history() returns trigger
language plpgsql set search_path = cmdb, public as $$
declare
    v_kind text := case tg_table_name when 'ci_class' then 'class' when 'attr_def' then 'attribute'
                                      when 'rel_attr_def' then 'rel_attribute' else tg_table_name end;
    v_old jsonb := case when tg_op <> 'INSERT' then metamodel_row(v_kind, to_jsonb(old)) end;
    v_new jsonb := case when tg_op <> 'DELETE' then metamodel_row(v_kind, to_jsonb(new)) end;
    r jsonb := coalesce(v_new, v_old);
    v_diff jsonb := row_diff(v_old, v_new);
begin
    if tg_op = 'UPDATE' and v_diff = '{}'::jsonb then
        return null;
    end if;
    insert into metamodel.history (change_set_id, kind, item, op, diff)
    values (nullif(current_setting('cmdb.change_set_id', true), '')::bigint, v_kind,
            case v_kind when 'class' then r ->> 'code'
                      when 'attribute' then concat(r ->> 'class', '.', r ->> 'code')
                      when 'rel_attribute' then concat(r ->> 'rel_type', '.', r ->> 'code')
                      when 'lifecycle_transition' then format('%s: %s to %s', r ->> 'class', r ->> 'from_state',
                                                              r ->> 'to_state')
                      when 'rel_type' then r ->> 'code'
                      else format('%s: %s to %s', r ->> 'rel_type', r ->> 'source_class', r ->> 'target_class') end,
            left(tg_op, 1), v_diff);
    return null;
end $$;

-- Triggers of one event run in name order: the administrator check first, the history last (as migration 0019).
create trigger lifecycle_transition_0_admin before insert or update or delete on metamodel.lifecycle_transition
    for each row execute function trg_metamodel_admin();
create trigger lifecycle_transition_9_history after insert or update or delete on metamodel.lifecycle_transition
    for each row execute function trg_metamodel_history();

-- The transitions of one class as the API gives them: [{"from", "to"}], in the order of the states.
create function lifecycle_transitions_json(p_class_id smallint) returns jsonb
language sql stable set search_path = cmdb, public as $$
    select coalesce(jsonb_agg(jsonb_build_object('from', t.from_state, 'to', t.to_state)
                              order by f.sort_order, s.sort_order), '[]'::jsonb)
    from metamodel.lifecycle_transition t
    join lifecycle_state f on f.code = t.from_state
    join lifecycle_state s on s.code = t.to_state
    where t.class_id = p_class_id
$$;

-- Every class with rules of its own, parents first: [{"class", "class_label", "transitions"}].
create function lifecycle_transitions() returns jsonb
language sql stable set search_path = cmdb, public as $$
    select coalesce(jsonb_agg(jsonb_build_object('class', k.code, 'class_label', k.label,
                                                 'transitions', lifecycle_transitions_json(k.id))
                              order by k.path), '[]'::jsonb)
    from ci_class k
    where exists (select 1 from metamodel.lifecycle_transition t where t.class_id = k.id)
$$;

-- The rules that hold for the items of class p_class: `defined_on` is the class that holds them (the class itself or
-- one above it), null when no class of its branch has rules (every change allowed). Null when the class does not
-- exist.
create function lifecycle_transitions_of(p_class text) returns jsonb
language sql stable set search_path = cmdb, public as $$
    select jsonb_build_object('class', c.code, 'defined_on', r.code,
                              'transitions', case when r.id is null then '[]'::jsonb
                                                  else lifecycle_transitions_json(r.id) end)
    from ci_class c
    left join ci_class r on r.id = lifecycle_rule_class(c.id)
    where c.code = p_class
$$;

-- Set the transitions of class p_class to p_list ([{"from", "to"}]); an empty list removes the rules of the class,
-- which then follows the class above it. Administrators only (CMD03). Each transition added or removed is a row of
-- metamodel.history. Returns the rules of the class as lifecycle_transitions() gives one; null when the class does not
-- exist. A state that does not exist, or a transition from a state to itself, is refused with CMD01.
create function lifecycle_transitions_set(p_class text, p_list jsonb) returns jsonb
language plpgsql set search_path = cmdb, public as $$
declare
    k ci_class;
    bad text;
begin
    perform metamodel_check_admin();
    select * into k from ci_class where code = p_class for update;
    if k.id is null then
        return null;
    end if;
    if jsonb_typeof(p_list) is distinct from 'array' then
        raise exception 'the transitions must be a list' using errcode = 'CMD01';
    end if;
    select string_agg(distinct x.state, ', ' order by x.state) into bad
    from jsonb_array_elements(p_list) e
    cross join lateral (values (e ->> 'from'), (e ->> 'to')) as x(state)
    where not exists (select 1 from lifecycle_state s where s.code = x.state);
    if bad is not null or exists (select 1 from jsonb_array_elements(p_list) e
                                  where e ->> 'from' is null or e ->> 'to' is null) then
        raise exception 'unknown lifecycle state: %', coalesce(bad, '(empty)') using errcode = 'CMD01';
    end if;
    if exists (select 1 from jsonb_array_elements(p_list) e where e ->> 'from' = e ->> 'to') then
        raise exception 'a transition goes from a state to another state' using errcode = 'CMD01';
    end if;
    delete from metamodel.lifecycle_transition t
    where t.class_id = k.id
      and not exists (select 1 from jsonb_array_elements(p_list) e
                      where e ->> 'from' = t.from_state and e ->> 'to' = t.to_state);
    insert into metamodel.lifecycle_transition (class_id, from_state, to_state)
    select distinct k.id, e ->> 'from', e ->> 'to'
    from jsonb_array_elements(p_list) e
    on conflict do nothing;
    return jsonb_build_object('class', k.code, 'class_label', k.label,
                              'transitions', lifecycle_transitions_json(k.id));
end $$;

-- 4. Restore needs the right to delete -------------------------------------------------------------------------------

-- Replaces rights.trg_ci_rights of migration 0011: bringing a deleted CI back (deleted_at set to null) is `delete`,
-- the right that took it away, not `update`. Otherwise the same.
-- Writes to CIs: insert is `create`, setting deleted_at (or a real delete) and restoring are `delete`, any other
-- update `update`.
create or replace function rights.trg_ci_rights()
returns trigger language plpgsql set search_path = rights, cmdb, public as $$
begin
    if tg_op = 'INSERT' then
        perform check_right(new.class_id, 'create');
        return new;
    elsif tg_op = 'DELETE' then
        perform check_right(old.class_id, 'delete');
        return old;
    elsif (old.deleted_at is null) <> (new.deleted_at is null) then
        perform check_right(old.class_id, 'delete');
    else
        perform check_right(old.class_id, 'update');
    end if;
    return new;
end $$;

-- 5. Restore ---------------------------------------------------------------------------------------------------------

-- Bring the deleted CI p_ci back, with the relationships deleted with it (see the head of this file). Runs as the
-- caller: row level security hides the items and relationships the caller may not read, and the triggers check the
-- rights, the write scope, the owner, the attributes and the uniqueness rules of the CI (an error stops it all), then
-- the relationship rules and the `link` right of each relationship (an error leaves that one deleted, with the
-- reason). The other end of each relationship is locked (for share) before its `deleted_at` is read, so it cannot be
-- deleted meanwhile and leave a live relationship to a deleted item. Every change is a version in the change set of
-- the request.
-- Null when the CI does not exist or the caller may not read it; {"restored": false} when it is not deleted;
-- otherwise {"restored": true, "id", "relationships_restored", "relationships_not_restored": [{"id", "rel_type",
-- "direction", "ci": {"id", "name", "class"}, "reason"}]}. A relationship listed there (a rule or the rights refuse
-- it, or its other end is deleted) stays deleted; it can be restored later, alone, with cmdb.restore_rel.
create function restore_ci(p_ci uuid) returns jsonb
language plpgsql set search_path = cmdb, public as $$
declare
    gone timestamptz;
    found_ci boolean;
    r record;
    entry jsonb;
    restored int := 0;
    refused jsonb := '[]'::jsonb;
begin
    select true, c.deleted_at into found_ci, gone from ci c where c.id = p_ci for update;
    if found_ci is null then
        return null;
    end if;
    if gone is null then
        return jsonb_build_object('restored', false);
    end if;
    update ci set deleted_at = null where id = p_ci;

    for r in
        select l.id, t.code as rel_type,
               case when l.source_ci_id = p_ci then 'outgoing' else 'incoming' end as direction,
               o.id as other_id, o.name as other_name, k.code as other_class, o.deleted_at is not null as other_deleted
        from ci_rel l
        join rel_type t on t.id = l.rel_type_id
        join ci o on o.id = case when l.source_ci_id = p_ci then l.target_ci_id else l.source_ci_id end
        join ci_class k on k.id = o.class_id
        where (l.source_ci_id = p_ci or l.target_ci_id = p_ci) and l.deleted_at = gone
        order by l.created_at, l.id
        for share of o
    loop
        entry := jsonb_build_object(
            'id', r.id, 'rel_type', r.rel_type, 'direction', r.direction,
            'ci', jsonb_build_object('id', r.other_id, 'name', r.other_name, 'class', r.other_class));
        if r.other_deleted then
            refused := refused || (entry || jsonb_build_object(
                'reason', 'the item at the other end is deleted: restore it first, then this relationship'));
            continue;
        end if;
        begin
            update ci_rel set deleted_at = null where id = r.id;
            restored := restored + 1;
        exception
            when sqlstate 'CMD01' or sqlstate 'CMD03' then
                refused := refused || (entry || jsonb_build_object('reason', sqlerrm));
            when unique_violation then
                refused := refused || (entry || jsonb_build_object('reason', 'the same relationship exists already'));
        end;
    end loop;
    return jsonb_build_object('restored', true, 'id', p_ci, 'relationships_restored', restored,
                              'relationships_not_restored', refused);
end $$;

-- Bring the deleted relationship p_rel back, alone: one that a restore of its item left deleted (a rule or the rights
-- refused it then, its other end was deleted, or the caller could not read its other end). Runs as the caller, through
-- the triggers of every write: the `link` right, the write scope, the relationship rules (classes, most targets,
-- symmetric pairs, subnets, racks) and the unique index of live relationships (409). Both ends must be live (CMD01);
-- they are locked (for share), in the order of their ids, before the relationship, so neither is deleted meanwhile.
-- Null when the relationship does not exist or the caller may not read both ends (row level security: 404, nothing
-- named); {"restored": false} when it is not deleted; {"restored": true} otherwise.
create function restore_rel(p_rel uuid) returns jsonb
language plpgsql set search_path = cmdb, public as $$
declare
    l ci_rel;
    dead text;
begin
    select * into l from ci_rel where id = p_rel;
    if l.id is null then
        return null;
    end if;
    perform 1 from ci c where c.id in (l.source_ci_id, l.target_ci_id) order by c.id for share;
    select * into l from ci_rel where id = p_rel for update;
    if l.id is null then
        return null;
    end if;
    if l.deleted_at is null then
        return jsonb_build_object('restored', false);
    end if;
    select string_agg(c.name, ', ' order by c.name) into dead
    from ci c
    where c.id in (l.source_ci_id, l.target_ci_id) and c.deleted_at is not null;
    if dead is not null then
        raise exception 'the relationship links a deleted item (%): restore the item first', dead
            using errcode = 'CMD01';
    end if;
    update ci_rel set deleted_at = null where id = p_rel;
    return jsonb_build_object('restored', true);
end $$;

-- 6. The CSV import checks the transitions ---------------------------------------------------------------------------

-- A row that changes the lifecycle of an existing item in a way the rules of its class do not allow is an error of
-- the row, in the dry run too (the trigger would refuse the whole import when it is applied).
create function import_cis_transitions()
returns void language plpgsql set search_path = cmdb, public as $$
begin
    update imp i set messages = i.messages || e.refused
    from (select x.line, lifecycle_transition_error(c.class_id, x.old_lifecycle, x.lifecycle) as refused
          from imp x join ci c on c.id = x.ci_id
          where x.lifecycle is not null and x.old_lifecycle is not null and x.lifecycle <> x.old_lifecycle) e
    where e.line = i.line and e.refused is not null;
end $$;

-- Replaces cmdb.import_cis of migration 0022: a row that changes the lifecycle of an item in a way the rules of its
-- class do not allow is an error of the row (cmdb.import_cis_transitions). Otherwise the same.
create or replace function cmdb.import_cis(p_rows jsonb, p_apply boolean, p_decimal_comma boolean)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    failed boolean;
    grants uuid[];
begin
    create temp table imp (
        line int primary key, class_code text, class_id smallint, name text, lifecycle text, cells jsonb,
        attrs jsonb not null default '{}', ci_id uuid, old_attrs jsonb, old_lifecycle text, action text,
        messages text[] not null default '{}', org_text text, org_id uuid, old_org_id uuid, criticality text,
        old_criticality text, model_text text, model_id uuid, old_model_id uuid, os_text text, os_id uuid,
        old_os_id uuid, idents jsonb not null default '{}', new_idents jsonb not null default '[]'
    ) on commit drop;

    insert into imp (line, class_code, class_id, name, lifecycle, cells, org_text, criticality, model_text, os_text,
                     idents, messages)
    select (r ->> 'line')::int, btrim(r ->> 'class'), k.id, btrim(r ->> 'name'), nullif(btrim(r ->> 'lifecycle'), ''),
           coalesce(r -> 'attrs', '{}'), nullif(btrim(r ->> 'organization'), ''),
           nullif(lower(btrim(r ->> 'criticality')), ''),
           nullif(btrim(r ->> 'product_model'), ''), nullif(btrim(r ->> 'os'), ''),
           case when jsonb_typeof(r -> 'identifiers') = 'object' then r -> 'identifiers' else '{}' end,
           case when r ->> 'error' is not null then array[r ->> 'error'] else '{}' end
           || case when coalesce(btrim(r ->> 'class'), '') = '' then array['the class is empty']
                   when k.id is null then array[format('unknown class "%s"', btrim(r ->> 'class'))]
                   when k.is_abstract then array[format('class "%s" groups other classes and cannot hold items',
                                                        k.code)]
                   else '{}' end
           || case when coalesce(btrim(r ->> 'name'), '') = '' then array['the name is empty'] else '{}' end
           || case when nullif(btrim(r ->> 'lifecycle'), '') is not null
                        and not exists (select 1 from lifecycle_state s where s.code = btrim(r ->> 'lifecycle'))
                   then array[format('unknown lifecycle "%s"', btrim(r ->> 'lifecycle'))] else '{}' end
           || case when nullif(btrim(r ->> 'criticality'), '') is not null
                        and criticality_rank(lower(btrim(r ->> 'criticality'))) is null
                   then array[format('criticality: "%s" is not one of: critical, high, medium, low',
                                     btrim(r ->> 'criticality'))] else '{}' end
    from jsonb_array_elements(p_rows) r
    left join ci_class k on k.code = btrim(r ->> 'class');
    analyze imp;  -- temp tables are never analyzed on their own: give the planner row counts

    perform import_cis_organization();
    perform import_cis_check(p_decimal_comma);
    if exists (select 1 from imp where model_text is not null or os_text is not null) then
        perform import_cis_models();
    end if;
    update imp i set old_org_id = c.org_id, old_criticality = c.criticality, old_model_id = c.product_model_id,
                     old_os_id = c.os_model_id
    from ci c where c.id = i.ci_id;

    -- A new item without an organization, for a caller with a scope: their only write grant.
    if not rights.scope_all() then
        grants := rights.caller_write_grants();
        if cardinality(grants) = 1 then
            update imp set org_id = grants[1] where ci_id is null and org_id is null and org_text is null;
        end if;
    end if;

    if exists (select 1 from imp where idents <> '{}'::jsonb) then
        perform import_cis_identifiers();
    end if;
    if exists (select 1 from uniqueness_rule) then
        perform import_cis_unique();
    end if;
    if exists (select 1 from metamodel.lifecycle_transition) then
        perform import_cis_transitions();
    end if;

    update imp set action = case
        when cardinality(messages) > 0 then 'error'
        when ci_id is null then 'create'
        when old_attrs || attrs <> old_attrs or coalesce(lifecycle, old_lifecycle) <> old_lifecycle
             or coalesce(org_id, old_org_id) <> old_org_id
             or coalesce(criticality, old_criticality) is distinct from old_criticality
             or coalesce(model_id, old_model_id) is distinct from old_model_id
             or coalesce(os_id, old_os_id) is distinct from old_os_id
             or new_idents <> '[]'::jsonb then 'update'
        else 'unchanged' end;

    -- Rights, once per class (few classes, many rows): importing the class, then creating or changing its items.
    update imp i set action = 'error',
        messages = i.messages || format('your roles do not allow %s items of class %s',
                                        case when not k.may_import then 'importing'
                                             when i.action = 'create' then 'creating' else 'changing' end, k.label)
    from (select id, label, rights.may(id, 'import') as may_import, rights.may(id, 'create') as may_create,
                 rights.may(id, 'update') as may_update
          from ci_class where id in (select class_id from imp)) k
    where i.class_id = k.id
      and (not k.may_import
           or (i.action = 'create' and not k.may_create)
           or (i.action = 'update' and not k.may_update));

    -- Write scope (ADR 0017): the organization of the item, old and new.
    if not rights.scope_all() then
        update imp set action = 'error', messages = messages || case
            when action = 'create' and org_id is null and cardinality(grants) = 0
                then 'you have no write access to any organization'
            when action = 'create' and org_id is null
                then 'you have write access to several organizations: choose the organization of the new item '
                     '(column organization)'
            when action = 'update' and not rights.may_write_org(old_org_id)
                then 'you have no write access to the organization of this item'
            else format('you have no write access to organization "%s"', org_text) end
        where (action = 'create' and (org_id is null or not rights.may_write_org(org_id)))
           or (action = 'update' and (not rights.may_write_org(old_org_id)
                                      or (org_id is not null and not rights.may_write_org(org_id))));
    end if;

    failed := exists (select 1 from imp where action = 'error');
    if p_apply and not failed then
        -- Fresh row counts: with the counts of the first analyze (no action yet) the planner expects one new item
        -- and matches the new items to their rows with a nested loop, which grows with the square of the rows.
        analyze imp;
        with made as (
            insert into ci (class_id, name, lifecycle, attrs, org_id, criticality, product_model_id, os_model_id)
            select class_id, name, coalesce(lifecycle, 'planned'), attrs, org_id, criticality, model_id, os_id
            from imp
            where action = 'create'
            order by line
            returning id, class_id, name)
        update imp i set ci_id = m.id from made m
        where i.action = 'create' and i.class_id = m.class_id and i.name = m.name;

        update ci c set attrs = c.attrs || i.attrs, lifecycle = coalesce(i.lifecycle, c.lifecycle),
                        org_id = coalesce(i.org_id, c.org_id), criticality = coalesce(i.criticality, c.criticality),
                        product_model_id = coalesce(i.model_id, c.product_model_id),
                        os_model_id = coalesce(i.os_id, c.os_model_id)
        from imp i where i.action = 'update' and c.id = i.ci_id;

        insert into ci_identifier (ci_id, kind, value, source)
        select i.ci_id, n ->> 'kind', n ->> 'value', 'csv'
        from imp i cross join lateral jsonb_array_elements(i.new_idents) n
        where i.action in ('create', 'update')
        order by i.line, n ->> 'kind';
    end if;

    return (select jsonb_build_object(
        'applied', p_apply and not failed,
        'total', count(*),
        'created', count(*) filter (where action = 'create'),
        'updated', count(*) filter (where action = 'update'),
        'unchanged', count(*) filter (where action = 'unchanged'),
        'errors', count(*) filter (where action = 'error'),
        'rows', coalesce(jsonb_agg(jsonb_build_object(
            'line', line, 'action', action, 'id', ci_id,
            'item', concat_ws(' ', class_code, name), 'messages', to_jsonb(messages)) order by line), '[]'::jsonb))
    from imp);
end $$;
