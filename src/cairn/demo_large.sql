-- A large fictional estate for query plan checks (docs/data-access.md rule 7): about 5,000 CIs and 13,000
-- relationships over 2 datacenters. Every name starts with `demo-big-`. Loaded on demand by
-- `python -m cairn.demo --large`, after the small demo estate. Not a migration: never part of production.
--
-- Set-based and deterministic: every CI and relationship comes from generate_series and modular arithmetic, no
-- random(). Only the ids (uuidv7) and timestamps differ between two loads. The triggers stay on, so every row is
-- validated against the metamodel and gets its history, as real data would. Safe to run again: a CI or a
-- relationship that exists is skipped.
--
-- The shape (n is the number in the name):
--   datacenter          2    demo-big-dc-1, demo-big-dc-2, each in a building of a site (ADR 0019)
--   site, building      2+2  demo-big-site-1 and 2, demo-big-bldg-1 and 2: datacenter d is in building d of site d
--   room                4    demo-big-room-1-1 to demo-big-room-2-2: 2 data halls in each datacenter
--   server            400    0001-0240 ESXi hosts (12 per VMware cluster), 0241-0340 database servers,
--                            0341-0400 Red Hat cluster nodes (2 per cluster, one in each datacenter); the ESXi
--                            hosts are located in their datacenter, the others in a room of it
--   vmware_cluster     20    HA on, except 10 and 20 (off) and 05 and 15 (not recorded)
--   redhat_cluster     30    for database instances in `cluster` mode
--   windows_cluster    10    2 Windows VMs each
--   openshift_workload 50    3 OpenShift node VMs each (VMs 2041-2100); workloads 10, 20, ... have 1 replica
--   virtual_machine  2100    on the ESXi hosts, round robin; every third one up to 2040 is Windows
--   database_instance 500    0001-0060 cluster, 0061-0260 none (single server), 0261-0400 active_passive over
--                            the 2 datacenters, 0401-0480 vm_restart, 0481-0500 HA mode not recorded
--   application       400    each with a prod instance; 0001-0400 a test one; 0001-0200 a dev one too
--   application_instance 1000 prod: active_active, vm_restart, container_replicas, cluster or none (app n mod 5);
--                            HA mode not recorded for apps 0050, 0100, ...; test and dev: none
--   business_service  100    each depends on 4 applications; 001-010 also depend on 2 other services; criticality
--                            critical, high, medium, low in turn (001 critical); applications 0005, 0010, ... high
--   software          400    each installed on (runs on) 8 hosts; prod instances depend on one of 001-040
--
-- Class packs (ADR 0026), each in its own block below:
--   container_platform  2    demo-big-ocpc-1 and 2, with the OpenShift node VMs as members
--   namespace          20    on the platforms; each OpenShift workload runs in one
--   container_image    40    each with a digest; each workload uses one
--   database_schema   100    on database instances 0001-0100; the prod instance of application n uses schema n
--   network devices     8    per datacenter 2 switches, a router and a firewall, in its first room, cabled together
--   subnet, ip_address 2+400 10.20.1.0/24 and 10.20.2.0/24, 200 addresses each, assigned to VMs 0001-0400
--   storage            54    per datacenter an array and a NAS; 40 volumes mounted by database servers, 10 shares
--   racks and power    18    a rack per room with a blade enclosure in units 10-19 and 2 PDUs; a UPS per datacenter
--   end-user devices   34    20 PCs, 10 phones, 4 printers of the business units; software 001 runs on every PC
--   ci_group            5    4 patch groups of 100 VMs each; a billing landscape with applications 0001-0010
--   software_licence    4    RHEL, Windows Server, Oracle Database and Microsoft 365 contracts and what they cover
--   component          40    an API and a UI of applications 0001-0020, each with a Git URL; the prod and test
--                            instances of the application are instances of both, OpenShift workload n of the API
--   api                20    the API of application n provides API n; its UI consumes it, and the API of
--                            application n+1 too (optional for an even n)
--
-- Product models (ADR 0021): every server has a hardware model, and every server and VM an operating system.
-- Identifiers (ADR 0024): every server has a serial number, every VM a host name and a MAC address.
--
-- Owners (ADR 0017): applications, their instances, database instances and business services belong to the four
-- business units of the small demo estate (number in the name mod 4); everything else is shared infrastructure of
-- Demo Infrastructure. So an application of one unit runs on hosts of the IT department, as in real life.
select cmdb.begin_change('demo-data', 'Load the large fictional demo estate', gen_random_uuid(), null);

insert into cmdb.ci (class_id, name, lifecycle, attrs, org_id, criticality, product_model_id, os_model_id)
with
datacenters as (
    select 'datacenter' as class_code, 'demo-big-dc-' || n as name, 'active' as lifecycle, '{}'::jsonb as attrs
    from generate_series(1, 2) as n),
-- the places around each datacenter (migration 0018): fictional towns, the user-assigned country code ZZ
locations as (
    select 'site', 'demo-big-site-' || n, 'active',
           jsonb_build_object('address', n || ' Demo Street', 'postal_code', '0000' || n,
                              'city', 'Demo Town ' || n, 'country', 'ZZ')
    from generate_series(1, 2) as n
    union all
    select 'building', 'demo-big-bldg-' || n, 'active', jsonb_build_object('address', n || ' Demo Street')
    from generate_series(1, 2) as n
    union all
    select 'room', 'demo-big-room-' || d || '-' || r, 'active', '{}'::jsonb
    from generate_series(1, 2) as d, generate_series(1, 2) as r),
servers as (
    select 'server', 'demo-big-srv-' || to_char(n, 'FM0000'),
           case when n % 50 = 0 then 'maintenance' else 'active' end,
           jsonb_build_object(
               'fqdn', 'demo-big-srv-' || to_char(n, 'FM0000') || '.demo.invalid', 'os_family', 'linux',
               'cpu_count', case when n <= 240 then 64 when n <= 340 then 32 else 16 end,
               'memory_mb', case when n <= 240 then 524288 when n <= 340 then 262144 else 131072 end)
    from generate_series(1, 400) as n),
vmware_clusters as (
    select 'vmware_cluster', 'demo-big-vmw-' || to_char(n, 'FM00'), 'active',
           case when n % 10 = 0 then '{"ha_enabled": false}'::jsonb
                when n % 10 = 5 then '{}'::jsonb
                else '{"ha_enabled": true}'::jsonb end
    from generate_series(1, 20) as n),
redhat_clusters as (
    select 'redhat_cluster', 'demo-big-rhc-' || to_char(n, 'FM00'), 'active', '{}'::jsonb
    from generate_series(1, 30) as n),
windows_clusters as (
    select 'windows_cluster', 'demo-big-wsc-' || to_char(n, 'FM00'), 'active', '{}'::jsonb
    from generate_series(1, 10) as n),
openshift_workloads as (
    select 'openshift_workload', 'demo-big-ocp-' || to_char(n, 'FM00'), 'active',
           jsonb_build_object('replicas', case when n % 10 = 0 then 1 else 2 + n % 3 end)
    from generate_series(1, 50) as n),
vms as (
    select 'virtual_machine', 'demo-big-vm-' || to_char(n, 'FM0000'), 'active',
           jsonb_build_object(
               'fqdn', 'demo-big-vm-' || to_char(n, 'FM0000') || '.demo.invalid',
               'os_family', case when n % 3 = 0 and n <= 2040 then 'windows' else 'linux' end,
               'cpu_count', 2 << (n % 3), 'memory_mb', 4096 << (n % 3))
    from generate_series(1, 2100) as n),
databases as (
    select 'database_instance', 'demo-big-db-' || to_char(n, 'FM0000'), 'active',
           jsonb_build_object(
               'engine', (array['PostgreSQL', 'Oracle', 'SQL Server', 'MariaDB'])[1 + n % 4],
               'version', (array['17', '19c', '2022', '11.4'])[1 + n % 4],
               'port', (array[5432, 1521, 1433, 3306])[1 + n % 4])
           || case when n <= 60 then '{"ha_mode": "cluster"}'::jsonb
                   when n <= 260 then '{"ha_mode": "none"}'::jsonb
                   when n <= 400 then '{"ha_mode": "active_passive"}'::jsonb
                   when n <= 480 then '{"ha_mode": "vm_restart"}'::jsonb
                   else '{}'::jsonb end
    from generate_series(1, 500) as n),
applications as (
    select 'application', 'demo-big-app-' || to_char(n, 'FM0000'), 'active', '{}'::jsonb
    from generate_series(1, 400) as n),
-- instance n: application ((n - 1) % 400) + 1; 1-400 prod, 401-800 test, 801-1000 dev
instances as (
    select 'application_instance',
           'demo-big-app-' || to_char((n - 1) % 400 + 1, 'FM0000') || '-' || (array['prod', 'test', 'dev'])[(n - 1) / 400 + 1],
           'active',
           jsonb_build_object('environment', (array['production', 'test', 'development'])[(n - 1) / 400 + 1])
           || case when n > 400 then '{"ha_mode": "none"}'::jsonb
                   when n % 50 = 0 then '{}'::jsonb
                   else jsonb_build_object('ha_mode', (array['active_active', 'vm_restart', 'container_replicas',
                                                             'cluster', 'none'])[n % 5 + 1]) end
    from generate_series(1, 1000) as n),
services as (
    select 'business_service', 'demo-big-svc-' || to_char(n, 'FM000'), 'active', '{}'::jsonb
    from generate_series(1, 100) as n),
software as (
    select 'software', 'demo-big-sw-' || to_char(n, 'FM000'), 'active',
           jsonb_build_object(
               'vendor', (array['Red Hat', 'Microsoft', 'Oracle', 'Apache', 'VMware', 'OpenSSL', 'Eclipse',
                                'Nginx'])[1 + n % 8],
               'version', (1 + n % 9) || '.' || (n % 13))
    from generate_series(1, 400) as n),
all_cis as (
    select * from datacenters
    union all select * from locations
    union all select * from servers
    union all select * from vmware_clusters
    union all select * from redhat_clusters
    union all select * from windows_clusters
    union all select * from openshift_workloads
    union all select * from vms
    union all select * from databases
    union all select * from applications
    union all select * from instances
    union all select * from services
    union all select * from software)
-- Business criticality (ADR 0018): every business service, from critical (001, 005, ...) to low; every fifth
-- application is high.
select k.id, a.name, a.lifecycle, a.attrs, o.id,
       case when a.class_code = 'business_service'
            then (array['critical', 'high', 'medium', 'low'])[1 + (substring(a.name from '\d+')::int - 1) % 4]
            when a.class_code = 'application' and substring(a.name from '\d+')::int % 5 = 0 then 'high' end,
       -- Product models (ADR 0021), those of the small demo estate: servers DS-640 (support ended), DS-740 (ends
       -- soon) and DS-840 in turn; ESXi hosts run Demo Hypervisor 7 (ended), the other servers and the Linux VMs
       -- Demo Linux 9, or 8 (ends soon) for every fourth one, the Windows VMs Demo Server OS 2016 (ends soon).
       (select m.id from catalog.product_model m where m.version = '' and a.class_code = 'server'
           and m.name = (array['DS-640', 'DS-740', 'DS-840'])[1 + substring(a.name from '\d+')::int % 3]),
       (select m.id from catalog.product_model m where m.name || ' ' || m.version = case
           when a.class_code = 'server' and substring(a.name from '\d+')::int <= 240 then 'Demo Hypervisor 7'
           when a.class_code in ('server', 'virtual_machine') and a.attrs ->> 'os_family' = 'windows'
               then 'Demo Server OS 2016'
           when a.class_code in ('server', 'virtual_machine') and substring(a.name from '\d+')::int % 4 = 0
               then 'Demo Linux 8'
           when a.class_code in ('server', 'virtual_machine') then 'Demo Linux 9' end)
from all_cis a
join cmdb.ci_class k on k.code = a.class_code
join party.party o on o.kind = 'organization' and o.external_id = case
    when a.class_code in ('application', 'application_instance', 'database_instance', 'business_service')
    then (array['demo-org-commerce', 'demo-org-energy', 'demo-org-finance', 'demo-org-health'])[
             1 + substring(a.name from '\d+')::int % 4]
    else 'demo-org-infra' end
where not exists (select 1 from cmdb.ci c where c.class_id = k.id and c.name = a.name and c.deleted_at is null);

-- Statistics for the 5,000 new rows: without them the relationship triggers below plan a scan of the whole ci table
-- for each new relationship, and the load takes 10 times longer.
analyze cmdb.ci;

-- Relationships, by name. Numbers follow the shape described at the top of this file.
insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)
with
-- each datacenter in a building of a site, and its 2 rooms in it
location_links as (
    select 'located_in' as rel, 'demo-big-bldg-' || n as source, 'demo-big-site-' || n as target
    from generate_series(1, 2) as n
    union all
    select 'located_in', 'demo-big-dc-' || n, 'demo-big-bldg-' || n from generate_series(1, 2) as n
    union all
    select 'located_in', 'demo-big-room-' || d || '-' || r, 'demo-big-dc-' || d
    from generate_series(1, 2) as d, generate_series(1, 2) as r),
-- an ESXi host is in VMware cluster ((n - 1) / 12) + 1; odd clusters are in dc-1, even ones in dc-2
esx_placement as (
    select n, (n - 1) / 12 + 1 as cluster, (n - 1) / 12 % 2 + 1 as dc from generate_series(1, 240) as n),
vm_placement as (
    select v.n, e.n as server, e.dc
    from generate_series(1, 2100) as v(n)
    join esx_placement e on e.n = (v.n - 1) % 240 + 1),
server_links as (
    select 'located_in' as rel, 'demo-big-srv-' || to_char(n, 'FM0000') as source, 'demo-big-dc-' || dc as target
    from esx_placement
    union all
    select 'member_of', 'demo-big-srv-' || to_char(n, 'FM0000'), 'demo-big-vmw-' || to_char(cluster, 'FM00')
    from esx_placement
    union all
    select 'located_in', 'demo-big-srv-' || to_char(n, 'FM0000'),
           'demo-big-room-' || (n % 2 + 1) || '-' || (n / 2 % 2 + 1)
    from generate_series(241, 400) as n
    union all
    select 'member_of', 'demo-big-srv-' || to_char(n, 'FM0000'), 'demo-big-rhc-' || to_char((n - 341) / 2 + 1, 'FM00')
    from generate_series(341, 400) as n),
vm_links as (
    select 'runs_on' as rel, 'demo-big-vm-' || to_char(n, 'FM0000') as source,
           'demo-big-srv-' || to_char(server, 'FM0000') as target
    from vm_placement
    union all
    select 'located_in', 'demo-big-vm-' || to_char(n, 'FM0000'), 'demo-big-dc-' || dc
    from vm_placement
    union all
    -- Windows cluster w: VMs 6w - 3 and 6w (both Windows)
    select 'member_of', 'demo-big-vm-' || to_char(6 * w - j, 'FM0000'), 'demo-big-wsc-' || to_char(w, 'FM00')
    from generate_series(1, 10) as w, (values (0), (3)) as p(j)
    union all
    -- OpenShift workload o: 3 of the 60 node VMs 2041-2100
    select 'member_of', 'demo-big-vm-' || to_char(2041 + ((o - 1) * 3 + j) % 60, 'FM0000'),
           'demo-big-ocp-' || to_char(o, 'FM00')
    from generate_series(1, 50) as o, generate_series(0, 2) as j),
database_links as (
    select 'runs_on' as rel, 'demo-big-db-' || to_char(n, 'FM0000') as source,
           case when n <= 60 then 'demo-big-rhc-' || to_char((n - 1) % 30 + 1, 'FM00')
                when n <= 260 then 'demo-big-srv-' || to_char(241 + (n - 61) % 100, 'FM0000')
                when n <= 400 then 'demo-big-srv-' || to_char(241 + (n - 261) % 100, 'FM0000')
                when n <= 480 then 'demo-big-vm-' || to_char(100 + (n - 401) * 10 + 1, 'FM0000')
                else 'demo-big-srv-' || to_char(241 + n % 100, 'FM0000') end as target
    from generate_series(1, 500) as n
    union all
    -- the passive node of an active_passive database, in the other datacenter
    select 'runs_on', 'demo-big-db-' || to_char(n, 'FM0000'), 'demo-big-srv-' || to_char(241 + (n - 261 + 51) % 100, 'FM0000')
    from generate_series(261, 400) as n),
-- prod instance of application a, by HA mode (a % 5): 0 active_active on 2 VMs in 2 datacenters, 1 vm_restart,
-- 2 container_replicas on an OpenShift workload, 3 cluster on a Windows cluster, 4 none on one VM
instance_links as (
    select 'runs_on' as rel, 'demo-big-app-' || to_char(a, 'FM0000') || '-prod' as source,
           case a % 5
               when 0 then 'demo-big-vm-' || to_char(a * 5 % 2040 + 1, 'FM0000')
               when 1 then 'demo-big-vm-' || to_char((a * 5 + 2) % 2040 + 1, 'FM0000')
               when 2 then 'demo-big-ocp-' || to_char((a - 1) / 5 % 50 + 1, 'FM00')
               when 3 then 'demo-big-wsc-' || to_char((a - 1) / 5 % 10 + 1, 'FM00')
               else 'demo-big-vm-' || to_char((a * 5 + 3) % 2040 + 1, 'FM0000') end as target
    from generate_series(1, 400) as a
    union all
    select 'runs_on', 'demo-big-app-' || to_char(a, 'FM0000') || '-prod',
           'demo-big-vm-' || to_char((a * 5 + 1020) % 2040 + 1, 'FM0000')
    from generate_series(5, 400, 5) as a
    union all
    select 'runs_on',
           'demo-big-app-' || to_char((n - 1) % 400 + 1, 'FM0000') || (array['-test', '-dev'])[(n - 1) / 400],
           'demo-big-vm-' || to_char(n * 7 % 2040 + 1, 'FM0000')
    from generate_series(401, 1000) as n
    union all
    select 'contains', 'demo-big-app-' || to_char((n - 1) % 400 + 1, 'FM0000'),
           'demo-big-app-' || to_char((n - 1) % 400 + 1, 'FM0000') || (array['-prod', '-test', '-dev'])[(n - 1) / 400 + 1]
    from generate_series(1, 1000) as n
    union all
    select 'depends_on',
           'demo-big-app-' || to_char((n - 1) % 400 + 1, 'FM0000') || (array['-prod', '-test', '-dev'])[(n - 1) / 400 + 1],
           'demo-big-db-' || to_char((n - 1) % 500 + 1, 'FM0000')
    from generate_series(1, 1000) as n
    union all
    -- every seventh prod instance calls the prod instance of the next application
    select 'depends_on', 'demo-big-app-' || to_char(a, 'FM0000') || '-prod',
           'demo-big-app-' || to_char(a % 400 + 1, 'FM0000') || '-prod'
    from generate_series(7, 400, 7) as a
    union all
    select 'depends_on', 'demo-big-app-' || to_char(a, 'FM0000') || '-prod', 'demo-big-sw-' || to_char(a % 40 + 1, 'FM000')
    from generate_series(1, 400) as a),
service_links as (
    select 'depends_on' as rel, 'demo-big-svc-' || to_char(s, 'FM000') as source,
           'demo-big-app-' || to_char((s - 1) * 4 + j, 'FM0000') as target
    from generate_series(1, 100) as s, generate_series(1, 4) as j
    union all
    select 'depends_on', 'demo-big-svc-' || to_char(s, 'FM000'), 'demo-big-svc-' || to_char(s + j, 'FM000')
    from generate_series(1, 10) as s, (values (10), (20)) as p(j)),
-- software k on 8 hosts out of 2,500: 1-400 are the servers, 401-2500 the VMs
software_links as (
    select 'runs_on' as rel, 'demo-big-sw-' || to_char(k, 'FM000') as source,
           case when h <= 400 then 'demo-big-srv-' || to_char(h, 'FM0000')
                else 'demo-big-vm-' || to_char(h - 400, 'FM0000') end as target
    from generate_series(1, 400) as k, generate_series(0, 7) as j,
         lateral (select (k * 37 + j * 311) % 2500 + 1 as h) as host),
all_links as (
    select * from location_links
    union all select * from server_links
    union all select * from vm_links
    union all select * from database_links
    union all select * from instance_links
    union all select * from service_links
    union all select * from software_links),
-- the CIs of this estate, by name (names are unique within `demo-big-`)
big as materialized (select id, name from cmdb.ci where name like 'demo-big-%' and deleted_at is null)
select t.id, s.id, g.id
from all_links l
join cmdb.rel_type t on t.code = l.rel
join big s on s.name = l.source
join big g on g.name = l.target
where not exists (
    select 1 from cmdb.ci_rel r
    where r.rel_type_id = t.id and r.source_ci_id = s.id and r.target_ci_id = g.id and r.deleted_at is null);

-- Identifiers (ADR 0024): a serial number for every server, a host name and a MAC address for every VM. VMs 0500,
-- 1000, 1500 and 2000 have the host name of the VM before them, so the duplicates report has pairs to show.
insert into cmdb.ci_identifier (ci_id, kind, value, source)
select c.id, v.kind, v.value, 'demo'
from (
    select 'demo-big-srv-' || to_char(n, 'FM0000') as name, 'serial_number' as kind,
           'DBSN' || to_char(n, 'FM000000') as value
    from generate_series(1, 400) as n
    union all
    select 'demo-big-vm-' || to_char(n, 'FM0000'), 'hostname',
           'demo-big-vm-' || to_char(case when n % 500 = 0 then n - 1 else n end, 'FM0000') || '.demo.example'
    from generate_series(1, 2100) as n
    union all
    select 'demo-big-vm-' || to_char(n, 'FM0000'), 'mac_address', '005056' || lpad(to_hex(n), 6, '0')
    from generate_series(1, 2100) as n) v
join cmdb.ci c on c.name = v.name and c.deleted_at is null
where not exists (select 1 from cmdb.ci_identifier i where i.ci_id = c.id and i.kind = v.kind);

-- Class pack: containers and images (migration 0024, ADR 0026). Platform p (1, 2) has the OpenShift node VMs of its
-- parity (2041-2100) as members; namespace n (01-20) runs on platform n mod 2 + 1; workload o runs in namespace
-- (o - 1) mod 20 + 1 and uses image (o - 1) mod 40 + 1 in its container `main`; every image has a digest.
insert into cmdb.ci (class_id, name, lifecycle, attrs, org_id)
select k.id, v.name, 'active', v.attrs, o.id
from (
    select 'container_platform' as class_code, 'demo-big-ocpc-' || n as name,
           jsonb_build_object('distribution', 'openshift', 'platform_version', '4.16',
                              'api_url', 'https://api.ocpc-' || n || '.demo.invalid:6443') as attrs
    from generate_series(1, 2) as n
    union all
    select 'namespace', 'demo-big-ns-' || to_char(n, 'FM00'), '{}'::jsonb from generate_series(1, 20) as n
    union all
    select 'container_image', 'demo-big-img-' || to_char(n, 'FM00'),
           jsonb_build_object('registry', 'registry.demo.invalid', 'repository', 'demo/app-' || to_char(n, 'FM00'),
                              'tag', '1.' || n % 7)
    from generate_series(1, 40) as n) v
join cmdb.ci_class k on k.code = v.class_code
join party.party o on o.kind = 'organization' and o.external_id = 'demo-org-infra'
where not exists (select 1 from cmdb.ci c where c.class_id = k.id and c.name = v.name and c.deleted_at is null);

insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id, attrs)
with
links as (
    select 'member_of' as rel, 'demo-big-vm-' || to_char(n, 'FM0000') as source, 'demo-big-ocpc-' || (n % 2 + 1) as target,
           '{}'::jsonb as attrs
    from generate_series(2041, 2100) as n
    union all
    select 'runs_on', 'demo-big-ns-' || to_char(n, 'FM00'), 'demo-big-ocpc-' || (n % 2 + 1), '{}'::jsonb
    from generate_series(1, 20) as n
    union all
    select 'runs_on', 'demo-big-ocp-' || to_char(o, 'FM00'), 'demo-big-ns-' || to_char((o - 1) % 20 + 1, 'FM00'),
           '{}'::jsonb
    from generate_series(1, 50) as o
    union all
    select 'uses_image', 'demo-big-ocp-' || to_char(o, 'FM00'), 'demo-big-img-' || to_char((o - 1) % 40 + 1, 'FM00'),
           '{"container": "main"}'::jsonb
    from generate_series(1, 50) as o),
big as materialized (select id, name from cmdb.ci where name like 'demo-big-%' and deleted_at is null)
select t.id, s.id, g.id, l.attrs
from links l
join cmdb.rel_type t on t.code = l.rel
join big s on s.name = l.source
join big g on g.name = l.target
where not exists (
    select 1 from cmdb.ci_rel r
    where r.rel_type_id = t.id and r.source_ci_id = s.id and r.target_ci_id = g.id and r.deleted_at is null);

insert into cmdb.ci_identifier (ci_id, kind, value, source)
select c.id, 'image_digest', 'sha256:' || encode(sha256(convert_to(c.name, 'UTF8')), 'hex'), 'demo'
from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id
where k.code = 'container_image' and c.name like 'demo-big-img-%' and c.deleted_at is null
  and not exists (select 1 from cmdb.ci_identifier i where i.ci_id = c.id and i.kind = 'image_digest');

-- Class pack: database schemas (migration 0025, ADR 0026). Schema n (0001-0100) runs on database instance n and
-- belongs to its owner; the prod instance of application n depends on it.
insert into cmdb.ci (class_id, name, lifecycle, attrs, org_id)
select k.id, 'demo-big-sch-' || to_char(n, 'FM0000'), 'active',
       jsonb_build_object('size_mb', n * 100, 'character_set', 'UTF8', 'schema_account', 'app_' || n), o.id
from generate_series(1, 100) as n
join cmdb.ci_class k on k.code = 'database_schema'
join party.party o on o.kind = 'organization'
 and o.external_id = (array['demo-org-commerce', 'demo-org-energy', 'demo-org-finance', 'demo-org-health'])[1 + n % 4]
where not exists (select 1 from cmdb.ci c where c.class_id = k.id and c.name = 'demo-big-sch-' || to_char(n, 'FM0000')
                  and c.deleted_at is null);

insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)
with
links as (
    select 'runs_on' as rel, 'demo-big-sch-' || to_char(n, 'FM0000') as source,
           'demo-big-db-' || to_char(n, 'FM0000') as target
    from generate_series(1, 100) as n
    union all
    select 'depends_on', 'demo-big-app-' || to_char(n, 'FM0000') || '-prod', 'demo-big-sch-' || to_char(n, 'FM0000')
    from generate_series(1, 100) as n),
big as materialized (select id, name from cmdb.ci where name like 'demo-big-%' and deleted_at is null)
select t.id, s.id, g.id
from links l
join cmdb.rel_type t on t.code = l.rel
join big s on s.name = l.source
join big g on g.name = l.target
where not exists (
    select 1 from cmdb.ci_rel r
    where r.rel_type_id = t.id and r.source_ci_id = s.id and r.target_ci_id = g.id and r.deleted_at is null);

-- Class pack: network (migration 0026, ADR 0026). In each datacenter d: 2 switches (demo-big-swi-d-1, -2), a router
-- and a firewall, in its first room, cabled together; subnet d (10.20.d.0/24) holds 200 addresses, .11 to .210,
-- assigned to the VMs 0001-0400 (VM n gets 10.20.(n - 1) / 200 + 1.(n - 1) mod 200 + 11).
insert into cmdb.ci (class_id, name, lifecycle, attrs, org_id)
select k.id, v.name, 'active', v.attrs, o.id
from (
    select 'network_switch' as class_code, 'demo-big-swi-' || d || '-' || j as name,
           jsonb_build_object('network_role', case j when 1 then 'core' else 'access' end, 'port_count', 48,
                              'management_ip', '10.0.' || d || '.' || j) as attrs
    from generate_series(1, 2) as d, generate_series(1, 2) as j
    union all
    select 'network_router', 'demo-big-rtr-' || d, jsonb_build_object('network_role', 'edge', 'management_ip', '10.0.' || d || '.10')
    from generate_series(1, 2) as d
    union all
    select 'network_firewall', 'demo-big-fw-' || d,
           jsonb_build_object('network_role', 'edge', 'management_ip', '10.0.' || d || '.20')
    from generate_series(1, 2) as d
    union all
    select 'subnet', 'demo-big-net-' || d,
           jsonb_build_object('network', '10.20.' || d || '.0/24', 'gateway', '10.20.' || d || '.1', 'vlan_id', 100 + d)
    from generate_series(1, 2) as d
    union all
    select 'ip_address', 'demo-big-ip-' || to_char(n, 'FM0000'),
           jsonb_build_object('address', '10.20.' || ((n - 1) / 200 + 1) || '.' || ((n - 1) % 200 + 11),
                              'dns_name', 'demo-big-vm-' || to_char(n, 'FM0000') || '.demo.invalid',
                              'allocation', 'static')
    from generate_series(1, 400) as n) v
join cmdb.ci_class k on k.code = v.class_code
join party.party o on o.kind = 'organization' and o.external_id = 'demo-org-infra'
where not exists (select 1 from cmdb.ci c where c.class_id = k.id and c.name = v.name and c.deleted_at is null);

insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id, attrs)
with
links as (
    select 'located_in' as rel, x.name as source, 'demo-big-room-' || x.d || '-1' as target, '{}'::jsonb as attrs
    from (select 'demo-big-swi-' || d || '-' || j as name, d from generate_series(1, 2) as d, generate_series(1, 2) as j
          union all select 'demo-big-rtr-' || d, d from generate_series(1, 2) as d
          union all select 'demo-big-fw-' || d, d from generate_series(1, 2) as d) x
    union all
    select 'cabled_to', 'demo-big-swi-' || d || '-2', 'demo-big-swi-' || d || '-1',
           '{"source_port": "Te1/0/1", "target_port": "Te1/0/48"}'::jsonb
    from generate_series(1, 2) as d
    union all
    select 'cabled_to', 'demo-big-swi-' || d || '-1', 'demo-big-fw-' || d,
           '{"source_port": "Te1/0/47", "target_port": "port1"}'::jsonb
    from generate_series(1, 2) as d
    union all
    select 'cabled_to', 'demo-big-fw-' || d, 'demo-big-rtr-' || d, '{"source_port": "port2", "target_port": "Gi0/0"}'::jsonb
    from generate_series(1, 2) as d
    union all
    select 'in_subnet', 'demo-big-ip-' || to_char(n, 'FM0000'), 'demo-big-net-' || ((n - 1) / 200 + 1), '{}'::jsonb
    from generate_series(1, 400) as n
    union all
    select 'assigned_to', 'demo-big-ip-' || to_char(n, 'FM0000'), 'demo-big-vm-' || to_char(n, 'FM0000'), '{}'::jsonb
    from generate_series(1, 400) as n),
big as materialized (select id, name from cmdb.ci where name like 'demo-big-%' and deleted_at is null)
select t.id, s.id, g.id, l.attrs
from links l
join cmdb.rel_type t on t.code = l.rel
join big s on s.name = l.source
join big g on g.name = l.target
where not exists (
    select 1 from cmdb.ci_rel r
    where r.rel_type_id = t.id and r.source_ci_id = s.id and r.target_ci_id = g.id and r.deleted_at is null);

-- Class pack: storage (migration 0027, ADR 0026). In each datacenter d: an array demo-big-san-d and a NAS
-- demo-big-nas-d in its second room. Volume n (01-40) is on array n mod 2 + 1 and mounted on /data by database server
-- 240 + n; share n (01-10) is on NAS n mod 2 + 1 and mounted read-only by VM n.
insert into cmdb.ci (class_id, name, lifecycle, attrs, org_id)
select k.id, v.name, 'active', v.attrs, o.id
from (
    select 'storage_array' as class_code, 'demo-big-san-' || d as name,
           jsonb_build_object('capacity_tb', 500, 'firmware_version', '6.1') as attrs
    from generate_series(1, 2) as d
    union all
    select 'nas', 'demo-big-nas-' || d, jsonb_build_object('capacity_tb', 200) from generate_series(1, 2) as d
    union all
    select 'logical_volume', 'demo-big-lun-' || to_char(n, 'FM00'),
           jsonb_build_object('size_gb', 512, 'raid_level', 'raid6', 'lun_id', n::text)
    from generate_series(1, 40) as n
    union all
    select 'file_share', 'demo-big-share-' || to_char(n, 'FM00'),
           jsonb_build_object('share_path', '/export/share' || n, 'share_protocol', 'nfs', 'size_gb', 100)
    from generate_series(1, 10) as n) v
join cmdb.ci_class k on k.code = v.class_code
join party.party o on o.kind = 'organization' and o.external_id = 'demo-org-infra'
where not exists (select 1 from cmdb.ci c where c.class_id = k.id and c.name = v.name and c.deleted_at is null);

insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id, attrs)
with
links as (
    select 'located_in' as rel, x.name || d as source, 'demo-big-room-' || d || '-2' as target, '{}'::jsonb as attrs
    from generate_series(1, 2) as d, (values ('demo-big-san-'), ('demo-big-nas-')) as x(name)
    union all
    select 'contains', 'demo-big-san-' || (n % 2 + 1), 'demo-big-lun-' || to_char(n, 'FM00'), '{}'::jsonb
    from generate_series(1, 40) as n
    union all
    select 'contains', 'demo-big-nas-' || (n % 2 + 1), 'demo-big-share-' || to_char(n, 'FM00'), '{}'::jsonb
    from generate_series(1, 10) as n
    union all
    select 'mounts', 'demo-big-srv-' || to_char(240 + n, 'FM0000'), 'demo-big-lun-' || to_char(n, 'FM00'),
           '{"mount_point": "/data", "access": "read-write"}'::jsonb
    from generate_series(1, 40) as n
    union all
    select 'mounts', 'demo-big-vm-' || to_char(n, 'FM0000'), 'demo-big-share-' || to_char(n, 'FM00'),
           '{"mount_point": "/mnt/share", "access": "read-only"}'::jsonb
    from generate_series(1, 10) as n),
big as materialized (select id, name from cmdb.ci where name like 'demo-big-%' and deleted_at is null)
select t.id, s.id, g.id, l.attrs
from links l
join cmdb.rel_type t on t.code = l.rel
join big s on s.name = l.source
join big g on g.name = l.target
where not exists (
    select 1 from cmdb.ci_rel r
    where r.rel_type_id = t.id and r.source_ci_id = s.id and r.target_ci_id = g.id and r.deleted_at is null);

insert into cmdb.ci_identifier (ci_id, kind, value, source)
select c.id, 'wwn', '60:05:08:b4:00:10:6b:' || lpad(to_hex(substring(c.name from '\d+$')::int), 2, '0'), 'demo'
from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id
where k.code = 'logical_volume' and c.name like 'demo-big-lun-%' and c.deleted_at is null
  and not exists (select 1 from cmdb.ci_identifier i where i.ci_id = c.id and i.kind = 'wwn');

-- Class pack: racks and power (migration 0028, ADR 0026). Each room d-r has a 42-unit rack demo-big-rack-d-r with
-- a blade enclosure demo-big-encl-d-r in units 10 to 19 and two PDUs (-1, -2; numbers, so that the duplicates report
-- does not see two alike names) on its sides; the PDUs of datacenter d
-- are powered by the UPS demo-big-ups-d, and each enclosure by its two PDUs.
insert into cmdb.ci (class_id, name, lifecycle, attrs, org_id)
select k.id, v.name, 'active', v.attrs, o.id
from (
    select 'rack' as class_code, 'demo-big-rack-' || d || '-' || r as name, '{"height_u": 42}'::jsonb as attrs
    from generate_series(1, 2) as d, generate_series(1, 2) as r
    union all
    select 'enclosure', 'demo-big-encl-' || d || '-' || r, '{"slot_count": 16}'::jsonb
    from generate_series(1, 2) as d, generate_series(1, 2) as r
    union all
    select 'pdu', 'demo-big-pdu-' || d || '-' || r || '-' || p, '{"outlet_count": 24}'::jsonb
    from generate_series(1, 2) as d, generate_series(1, 2) as r, (values ('1'), ('2')) as x(p)
    union all
    select 'power_source', 'demo-big-ups-' || d, '{"source_kind": "ups", "capacity_kva": 400}'::jsonb
    from generate_series(1, 2) as d) v
join cmdb.ci_class k on k.code = v.class_code
join party.party o on o.kind = 'organization' and o.external_id = 'demo-org-infra'
where not exists (select 1 from cmdb.ci c where c.class_id = k.id and c.name = v.name and c.deleted_at is null);

insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id, attrs)
with
links as (
    select 'located_in' as rel, 'demo-big-rack-' || d || '-' || r as source, 'demo-big-room-' || d || '-' || r as target,
           '{}'::jsonb as attrs
    from generate_series(1, 2) as d, generate_series(1, 2) as r
    union all
    select 'located_in', 'demo-big-encl-' || d || '-' || r, 'demo-big-rack-' || d || '-' || r,
           '{"position_u": 10, "height_units": 10}'::jsonb
    from generate_series(1, 2) as d, generate_series(1, 2) as r
    union all
    select 'located_in', 'demo-big-pdu-' || d || '-' || r || '-' || p, 'demo-big-rack-' || d || '-' || r, '{}'::jsonb
    from generate_series(1, 2) as d, generate_series(1, 2) as r, (values ('1'), ('2')) as x(p)
    union all
    select 'powered_by', 'demo-big-pdu-' || d || '-' || r || '-' || p, 'demo-big-ups-' || d, '{}'::jsonb
    from generate_series(1, 2) as d, generate_series(1, 2) as r, (values ('1'), ('2')) as x(p)
    union all
    select 'powered_by', 'demo-big-encl-' || d || '-' || r, 'demo-big-pdu-' || d || '-' || r || '-' || p,
           '{"outlet": "A1"}'::jsonb
    from generate_series(1, 2) as d, generate_series(1, 2) as r, (values ('1'), ('2')) as x(p)),
big as materialized (select id, name from cmdb.ci where name like 'demo-big-%' and deleted_at is null)
select t.id, s.id, g.id, l.attrs
from links l
join cmdb.rel_type t on t.code = l.rel
join big s on s.name = l.source
join big g on g.name = l.target
where not exists (
    select 1 from cmdb.ci_rel r
    where r.rel_type_id = t.id and r.source_ci_id = s.id and r.target_ci_id = g.id and r.deleted_at is null);

-- Class pack: end-user devices (migration 0029, ADR 0026). 20 PCs (laptops, every fifth a desktop) with a serial
-- number, 10 phones with an IMEI, 4 printers; they belong to the business units in turn (number mod 4). Software 001
-- runs on every PC. No contact is added: the demo people stay as they are.
insert into cmdb.ci (class_id, name, lifecycle, attrs, org_id)
select k.id, v.name, 'active', v.attrs, o.id
from (
    select 'pc' as class_code, 'demo-big-pc-' || to_char(n, 'FM00') as name, n,
           jsonb_build_object('form_factor', case when n % 5 = 0 then 'desktop' else 'laptop' end,
                              'purchase_date', '2025-01-' || to_char(n, 'FM00')) as attrs
    from generate_series(1, 20) as n
    union all
    select 'mobile_phone', 'demo-big-phone-' || to_char(n, 'FM00'), n,
           jsonb_build_object('phone_number', '+33 6 00 00 00 ' || to_char(n, 'FM00'))
    from generate_series(1, 10) as n
    union all
    select 'peripheral', 'demo-big-prn-' || n, n, '{"peripheral_kind": "printer"}'::jsonb
    from generate_series(1, 4) as n) v
join cmdb.ci_class k on k.code = v.class_code
join party.party o on o.kind = 'organization'
 and o.external_id = (array['demo-org-commerce', 'demo-org-energy', 'demo-org-finance', 'demo-org-health'])[1 + v.n % 4]
where not exists (select 1 from cmdb.ci c where c.class_id = k.id and c.name = v.name and c.deleted_at is null);

insert into cmdb.ci_identifier (ci_id, kind, value, source)
select c.id, v.kind, v.value, 'demo'
from (
    select 'demo-big-pc-' || to_char(n, 'FM00') as name, 'serial_number' as kind, 'DBPC' || to_char(n, 'FM000000') as value
    from generate_series(1, 20) as n
    union all
    select 'demo-big-phone-' || to_char(n, 'FM00'), 'imei', '35000000000' || to_char(n, 'FM0000')
    from generate_series(1, 10) as n) v
join cmdb.ci c on c.name = v.name and c.deleted_at is null
where not exists (select 1 from cmdb.ci_identifier i where i.ci_id = c.id and i.kind = v.kind);

insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)
select t.id, s.id, g.id
from generate_series(1, 20) as n
join cmdb.rel_type t on t.code = 'runs_on'
join cmdb.ci s on s.name = 'demo-big-sw-001' and s.deleted_at is null
join cmdb.ci g on g.name = 'demo-big-pc-' || to_char(n, 'FM00') and g.deleted_at is null
where not exists (
    select 1 from cmdb.ci_rel r
    where r.rel_type_id = t.id and r.source_ci_id = s.id and r.target_ci_id = g.id and r.deleted_at is null);

-- Class pack: CI groups (migration 0030, ADR 0026). Patch groups demo-big-patch-1 to -4: VM n (0001-0400) is in
-- group n mod 4 + 1, 100 VMs each. The landscape demo-big-landscape-billing holds applications 0001-0010 and
-- service 001.
insert into cmdb.ci (class_id, name, lifecycle, attrs)
select k.id, v.name, 'active', v.attrs
from (
    select 'demo-big-patch-' || n as name,
           jsonb_build_object('group_kind', 'patch_group', 'purpose', 'VMs patched in wave ' || n) as attrs
    from generate_series(1, 4) as n
    union all
    select 'demo-big-landscape-billing',
           '{"group_kind": "application_landscape", "purpose": "The billing applications and their service"}'::jsonb) v
join cmdb.ci_class k on k.code = 'ci_group'
where not exists (select 1 from cmdb.ci c where c.class_id = k.id and c.name = v.name and c.deleted_at is null);

insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)
select t.id, s.id, g.id
from (
    select 'demo-big-vm-' || to_char(n, 'FM0000') as source, 'demo-big-patch-' || (n % 4 + 1) as target
    from generate_series(1, 400) as n
    union all
    select 'demo-big-app-' || to_char(n, 'FM0000'), 'demo-big-landscape-billing'
    from generate_series(1, 10) as n
    union all
    select 'demo-big-svc-001', 'demo-big-landscape-billing') v
join cmdb.rel_type t on t.code = 'in_group'
join cmdb.ci s on s.name = v.source and s.deleted_at is null
join cmdb.ci g on g.name = v.target and g.deleted_at is null
where not exists (
    select 1 from cmdb.ci_rel r
    where r.rel_type_id = t.id and r.source_ci_id = s.id and r.target_ci_id = g.id and r.deleted_at is null);

-- Class pack: software licences (migration 0052, ADR 0048). Four contracts of Demo Infrastructure: RHEL for the
-- servers 0001-0400, Windows Server for the VMs 0001-0700, Oracle Database for the database instances 0001-0060 and
-- Microsoft 365 for the 20 PCs.
insert into cmdb.ci (class_id, name, lifecycle, attrs)
select k.id, v.name, 'active', v.attrs::jsonb
from (values
    ('demo-big-lic-rhel', '{"publisher": "Red Hat", "licence_kind": "subscription", "licence_metric": "server",
      "licence_quantity": 450, "licence_start": "2026-01-01", "licence_end": "2028-12-31", "contract_ref": "RH-0001"}'),
    ('demo-big-lic-windows', '{"publisher": "Microsoft", "licence_kind": "enterprise_agreement",
      "licence_metric": "core", "licence_quantity": 5600, "licence_start": "2025-07-01", "licence_end": "2028-06-30",
      "contract_ref": "EA-0002"}'),
    ('demo-big-lic-oracle', '{"publisher": "Oracle", "licence_kind": "perpetual", "licence_metric": "socket",
      "licence_quantity": 120, "licence_start": "2019-03-01", "contract_ref": "OR-0003"}'),
    ('demo-big-lic-office', '{"publisher": "Microsoft", "licence_kind": "subscription",
      "licence_metric": "named_user", "licence_quantity": 25, "licence_start": "2026-01-01",
      "licence_end": "2026-12-31", "contract_ref": "EA-0004"}')) as v(name, attrs)
join cmdb.ci_class k on k.code = 'software_licence'
where not exists (select 1 from cmdb.ci c where c.class_id = k.id and c.name = v.name and c.deleted_at is null);

insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)
select t.id, s.id, g.id
from (
    select 'demo-big-lic-rhel' as source, 'demo-big-srv-' || to_char(n, 'FM0000') as target
    from generate_series(1, 400) as n
    union all
    select 'demo-big-lic-windows', 'demo-big-vm-' || to_char(n, 'FM0000') from generate_series(1, 700) as n
    union all
    select 'demo-big-lic-oracle', 'demo-big-db-' || to_char(n, 'FM0000') from generate_series(1, 60) as n
    union all
    select 'demo-big-lic-office', 'demo-big-pc-' || to_char(n, 'FM00') from generate_series(1, 20) as n) v
join cmdb.rel_type t on t.code = 'licensed_for'
join cmdb.ci s on s.name = v.source and s.deleted_at is null
join cmdb.ci g on g.name = v.target and g.deleted_at is null
where not exists (
    select 1 from cmdb.ci_rel r
    where r.rel_type_id = t.id and r.source_ci_id = s.id and r.target_ci_id = g.id and r.deleted_at is null);

-- Components (migration 0053, ADR 0049). Applications 0001-0020 each have an API (Java, Maven) and a UI (TypeScript,
-- npm), built by Demo Infrastructure; each has a Git URL, the API its Maven coordinates, the UI its npm package. The
-- prod and test instances of the application are instances of both; OpenShift workload n (01-20) runs the API of
-- application n.
insert into cmdb.ci (class_id, name, lifecycle, attrs, org_id)
select k.id, v.name, 'active', v.attrs, o.id
from (
    select 'demo-big-comp-' || to_char(n, 'FM0000') || '-' || p.part as name,
           case p.part when 'api' then '{"component_kind": "backend", "language": "java", "build_tool": "maven"}'
                else '{"component_kind": "frontend", "language": "typescript", "build_tool": "npm"}' end::jsonb
               as attrs
    from generate_series(1, 20) as n, (values ('api'), ('ui')) as p(part)) v
join cmdb.ci_class k on k.code = 'component'
join party.party o on o.kind = 'organization' and o.external_id = 'demo-org-infra'
where not exists (select 1 from cmdb.ci c where c.class_id = k.id and c.name = v.name and c.deleted_at is null);

insert into cmdb.ci_identifier (ci_id, kind, value, source)
select c.id, v.kind, v.value, 'demo'
from cmdb.ci c
join cmdb.ci_class k on k.id = c.class_id and k.code = 'component'
cross join lateral (
    select 'git_url' as kind, 'https://git.demo.invalid/apps/' || substr(c.name, 10) || '.git' as value
    union all
    select case when c.name like '%-api' then 'maven_coordinates' else 'npm_package' end,
           case when c.name like '%-api' then 'invalid.demo.apps:' || substr(c.name, 10)
                else '@demo/' || substr(c.name, 10) end) v
where c.name like 'demo-big-comp-%' and c.deleted_at is null
  and not exists (select 1 from cmdb.ci_identifier i where i.ci_id = c.id and i.kind = v.kind);

insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)
select t.id, s.id, g.id
from (
    select 'contains' as rel, 'demo-big-app-' || to_char(n, 'FM0000') as source,
           'demo-big-comp-' || to_char(n, 'FM0000') || '-' || p.part as target
    from generate_series(1, 20) as n, (values ('api'), ('ui')) as p(part)
    union all
    select 'instance_of', 'demo-big-app-' || to_char(n, 'FM0000') || '-' || e.env,
           'demo-big-comp-' || to_char(n, 'FM0000') || '-' || p.part
    from generate_series(1, 20) as n, (values ('api'), ('ui')) as p(part), (values ('prod'), ('test')) as e(env)
    union all
    select 'instance_of', 'demo-big-ocp-' || to_char(n, 'FM00'), 'demo-big-comp-' || to_char(n, 'FM0000') || '-api'
    from generate_series(1, 20) as n) v
join cmdb.rel_type t on t.code = v.rel
join cmdb.ci s on s.name = v.source and s.deleted_at is null
join cmdb.ci g on g.name = v.target and g.deleted_at is null
where not exists (
    select 1 from cmdb.ci_rel r
    where r.rel_type_id = t.id and r.source_ci_id = s.id and r.target_ci_id = g.id and r.deleted_at is null);

-- APIs (migration 0055, ADR 0051). API n (0001-0020), REST version 1 with its code, built by Demo Infrastructure, is
-- provided by the API component of application n and consumed by its UI component (blocking) and by the API
-- component of application n+1 (degraded for an odd n, optional for an even n).
insert into cmdb.ci (class_id, name, lifecycle, attrs, org_id)
select k.id, 'demo-big-api-' || to_char(n, 'FM0000'), 'active',
       jsonb_build_object('style', 'rest', 'version_major', 1, 'base_path', '/app-' || to_char(n, 'FM0000') || '/v1'),
       o.id
from generate_series(1, 20) as n
join cmdb.ci_class k on k.code = 'api'
join party.party o on o.kind = 'organization' and o.external_id = 'demo-org-infra'
where not exists (select 1 from cmdb.ci c
                  where c.class_id = k.id and c.name = 'demo-big-api-' || to_char(n, 'FM0000') and c.deleted_at is null);

insert into cmdb.ci_identifier (ci_id, kind, value, source)
select c.id, 'api_id', 'app-' || substr(c.name, 14), 'demo'
from cmdb.ci c
join cmdb.ci_class k on k.id = c.class_id and k.code = 'api'
where c.name like 'demo-big-api-%' and c.deleted_at is null
  and not exists (select 1 from cmdb.ci_identifier i where i.ci_id = c.id and i.kind = 'api_id');

insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id, attrs)
select t.id, s.id, g.id, v.attrs
from (
    select 'provides' as rel, 'demo-big-comp-' || to_char(n, 'FM0000') || '-api' as source,
           'demo-big-api-' || to_char(n, 'FM0000') as target, '{}'::jsonb as attrs
    from generate_series(1, 20) as n
    union all
    select 'consumes', 'demo-big-comp-' || to_char(n, 'FM0000') || '-ui', 'demo-big-api-' || to_char(n, 'FM0000'),
           '{"criticality": "blocking", "protocol": "https"}'
    from generate_series(1, 20) as n
    union all
    select 'consumes', 'demo-big-comp-' || to_char(n + 1, 'FM0000') || '-api', 'demo-big-api-' || to_char(n, 'FM0000'),
           jsonb_build_object('criticality', case when n % 2 = 0 then 'optional' else 'degraded' end,
                              'protocol', 'https', 'auth', 'mtls')
    from generate_series(1, 19) as n) v
join cmdb.rel_type t on t.code = v.rel
join cmdb.ci s on s.name = v.source and s.deleted_at is null
join cmdb.ci g on g.name = v.target and g.deleted_at is null
where not exists (
    select 1 from cmdb.ci_rel r
    where r.rel_type_id = t.id and r.source_ci_id = s.id and r.target_ci_id = g.id and r.deleted_at is null);

-- Fresh statistics, so a plan check right after the load sees the real table sizes.
analyze cmdb.ci_identifier;
analyze cmdb.ci_rel;
analyze cmdb.ci_history;
analyze cmdb.ci_rel_history;
