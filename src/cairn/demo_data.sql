-- A small fictional estate for demos: 2 datacenters, a VMware cluster, servers, VMs, databases, applications and
-- business services. Every name starts with `demo-`. Safe to run again: a CI or relationship that exists is skipped.
-- Run by `python -m cairn.demo` after the migrations. Not a migration: it is optional and never part of production.
select cmdb.begin_change('demo-data', 'Load the fictional demo estate', gen_random_uuid(), null);

insert into cmdb.ci (class_id, name, lifecycle, attrs)
select k.id, v.name, 'active', v.attrs::jsonb
from (values
    ('datacenter', 'demo-dc-north', '{}'),
    ('datacenter', 'demo-dc-south', '{}'),
    ('vmware_cluster', 'demo-cluster-vmware-01', '{"ha_enabled": true}'),
    ('server', 'demo-esx-01', '{"fqdn": "demo-esx-01.demo.invalid", "os_family": "linux", "cpu_count": 64, "memory_mb": 524288}'),
    ('server', 'demo-esx-02', '{"fqdn": "demo-esx-02.demo.invalid", "os_family": "linux", "cpu_count": 64, "memory_mb": 524288}'),
    ('server', 'demo-esx-03', '{"fqdn": "demo-esx-03.demo.invalid", "os_family": "linux", "cpu_count": 64, "memory_mb": 524288}'),
    ('server', 'demo-esx-04', '{"fqdn": "demo-esx-04.demo.invalid", "os_family": "linux", "cpu_count": 64, "memory_mb": 524288}'),
    ('server', 'demo-srv-db-01', '{"fqdn": "demo-srv-db-01.demo.invalid", "os_family": "linux", "cpu_count": 32, "memory_mb": 262144}'),
    ('server', 'demo-srv-db-02', '{"fqdn": "demo-srv-db-02.demo.invalid", "os_family": "linux", "cpu_count": 32, "memory_mb": 262144}'),
    ('virtual_machine', 'demo-vm-billing-01', '{"fqdn": "demo-vm-billing-01.demo.invalid", "os_family": "linux", "cpu_count": 4, "memory_mb": 16384}'),
    ('virtual_machine', 'demo-vm-billing-02', '{"fqdn": "demo-vm-billing-02.demo.invalid", "os_family": "linux", "cpu_count": 4, "memory_mb": 16384}'),
    ('virtual_machine', 'demo-vm-portal-01', '{"fqdn": "demo-vm-portal-01.demo.invalid", "os_family": "linux", "cpu_count": 2, "memory_mb": 8192}'),
    ('virtual_machine', 'demo-vm-portal-02', '{"fqdn": "demo-vm-portal-02.demo.invalid", "os_family": "linux", "cpu_count": 2, "memory_mb": 8192}'),
    ('virtual_machine', 'demo-vm-crm-01', '{"fqdn": "demo-vm-crm-01.demo.invalid", "os_family": "windows", "cpu_count": 4, "memory_mb": 16384}'),
    ('virtual_machine', 'demo-vm-crm-02', '{"fqdn": "demo-vm-crm-02.demo.invalid", "os_family": "windows", "cpu_count": 4, "memory_mb": 16384}'),
    ('database_instance', 'demo-db-billing', '{"engine": "PostgreSQL", "version": "18", "port": 5432, "ha_mode": "none"}'),
    ('database_instance', 'demo-db-portal', '{"engine": "PostgreSQL", "version": "18", "port": 5432, "ha_mode": "none"}'),
    ('database_instance', 'demo-db-crm', '{"engine": "PostgreSQL", "version": "17", "port": 5432, "ha_mode": "none"}'),
    ('application', 'demo-app-billing', '{}'),
    ('application', 'demo-app-portal', '{}'),
    ('application', 'demo-app-crm', '{}'),
    ('application_instance', 'demo-app-billing-prod', '{"environment": "production", "ha_mode": "active_active"}'),
    ('application_instance', 'demo-app-billing-test', '{"environment": "test", "ha_mode": "none"}'),
    ('application_instance', 'demo-app-portal-prod', '{"environment": "production", "ha_mode": "active_active"}'),
    ('application_instance', 'demo-app-crm-prod', '{"environment": "production", "ha_mode": "active_passive"}'),
    ('business_service', 'demo-svc-invoicing', '{}'),
    ('business_service', 'demo-svc-customer-portal', '{}')
) as v(class_code, name, attrs)
join cmdb.ci_class k on k.code = v.class_code
where not exists (select 1 from cmdb.ci c where c.class_id = k.id and c.name = v.name and c.deleted_at is null);

insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)
select t.id, s.id, g.id
from (values
    ('located_in', 'demo-esx-01', 'demo-dc-north'),
    ('located_in', 'demo-esx-02', 'demo-dc-north'),
    ('located_in', 'demo-esx-03', 'demo-dc-south'),
    ('located_in', 'demo-esx-04', 'demo-dc-south'),
    ('located_in', 'demo-srv-db-01', 'demo-dc-north'),
    ('located_in', 'demo-srv-db-02', 'demo-dc-south'),
    ('member_of', 'demo-esx-01', 'demo-cluster-vmware-01'),
    ('member_of', 'demo-esx-02', 'demo-cluster-vmware-01'),
    ('member_of', 'demo-esx-03', 'demo-cluster-vmware-01'),
    ('member_of', 'demo-esx-04', 'demo-cluster-vmware-01'),
    ('runs_on', 'demo-vm-billing-01', 'demo-esx-01'),
    ('runs_on', 'demo-vm-billing-02', 'demo-esx-03'),
    ('runs_on', 'demo-vm-portal-01', 'demo-esx-02'),
    ('runs_on', 'demo-vm-portal-02', 'demo-esx-04'),
    ('runs_on', 'demo-vm-crm-01', 'demo-esx-01'),
    ('runs_on', 'demo-vm-crm-02', 'demo-esx-03'),
    ('runs_on', 'demo-db-billing', 'demo-srv-db-01'),
    ('runs_on', 'demo-db-portal', 'demo-srv-db-01'),
    ('runs_on', 'demo-db-crm', 'demo-srv-db-02'),
    ('contains', 'demo-app-billing', 'demo-app-billing-prod'),
    ('contains', 'demo-app-billing', 'demo-app-billing-test'),
    ('contains', 'demo-app-portal', 'demo-app-portal-prod'),
    ('contains', 'demo-app-crm', 'demo-app-crm-prod'),
    ('runs_on', 'demo-app-billing-prod', 'demo-vm-billing-01'),
    ('runs_on', 'demo-app-billing-prod', 'demo-vm-billing-02'),
    ('runs_on', 'demo-app-billing-test', 'demo-vm-crm-01'),
    ('runs_on', 'demo-app-portal-prod', 'demo-vm-portal-01'),
    ('runs_on', 'demo-app-portal-prod', 'demo-vm-portal-02'),
    ('runs_on', 'demo-app-crm-prod', 'demo-vm-crm-01'),
    ('runs_on', 'demo-app-crm-prod', 'demo-vm-crm-02'),
    ('depends_on', 'demo-app-billing-prod', 'demo-db-billing'),
    ('depends_on', 'demo-app-portal-prod', 'demo-db-portal'),
    ('depends_on', 'demo-app-crm-prod', 'demo-db-crm'),
    ('depends_on', 'demo-app-portal-prod', 'demo-app-billing-prod'),
    ('depends_on', 'demo-svc-invoicing', 'demo-app-billing'),
    ('depends_on', 'demo-svc-customer-portal', 'demo-app-portal'),
    ('depends_on', 'demo-svc-customer-portal', 'demo-app-crm')
) as v(rel, source, target)
join cmdb.rel_type t on t.code = v.rel
join cmdb.ci s on s.name = v.source and s.deleted_at is null
join cmdb.ci g on g.name = v.target and g.deleted_at is null
where not exists (
    select 1 from cmdb.ci_rel r
    where r.rel_type_id = t.id and r.source_ci_id = s.id and r.target_ci_id = g.id and r.deleted_at is null);
