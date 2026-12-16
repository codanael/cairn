-- APIs and the CIs that expose them, step 2 (design note "APIs and the CIs that expose them", 2026-12-16, section 4;
-- ADR 0065), in the schemas `cmdb` and `reporting`.
--
-- An API is provided by a component (migration 0055). Some APIs have no component in Cairn: bought software, or an
-- old application nobody split into components. Until now such an API could not be linked to anything, so it lived
-- on its own. This migration:
--
-- - adds the rules `provides` and `consumes` from an `application` to an `api`. A component stays the normal way; an
--   application is the fallback when its components are not known. Impact is that of the types: a bad application
--   takes the API it provides down (to_target), and a down API hits the application that consumes it (to_source).
--   The attributes of `consumes` (criticality, protocol, ...) are those of the type, so they work here too.
-- - seeds two data quality rules (phase 6, migration 0061), on, severity medium:
--   - `api-without-provider`: an active or maintenance API with no active or maintenance provider (component or
--     application). It lives on its own: say who exposes it.
--   - `api-with-several-providers`: an active or maintenance API with 2 providers or more. This is allowed (an old and
--     a new component during a move), but often a mistake.
--
-- The rules of `provides` and `consumes` are seeded without metamodel history, as in migration 0055, so
-- `cmdb.metamodel_builtin` treats them as built-in. A rule that exists already (made by an administrator) is kept as it
-- is. A quality rule with one of the new codes stops the migration with a plain message. No table, no function, no new
-- extension.
--
-- Undo: delete the `provides` and `consumes` relationships whose source is an application (or move them to a
-- component), then the two rules from `application` to `api`; delete the quality rules `api-without-provider` and
-- `api-with-several-providers` (their findings and daily counts go with them).
set local search_path = cmdb, public;

-- 1. The codes must be free ------------------------------------------------------------------------------------------

do $$
declare
    found text;
begin
    select string_agg(code, ', ' order by code) into found
    from reporting.quality_rule
    where code in ('api-without-provider', 'api-with-several-providers');
    if found is not null then
        raise exception 'the quality rule(s) % exist already (reporting.quality_rule), maybe made by an '
                        'administrator; this migration adds them. Delete them, then run the migration again', found;
    end if;
end $$;

-- 2. An application may provide and consume an API -------------------------------------------------------------------

alter table rel_rule disable trigger rel_rule_9_history;

insert into rel_rule (rel_type_id, source_class_id, target_class_id, max_targets)
select t.id, s.id, g.id, null
from (values ('provides', 'application', 'api'), ('consumes', 'application', 'api')) as v(rel, source, target)
join rel_type t on t.code = v.rel
join ci_class s on s.code = v.source
join ci_class g on g.code = v.target
where not exists (
    select 1 from rel_rule r where r.rel_type_id = t.id and r.source_class_id = s.id and r.target_class_id = g.id);

alter table rel_rule enable trigger rel_rule_9_history;

-- 3. Two data quality rules ------------------------------------------------------------------------------------------

-- Written as in migration 0061: before any change set, so with no version in reporting.history. A rule whose model is
-- not here (an administrator removed the class or the type) is stored as broken, with the message of the engine.
alter table reporting.quality_rule disable trigger quality_rule_0_rules;
alter table reporting.quality_rule disable trigger quality_rule_history;
insert into reporting.quality_rule (code, name, description, category, scope, test, test_finds, updated_by)
values
    ('api-without-provider', 'API with no provider',
     'An active API must be provided by an active component or application. Link the component (or the '
     'application) that exposes it with "provides".', 'relationships',
     '{"v": 1, "class": "api", "where": {"field": "lifecycle", "op": "in", "value": ["active", "maintenance"]}}',
     '{"rel": "provides", "direction": "in", "where": {"field": "lifecycle", "op": "in", '
     '"value": ["active", "maintenance"]}}', 'valid', 'migration 0072'),
    ('api-with-several-providers', 'API with several providers',
     'This active API has 2 providers or more. That is right during a move from an old component to a new one; '
     'otherwise, remove the wrong link.', 'relationships',
     '{"v": 1, "class": "api", "where": {"field": "lifecycle", "op": "in", "value": ["active", "maintenance"]}}',
     '{"rel": "provides", "direction": "in", "count": {"op": "ge", "value": 2}}', 'errors', 'migration 0072');
update reporting.quality_rule r set state = 'broken', problem = p.problem
from (select q.id, reporting.rule_problem(q.scope, q.test, q.test_finds) as problem
      from reporting.quality_rule q
      where q.code in ('api-without-provider', 'api-with-several-providers')) p
where p.id = r.id and p.problem is not null;
alter table reporting.quality_rule enable trigger quality_rule_0_rules;
alter table reporting.quality_rule enable trigger quality_rule_history;
