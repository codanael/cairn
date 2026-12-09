-- Class pack: CI groups (roadmap 3.5, ADR 0026, section "CI groups").
--
-- Data only (docs/data-model.md principle 1): a class, a lookup list, a relationship type, a relationship rule and a
-- right. No table, no function.
--
-- - `ci_group`: a named set of CIs that people want to see together: an application landscape, a patch group, the
--   CIs of a maintenance window, of a project. Its kind comes from the lookup list `group_kind`; its purpose is free
--   text. A group is a CI, so it has an owner, contacts, documents and history like any other.
-- - Membership is the new relationship type `in_group` ("is in group" / "has member"), from the member to the group.
--   Any CI may be in any number of groups (rule ci -> ci_group, no limit); a group may be in another group. Its
--   impact is `none`: being in the same group says nothing about what breaks when a member is down, so impact, the
--   high-availability state and the graph do not follow it. `member_of` (ADR 0007) is not reused: it means a cluster
--   member and carries redundancy.
-- - A product owner may delete the groups (create, update and link come from the `ci` right of migration 0011).
--
-- The seed is written without metamodel history, as in migration 0023 (ADR 0026). A list made by an administrator
-- with the same code is used as it is; a class `ci_group` or a relationship type `in_group` stops the migration with a
-- plain message.
--
-- Undo: delete the items of class `ci_group` (and so their links), then the rule, the right, the attributes, the
-- relationship type, the class and the list (unless an administrator made it before).
set local search_path = cmdb, public;

-- 1. The codes must be free ------------------------------------------------------------------------------------------

do $$
begin
    if exists (select 1 from cmdb.ci_class where code = 'ci_group') then
        raise exception 'the class ci_group exists already (cmdb.ci_class), maybe made by an administrator; this '
                        'migration adds it. Delete it (possible while it has no items), then run the migration again';
    end if;
    if exists (select 1 from cmdb.rel_type where code = 'in_group') then
        raise exception 'the relationship type in_group exists already (cmdb.rel_type), maybe made by an '
                        'administrator; this migration adds it. Delete it (possible while it has no links), then run '
                        'the migration again';
    end if;
end $$;

alter table ci_class disable trigger ci_class_9_history;
alter table attr_def disable trigger attr_def_9_history;
alter table rel_type disable trigger rel_type_9_history;
alter table rel_rule disable trigger rel_rule_9_history;
alter table rights.class_right disable trigger class_right_history;

-- 2. Lookup list -----------------------------------------------------------------------------------------------------

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('group_kind', 'Group kind', 'Kinds of CI groups')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('application_landscape', 'Application landscape', 10), ('patch_group', 'Patch group', 20),
             ('maintenance_window', 'Maintenance window', 30), ('project', 'Project', 40),
             ('other', 'Other', 90)) as v(code, label, sort_order)
cross join list;

-- 3. Class and attributes --------------------------------------------------------------------------------------------

insert into ci_class (code, label, parent_id, is_abstract, description)
select 'ci_group', 'CI group', id, false,
       'A named set of CIs seen together: an application landscape, a patch group, a project'
from ci_class where code = 'ci';

insert into attr_def (class_id, code, label, data_type, lookup_list_id, help_text)
select c.id, v.code, v.label, v.data_type, l.id, v.help_text
from (values
    ('group_kind', 'Kind', 'lookup', 'group_kind', null::text),
    ('purpose', 'Purpose', 'text', null, 'Why the CIs are grouped, in a sentence or two')
) as v(code, label, data_type, list, help_text)
join ci_class c on c.code = 'ci_group'
left join catalog.lookup_list l on l.code = v.list;

-- 4. Relationship type and rule --------------------------------------------------------------------------------------

insert into rel_type (code, forward_label, reverse_label, is_containment, is_symmetric, impact_flows) values
    ('in_group', 'is in group', 'has member', false, false, 'none');

insert into rel_rule (rel_type_id, source_class_id, target_class_id, max_targets)
select t.id, s.id, g.id, null
from rel_type t, ci_class s, ci_class g
where t.code = 'in_group' and s.code = 'ci' and g.code = 'ci_group';

-- 5. Rights ----------------------------------------------------------------------------------------------------------

insert into rights.class_right (role, class_id, action, allowed)
select 'product-owner', k.id, 'delete', true
from ci_class k
where k.code = 'ci_group';

alter table ci_class enable trigger ci_class_9_history;
alter table attr_def enable trigger attr_def_9_history;
alter table rel_type enable trigger rel_type_9_history;
alter table rel_rule enable trigger rel_rule_9_history;
alter table rights.class_right enable trigger class_right_history;
