-- The role `operator` for infrastructure engineers, and product owners narrowed to the application side (ADR 0066,
-- question 2 of the UX plan, approved by the owner with the recommended default).
--
-- - New role `operator` (Keycloak realm role of the same name): may write, Editor profile in the web UI.
-- - Default rights, as data (the Rights page still changes them):
--   - `product-owner`: create, change, delete, link and import on the application side: application,
--     application_instance, business_service, api, component, database_instance, database_schema, software,
--     software_licence, container_image and ci_group.
--   - `operator`: the same actions on the infrastructure side: host (server, virtual_machine), cluster (all its
--     subclasses), container_platform, namespace, network_device, ip_address, subnet, storage_device,
--     logical_volume, file_share, location, power_device, end_user_device and ci_group. A right on a class covers its
--     subclasses (migration 0011).
--   - The rights of product owners on the root class `ci` (create, change, link and import on every class, kept "until
--     the owner decides" by migration 0011) are removed.
-- - Rights an administrator changed by hand are kept. A right (role, class, action) that has a row in
--   rights.class_right_history was set through the Rights page (the seeds of migrations 0011, 0025 and 0030 wrote no
--   history). A right on a class covers its subclasses, so the rule is: for a role and an action, this migration never
--   changes the effective right (rights.roles_allow) on a class where that class or one of its ancestors has a hand
--   edit. So it adds no default on a class with a hand edit on itself, an ancestor or a subclass, and it removes a
--   right of product owners on `ci` only when no class under a hand edit takes its right from that row. Example: an
--   administrator removed product owners' import on `ci` (ADR 0013 told them to): they get no import anywhere after
--   this migration either.
--   Spotting hand edits relies on rights.class_right_history being complete: nothing prunes it, but a change made by
--   a DBA with the trigger off would go unseen and be treated as a default.
-- - A database in use (it has change sets) gets these changes in the rights history, in a change set of this
--   migration, so the Rights page shows what changed and why. A new database gets them as a seed, without history,
--   as migration 0011 did.
-- - Sources may run with the role `operator` too (the check of recon.source.roles, migration 0032).
--
-- Undo: delete the rights of `operator`, give `product-owner` create, update, link and import on `ci` again, put back
-- the check of recon.source.roles of migration 0032, and delete the role `operator` from rights.user_role.

set local search_path = rights, cmdb, public;

-- 1. The role ---------------------------------------------------------------------------------------------------------

insert into user_role (code, label, can_write, sort_order) values ('operator', 'Operator', true, 35);

alter table recon.source drop constraint source_roles_check;
alter table recon.source add constraint source_roles_check
    check (roles <@ '{importer,product-owner,operator,risk-manager,rssi,it-manager}'::text[]);

-- 2. History or seed --------------------------------------------------------------------------------------------------

do $$
begin
    if exists (select 1 from cmdb.change_set) then
        perform cmdb.begin_change('cairn-migrate', 'Migration 0078: new role operator for the infrastructure classes; '
                                  'product owners keep the application classes only (ADR 0066)', null, null, 'job');
    else
        alter table rights.class_right disable trigger class_right_history;
    end if;
end $$;

-- 3. The defaults -----------------------------------------------------------------------------------------------------

-- A right an administrator set by hand: it has history.
create temp table hand_set_0078 on commit drop as
select distinct role, class_id, action from class_right_history;

-- Product owners lose their rights on the root class, unless a class under a hand edit (for the same action) takes its
-- right from that row: then removing it would change a right set by hand. A hand edit on `ci` itself is such a case.
delete from class_right cr
using ci_class k
where k.id = cr.class_id and k.code = 'ci' and cr.role = 'product-owner'
  and not exists (
      select 1
      from hand_set_0078 h
      join ci_class edited on edited.id = h.class_id
      join ci_class c on edited.path @> c.path
      where h.role = cr.role and h.action = cr.action
        and (select nearest.class_id
             from class_right nearest
             join ci_class anc on anc.id = nearest.class_id
             where nearest.role = cr.role and nearest.action = cr.action and anc.path @> c.path
             order by nlevel(anc.path) desc
             limit 1) = cr.class_id);

-- The new defaults. A right that exists already stays as it is. No default goes on a class with a hand edit (same role
-- and action) on itself, an ancestor (the right there covers this class) or a subclass (the new row would change what
-- the subclass inherits). Classes an administrator deleted are skipped.
insert into class_right (role, class_id, action, allowed)
select v.role, k.id, a.code, true
from (values
    ('product-owner', array['application', 'application_instance', 'business_service', 'api', 'component',
                            'database_instance', 'database_schema', 'software', 'software_licence', 'container_image',
                            'ci_group']),
    ('operator', array['host', 'cluster', 'container_platform', 'namespace', 'network_device', 'ip_address', 'subnet',
                       'storage_device', 'logical_volume', 'file_share', 'location', 'power_device', 'end_user_device',
                       'ci_group'])
) as v(role, classes)
join ci_class k on k.code = any (v.classes)
cross join right_action a
where a.code in ('create', 'update', 'delete', 'link', 'import')
  and not exists (select 1
                  from hand_set_0078 h
                  join ci_class edited on edited.id = h.class_id
                  where h.role = v.role and h.action = a.code
                    and (edited.path @> k.path or k.path @> edited.path))
on conflict (role, class_id, action) do nothing;

alter table class_right enable trigger class_right_history;
