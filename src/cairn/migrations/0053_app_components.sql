-- Application delivery sources, step 1: components (roadmap 8.1, ADR 0049), in the schema `cmdb`.
--
-- A component is the part of an application that one repository builds into one artifact: an Angular front end, a
-- Java back end, a batch. It sits between the application and its instances, and it is the anchor of the build-time
-- links of the next steps (the repository, the Sonar project, the packages: roadmap 8.2) and of an SBOM (8.6).
-- Data only, as a class pack (ADR 0026), plus one more mode of normalization:
--
-- - The class `component` under `ci`, with a kind (lookup list `component_kind`: back end, front end, batch, library,
--   other), a language (`programming_language`), a build tool (`build_tool`) and the folder of the build inside the
--   repository (`repository_path`, for a repository that builds several components). A component belongs to one
--   organization, usually the one that builds it (design section 3.5).
-- - The relationship type `instance_of` ("is an instance of" / "has instance"), from an application instance or an
--   OpenShift workload to the component it runs. Impact flows to the instance (to_source, as `uses_image`): bad code,
--   or a vulnerable library in it, reaches every instance, then the applications and the business services. So the
--   CVE ranking of phase 5 reaches the instances of each unit from an SBOM on the component (vuln.ci_reach), with no
--   change in `vuln`.
-- - An application `contains` its components, with no impact (rule override `none`): a bad component reaches the
--   application through its instances. With impact, the components would join the instances in the one group of
--   alternative providers (`contains`, any_of) of the application, and a healthy component would keep the application
--   only degraded when every instance is lost. An application or a component may `depends_on` a component of another
--   application (a shared library or service).
-- - Identifier kinds for the keys of the delivery tools: `git_url` (the new mode `git_url`), `maven_coordinates`,
--   `npm_package`, `image_repository`, `sonar_project_key` and `k8s_workload`. `image_digest` (migration 0024) and
--   `file_sha256` (migration 0043) exist already. A component holds the build-time keys, an instance or a workload the
--   run-time keys. No uniqueness rule is seeded (ADR 0026); ADR 0049 names the suggested ones.
-- - The mode `git_url` of cmdb.normalize_identifier: no scheme, no user, no port, the `:` of an SSH address turned
--   into `/`, no `.git` and no `/` at the end, no query; the host in lower case, the path as written. So
--   `git@git.corp:pay/payments-api.git` and `https://user@GIT.corp/pay/payments-api` are one value,
--   `git.corp/pay/payments-api`. A value with a space, or with no path, is not valid.
--
-- Replaces cmdb.normalize_identifier of migration 0022 (the only definition): one more mode, the other modes the same.
-- The check of cmdb.identifier_kind.normalize allows the new mode. No stored value changes.
--
-- The seed is written without metamodel history, as in migration 0023: the metamodel version of a new database stays
-- 0 and `cmdb.metamodel_builtin` treats the class and the type as built-in. A lookup list that an administrator made
-- already is used as it is. A class, a relationship type or an identifier kind with one of the new codes stops the
-- migration with a plain message. No table, no SECURITY DEFINER function, no new extension.
--
-- Undo: delete the items of class `component` (and so their links), then the rules, the type `instance_of`, the
-- attributes and the class; the identifier kinds of this migration (after their identifiers); the three lists (unless
-- an administrator made them before); make cmdb.normalize_identifier again from migration 0022 and put back the check
-- of identifier_kind.normalize without `git_url`.
set local search_path = cmdb, public;

-- 1. The codes must be free ------------------------------------------------------------------------------------------

do $$
declare
    found text;
begin
    if exists (select 1 from cmdb.ci_class where code = 'component') then
        raise exception 'the class component exists already (cmdb.ci_class), maybe made by an administrator; this '
                        'migration adds it. Delete it (possible while it has no items), then run the migration again';
    end if;
    if exists (select 1 from cmdb.rel_type where code = 'instance_of') then
        raise exception 'the relationship type instance_of exists already (cmdb.rel_type), maybe made by an '
                        'administrator; this migration adds it. Delete it (possible while it has no links), then run '
                        'the migration again';
    end if;
    select string_agg(code, ', ' order by code) into found
    from cmdb.identifier_kind
    where code in ('git_url', 'maven_coordinates', 'npm_package', 'image_repository', 'sonar_project_key',
                   'k8s_workload');
    if found is not null then
        raise exception 'the identifier kind(s) % exist already (cmdb.identifier_kind); this migration adds them. '
                        'Delete them (after their identifiers), then run the migration again', found;
    end if;
end $$;

-- 2. The mode git_url ------------------------------------------------------------------------------------------------

alter table identifier_kind drop constraint identifier_kind_normalize_check;
alter table identifier_kind add constraint identifier_kind_normalize_check
    check (normalize in ('upper', 'lower', 'fqdn', 'mac', 'exact', 'git_url'));

-- Replaces cmdb.normalize_identifier of migration 0022: the mode `git_url` is new, the other modes are the same.
-- The normalized form of an identifier value, for mode p_mode (identifier_kind.normalize); null when the value is not
-- valid for that mode (empty, a MAC address without 12 hex digits, a host name with spaces, a Git address with no
-- path). `git_url`: with a scheme (`https://`, `ssh://`), the scheme, the user and the port go; without one (the SSH
-- form `git@host:path`), the user goes and the first `:` becomes `/`. The user is everything up to the last `@`
-- before the host; a host may be an IPv6 address in brackets (`[2001:db8::1]`). Then the query, the `/` and the
-- `.git` at the end go, and the host is put in lower case. No `set search_path`: it reads no table.
create or replace function normalize_identifier(p_mode text, p_value text)
returns text language sql immutable as $$
    select nullif(case p_mode
        when 'upper' then upper(v)
        when 'lower' then lower(v)
        when 'fqdn' then case when v !~ '\s' then lower(rtrim(v, '.')) end
        when 'mac' then case when h ~ '^[0-9a-f]{12}$'
                             then regexp_replace(h, '^(..)(..)(..)(..)(..)(..)$', '\1:\2:\3:\4:\5:\6') end
        when 'exact' then v
        when 'git_url' then case when v !~ '\s' and g ~ '^[^/]+/.*[^/]$'
                                 then lower(split_part(g, '/', 1)) || substr(g, length(split_part(g, '/', 1)) + 1)
                            end
    end, '')
    from (select btrim(p_value, E' \t\r\n') as v) t,
         lateral (select lower(regexp_replace(t.v, '[\s:.-]', '', 'g')) as h) m,
         lateral (select regexp_replace(regexp_replace(
                    case when t.v ~ '^[A-Za-z][A-Za-z0-9+.-]*://'
                         -- scheme://[user[:password]@]host[:port]/path
                         then regexp_replace(regexp_replace(t.v, '^[A-Za-z][A-Za-z0-9+.-]*://([^/]*@)?', ''),
                                             '^(\[[^]/]*\]|[^/:\[]+):[0-9]*(/|$)', '\1\2')
                         -- [user@]host:path, the host maybe an IPv6 address in brackets
                         else regexp_replace(regexp_replace(t.v, '^[^/:]*@', ''), '^(\[[^]/]*\]|[^/:\[]+):/*', '\1/')
                    end, '[?#].*$', ''), '(/*\.git)?/*$', '') as g) u
$$;

-- 3. Lookup lists ----------------------------------------------------------------------------------------------------

alter table ci_class disable trigger ci_class_9_history;
alter table attr_def disable trigger attr_def_9_history;
alter table rel_type disable trigger rel_type_9_history;
alter table rel_rule disable trigger rel_rule_9_history;

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('component_kind', 'Component kind', 'What a component of an application is')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('backend', 'Back end', 10), ('frontend', 'Front end', 20), ('batch', 'Batch', 30),
             ('library', 'Library', 40), ('other', 'Other', 90)) as v(code, label, sort_order)
cross join list;

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('programming_language', 'Programming language', 'The main language of a component')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('java', 'Java', 10), ('kotlin', 'Kotlin', 20), ('typescript', 'TypeScript', 30),
             ('javascript', 'JavaScript', 40), ('python', 'Python', 50), ('csharp', 'C#', 60), ('go', 'Go', 70),
             ('php', 'PHP', 80), ('other', 'Other', 90)) as v(code, label, sort_order)
cross join list;

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('build_tool', 'Build tool', 'The tool that builds a component')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('maven', 'Maven', 10), ('gradle', 'Gradle', 20), ('npm', 'npm', 30), ('python', 'Python tools', 40),
             ('dotnet', '.NET', 50), ('go', 'Go', 60), ('docker', 'Docker', 70), ('other', 'Other', 90))
     as v(code, label, sort_order)
cross join list;

-- 4. Class and attributes --------------------------------------------------------------------------------------------

insert into ci_class (code, label, parent_id, is_abstract, description)
select 'component', 'Component', id, false,
       'A part of an application that one repository builds and that is deployed: a back end, a front end, a batch'
from ci_class where code = 'ci';

insert into attr_def (class_id, code, label, data_type, lookup_list_id, help_text)
select c.id, v.code, v.label, v.data_type, l.id, v.help_text
from (values
    ('component_kind', 'Kind', 'lookup', 'component_kind', null::text),
    ('language', 'Language', 'lookup', 'programming_language', 'The main language of the code'),
    ('build_tool', 'Build tool', 'lookup', 'build_tool', null::text),
    ('repository_path', 'Folder in the repository', 'string', null,
     'Only when the repository builds several components: the folder of this one, for example services/api')
) as v(code, label, data_type, list, help_text)
join ci_class c on c.code = 'component'
left join catalog.lookup_list l on l.code = v.list;

-- 5. Identifier kinds ------------------------------------------------------------------------------------------------

insert into identifier_kind (code, label, normalize, description, sort_order) values
    ('git_url', 'Git URL', 'git_url',
     'Address of the Git repository of a component, for example https://git.example/pay/payments-api.git', 130),
    ('maven_coordinates', 'Maven coordinates', 'exact',
     'Group and artifact of a Maven package, for example com.example.pay:payments-api', 140),
    ('npm_package', 'npm package', 'exact', 'Name of an npm package, for example @example/pay-ui', 150),
    ('image_repository', 'Image repository', 'lower',
     'Registry and repository of the container images of a component, without tag, for example '
     'registry.example/pay/payments-api', 160),
    ('sonar_project_key', 'Sonar project key', 'exact', 'Key of the project in SonarQube, for example PAY_API', 170),
    ('k8s_workload', 'Kubernetes workload', 'exact',
     'Cluster, namespace, kind and name of a workload, for example dc1/pay-prod/Deployment/payments-api', 180);

-- 6. Relationship type and rules -------------------------------------------------------------------------------------

-- instance_of: if the component is bad (its code, a library in it), its instances are impacted (to_source).
insert into rel_type (code, forward_label, reverse_label, is_containment, is_symmetric, impact_flows) values
    ('instance_of', 'is an instance of', 'has instance', false, false, 'to_source');

-- contains (application to component) carries no impact: the instances carry it (see the header).
insert into rel_rule (rel_type_id, source_class_id, target_class_id, max_targets, impact_flows)
select t.id, s.id, g.id, null, v.impact_flows
from (values
    ('contains', 'application', 'component', 'none'),
    ('instance_of', 'application_instance', 'component', null::text),
    ('instance_of', 'openshift_workload', 'component', null),
    ('depends_on', 'application', 'component', null),
    ('depends_on', 'component', 'component', null)
) as v(rel, source, target, impact_flows)
join rel_type t on t.code = v.rel
join ci_class s on s.code = v.source
join ci_class g on g.code = v.target;

alter table ci_class enable trigger ci_class_9_history;
alter table attr_def enable trigger attr_def_9_history;
alter table rel_type enable trigger rel_type_9_history;
alter table rel_rule enable trigger rel_rule_9_history;
