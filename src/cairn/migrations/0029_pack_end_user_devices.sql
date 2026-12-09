-- Class pack: end-user devices (roadmap 3.5, ADR 0026, section "End-user devices").
--
-- Data only (docs/data-model.md principle 1): classes, attributes, two lookup lists, an identifier kind, a contact
-- role, relationship rules and product model rules. No table, no function.
--
-- - `end_user_device` (abstract) with `pc` (a desktop, a laptop, a thin client: lookup list `pc_form_factor`),
--   `mobile_phone` (with its number, type `phone`), `tablet` and `peripheral` (a printer, a scanner, a screen: lookup
--   list `peripheral_kind`). A purchase date and the end of the warranty. Its product model is hardware and its
--   operating system an `os` model (ADR 0021), so the end-of-support report covers devices too.
-- - Identity: a phone or a tablet has an IMEI (new kind `imei`). No uniqueness rule is seeded (ADR 0026); the
--   suggested one is global, on the IMEI of `end_user_device`. An administrator adds rules where wanted.
-- - The person who uses a device is a contact with the new role `device_user` (ADR 0018), not an attribute: people
--   are not CIs, and they are personal data (ADR 0015).
-- - A device is located in one place (an office is a room); a PC is cabled to peripherals; an IP address may be
--   assigned to a device; software runs on a PC (the CVE use case reaches it).
--
-- The seed is written without metamodel history, as in migration 0023 (ADR 0026). Lists or a contact role made by an
-- administrator with the same codes are used as they are; a class with one of the new codes, or the identifier kind
-- `imei`, stops the migration with a plain message.
--
-- Undo: delete the items of the new classes and the contacts with the role `device_user`, then the rules,
-- the product model rules, the attributes and the classes, the identifier kind `imei` (after its
-- identifiers), the role and the two lists (unless an administrator made them before).
set local search_path = cmdb, public;

-- 1. The codes must be free ------------------------------------------------------------------------------------------

do $$
declare
    found text;
begin
    select string_agg(code, ', ' order by code) into found
    from cmdb.ci_class where code in ('end_user_device', 'pc', 'mobile_phone', 'tablet', 'peripheral');
    if found is not null then
        raise exception 'class(es) % exist already (cmdb.ci_class), maybe made by an administrator; this migration adds '
                        'classes with these codes. Delete them (possible while they have no items), then run the '
                        'migration again', found;
    end if;
    if exists (select 1 from cmdb.identifier_kind where code = 'imei') then
        raise exception 'the identifier kind imei exists already (cmdb.identifier_kind); this migration adds it. Delete '
                        'it (after its identifiers), then run the migration again';
    end if;
end $$;

alter table ci_class disable trigger ci_class_9_history;
alter table attr_def disable trigger attr_def_9_history;
alter table rel_rule disable trigger rel_rule_9_history;

-- 2. Lookup lists and the contact role -------------------------------------------------------------------------------

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('pc_form_factor', 'PC form factor', 'Kinds of PCs')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('desktop', 'Desktop', 10), ('laptop', 'Laptop', 20), ('thin_client', 'Thin client', 30),
             ('workstation', 'Workstation', 40)) as v(code, label, sort_order)
cross join list;

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('peripheral_kind', 'Peripheral kind', 'Kinds of peripherals')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('printer', 'Printer', 10), ('scanner', 'Scanner', 20), ('screen', 'Screen', 30),
             ('other', 'Other', 90)) as v(code, label, sort_order)
cross join list;

insert into party.contact_role (code, label, sort_order) values ('device_user', 'User of the device', 60)
on conflict (code) do nothing;

-- 3. Classes and attributes ------------------------------------------------------------------------------------------

insert into ci_class (code, label, parent_id, is_abstract, description)
select 'end_user_device', 'End-user device', id, true, 'A device that a person uses: a PC, a phone, a printer'
from ci_class where code = 'ci';

insert into ci_class (code, label, parent_id, is_abstract, description)
select v.code, v.label, p.id, false, v.description
from (values
    ('pc', 'PC', 'A desktop, a laptop or a thin client'),
    ('mobile_phone', 'Mobile phone', 'A mobile phone of the organization'),
    ('tablet', 'Tablet', 'A tablet of the organization'),
    ('peripheral', 'Peripheral', 'A printer, a scanner, a screen or another peripheral')
) as v(code, label, description)
cross join ci_class p
where p.code = 'end_user_device';

insert into attr_def (class_id, code, label, data_type, lookup_list_id, help_text)
select c.id, v.code, v.label, v.data_type, l.id, v.help_text
from (values
    ('end_user_device', 'purchase_date', 'Purchase date', 'date', null::text, null::text),
    ('end_user_device', 'warranty_end', 'End of warranty', 'date', null, null),
    ('pc', 'form_factor', 'Form factor', 'lookup', 'pc_form_factor', null),
    ('mobile_phone', 'phone_number', 'Phone number', 'phone', null, 'In international format, for example +33 1 23 45 67 89'),
    ('peripheral', 'peripheral_kind', 'Kind', 'lookup', 'peripheral_kind', null)
) as v(class_code, code, label, data_type, list, help_text)
join ci_class c on c.code = v.class_code
left join catalog.lookup_list l on l.code = v.list;

-- 4. Identity ---------------------------------------------------------------------------------------------------------

insert into identifier_kind (code, label, normalize, description, sort_order) values
    ('imei', 'IMEI', 'exact', 'The 15-digit IMEI of a phone or a tablet', 100);

-- 5. Relationship rules ----------------------------------------------------------------------------------------------

insert into rel_rule (rel_type_id, source_class_id, target_class_id, max_targets)
select t.id, s.id, g.id, v.max_targets
from (values
    ('located_in', 'end_user_device', 'location', 1),
    ('cabled_to', 'pc', 'peripheral', null::int),
    ('cabled_to', 'end_user_device', 'network_device', null),
    ('assigned_to', 'ip_address', 'end_user_device', 1),
    ('runs_on', 'software', 'pc', null)
) as v(rel, source, target, max_targets)
join rel_type t on t.code = v.rel
join ci_class s on s.code = v.source
join ci_class g on g.code = v.target;

-- 6. Product models --------------------------------------------------------------------------------------------------

insert into catalog.class_model_rule (class_id, field, kind)
select k.id, v.field, v.kind
from (values ('product_model', 'hardware'), ('os_model', 'os')) as v(field, kind)
cross join ci_class k
where k.code = 'end_user_device';

alter table ci_class enable trigger ci_class_9_history;
alter table attr_def enable trigger attr_def_9_history;
alter table rel_rule enable trigger rel_rule_9_history;
