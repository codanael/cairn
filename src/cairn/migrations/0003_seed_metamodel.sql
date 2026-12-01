-- Base metamodel: classes, attributes, lifecycle states, relationship types and rules.
-- It is data: more classes are inserts, not migrations.
set local search_path = cmdb, public;

insert into lifecycle_state (code, label, is_operational, sort_order) values
    ('planned', 'Planned', false, 10),
    ('ordered', 'Ordered', false, 20),
    ('in_stock', 'In stock', false, 30),
    ('active', 'Active', true, 40),
    ('maintenance', 'Maintenance', true, 50),
    ('retired', 'Retired', false, 60),
    ('disposed', 'Disposed', false, 70);

insert into ci_class (code, label, is_abstract, description) values
    ('ci', 'Configuration item', true, 'Root of every class');

insert into ci_class (code, label, parent_id, is_abstract, description)
select v.code, v.label, p.id, v.is_abstract, v.description
from (values
    ('host', 'Host', 'ci', true, 'Something that runs workloads: a server or a virtual machine'),
    ('database_instance', 'Database instance', 'ci', false, 'A running database engine'),
    ('application', 'Application', 'ci', false, 'An application as the business knows it'),
    ('application_instance', 'Application instance', 'ci', false, 'An application deployed in one environment'),
    ('business_service', 'Business service', 'ci', false, 'A service delivered to the business'),
    ('software', 'Software', 'ci', false, 'A software product, installed or not')
) as v(code, label, parent, is_abstract, description)
join ci_class p on p.code = v.parent;

insert into ci_class (code, label, parent_id, is_abstract, description)
select v.code, v.label, p.id, false, v.description
from (values
    ('server', 'Server', 'host', 'Physical server'),
    ('virtual_machine', 'Virtual machine', 'host', 'Virtual machine on a hypervisor')
) as v(code, label, parent, description)
join ci_class p on p.code = v.parent;

insert into attr_def (class_id, code, label, data_type, enum_values, is_indexed)
select c.id, v.code, v.label, v.data_type, v.enum_values, v.is_indexed
from (values
    ('host', 'fqdn', 'FQDN', 'string', null::text[], true),
    ('host', 'os_family', 'OS family', 'enum', array['linux', 'windows', 'unix', 'other'], true),
    ('host', 'cpu_count', 'CPU count', 'int', null, false),
    ('host', 'memory_mb', 'Memory (MB)', 'int', null, false),
    ('database_instance', 'engine', 'Engine', 'string', null, false),
    ('database_instance', 'version', 'Version', 'string', null, false),
    ('database_instance', 'port', 'Port', 'int', null, false),
    ('application_instance', 'environment', 'Environment', 'string', null, false),
    ('software', 'vendor', 'Vendor', 'string', null, false),
    ('software', 'version', 'Version', 'string', null, false)
) as v(class_code, code, label, data_type, enum_values, is_indexed)
join ci_class c on c.code = v.class_code;

insert into rel_type (code, forward_label, reverse_label, is_containment, is_symmetric, impact_flows) values
    ('runs_on', 'runs on', 'hosts', false, false, 'to_source'),
    ('depends_on', 'depends on', 'is used by', false, false, 'to_source'),
    ('contains', 'contains', 'is contained in', true, false, 'to_target'),
    ('connected_to', 'is connected to', 'is connected to', false, true, 'both');

insert into rel_rule (rel_type_id, source_class_id, target_class_id, max_targets)
select t.id, s.id, g.id, v.max_targets
from (values
    ('runs_on', 'virtual_machine', 'server', 1),
    ('runs_on', 'application_instance', 'host', 1),
    ('runs_on', 'database_instance', 'host', 1),
    ('runs_on', 'software', 'host', null),
    ('depends_on', 'application', 'database_instance', null),
    ('depends_on', 'application', 'application', null),
    ('depends_on', 'application_instance', 'database_instance', null),
    ('depends_on', 'application_instance', 'application_instance', null),
    ('depends_on', 'application_instance', 'software', null),
    ('depends_on', 'business_service', 'application', null),
    ('depends_on', 'business_service', 'application_instance', null),
    ('depends_on', 'business_service', 'business_service', null),
    ('contains', 'application', 'application_instance', null),
    ('contains', 'business_service', 'business_service', null),
    ('connected_to', 'host', 'host', null),
    ('connected_to', 'application_instance', 'application_instance', null)
) as v(rel, source, target, max_targets)
join rel_type t on t.code = v.rel
join ci_class s on s.code = v.source
join ci_class g on g.code = v.target;
