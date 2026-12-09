-- Class pack: containers and images (roadmap 3.5, ADR 0026, section "Containers and images").
--
-- Data only (docs/data-model.md principle 1): classes, attributes, a lookup list, an identifier kind, a relationship
-- type with one attribute, relationship rules and a product model rule. No table, no function.
--
-- - `container_platform`: an OpenShift or Kubernetes cluster. Its nodes are members of it (`member_of`; if a node
--   fails, the platform is degraded while another node works). It is not under `cluster`: that subtree holds what
--   instances run on for the HA evaluation (migration 0005), and here workloads run in namespaces instead.
-- - `namespace`: a namespace (an OpenShift project) that runs on one platform. An OpenShift workload (migration 0005)
--   runs in one namespace. Impact: platform -> namespace -> workload -> the instances that run on the workload.
-- - `container_image`: an image in a registry. Its digest is an identifier (kind `image_digest`, lower case). No
--   uniqueness rule is seeded (ADR 0026); the suggested one is global, on `container_image`. A workload or an
--   instance `uses_image` an image, with the name of the container as an attribute of the relationship. Impact flows
--   from the image to who uses it: a bad image (a CVE) reaches the workloads, then the applications and the business
--   services.
--
-- The seed is written without metamodel history, as in migration 0023: it comes with Cairn, the metamodel version of
-- a new database stays 0 and `cmdb.metamodel_builtin` treats the new classes and types as built-in. A lookup list
-- `container_distribution` that an administrator made already is used as it is. A class or a relationship type with
-- one of the new codes stops the migration with a plain message.
--
-- Undo: delete the items of the new classes, then the rules, the relationship attribute, the type `uses_image`, the
-- product model rule, the attributes and the classes, the identifier kind `image_digest` (after
-- its identifiers) and the list `container_distribution` (unless an administrator made it before).
set local search_path = cmdb, public;

-- 1. The codes must be free ------------------------------------------------------------------------------------------

do $$
declare
    found text;
begin
    select string_agg(code, ', ' order by code) into found
    from cmdb.ci_class where code in ('container_platform', 'namespace', 'container_image');
    if found is not null then
        raise exception 'class(es) % exist already (cmdb.ci_class), maybe made by an administrator; this migration adds '
                        'classes with these codes. Delete them (possible while they have no items), then run the '
                        'migration again', found;
    end if;
    select string_agg(code, ', ' order by code) into found from cmdb.rel_type where code in ('uses_image');
    if found is not null then
        raise exception 'relationship type(s) % exist already (cmdb.rel_type); this migration adds a type with this '
                        'code. Delete its rules and relationships and the type, then run the migration again', found;
    end if;
    if exists (select 1 from cmdb.identifier_kind where code = 'image_digest') then
        raise exception 'the identifier kind image_digest exists already (cmdb.identifier_kind); this migration adds '
                        'it. Delete it (after its identifiers), then run the migration again';
    end if;
end $$;

alter table ci_class disable trigger ci_class_9_history;
alter table attr_def disable trigger attr_def_9_history;
alter table rel_type disable trigger rel_type_9_history;
alter table rel_rule disable trigger rel_rule_9_history;
alter table rel_attr_def disable trigger rel_attr_def_9_history;

-- 2. Lookup list ------------------------------------------------------------------------------------------------------

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('container_distribution', 'Container distribution', 'Distributions of container platforms')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('openshift', 'OpenShift', 10), ('okd', 'OKD', 20), ('kubernetes', 'Kubernetes', 30),
             ('other', 'Other', 90)) as v(code, label, sort_order)
cross join list;

-- 3. Classes and attributes -------------------------------------------------------------------------------------------

insert into ci_class (code, label, parent_id, is_abstract, description)
select v.code, v.label, p.id, false, v.description
from (values
    ('container_platform', 'Container platform', 'ci',
     'An OpenShift or Kubernetes cluster: its nodes are members of it'),
    ('namespace', 'Namespace', 'ci', 'A namespace (an OpenShift project) of a container platform'),
    ('container_image', 'Container image', 'ci', 'A container image in a registry, known by its digest')
) as v(code, label, parent, description)
join ci_class p on p.code = v.parent;

insert into attr_def (class_id, code, label, data_type, lookup_list_id, help_text)
select c.id, v.code, v.label, v.data_type, l.id, v.help_text
from (values
    ('container_platform', 'distribution', 'Distribution', 'lookup', 'container_distribution', null::text),
    ('container_platform', 'platform_version', 'Version', 'string', null, 'For example 4.16'),
    ('container_platform', 'api_url', 'API address', 'url', null, 'For example https://api.ocp1.example:6443'),
    ('container_platform', 'console_url', 'Console address', 'url', null, null),
    ('container_image', 'registry', 'Registry', 'string', null, 'For example registry.example.local'),
    ('container_image', 'repository', 'Repository', 'string', null, 'For example billing/api'),
    ('container_image', 'tag', 'Tag', 'string', null, 'For example 2.4.1')
) as v(class_code, code, label, data_type, list, help_text)
join ci_class c on c.code = v.class_code
left join catalog.lookup_list l on l.code = v.list;

-- 4. Identifier kind ------------------------------------------------------------------------------------------------

insert into identifier_kind (code, label, normalize, description, sort_order) values
    ('image_digest', 'Image digest', 'lower', 'Digest of a container image, for example sha256:9f86d08...', 80);

-- 5. Relationship type and rules -------------------------------------------------------------------------------------

-- uses_image: if the image is bad, who uses it is impacted (to_source, as depends_on).
insert into rel_type (code, forward_label, reverse_label, is_containment, is_symmetric, impact_flows) values
    ('uses_image', 'uses image', 'is used by', false, false, 'to_source');

insert into rel_attr_def (rel_type_id, code, label, data_type, help_text)
select t.id, 'container', 'Container', 'string', 'The name of the container that runs the image, for example api'
from rel_type t where t.code = 'uses_image';

insert into rel_rule (rel_type_id, source_class_id, target_class_id, max_targets)
select t.id, s.id, g.id, v.max_targets
from (values
    ('member_of', 'host', 'container_platform', null::int),
    ('runs_on', 'namespace', 'container_platform', 1),
    ('runs_on', 'openshift_workload', 'namespace', 1),
    ('uses_image', 'openshift_workload', 'container_image', null),
    ('uses_image', 'application_instance', 'container_image', null)
) as v(rel, source, target, max_targets)
join rel_type t on t.code = v.rel
join ci_class s on s.code = v.source
join ci_class g on g.code = v.target;

-- 6. Product models --------------------------------------------------------------------------------------------------

-- An image is built from a software product (ADR 0021), so its end of support can be known.
insert into catalog.class_model_rule (class_id, field, kind)
select id, 'product_model', 'software' from ci_class where code = 'container_image';

alter table ci_class enable trigger ci_class_9_history;
alter table attr_def enable trigger attr_def_9_history;
alter table rel_type enable trigger rel_type_9_history;
alter table rel_rule enable trigger rel_rule_9_history;
alter table rel_attr_def enable trigger rel_attr_def_9_history;
