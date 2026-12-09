-- Class pack: network devices, subnets and IP addresses, inventory only (roadmap 3.5, ADR 0025, section "Network").
--
-- Data (docs/data-model.md principle 1): classes, attributes, two lookup lists, two relationship types, rules and
-- product model rules. Code: one check of integrity, in two triggers.
--
-- - `network_device` (abstract) with `network_switch`, `network_router`, `network_firewall` and `load_balancer`: a
--   management address, a firmware version, a role (lookup list `network_role`) and a number of ports. A device is
--   located in a place (a room, later a rack) and cabled to hosts and other devices (`cabled_to`, migration 0023, with
--   the ports). Its product model is hardware or an appliance, its operating system an `os` model (ADR 0021).
-- - `subnet`: a network (type `cidr`, required), a gateway and a VLAN number.
-- - `ip_address`: an address (type `ip`, required), a DNS name and an allocation (lookup list `ip_allocation`). No
--   uniqueness rule is seeded (ADR 0025); the suggested ones are on the network and on the address, per organization
--   (two units may use the same private range). An address `in_subnet` one subnet, and is `assigned_to` one host or
--   network device. Impact: a failed subnet impacts its addresses, a failed address the item it is assigned to.
-- - The address of an IP address must be inside the network of its subnet (CMD01). Checked when the link is made or
--   moved (trigger ci_rel_validate_subnet) and when the address or the network changes (trigger ci_4_subnet). Both
--   read as the caller, with no SECURITY DEFINER function. A scoped caller does not see the addresses of the
--   organizations they may not read, so they may only make the network of a subnet larger (the old network inside
--   the new one: no address can fall outside); a smaller or another network is for callers who read every
--   organization (CMD03). Advisory locks (per subnet, and per address for the link) make a link, a change of an
--   address and a change of a network take turns, so two transactions at the same time cannot leave an address
--   outside (ADR 0025).
-- - The addresses and networks of the pack (`address`, `network`, `gateway`, `management_ip`) are kept in one form:
--   `host(v::inet)` for an address, `v::cidr::text` for a network (trigger ci_3_net_normalize). So `FD00:0:0::1` is
--   stored as `fd00::1`, and the suggested uniqueness rules compare two ways to write one IPv6 address as equal.
--
-- Not here (inventory only, roadmap "Not planned"): DNS and DHCP, allocation of free addresses, interfaces as items.
--
-- The seed is written without metamodel history, as in migration 0023 (ADR 0025). Lists made by an administrator
-- with the same codes are used as they are; a class or a relationship type with one of the new codes stops the
-- migration with a plain message.
--
-- Undo: drop the triggers ci_rel_validate_subnet, ci_4_subnet and ci_3_net_normalize and their functions; delete the
-- items of the new
-- classes, then the rules, the product model rules, the types, the attributes and the classes,
-- and the two lists (unless an administrator made them before).
set local search_path = cmdb, public;

-- 1. The codes must be free ------------------------------------------------------------------------------------------

do $$
declare
    found text;
begin
    select string_agg(code, ', ' order by code) into found
    from cmdb.ci_class
    where code in ('network_device', 'network_switch', 'network_router', 'network_firewall', 'load_balancer', 'subnet',
                   'ip_address');
    if found is not null then
        raise exception 'class(es) % exist already (cmdb.ci_class), maybe made by an administrator; this migration adds '
                        'classes with these codes. Delete them (possible while they have no items), then run the '
                        'migration again', found;
    end if;
    select string_agg(code, ', ' order by code) into found from cmdb.rel_type where code in ('in_subnet', 'assigned_to');
    if found is not null then
        raise exception 'relationship type(s) % exist already (cmdb.rel_type); this migration adds types with these '
                        'codes. Delete their rules and relationships and the types, then run the migration again', found;
    end if;
end $$;

alter table ci_class disable trigger ci_class_9_history;
alter table attr_def disable trigger attr_def_9_history;
alter table rel_type disable trigger rel_type_9_history;
alter table rel_rule disable trigger rel_rule_9_history;

-- 2. Lookup lists ----------------------------------------------------------------------------------------------------

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('network_role', 'Network role', 'Roles of network devices in the network')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('core', 'Core', 10), ('distribution', 'Distribution', 20), ('access', 'Access', 30),
             ('edge', 'Edge', 40), ('management', 'Management', 50)) as v(code, label, sort_order)
cross join list;

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('ip_allocation', 'IP allocation', 'How an IP address is given to an item')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('static', 'Static', 10), ('dhcp', 'DHCP', 20), ('reserved', 'Reserved', 30),
             ('virtual', 'Virtual (shared)', 40)) as v(code, label, sort_order)
cross join list;

-- 3. Classes and attributes ------------------------------------------------------------------------------------------

insert into ci_class (code, label, parent_id, is_abstract, description)
select 'network_device', 'Network device', id, true, 'A device that carries network traffic'
from ci_class where code = 'ci';

insert into ci_class (code, label, parent_id, is_abstract, description)
select v.code, v.label, p.id, v.is_abstract, v.description
from (values
    ('network_switch', 'Switch', 'network_device', false, 'A network switch'),
    ('network_router', 'Router', 'network_device', false, 'A router'),
    ('network_firewall', 'Firewall', 'network_device', false, 'A network firewall'),
    ('load_balancer', 'Load balancer', 'network_device', false, 'A load balancer or an application delivery controller'),
    ('subnet', 'Subnet', 'ci', false, 'An IP network, such as 10.1.2.0/24'),
    ('ip_address', 'IP address', 'ci', false, 'An IP address recorded in a subnet')
) as v(code, label, parent, is_abstract, description)
join ci_class p on p.code = v.parent;

insert into attr_def (class_id, code, label, data_type, lookup_list_id, is_required, help_text)
select c.id, v.code, v.label, v.data_type, l.id, v.is_required, v.help_text
from (values
    ('network_device', 'management_ip', 'Management address', 'ip', null::text, false, null::text),
    ('network_device', 'firmware_version', 'Firmware version', 'string', null, false, null),
    ('network_device', 'network_role', 'Role', 'lookup', 'network_role', false, null),
    ('network_device', 'port_count', 'Number of ports', 'int', null, false, null),
    ('subnet', 'network', 'Network', 'cidr', null, true, 'The address and the prefix length, for example 10.1.2.0/24'),
    ('subnet', 'gateway', 'Gateway', 'ip', null, false, null),
    ('subnet', 'vlan_id', 'VLAN', 'int', null, false, 'The VLAN number, from 1 to 4094'),
    ('ip_address', 'address', 'Address', 'ip', null, true, 'For example 10.1.2.15'),
    ('ip_address', 'dns_name', 'DNS name', 'string', null, false, 'For example web01.example.local'),
    ('ip_address', 'allocation', 'Allocation', 'lookup', 'ip_allocation', false, null)
) as v(class_code, code, label, data_type, list, is_required, help_text)
join ci_class c on c.code = v.class_code
left join catalog.lookup_list l on l.code = v.list;

-- 4. Relationship types and rules ------------------------------------------------------------------------------------

-- in_subnet: if the subnet fails, its addresses are impacted. assigned_to: if the address fails, the item it is
-- assigned to is impacted.
insert into rel_type (code, forward_label, reverse_label, is_containment, is_symmetric, impact_flows) values
    ('in_subnet', 'is in subnet', 'has address', false, false, 'to_source'),
    ('assigned_to', 'is assigned to', 'has IP address', false, false, 'to_target');

insert into rel_rule (rel_type_id, source_class_id, target_class_id, max_targets)
select t.id, s.id, g.id, v.max_targets
from (values
    ('in_subnet', 'ip_address', 'subnet', 1),
    ('assigned_to', 'ip_address', 'host', 1),
    ('assigned_to', 'ip_address', 'network_device', 1),
    ('located_in', 'network_device', 'location', 1),
    ('cabled_to', 'network_device', 'network_device', null::int),
    ('cabled_to', 'network_device', 'host', null),
    ('cabled_to', 'host', 'network_device', null)
) as v(rel, source, target, max_targets)
join rel_type t on t.code = v.rel
join ci_class s on s.code = v.source
join ci_class g on g.code = v.target;

-- 6. Product models --------------------------------------------------------------------------------------------------

insert into catalog.class_model_rule (class_id, field, kind)
select k.id, v.field, v.kind
from (values ('product_model', 'hardware'), ('product_model', 'appliance'), ('os_model', 'os')) as v(field, kind)
cross join ci_class k
where k.code = 'network_device';

alter table ci_class enable trigger ci_class_9_history;
alter table attr_def enable trigger attr_def_9_history;
alter table rel_type enable trigger rel_type_9_history;
alter table rel_rule enable trigger rel_rule_9_history;

-- 7. An address is inside its subnet ---------------------------------------------------------------------------------

-- A live `in_subnet` relationship, new or moved to another address or subnet, links an address inside the network of
-- the subnet. Runs after ci_rel_validate (trigger names run in order), so the classes are already checked; an end
-- without the value (another class an administrator allowed) is not checked. As the caller: reads the two ends only.
-- Locks first the address, then the subnet (the same order as trg_ci_subnet, so no deadlock), and reads the two ends
-- after the locks: a change of the address or of the network at the same time waits, or is seen once committed.
create function trg_ci_rel_subnet() returns trigger language plpgsql set search_path = cmdb, public as $$
declare
    v_address text;
    v_network text;
begin
    if new.deleted_at is not null or new.rel_type_id is distinct from (select id from rel_type where code = 'in_subnet')
    then
        return new;
    end if;
    if tg_op = 'UPDATE' and old.deleted_at is null and old.rel_type_id = new.rel_type_id
       and old.source_ci_id = new.source_ci_id and old.target_ci_id = new.target_ci_id then
        return new;
    end if;
    perform pg_advisory_xact_lock(hashtextextended('ip_address:' || new.source_ci_id::text, 0));
    perform pg_advisory_xact_lock(hashtextextended('subnet:' || new.target_ci_id::text, 0));
    select s.attrs ->> 'address', t.attrs ->> 'network' into v_address, v_network
    from ci s, ci t
    where s.id = new.source_ci_id and t.id = new.target_ci_id;
    if v_address is not null and v_network is not null and not (v_address::inet <<= v_network::cidr) then
        raise exception 'the address % is not inside the network % of the subnet', v_address, v_network
            using errcode = 'CMD01';
    end if;
    return new;
end $$;
create trigger ci_rel_validate_subnet before insert or update on ci_rel
    for each row execute function trg_ci_rel_subnet();

-- When the address of an item or the network of an item changes: the address stays inside the network of its subnet,
-- and the addresses of a subnet stay inside its new network (up to 3 are named). Runs after ci_1_validate and
-- ci_3_net_normalize, so the values have their types and their one form. Only CIs with `in_subnet` relationships are
-- concerned; a site that changes its postal `address` finds none.
-- Locks (advisory, to the end of the transaction), then reads: a new address locks itself, then the subnet it is in;
-- a new network locks its subnet. So a link, an address and a network of one subnet take turns.
-- A scoped caller (read isolation on, ADR 0017) may only make the network of a subnet larger: they do not see the
-- addresses of other organizations, so they could not check them.
create function trg_ci_subnet() returns trigger language plpgsql set search_path = cmdb, public as $$
declare
    v_subnet uuid;
    v_network text;
    n bigint;
    found text;
begin
    if new.deleted_at is not null then
        return new;
    end if;
    if (old.attrs -> 'address') is distinct from (new.attrs -> 'address') and new.attrs ? 'address' then
        perform pg_advisory_xact_lock(hashtextextended('ip_address:' || new.id::text, 0));
        select r.target_ci_id into v_subnet
        from ci_rel r
        join rel_type t on t.id = r.rel_type_id and t.code = 'in_subnet'
        where r.source_ci_id = new.id and r.deleted_at is null
        limit 1;
        if v_subnet is not null then
            perform pg_advisory_xact_lock(hashtextextended('subnet:' || v_subnet::text, 0));
            -- Read again after the lock: a new network committed meanwhile is seen.
            select g.attrs ->> 'network' into v_network
            from ci_rel r
            join rel_type t on t.id = r.rel_type_id and t.code = 'in_subnet'
            join ci g on g.id = r.target_ci_id
            where r.source_ci_id = new.id and r.deleted_at is null and g.attrs ? 'network';
            if v_network is not null and not ((new.attrs ->> 'address')::inet <<= v_network::cidr) then
                raise exception 'the address % is not inside the network % of its subnet', new.attrs ->> 'address',
                    v_network using errcode = 'CMD01';
            end if;
        end if;
    end if;
    if (old.attrs -> 'network') is distinct from (new.attrs -> 'network') and new.attrs ? 'network' then
        perform pg_advisory_xact_lock(hashtextextended('subnet:' || new.id::text, 0));
        if old.attrs ? 'network' and (select rights.read_isolated()) and class_under(new.class_id, 'subnet')
           and not ((old.attrs ->> 'network')::cidr <<= (new.attrs ->> 'network')::cidr) then
            raise exception 'you may only make the network of a subnet larger, so that it still holds %: addresses '
                            'of organizations you may not read may be in it', old.attrs ->> 'network'
                using errcode = 'CMD03';
        end if;
        select count(*), string_agg(b.address, ', ' order by b.address) filter (where b.rn <= 3) into n, found
        from (select s.attrs ->> 'address' as address,
                     row_number() over (order by (s.attrs ->> 'address')::inet) as rn
              from ci_rel r
              join rel_type t on t.id = r.rel_type_id and t.code = 'in_subnet'
              join ci s on s.id = r.source_ci_id and s.deleted_at is null
              where r.target_ci_id = new.id and r.deleted_at is null and s.attrs ? 'address'
                and not ((s.attrs ->> 'address')::inet <<= (new.attrs ->> 'network')::cidr)) b;
        if n > 0 then
            raise exception '% address(es) of the subnet are not inside the network %: %', n,
                new.attrs ->> 'network', found using errcode = 'CMD01';
        end if;
    end if;
    return new;
end $$;
create trigger ci_4_subnet before update of attrs on ci
    for each row
    when ((old.attrs -> 'address') is distinct from (new.attrs -> 'address')
          or (old.attrs -> 'network') is distinct from (new.attrs -> 'network'))
    execute function trg_ci_subnet();

-- 8. One form for addresses and networks -----------------------------------------------------------------------------

-- The attributes `address`, `network`, `gateway` and `management_ip` of type `ip` or `cidr` (the ones of this pack; a
-- postal `address` of type string is left alone) are written in one form: `host(v::inet)` for an address,
-- `v::cidr::text` for a network. Runs after ci_1_validate (name order), which refuses a value that is not of its
-- type, and before the checks above and the uniqueness keys (ci_8_unique).
create function trg_ci_net_normalize() returns trigger language plpgsql set search_path = cmdb, public as $$
declare
    d record;
    v text;
begin
    for d in select e.code, e.data_type
             from class_attr_effective e
             where e.class_id = new.class_id and e.code in ('address', 'network', 'gateway', 'management_ip')
               and e.data_type in ('ip', 'cidr') and jsonb_typeof(new.attrs -> e.code) = 'string'
    loop
        v := new.attrs ->> d.code;
        v := case d.data_type when 'ip' then host(v::inet) else v::cidr::text end;
        if v is distinct from new.attrs ->> d.code then
            new.attrs := jsonb_set(new.attrs, array[d.code], to_jsonb(v));
        end if;
    end loop;
    return new;
end $$;
create trigger ci_3_net_normalize before insert or update of attrs on ci
    for each row
    when (new.attrs ?| array['address', 'network', 'gateway', 'management_ip'])
    execute function trg_ci_net_normalize();
