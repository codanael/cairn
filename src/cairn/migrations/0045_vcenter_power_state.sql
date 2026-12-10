-- Reconciliation, step 11: the vCenter connector (roadmap 4.6, ADR 0041). Data only.
--
-- The attribute `power_state` of hosts (servers and virtual machines): on, off, suspended, standby or unknown, as
-- vCenter gives it. The connector maps it, and its template "which source wins" rules put vCenter before edits by
-- hand for it, as for the CPU count and the memory. No table, no function.
--
-- The seed is written without metamodel history, as in migrations 0023 and 0024: it comes with Cairn and
-- `cmdb.metamodel_builtin` treats it as built-in. An attribute `power_state` that an administrator made already stops
-- the migration with a plain message.
--
-- Undo: delete the claims and the rules of `attr:power_state`, remove the key `power_state` from the attributes of
-- the items (`update cmdb.ci set attrs = attrs - 'power_state'`), then delete the attribute.
set local search_path = cmdb, public;

do $$
begin
    if exists (select 1 from cmdb.attr_def where code = 'power_state') then
        raise exception 'an attribute power_state exists already (cmdb.attr_def), maybe made by an administrator; this '
                        'migration adds it to the class host. Rename or delete it, then run the migration again';
    end if;
end $$;

alter table attr_def disable trigger attr_def_9_history;

insert into attr_def (class_id, code, label, data_type, enum_values, help_text)
select c.id, 'power_state', 'Power state', 'enum', array['on', 'off', 'suspended', 'standby', 'unknown'],
       'As the hypervisor or vCenter gives it'
from ci_class c
where c.code = 'host';

alter table attr_def enable trigger attr_def_9_history;
