-- Class pack: database schemas (roadmap 3.5, ADR 0026, section "Database schemas").
--
-- Data only (docs/data-model.md principle 1): a class, its attributes, relationship rules and the rights of product
-- owners. No table, no function.
--
-- - `database_schema`: a schema (or a database) inside a database instance. It `runs_on` one instance (if the
--   instance fails, its schemas are impacted). An application or an application instance `depends_on` the schemas
--   it uses, and an application instance may send data to one (`data_flow`, migration 0023, with its protocol and
--   port). So the impact walk goes instance -> schema -> application, and a list of the schemas of an instance is the
--   list of what it hosts.
-- - Product owners get on schemas the rights they have on database instances (migration 0011): create, change,
--   delete and link. Written without history, as the seed of migration 0011.
--
-- The seed is written without metamodel history, as in migration 0023 (ADR 0026). A class `database_schema` made by
-- an administrator stops the migration with a plain message.
--
-- Undo: delete the items of the class, then the rights of product owners on it, the rules, the attributes and the
-- class.
set local search_path = cmdb, public;

-- 1. The code must be free --------------------------------------------------------------------------------------------

do $$
begin
    if exists (select 1 from cmdb.ci_class where code = 'database_schema') then
        raise exception 'a class database_schema exists already (cmdb.ci_class), maybe made by an administrator; this '
                        'migration adds a class with this code. Delete it (possible while it has no items), then run '
                        'the migration again';
    end if;
end $$;

alter table ci_class disable trigger ci_class_9_history;
alter table attr_def disable trigger attr_def_9_history;
alter table rel_rule disable trigger rel_rule_9_history;
alter table rights.class_right disable trigger class_right_history;

-- 2. Class and attributes ---------------------------------------------------------------------------------------------

insert into ci_class (code, label, parent_id, is_abstract, description)
select 'database_schema', 'Database schema', id, false,
       'A schema or a database inside a database instance, used by applications'
from ci_class where code = 'ci';

insert into attr_def (class_id, code, label, data_type, help_text)
select c.id, v.code, v.label, v.data_type, v.help_text
from (values
    ('size_mb', 'Size (MB)', 'int', null::text),
    ('character_set', 'Character set', 'string', 'For example UTF8 or AL32UTF8'),
    ('schema_account', 'Owner account', 'string', 'The database account that owns the schema, for example billing_app')
) as v(code, label, data_type, help_text)
cross join ci_class c
where c.code = 'database_schema';

-- 3. Relationship rules ----------------------------------------------------------------------------------------------

insert into rel_rule (rel_type_id, source_class_id, target_class_id, max_targets)
select t.id, s.id, g.id, v.max_targets
from (values
    ('runs_on', 'database_schema', 'database_instance', 1),
    ('depends_on', 'application', 'database_schema', null::int),
    ('depends_on', 'application_instance', 'database_schema', null),
    ('data_flow', 'application_instance', 'database_schema', null)
) as v(rel, source, target, max_targets)
join rel_type t on t.code = v.rel
join ci_class s on s.code = v.source
join ci_class g on g.code = v.target;

-- 4. Rights ------------------------------------------------------------------------------------------------------------

insert into rights.class_right (role, class_id, action, allowed)
select 'product-owner', k.id, a.code, true
from ci_class k
join rights.right_action a on a.code in ('create', 'update', 'delete', 'link')
where k.code = 'database_schema';

alter table ci_class enable trigger ci_class_9_history;
alter table attr_def enable trigger attr_def_9_history;
alter table rel_rule enable trigger rel_rule_9_history;
alter table rights.class_right enable trigger class_right_history;
