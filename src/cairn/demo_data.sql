-- A small fictional estate for demos: 2 datacenters, a VMware cluster, servers, VMs, databases, applications and
-- business services. Every name starts with `demo-`. Safe to run again: a CI or relationship that exists is skipped.
-- Run by `python -m cairn.demo` after the migrations. Not a migration: it is optional and never part of production.
select cmdb.begin_change('demo-data', 'Load the fictional demo estate', gen_random_uuid(), null);

-- Organizations, teams and people (module `party`). The names are made up; emails end with `.invalid`. Every
-- external id starts with `demo-`. Parents are inserted before their children, one level per statement.
-- Tenancy (ADR 0017): Demo IT is the IT department that runs the shared infrastructure for four business units
-- (Demo Commerce, Demo Energy, Demo Finance and Demo Health). The organizations come first: every CI has an owner.
insert into party.party (kind, name, external_id)
select 'organization', 'Demo Group', 'demo-org-group'
where not exists (select 1 from party.party where kind = 'organization' and external_id = 'demo-org-group');

insert into party.party (kind, name, parent_id, external_id)
select 'organization', v.name, p.id, v.ext
from (values
    ('Demo IT', 'demo-org-it', 'demo-org-group'),
    ('Demo Finance', 'demo-org-finance', 'demo-org-group'),
    ('Demo Commerce', 'demo-org-commerce', 'demo-org-group'),
    ('Demo Health', 'demo-org-health', 'demo-org-group'),
    ('Demo Energy', 'demo-org-energy', 'demo-org-group')
) as v(name, ext, parent)
join party.party p on p.kind = 'organization' and p.external_id = v.parent
where not exists (select 1 from party.party x where x.kind = 'organization' and x.external_id = v.ext);

insert into party.party (kind, name, parent_id, external_id)
select 'organization', v.name, p.id, v.ext
from (values
    ('Demo Infrastructure', 'demo-org-infra', 'demo-org-it'),
    ('Demo Applications', 'demo-org-apps', 'demo-org-it')
) as v(name, ext, parent)
join party.party p on p.kind = 'organization' and p.external_id = v.parent
where not exists (select 1 from party.party x where x.kind = 'organization' and x.external_id = v.ext);

insert into party.party (kind, name, parent_id, external_id)
select 'team', v.name, p.id, v.ext
from (values
    ('Demo Linux team', 'demo-team-linux', 'demo-org-infra'),
    ('Demo Database team', 'demo-team-db', 'demo-org-infra'),
    ('Demo Billing team', 'demo-team-billing', 'demo-org-apps'),
    ('Demo Portal team', 'demo-team-portal', 'demo-org-apps')
) as v(name, ext, parent)
join party.party p on p.kind = 'organization' and p.external_id = v.parent
where not exists (select 1 from party.party x where x.kind = 'team' and x.external_id = v.ext);

-- People, then their managers (a manager must exist first).
insert into party.party (kind, name, email, username, parent_id, external_id)
select 'person', v.name, v.username || '@demo.invalid', v.username, p.id, 'demo-person-' || v.username
from (values
    ('Ada Sample', 'ada.sample', 'demo-org-it'),
    ('Ben Example', 'ben.example', 'demo-org-infra'),
    ('Cleo Placeholder', 'cleo.placeholder', 'demo-org-apps'),
    ('Dan Testcase', 'dan.testcase', 'demo-org-infra'),
    ('Eve Fictional', 'eve.fictional', 'demo-org-infra'),
    ('Finn Mockup', 'finn.mockup', 'demo-org-apps'),
    ('Gus Dummy', 'gus.dummy', 'demo-org-finance')
) as v(name, username, org)
join party.party p on p.kind = 'organization' and p.external_id = v.org
where not exists (
    select 1 from party.party x where x.kind = 'person' and x.external_id = 'demo-person-' || v.username);

update party.party p set manager_id = b.id
from (values
    ('ben.example', 'ada.sample'),
    ('cleo.placeholder', 'ada.sample'),
    ('dan.testcase', 'ben.example'),
    ('eve.fictional', 'ben.example'),
    ('finn.mockup', 'cleo.placeholder')
) as v(username, boss)
join party.party b on b.kind = 'person' and b.external_id = 'demo-person-' || v.boss
where p.kind = 'person' and p.external_id = 'demo-person-' || v.username and p.manager_id is null;

insert into party.team_member (team_id, person_id, role)
select t.id, p.id, v.role
from (values
    ('demo-team-linux', 'ben.example', 'lead'),
    ('demo-team-linux', 'dan.testcase', 'member'),
    ('demo-team-db', 'eve.fictional', 'lead'),
    ('demo-team-db', 'dan.testcase', 'member'),
    ('demo-team-billing', 'cleo.placeholder', 'lead'),
    ('demo-team-billing', 'finn.mockup', 'member'),
    ('demo-team-portal', 'finn.mockup', 'lead')
) as v(team, username, role)
join party.party t on t.kind = 'team' and t.external_id = v.team
join party.party p on p.kind = 'person' and p.external_id = 'demo-person-' || v.username
where not exists (select 1 from party.team_member m where m.team_id = t.id and m.person_id = p.id);

-- Demo IT is the default owner of new CIs, and every tenant may read its CIs (shared infrastructure).
update party.party set shared_read = true
where kind = 'organization' and external_id in ('demo-org-it', 'demo-org-infra') and not shared_read;
insert into party.setting (default_organization_id)
select id from party.party where kind = 'organization' and external_id = 'demo-org-it'
on conflict do nothing;

-- Product models (ADR 0021): fictional manufacturers and models. The end-of-support dates follow the day of the load,
-- so the demo always has a model whose support has ended, one that ends soon and one that is supported.
insert into catalog.manufacturer (name, notes) values
    ('Demo Hardware', 'Fictional manufacturer of the demo data'),
    ('Demo Software', 'Fictional publisher of the demo data')
on conflict do nothing;
insert into catalog.product_model (manufacturer_id, name, version, kind, end_of_sale, end_of_support,
                                end_of_extended_support)
select f.id, v.name, v.version, v.kind, current_date + v.sale, current_date + v.support, current_date + v.extended
from (values
    ('Demo Hardware', 'DS-640', '', 'hardware', -900, -400, 300),
    ('Demo Hardware', 'DS-740', '', 'hardware', -200, 90, 800),
    ('Demo Hardware', 'DS-840', '', 'hardware', 600, 1500, 2200),
    ('Demo Software', 'Demo Hypervisor', '7', 'os', -700, -400, null),
    ('Demo Software', 'Demo Linux', '8', 'os', -300, 90, 1000),
    ('Demo Software', 'Demo Linux', '9', 'os', 500, 1500, 2500),
    ('Demo Software', 'Demo Server OS', '2016', 'os', -500, 60, 800)
) as v(manufacturer, name, version, kind, sale, support, extended)
join catalog.manufacturer f on f.name = v.manufacturer
on conflict do nothing;

-- The owners: the datacenters, the cluster and the hosts are shared infrastructure of Demo Infrastructure (in Demo
-- IT); each business unit owns its applications, services, databases and VMs.
-- Business criticality (ADR 0018) on the business services and the applications.
-- The hosts point to their hardware and operating system models.
insert into cmdb.ci (class_id, name, lifecycle, attrs, org_id, product_model_id, os_model_id, criticality)
select k.id, v.name, 'active', v.attrs::jsonb, o.id,
       (select m.id from catalog.product_model m where m.version = '' and m.name = case
            when v.name like 'demo-esx-%' then 'DS-740' when v.name like 'demo-srv-db-%' then 'DS-640' end),
       (select m.id from catalog.product_model m where m.name || ' ' || m.version = case
            when v.name like 'demo-esx-%' then 'Demo Hypervisor 7'
            when v.name like 'demo-srv-db-%' or v.name like 'demo-vm-portal-%' then 'Demo Linux 9'
            when v.name like 'demo-vm-billing-%' then 'Demo Linux 8'
            when v.name like 'demo-vm-crm-%' then 'Demo Server OS 2016' end),
       case v.name
    when 'demo-svc-invoicing' then 'critical'
    when 'demo-svc-customer-portal' then 'high'
    when 'demo-app-billing' then 'high'
    when 'demo-app-portal' then 'medium'
    when 'demo-app-crm' then 'medium' end
from (values
    ('datacenter', 'demo-dc-north', '{"city": "North Demo City", "country": "ZZ"}'),
    ('datacenter', 'demo-dc-south', '{"city": "South Demo City", "country": "ZZ"}'),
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
join party.party o on o.kind = 'organization' and o.external_id = case
    when v.name ~ 'billing|invoicing' then 'demo-org-finance'
    when v.name ~ 'portal' then 'demo-org-commerce'
    when v.name ~ 'crm' then 'demo-org-health'
    else 'demo-org-infra' end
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

-- Contacts (roadmap 2.3): owners of the applications, and support teams. The Linux and Database teams are in Demo
-- Infrastructure, which every unit may read (shared_read), so they can support the items of every unit.
insert into party.ci_contact (ci_id, party_id, role)
select c.id, p.id, v.role
from (values
    ('demo-app-billing', 'demo-person-cleo.placeholder', 'owner'),
    ('demo-app-billing', 'demo-team-billing', 'support_team'),
    ('demo-app-portal', 'demo-person-finn.mockup', 'owner'),
    ('demo-app-portal', 'demo-team-portal', 'support_team'),
    ('demo-svc-invoicing', 'demo-person-gus.dummy', 'business_owner'),
    ('demo-db-billing', 'demo-team-db', 'support_team'),
    ('demo-db-portal', 'demo-team-db', 'support_team'),
    ('demo-esx-01', 'demo-team-linux', 'support_team'),
    ('demo-esx-02', 'demo-team-linux', 'support_team')
) as v(ci, party, role)
join cmdb.ci c on c.name = v.ci and c.deleted_at is null
join party.party p on p.external_id = v.party
where not exists (
    select 1 from party.ci_contact k
    where k.ci_id = c.id and k.party_id = p.id and k.role = v.role and k.deleted_at is null);
