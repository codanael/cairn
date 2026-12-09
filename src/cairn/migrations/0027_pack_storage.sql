-- Class pack: storage (roadmap 3.5, ADR 0026, section "Storage").
--
-- Data only (docs/data-model.md principle 1): classes, attributes, two lookup lists, an identifier kind, a
-- relationship type with two attributes, rules and product model rules. No table, no function.
--
-- - `storage_device` (abstract) with `storage_array` (a SAN array), `nas` and `tape_library`: a capacity and a
--   firmware version; located in a place, cabled to hosts and network devices; hardware or an appliance.
-- - `logical_volume`: a LUN or a volume of an array, with a size, a RAID level (lookup list `raid_level`) and a LUN
--   number. Its World Wide Name is an identifier (kind `wwn`). No uniqueness rule is seeded
--   (ADR 0026); the suggested one is global, on `logical_volume`.
-- - `file_share`: an NFS export or an SMB share of a NAS, with its path and protocol (lookup list `share_protocol`).
-- - An array `contains` its volumes and a NAS its shares (a failed device impacts them), and a host `mounts` a volume
--   or a share, with the mount point and the access as attributes of the relationship (a failed volume impacts the
--   host).
--
-- The seed is written without metamodel history, as in migration 0023 (ADR 0026). Lists made by an administrator
-- with the same codes are used as they are; a class or a relationship type with one of the new codes, or the
-- identifier kind `wwn`, stops the migration with a plain message.
--
-- Undo: delete the items of the new classes, then the rules, the product model rules, the type
-- `mounts` and its attributes, the attributes and the classes, the identifier kind `wwn` (after its identifiers) and
-- the two lists (unless an administrator made them before).
set local search_path = cmdb, public;

-- 1. The codes must be free ------------------------------------------------------------------------------------------

do $$
declare
    found text;
begin
    select string_agg(code, ', ' order by code) into found
    from cmdb.ci_class
    where code in ('storage_device', 'storage_array', 'nas', 'tape_library', 'logical_volume', 'file_share');
    if found is not null then
        raise exception 'class(es) % exist already (cmdb.ci_class), maybe made by an administrator; this migration adds '
                        'classes with these codes. Delete them (possible while they have no items), then run the '
                        'migration again', found;
    end if;
    if exists (select 1 from cmdb.rel_type where code = 'mounts') then
        raise exception 'a relationship type mounts exists already (cmdb.rel_type); this migration adds a type with '
                        'this code. Delete its rules and relationships and the type, then run the migration again';
    end if;
    if exists (select 1 from cmdb.identifier_kind where code = 'wwn') then
        raise exception 'the identifier kind wwn exists already (cmdb.identifier_kind); this migration adds it. Delete '
                        'it (after its identifiers), then run the migration again';
    end if;
end $$;

alter table ci_class disable trigger ci_class_9_history;
alter table attr_def disable trigger attr_def_9_history;
alter table rel_type disable trigger rel_type_9_history;
alter table rel_rule disable trigger rel_rule_9_history;
alter table rel_attr_def disable trigger rel_attr_def_9_history;

-- 2. Lookup lists ----------------------------------------------------------------------------------------------------

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('raid_level', 'RAID level', 'How the disks of a volume are protected')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('raid0', 'RAID 0', 10), ('raid1', 'RAID 1', 20), ('raid5', 'RAID 5', 30), ('raid6', 'RAID 6', 40),
             ('raid10', 'RAID 10', 50), ('other', 'Other', 90)) as v(code, label, sort_order)
cross join list;

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('share_protocol', 'Share protocol', 'Protocols of file shares')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('nfs', 'NFS', 10), ('smb', 'SMB', 20), ('other', 'Other', 90)) as v(code, label, sort_order)
cross join list;

-- 3. Classes and attributes ------------------------------------------------------------------------------------------

insert into ci_class (code, label, parent_id, is_abstract, description)
select 'storage_device', 'Storage device', id, true, 'A device that stores data for hosts'
from ci_class where code = 'ci';

insert into ci_class (code, label, parent_id, is_abstract, description)
select v.code, v.label, p.id, false, v.description
from (values
    ('storage_array', 'Storage array', 'storage_device', 'A SAN storage array that gives volumes (LUNs) to hosts'),
    ('nas', 'NAS', 'storage_device', 'A network attached storage that gives file shares to hosts'),
    ('tape_library', 'Tape library', 'storage_device', 'A tape library for backups'),
    ('logical_volume', 'Logical volume', 'ci', 'A volume (a LUN) of a storage array'),
    ('file_share', 'File share', 'ci', 'An NFS export or an SMB share of a NAS')
) as v(code, label, parent, description)
join ci_class p on p.code = v.parent;

insert into attr_def (class_id, code, label, data_type, lookup_list_id, help_text)
select c.id, v.code, v.label, v.data_type, l.id, v.help_text
from (values
    ('storage_device', 'capacity_tb', 'Capacity (TB)', 'decimal', null::text, 'The usable capacity'),
    ('storage_device', 'firmware_version', 'Firmware version', 'string', null, null),
    ('logical_volume', 'size_gb', 'Size (GB)', 'decimal', null, null),
    ('logical_volume', 'raid_level', 'RAID level', 'lookup', 'raid_level', null),
    ('logical_volume', 'lun_id', 'LUN number', 'string', null, 'The number of the volume on the array, for example 12'),
    ('file_share', 'share_path', 'Path', 'string', null, 'For example /export/home or \\nas01\finance'),
    ('file_share', 'share_protocol', 'Protocol', 'lookup', 'share_protocol', null),
    ('file_share', 'size_gb', 'Size (GB)', 'decimal', null, null)
) as v(class_code, code, label, data_type, list, help_text)
join ci_class c on c.code = v.class_code
left join catalog.lookup_list l on l.code = v.list;

-- 4. Identifier kind ------------------------------------------------------------------------------------------------

insert into identifier_kind (code, label, normalize, description, sort_order) values
    ('wwn', 'WWN', 'lower', 'World Wide Name of a volume or a port, for example 60:05:08:b4:00:10:6b:ac', 90);

-- 5. Relationship type and rules -------------------------------------------------------------------------------------

-- mounts: if the volume or the share fails, the host that mounts it is impacted.
insert into rel_type (code, forward_label, reverse_label, is_containment, is_symmetric, impact_flows) values
    ('mounts', 'mounts', 'is mounted by', false, false, 'to_source');

insert into rel_attr_def (rel_type_id, code, label, data_type, enum_values, help_text)
select t.id, v.code, v.label, v.data_type, v.enum_values, v.help_text
from (values
    ('mount_point', 'Mount point', 'string', null::text[], 'For example /data or E:'),
    ('access', 'Access', 'enum', array['read-write', 'read-only'], null)
) as v(code, label, data_type, enum_values, help_text)
cross join rel_type t
where t.code = 'mounts';

insert into rel_rule (rel_type_id, source_class_id, target_class_id, max_targets)
select t.id, s.id, g.id, v.max_targets
from (values
    ('contains', 'storage_array', 'logical_volume', null::int),
    ('contains', 'nas', 'file_share', null),
    ('mounts', 'host', 'logical_volume', null),
    ('mounts', 'host', 'file_share', null),
    ('located_in', 'storage_device', 'location', 1),
    ('cabled_to', 'host', 'storage_device', null),
    ('cabled_to', 'storage_device', 'host', null),
    ('cabled_to', 'storage_device', 'network_device', null),
    ('cabled_to', 'network_device', 'storage_device', null)
) as v(rel, source, target, max_targets)
join rel_type t on t.code = v.rel
join ci_class s on s.code = v.source
join ci_class g on g.code = v.target;

-- 6. Product models --------------------------------------------------------------------------------------------------

insert into catalog.class_model_rule (class_id, field, kind)
select k.id, 'product_model', v.kind
from (values ('hardware'), ('appliance')) as v(kind)
cross join ci_class k
where k.code = 'storage_device';

alter table ci_class enable trigger ci_class_9_history;
alter table attr_def enable trigger attr_def_9_history;
alter table rel_type enable trigger rel_type_9_history;
alter table rel_rule enable trigger rel_rule_9_history;
alter table rel_attr_def enable trigger rel_attr_def_9_history;
