-- A fictional estate at the goal size (docs/sizing.md): 50,000 CIs by default and about 7 relationships per CI.
-- Every name starts with `demo-big-`, like the large estate, so the tools that pick names (scripts/load_test.py)
-- work on both. Load one of the two, not both. Loaded on demand by `python -m cairn.demo --scale`, after the small
-- demo estate. Not a migration: never part of production.
--
-- The sizes are parameters, set by cairn.demo before this file runs (`select set_config('demo.scale_items', ...)`):
--   demo.scale_items   total number of CIs, about (default 50000)
--   demo.scale_apps    number of applications (default 6% of the items); each has a prod and a test instance, and
--                      every second one a dev instance
-- The other classes follow the items: ESXi hosts 6%, database servers 2%, VMware clusters 1 per 12 hosts, database
-- instances 10%, business services 2%, software 6%; the virtual machines are what is left (about half).
--
-- Set-based and deterministic: no random(), every row comes from generate_series and modular arithmetic. Only the
-- ids (uuidv7) and timestamps differ between two loads. The triggers stay on, so every row is validated against the
-- metamodel and gets its history. Safe to run again: a CI that exists is skipped.
--
-- Owners (ADR 0017): the 4 business units of the small demo estate each have 10 team organizations under them
-- (`demo-org-team-01` ...). Application n belongs to team n mod 40; its instances, and the database instances and
-- business services of the same number, too. Applications 1 to 5 belong to `demo-org-team-po`, a small team of one
-- product owner (`demo-person-po`, the Keycloak subject `demo-sub-po`): the case of a person who sees few items.
-- Everything else is shared infrastructure of Demo Infrastructure. Owner contacts are 200 invented people.
select cmdb.begin_change('demo-data', 'Load the fictional demo estate at the goal size', gen_random_uuid(), null);

create temp table scale_p on commit drop as
with x as (select current_setting('demo.scale_items')::int as items, current_setting('demo.scale_apps')::int as apps),
y as (
    select items, apps, greatest(2, items / 12500) as dcs, items * 6 / 100 as esx, items * 2 / 100 as dbsrv,
           apps * 5 / 2 as inst, items / 10 as dbi, items * 2 / 100 as svc, items * 6 / 100 as sw
    from x)
select y.*, esx / 12 as vmw, esx + dbsrv as srv,
       greatest(1000, items - (dcs * 6 + esx + dbsrv + esx / 12 + dbi + apps + inst + svc + sw)) as vm
from y;

-- The people and the team organizations.
insert into party.party (kind, name, parent_id, external_id)
select 'organization', 'Demo Team ' || to_char(t, 'FM00'), u.id, 'demo-org-team-' || to_char(t, 'FM00')
from generate_series(1, 40) t
join party.party u on u.kind = 'organization'
    and u.external_id = (array['demo-org-commerce', 'demo-org-energy', 'demo-org-finance', 'demo-org-health'])[1 + t % 4]
where not exists (select 1 from party.party x where x.kind = 'organization'
                  and x.external_id = 'demo-org-team-' || to_char(t, 'FM00'));
insert into party.party (kind, name, parent_id, external_id)
select 'organization', 'Demo Product Team', u.id, 'demo-org-team-po'
from party.party u
where u.kind = 'organization' and u.external_id = 'demo-org-commerce'
  and not exists (select 1 from party.party x where x.kind = 'organization' and x.external_id = 'demo-org-team-po');

insert into party.party (kind, name, email, username, parent_id, external_id)
select 'person', f.name || ' ' || s.name, 'demo.person' || n || '@demo.invalid', 'demo.person' || n, t.id,
       'demo-person-' || n
from generate_series(1, 200) n
join (select row_number() over () - 1 as i, name from unnest(array['Alex', 'Bea', 'Chen', 'Dara', 'Eli', 'Fay', 'Gita',
        'Hugo', 'Ines', 'Jon', 'Kai', 'Lena', 'Milo', 'Nora', 'Omar', 'Pia', 'Quin', 'Rae', 'Sam', 'Tara']) as name) f
    on f.i = n % 20
join (select row_number() over () - 1 as i, name from unnest(array['Almond', 'Birch', 'Cedar', 'Dune', 'Elm', 'Fjord',
        'Grove', 'Heath', 'Ivy', 'Juniper']) as name) s on s.i = n / 20 % 10
join party.party t on t.kind = 'organization' and t.external_id = 'demo-org-team-' || to_char(1 + n % 40, 'FM00')
where not exists (select 1 from party.party x where x.kind = 'person' and x.external_id = 'demo-person-' || n);
insert into party.party (kind, name, email, username, parent_id, external_id, keycloak_subject)
select 'person', 'Pat Owner', 'demo.po@demo.invalid', 'demo.po', t.id, 'demo-person-po', 'demo-sub-po'
from party.party t
where t.kind = 'organization' and t.external_id = 'demo-org-team-po'
  and not exists (select 1 from party.party x where x.kind = 'person' and x.external_id = 'demo-person-po');

-- Every CI: (kind, n, name). `kind` is the class and the role in the shape below.
create temp table scale_ci (kind text not null, n int not null, class_code text not null, name text not null,
                            lifecycle text not null, attrs jsonb not null, id uuid, primary key (kind, n))
on commit drop;
insert into scale_ci (kind, n, class_code, name, lifecycle, attrs)
with p as (select * from scale_p),
words as (
    select array['billing', 'ledger', 'payroll', 'portal', 'catalog', 'orders', 'checkout', 'inventory', 'shipping',
                 'support', 'reports', 'identity', 'gateway', 'search', 'pricing', 'metering', 'grid', 'dispatch',
                 'claims', 'patients', 'scheduling', 'risk', 'treasury', 'archive'] as app,
           array['online-ordering', 'invoicing', 'payments', 'customer-care', 'fleet-planning', 'energy-trading',
                 'claims-handling', 'patient-booking', 'payroll-run', 'procurement', 'reporting', 'e-mail',
                 'document-archive', 'asset-tracking', 'billing-run', 'help-desk'] as svc,
           array['Nginx', 'OpenSSL', 'Apache HTTP Server', 'Eclipse Jetty', 'Redis', 'Red Hat JBoss', 'Tomcat',
                 'HAProxy'] as sw)
select kind, n, class_code, name,
       -- life cycle: a few items in maintenance, planned or retired, as in a real estate
       case when n % 97 = 0 then 'maintenance' when n % 211 = 0 then 'planned'
            when n % 389 = 0 and kind in ('vm', 'srv') then 'retired' else 'active' end, attrs
from (
    select 'dc' as kind, n, 'datacenter' as class_code, 'demo-big-dc-' || n as name, '{}'::jsonb as attrs
    from p, generate_series(1, p.dcs) n
    union all
    select 'site', n, 'site', 'demo-big-site-' || n,
           jsonb_build_object('address', n || ' Demo Street', 'postal_code', '0000' || n,
                              'city', 'Demo Town ' || n, 'country', 'ZZ')
    from p, generate_series(1, p.dcs) n
    union all
    select 'bldg', n, 'building', 'demo-big-bldg-' || n, jsonb_build_object('address', n || ' Demo Street')
    from p, generate_series(1, p.dcs) n
    union all
    select 'room', n, 'room', 'demo-big-room-' || ((n - 1) / 2 + 1) || '-' || ((n - 1) % 2 + 1), '{}'::jsonb
    from p, generate_series(1, p.dcs * 2) n
    union all
    select 'srv', n, 'server', 'demo-big-srv-' || to_char(n, 'FM0000'),
           jsonb_build_object('fqdn', 'demo-big-srv-' || to_char(n, 'FM0000') || '.demo.invalid', 'os_family', 'linux',
                              'cpu_count', case when n <= p.esx then 64 else 32 end,
                              'memory_mb', case when n <= p.esx then 524288 else 262144 end)
    from p, generate_series(1, p.srv) n
    union all
    select 'vmw', n, 'vmware_cluster', 'demo-big-vmw-' || to_char(n, 'FM000'),
           case when n % 10 = 0 then '{"ha_enabled": false}'::jsonb when n % 10 = 5 then '{}'::jsonb
                else '{"ha_enabled": true}'::jsonb end
    from p, generate_series(1, p.vmw) n
    union all
    select 'vm', n, 'virtual_machine', 'demo-big-vm-' || to_char(n, 'FM00000'),
           jsonb_build_object('fqdn', 'demo-big-vm-' || to_char(n, 'FM00000') || '.demo.invalid',
                              'os_family', case when n % 3 = 0 then 'windows' else 'linux' end,
                              'cpu_count', 2 << (n % 3), 'memory_mb', 4096 << (n % 3))
    from p, generate_series(1, p.vm) n
    union all
    select 'db', n, 'database_instance', 'demo-big-db-' || to_char(n, 'FM0000'),
           jsonb_build_object('engine', (array['PostgreSQL', 'Oracle', 'SQL Server', 'MariaDB'])[1 + n % 4],
                              'version', (array['17', '19c', '2022', '11.4'])[1 + n % 4],
                              'port', (array[5432, 1521, 1433, 3306])[1 + n % 4])
           || case n % 10 when 0 then '{}'::jsonb when 1 then '{"ha_mode": "cluster"}'::jsonb
                   when 2 then '{"ha_mode": "active_passive"}'::jsonb when 3 then '{"ha_mode": "vm_restart"}'::jsonb
                   else '{"ha_mode": "none"}'::jsonb end
    from p, generate_series(1, p.dbi) n
    union all
    select 'app', n, 'application', 'demo-big-app-' || to_char(n, 'FM0000') || '-' || w.app[1 + n % 24], '{}'::jsonb
    from p, words w, generate_series(1, p.apps) n
    -- instance i: application ((i - 1) % apps) + 1; the first `apps` are prod, then test, then dev
    union all
    select 'inst', i, 'application_instance',
           'demo-big-app-' || to_char((i - 1) % p.apps + 1, 'FM0000') || '-' || w.app[1 + ((i - 1) % p.apps + 1) % 24]
           || '-' || (array['prod', 'test', 'dev'])[(i - 1) / p.apps + 1],
           jsonb_build_object('environment', (array['production', 'test', 'development'])[(i - 1) / p.apps + 1])
           || case when i > p.apps then '{"ha_mode": "none"}'::jsonb when i % 50 = 0 then '{}'::jsonb
                   else jsonb_build_object('ha_mode', (array['active_active', 'vm_restart', 'container_replicas',
                                                             'cluster', 'none'])[i % 5 + 1]) end
    from p, words w, generate_series(1, p.inst) i
    union all
    select 'svc', n, 'business_service', 'demo-big-svc-' || to_char(n, 'FM0000') || '-' || w.svc[1 + n % 16], '{}'::jsonb
    from p, words w, generate_series(1, p.svc) n
    union all
    select 'sw', n, 'software', 'demo-big-sw-' || to_char(n, 'FM0000'),
           jsonb_build_object('vendor', (array['Red Hat', 'Microsoft', 'Oracle', 'Apache', 'VMware', 'OpenSSL',
                                               'Eclipse', 'Nginx'])[1 + n % 8], 'version', (1 + n % 9) || '.' || (n % 13))
    from p, words w, generate_series(1, p.sw) n) a;

insert into cmdb.ci (class_id, name, lifecycle, attrs, org_id, criticality, product_model_id, os_model_id)
select k.id, a.name, a.lifecycle, a.attrs, o.id,
       case when a.kind = 'svc' then (array['critical', 'high', 'medium', 'low'])[1 + (a.n - 1) % 4]
            when a.kind = 'app' and a.n % 5 = 0 then 'high' end,
       (select m.id from catalog.product_model m where m.version = '' and a.kind = 'srv'
           and m.name = (array['DS-640', 'DS-740', 'DS-840'])[1 + a.n % 3]),
       (select m.id from catalog.product_model m where m.name || ' ' || m.version = case
           when a.kind = 'srv' and a.n <= (select esx from scale_p) then 'Demo Hypervisor 7'
           when a.kind in ('srv', 'vm') and a.attrs ->> 'os_family' = 'windows' then 'Demo Server OS 2016'
           when a.kind in ('srv', 'vm') and a.n % 4 = 0 then 'Demo Linux 8'
           when a.kind in ('srv', 'vm') then 'Demo Linux 9' end)
from scale_ci a
join cmdb.ci_class k on k.code = a.class_code
join party.party o on o.kind = 'organization' and o.external_id = case
    when a.kind in ('app', 'inst') and ((a.n - 1) % (select apps from scale_p) + 1) <= 5 then 'demo-org-team-po'
    when a.kind in ('app', 'inst') then 'demo-org-team-' || to_char(1 + ((a.n - 1) % (select apps from scale_p) + 1) % 40, 'FM00')
    when a.kind in ('db', 'svc') then 'demo-org-team-' || to_char(1 + a.n % 40, 'FM00')
    else 'demo-org-infra' end
where not exists (select 1 from cmdb.ci c where c.class_id = k.id and c.name = a.name and c.deleted_at is null);

-- Statistics for the new rows: without them the relationship triggers plan a scan of the whole table for each
-- new relationship, and the load takes 10 times longer.
analyze cmdb.ci;

update scale_ci s set id = c.id from cmdb.ci c
where c.name = s.name and c.class_id = (select id from cmdb.ci_class where code = s.class_code) and c.deleted_at is null;
create unique index on scale_ci (id) where id is not null;
analyze scale_ci;

-- Relationships.
insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)
with p as (select * from scale_p),
links as (
    select 'located_in' as rel, 'bldg' as sk, n as sn, 'site' as tk, n as tn from p, generate_series(1, p.dcs) n
    union all select 'located_in', 'dc', n, 'bldg', n from p, generate_series(1, p.dcs) n
    union all select 'located_in', 'room', n, 'dc', (n - 1) / 2 + 1 from p, generate_series(1, p.dcs * 2) n
    -- an ESXi host is in VMware cluster ((n - 1) / 12) + 1, and in the datacenter of that cluster
    union all select 'located_in', 'srv', n, 'dc', (n - 1) / 12 % p.dcs + 1 from p, generate_series(1, p.esx) n
    union all select 'member_of', 'srv', n, 'vmw', (n - 1) / 12 + 1 from p, generate_series(1, p.esx) n
    union all select 'located_in', 'srv', n, 'room', n % (p.dcs * 2) + 1 from p, generate_series(p.esx + 1, p.srv) n
    union all select 'runs_on', 'vm', n, 'srv', (n - 1) % p.esx + 1 from p, generate_series(1, p.vm) n
    union all select 'located_in', 'vm', n, 'dc', ((n - 1) % p.esx) / 12 % p.dcs + 1 from p, generate_series(1, p.vm) n
    union all select 'runs_on', 'db', n, 'srv', p.esx + 1 + n % p.dbsrv from p, generate_series(1, p.dbi) n
    union all select 'runs_on', 'db', n, 'srv', p.esx + 1 + (n + 51) % p.dbsrv
        from p, generate_series(1, p.dbi) n where n % 10 = 2
    union all select 'contains', 'app', (i - 1) % p.apps + 1, 'inst', i from p, generate_series(1, p.inst) i
    union all select 'runs_on', 'inst', i, 'vm', i * 7 % p.vm + 1 from p, generate_series(1, p.inst) i
    union all select 'runs_on', 'inst', i, 'vm', (i * 7 + 1020) % p.vm + 1
        from p, generate_series(5, p.apps, 5) i
    union all select 'depends_on', 'inst', i, 'db', (i - 1) % p.dbi + 1 from p, generate_series(1, p.inst) i
    -- every seventh prod instance calls the prod instance of the next application; each prod instance uses a software
    union all select 'depends_on', 'inst', a, 'inst', a % p.apps + 1 from p, generate_series(7, p.apps, 7) a
    union all select 'depends_on', 'inst', a, 'sw', a % 40 + 1 from p, generate_series(1, p.apps) a
    union all select 'depends_on', 'svc', s, 'app', ((s - 1) * 4 + j) % p.apps + 1
        from p, generate_series(1, p.svc) s, generate_series(1, 4) j
    union all select 'depends_on', 'svc', s, 'svc', s + 10 from p, generate_series(1, p.svc - 10) s where s % 7 = 0
    -- software k runs on 8 hosts: the servers first, then the VMs
    union all select 'runs_on', 'sw', k, case when h <= p.srv then 'srv' else 'vm' end,
                      case when h <= p.srv then h else h - p.srv end
        from p, generate_series(1, p.sw) k, generate_series(0, 7) j,
             lateral (select (k * 37 + j * 311) % (p.srv + p.vm) + 1 as h) host)
select t.id, s.id, g.id
from links l
join cmdb.rel_type t on t.code = l.rel
join scale_ci s on s.kind = l.sk and s.n = l.sn
join scale_ci g on g.kind = l.tk and g.n = l.tn
where not exists (
    select 1 from cmdb.ci_rel r
    where r.rel_type_id = t.id and r.source_ci_id = s.id and r.target_ci_id = g.id and r.deleted_at is null);

-- Identifiers (ADR 0024): a serial number for every server, a host name and a MAC address for every VM.
insert into cmdb.ci_identifier (ci_id, kind, value, source)
select c.id, v.kind, v.value, 'demo'
from (
    select 'srv' as k, n, 'serial_number' as kind, 'DBSN' || to_char(n, 'FM000000') as value
    from scale_p, generate_series(1, srv) n
    union all select 'vm', n, 'hostname', 'demo-big-vm-' || to_char(n, 'FM00000') || '.demo.example'
    from scale_p, generate_series(1, vm) n
    union all select 'vm', n, 'mac_address', '005056' || lpad(to_hex(n), 6, '0') from scale_p, generate_series(1, vm) n) v
join scale_ci c on c.kind = v.k and c.n = v.n
where not exists (select 1 from cmdb.ci_identifier i where i.ci_id = c.id and i.kind = v.kind);

-- Owner contacts (ADR 0015): a person owns each application, database instance and business service; the
-- business owner of a service is another person. The product owner of the small team owns applications 1 to 5.
insert into party.ci_contact (ci_id, party_id, role)
select c.id, p.id, v.role
from (
    select 'app' as k, n, 'owner' as role, case when n <= 5 then 'po' else (1 + n % 200)::text end as person
    from scale_p, generate_series(1, apps) n
    union all select 'db', n, 'technical_owner', (1 + n % 200)::text from scale_p, generate_series(1, dbi) n
    union all select 'svc', n, 'business_owner', (1 + n * 3 % 200)::text from scale_p, generate_series(1, svc) n) v
join scale_ci c on c.kind = v.k and c.n = v.n
join party.party p on p.kind = 'person' and p.external_id = 'demo-person-' || v.person
where not exists (select 1 from party.ci_contact x where x.ci_id = c.id and x.party_id = p.id and x.role = v.role
                  and x.deleted_at is null);
