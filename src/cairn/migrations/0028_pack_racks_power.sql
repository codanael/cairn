-- Class pack: racks and power (roadmap 3.5, ADR 0026, section "Racks and power").
--
-- Data (docs/data-model.md principle 1): classes, attributes, a lookup list, a relationship type with an attribute,
-- two attributes of `located_in` and rules. Code: one check of integrity, in two triggers.
--
-- - `rack` and `enclosure` (a blade chassis) are places, under `location` (ADR 0019: "a new kind of place (a rack) is
--   an insert under location"). So the location path, the location tree and the HA walk through places cover them
--   with no change: a host in an enclosure in a rack in a room is lost when the room fails. A rack has a height in
--   units (required); it is located in a room, a floor, a building or a datacenter; an enclosure in a rack.
-- - The position in a rack is an attribute of the `located_in` relationship (ADR 0025): `position_u` (the lowest
--   unit, from 1 at the bottom) and `height_units` (default 1). The database refuses them in a place that is not a
--   rack; in a rack, the units must be inside the rack and free. An item in a rack may have no position (a PDU on
--   the side, an item not placed yet).
-- - Power: an abstract `power_device` with `power_source` (a feed, a UPS or a generator: lookup list
--   `power_source_kind`) and `pdu` (a power distribution unit, with outlets and a maximum current). A new type
--   `powered_by` (with the outlet as an attribute) links hosts, network and storage devices, enclosures and PDUs to
--   what powers them. Impact flows from the power to what it powers; providers are alternatives (`any_of`): a server
--   with two power supplies on two PDUs is only degraded when one PDU fails.
--
-- The units are kept free by a key table, `cmdb.rack_unit` (rack, unit, relationship), whose primary key holds a unit
-- for one item over every organization, as `cmdb.ci_unique_key` holds a value (migration 0022). No SECURITY DEFINER
-- function: the triggers run as the caller and write the keys with `insert ... on conflict do nothing`; the primary key
-- sees every row, the policies only let the caller read the keys of the relationships they may read. So in a shared
-- rack a scoped caller cannot take a unit that a hidden item takes, and the message does not name that item ("units
-- 30 to 31 of the rack are taken"). A rack that gets lower is checked the same way: the trigger tries to take the
-- units above the new height for a moment (rows with no relationship) and removes them at once. An advisory lock per
-- rack makes two placements, and a placement and a change of the height, take turns (ADR 0026).
--
-- The seed is written without metamodel history, as in migration 0023 (ADR 0026). A list made by an administrator
-- with the same code is used as it is; a class or a relationship type with one of the new codes, or an attribute
-- `position_u` or `height_units` of `located_in`, stops the migration with a plain message.
--
-- Undo: drop the triggers ci_rel_validate_rack, ci_rel_8_rack_units and ci_4_rack and their functions, and the table
-- cmdb.rack_unit (the keys only: they come from the relationships); delete the items of the new classes,
-- then the rules, the type `powered_by` and its attribute, the attributes of `located_in` added here (after removing
-- their values), the attributes and the classes, and the list (unless an administrator made it before).
set local search_path = cmdb, public;

-- 1. The codes must be free ------------------------------------------------------------------------------------------

do $$
declare
    found text;
begin
    select string_agg(code, ', ' order by code) into found
    from cmdb.ci_class where code in ('rack', 'enclosure', 'power_device', 'power_source', 'pdu');
    if found is not null then
        raise exception 'class(es) % exist already (cmdb.ci_class), maybe made by an administrator; this migration adds '
                        'classes with these codes. Delete them (possible while they have no items), then run the '
                        'migration again', found;
    end if;
    if exists (select 1 from cmdb.rel_type where code = 'powered_by') then
        raise exception 'a relationship type powered_by exists already (cmdb.rel_type); this migration adds a type with '
                        'this code. Delete its rules and relationships and the type, then run the migration again';
    end if;
    if exists (select 1 from cmdb.rel_attr_def d join cmdb.rel_type t on t.id = d.rel_type_id
               where t.code = 'located_in' and d.code in ('position_u', 'height_units')) then
        raise exception 'the relationship type located_in has an attribute position_u or height_units already '
                        '(cmdb.rel_attr_def); this migration adds them. Remove it, then run the migration again';
    end if;
end $$;

alter table ci_class disable trigger ci_class_9_history;
alter table attr_def disable trigger attr_def_9_history;
alter table rel_type disable trigger rel_type_9_history;
alter table rel_rule disable trigger rel_rule_9_history;
alter table rel_attr_def disable trigger rel_attr_def_9_history;

-- 2. Lookup list -----------------------------------------------------------------------------------------------------

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('power_source_kind', 'Power source kind', 'Kinds of power sources')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('grid', 'Grid feed', 10), ('ups', 'UPS', 20), ('generator', 'Generator', 30), ('other', 'Other', 90))
    as v(code, label, sort_order)
cross join list;

-- 3. Classes and attributes ------------------------------------------------------------------------------------------

insert into ci_class (code, label, parent_id, is_abstract, description)
select v.code, v.label, p.id, v.is_abstract, v.description
from (values
    ('rack', 'Rack', 'location', false, 'A rack of a room, with units numbered from 1 at the bottom'),
    ('enclosure', 'Enclosure', 'location', false, 'A blade chassis in a rack'),
    ('power_device', 'Power device', 'ci', true, 'Something that gives power to devices')
) as v(code, label, parent, is_abstract, description)
join ci_class p on p.code = v.parent;

insert into ci_class (code, label, parent_id, is_abstract, description)
select v.code, v.label, p.id, false, v.description
from (values
    ('power_source', 'Power source', 'A grid feed, a UPS or a generator'),
    ('pdu', 'PDU', 'A power distribution unit, usually in a rack')
) as v(code, label, description)
cross join ci_class p
where p.code = 'power_device';

insert into attr_def (class_id, code, label, data_type, lookup_list_id, is_required, help_text)
select c.id, v.code, v.label, v.data_type, l.id, v.is_required, v.help_text
from (values
    ('rack', 'height_u', 'Height (units)', 'int', null::text, true, 'The number of units, for example 42'),
    ('enclosure', 'slot_count', 'Number of slots', 'int', null, false, null),
    ('power_source', 'source_kind', 'Kind', 'lookup', 'power_source_kind', false, null),
    ('power_device', 'capacity_kva', 'Capacity (kVA)', 'decimal', null, false, null),
    ('pdu', 'outlet_count', 'Number of outlets', 'int', null, false, null)
) as v(class_code, code, label, data_type, list, is_required, help_text)
join ci_class c on c.code = v.class_code
left join catalog.lookup_list l on l.code = v.list;

-- 4. Units in a rack: attributes of located_in -----------------------------------------------------------------------

insert into rel_attr_def (rel_type_id, code, label, data_type, help_text)
select t.id, v.code, v.label, 'int', v.help_text
from (values
    ('position_u', 'Position (lowest unit)', 'In a rack only: the lowest unit the item takes, from 1 at the bottom'),
    ('height_units', 'Height (units)', 'In a rack only: the number of units the item takes; 1 when empty')
) as v(code, label, help_text)
cross join rel_type t
where t.code = 'located_in';

-- 5. Power: type and rules -------------------------------------------------------------------------------------------

-- powered_by: if the power fails, what it powers is impacted; several power providers are alternatives.
insert into rel_type (code, forward_label, reverse_label, is_containment, is_symmetric, impact_flows, provider_mode)
values ('powered_by', 'is powered by', 'powers', false, false, 'to_source', 'any_of');

insert into rel_attr_def (rel_type_id, code, label, data_type, help_text)
select t.id, 'outlet', 'Outlet', 'string', 'The outlet of the PDU, for example A12'
from rel_type t where t.code = 'powered_by';

insert into rel_rule (rel_type_id, source_class_id, target_class_id, max_targets)
select t.id, s.id, g.id, v.max_targets
from (values
    ('located_in', 'rack', 'room', 1),
    ('located_in', 'rack', 'floor', 1),
    ('located_in', 'rack', 'building', 1),
    ('located_in', 'rack', 'datacenter', 1),
    ('located_in', 'enclosure', 'rack', 1),
    ('located_in', 'power_device', 'location', 1),
    ('powered_by', 'host', 'power_device', null::int),
    ('powered_by', 'network_device', 'power_device', null),
    ('powered_by', 'storage_device', 'power_device', null),
    ('powered_by', 'enclosure', 'power_device', null),
    ('powered_by', 'pdu', 'power_device', null)
) as v(rel, source, target, max_targets)
join rel_type t on t.code = v.rel
join ci_class s on s.code = v.source
join ci_class g on g.code = v.target;

insert into catalog.class_model_rule (class_id, field, kind)
select k.id, 'product_model', 'hardware' from ci_class k where k.code in ('rack', 'enclosure', 'power_device');

alter table ci_class enable trigger ci_class_9_history;
alter table attr_def enable trigger attr_def_9_history;
alter table rel_type enable trigger rel_type_9_history;
alter table rel_rule enable trigger rel_rule_9_history;
alter table rel_attr_def enable trigger rel_attr_def_9_history;

-- 6. Units in a rack: the keys and the checks -----------------------------------------------------------------------

-- One row per unit an item takes in a rack: the primary key keeps a unit for one item, over every organization. Kept
-- by the triggers below (trg_ci_rel_rack_units, trg_ci_rack); never written by the API. A row with no relationship
-- (`rel_id` null) is a probe of trg_ci_rack, removed in the same statement. No relationship has a position before this
-- migration (the attributes are new), so there is nothing to fill.
create table rack_unit (
    rack_id uuid not null references ci on delete cascade,
    unit    int not null check (unit >= 1),
    rel_id  uuid references ci_rel on delete cascade,
    primary key (rack_id, unit)
);
create index rack_unit_rel on rack_unit (rel_id);
comment on table rack_unit is
    'One row per unit of a rack an item takes (its located_in relationship): the primary key keeps the unit (ADR 0026)';

-- A live `located_in` relationship with a position, new or changed: its target is a rack, and the units it takes are
-- inside the rack (1 to its height). Runs after ci_rel_validate (trigger names run in order). The advisory lock per
-- rack is taken before the height is read, so a change of the height at the same time is seen once committed. That
-- the units are free is checked after the row is written (trg_ci_rel_rack_units). As the caller.
create function trg_ci_rel_rack() returns trigger language plpgsql set search_path = cmdb, public as $$
declare
    v_pos int;
    v_units int;
    v_height int;
    v_rack boolean;
begin
    if new.deleted_at is not null or new.rel_type_id is distinct from (select id from rel_type where code = 'located_in')
       or not (new.attrs ? 'position_u' or new.attrs ? 'height_units') then
        return new;
    end if;
    if tg_op = 'UPDATE' and old.deleted_at is null and old.target_ci_id = new.target_ci_id
       and old.attrs -> 'position_u' is not distinct from new.attrs -> 'position_u'
       and old.attrs -> 'height_units' is not distinct from new.attrs -> 'height_units' then
        return new;
    end if;
    perform pg_advisory_xact_lock(hashtextextended('rack:' || new.target_ci_id::text, 0));
    select class_under(t.class_id, 'rack'), (t.attrs ->> 'height_u')::int into v_rack, v_height
    from ci t where t.id = new.target_ci_id;
    if not coalesce(v_rack, false) then
        raise exception 'a position in units is only for an item in a rack' using errcode = 'CMD01';
    end if;
    if not new.attrs ? 'position_u' then
        raise exception 'give the position (the lowest unit) with the height in units' using errcode = 'CMD01';
    end if;
    v_pos := (new.attrs ->> 'position_u')::int;
    v_units := coalesce((new.attrs ->> 'height_units')::int, 1);
    if v_pos < 1 or v_units < 1 then
        raise exception 'the position and the height in units start at 1' using errcode = 'CMD01';
    end if;
    if v_height is not null and v_pos + v_units - 1 > v_height then
        raise exception 'units % to % are outside the rack, which has % units', v_pos, v_pos + v_units - 1, v_height
            using errcode = 'CMD01';
    end if;
    return new;
end $$;
create trigger ci_rel_validate_rack before insert or update on ci_rel
    for each row execute function trg_ci_rel_rack();

-- Keep the units of a `located_in` relationship in step: remove the ones it no longer takes (deleted, moved, no
-- position), take the new ones. A unit another item holds is refused (CMD01); the message names that item only when
-- the caller may read it (read isolation, ADR 0017). The insert waits for a transaction that takes the same unit. After
-- the row is written, so the keys can point to it.
create function trg_ci_rel_rack_units() returns trigger language plpgsql set search_path = cmdb, public as $$
declare
    v_located smallint := (select id from rel_type where code = 'located_in');
    v_pos int;
    v_units int;
    v_taken int;
    v_other text;
begin
    if new.rel_type_id is distinct from v_located and (tg_op = 'INSERT' or old.rel_type_id is distinct from v_located)
    then
        return null;
    end if;
    if tg_op = 'UPDATE' and old.rel_type_id = new.rel_type_id and old.target_ci_id = new.target_ci_id
       and old.deleted_at is not distinct from new.deleted_at
       and old.attrs -> 'position_u' is not distinct from new.attrs -> 'position_u'
       and old.attrs -> 'height_units' is not distinct from new.attrs -> 'height_units' then
        return null;
    end if;
    if tg_op = 'UPDATE' then
        delete from rack_unit where rel_id = new.id;
    end if;
    if new.deleted_at is not null or new.rel_type_id is distinct from v_located or not new.attrs ? 'position_u' then
        return null;
    end if;
    v_pos := (new.attrs ->> 'position_u')::int;
    v_units := coalesce((new.attrs ->> 'height_units')::int, 1);
    with added as (
        insert into rack_unit (rack_id, unit, rel_id)
        select new.target_ci_id, u, new.id from generate_series(v_pos, v_pos + v_units - 1) u
        on conflict do nothing
        returning 1)
    select count(*) into v_taken from added;
    if v_taken = v_units then
        return null;
    end if;
    -- As the caller: an item of an organization it may not read is not named.
    select s.name into v_other
    from rack_unit k
    join ci_rel r on r.id = k.rel_id
    join ci s on s.id = r.source_ci_id
    where k.rack_id = new.target_ci_id and k.unit between v_pos and v_pos + v_units - 1 and k.rel_id <> new.id
    order by k.unit
    limit 1;
    if v_other is null then
        raise exception 'units % to % of the rack are taken', v_pos, v_pos + v_units - 1 using errcode = 'CMD01';
    end if;
    raise exception 'units % to % of the rack are taken by %', v_pos, v_pos + v_units - 1, v_other
        using errcode = 'CMD01';
end $$;
create trigger ci_rel_8_rack_units after insert or update on ci_rel
    for each row execute function trg_ci_rel_rack_units();

-- A rack that gets lower keeps every item it holds inside. The units above the new height (up to the old height: no
-- item is above it) must be free: the trigger takes them for a moment as keys with no relationship, which the primary
-- key refuses for a unit any item takes, visible to the caller or not, then removes them. Up to 3 items the caller may
-- read are named; a hidden one is not. The lock per rack is the one of the placements.
create function trg_ci_rack() returns trigger language plpgsql set search_path = cmdb, public as $$
declare
    v_new int;
    v_old int;
    v_free int;
    n bigint;
    found text;
begin
    if new.deleted_at is not null or not new.attrs ? 'height_u' or not class_under(new.class_id, 'rack') then
        return new;
    end if;
    perform pg_advisory_xact_lock(hashtextextended('rack:' || new.id::text, 0));
    v_new := (new.attrs ->> 'height_u')::int;
    v_old := (old.attrs ->> 'height_u')::int;
    if v_old is null or v_new >= v_old then
        return new;
    end if;
    with probe as (
        insert into rack_unit (rack_id, unit, rel_id)
        select new.id, u, null from generate_series(v_new + 1, v_old) u
        on conflict do nothing
        returning 1)
    select count(*) into v_free from probe;
    delete from rack_unit where rack_id = new.id and rel_id is null;
    if v_free = v_old - v_new then
        return new;
    end if;
    -- As the caller: the items it may read.
    select count(*), string_agg(b.name, ', ' order by b.name) filter (where b.rn <= 3) into n, found
    from (select s.name, row_number() over (order by s.name) as rn
          from rack_unit k
          join ci_rel r on r.id = k.rel_id
          join ci s on s.id = r.source_ci_id
          where k.rack_id = new.id and k.unit > v_new
          group by r.id, s.name) b;
    if n > 0 then
        raise exception '% item(s) of the rack are above unit %: %', n, v_new, found using errcode = 'CMD01';
    end if;
    raise exception 'units above unit % of the rack are taken', v_new using errcode = 'CMD01';
end $$;
create trigger ci_4_rack before update of attrs on ci
    for each row
    when ((old.attrs -> 'height_u') is distinct from (new.attrs -> 'height_u'))
    execute function trg_ci_rack();

-- 7. Who reads and writes the keys (ADR 0017) ------------------------------------------------------------------------

-- A key is visible when its relationship is (both ends visible, as cmdb.ci_rel), a probe when its rack is. Written by
-- the triggers only: the policies let a write through only from inside a trigger, as for cmdb.ci_unique_key.
grant select, insert, delete on rack_unit to cairn_scoped;
alter table rack_unit enable row level security;
create policy rack_unit_read on rack_unit for select to cairn_scoped
    using (case when rel_id is null then exists (select 1 from cmdb.ci c where c.id = rack_id)
                else exists (select 1 from cmdb.ci_rel r where r.id = rel_id) end);
create policy rack_unit_insert on rack_unit for insert to cairn_scoped
    with check (pg_trigger_depth() > 0
                and case when rel_id is null then exists (select 1 from cmdb.ci c where c.id = rack_id)
                         else exists (select 1 from cmdb.ci_rel r where r.id = rel_id) end);
create policy rack_unit_delete on rack_unit for delete to cairn_scoped
    using (pg_trigger_depth() > 0
           and case when rel_id is null then exists (select 1 from cmdb.ci c where c.id = rack_id)
                    else exists (select 1 from cmdb.ci_rel r where r.id = rel_id) end);
