-- The showcase part of the demo estate: more items, so that every screen of Cairn has something to show. It comes on
-- top of demo_data.sql (run that first) and uses only fictional names: every item starts with `demo-`, every person,
-- team and organization with `Demo`, every address ends with `.invalid` or is in a private range.
--
-- What it adds:
-- - Places: a site, a building, a room, two racks with units taken, power (a UPS and PDUs).
-- - Network: a core switch, a firewall, a load balancer, two subnets with IP addresses, cables with ports.
-- - Storage: a SAN array with volumes, a NAS with a file share, mounts.
-- - Containers: an OpenShift platform, a namespace, workloads and images.
-- - The online shop: a business service, an application with three components (front end, back end, batch), its
--   instances, and the payments API in two major versions with consumers of three criticalities (roadmap 8.10).
-- - Database schemas, software licences, end-user devices, groups (a patch wave, a maintenance window).
-- - Lifecycle: items in every state (planned to disposed), and allowed transitions for the class `server`.
-- - Identifiers on most items (serial numbers, host names, Git URLs, Maven coordinates, image digests, API ids).
-- - A dashboard `demo-estate` shared with everyone (ADR 0059).
--
-- Safe to run again: what exists is skipped. Run by `python -m cairn.demo --showcase` (cairn/demo_showcase.py), which
-- then adds the parts that go through the API and the worker (sync runs, SBOMs, CVE feeds, decisions, saved
-- searches). Not a migration: it is optional and never part of production.
select cmdb.begin_change('demo-data', 'Load the showcase part of the demo estate', gen_random_uuid(), null);

-- 1. Product models -------------------------------------------------------------------------------------------------

insert into catalog.product_model (manufacturer_id, name, version, kind, end_of_sale, end_of_support,
                                   end_of_extended_support)
select f.id, v.name, v.version, v.kind, current_date + v.sale, current_date + v.support, current_date + v.extended
from (values
    ('Demo Hardware', 'NS-9000', '', 'hardware', -1200, -30, 400),
    ('Demo Hardware', 'SA-500', '', 'hardware', 200, 1200, 1800),
    ('Demo Hardware', 'Laptop L14', '', 'hardware', 100, 700, null)
) as v(manufacturer, name, version, kind, sale, support, extended)
join catalog.manufacturer f on f.name = v.manufacturer
on conflict do nothing;

-- 2. Items ------------------------------------------------------------------------------------------------------------
-- The owner: org (external id of the organization). Business criticality on services and applications.

insert into cmdb.ci (class_id, name, lifecycle, attrs, org_id, criticality, product_model_id)
select k.id, v.name, v.lifecycle, v.attrs::jsonb, o.id, v.crit,
       (select m.id from catalog.product_model m where m.version = '' and m.name = v.model)
from (values
    -- Places and power
    ('site', 'demo-site-north', 'active', '{"city": "North Demo City", "country": "ZZ", "address": "1 Sample Street"}',
     'demo-org-infra', null, null),
    ('building', 'demo-bldg-north-a', 'active', '{"city": "North Demo City", "country": "ZZ"}', 'demo-org-infra', null,
     null),
    ('room', 'demo-room-north-1', 'active', '{}', 'demo-org-infra', null, null),
    ('rack', 'demo-rack-n1-01', 'active', '{"height_u": 42}', 'demo-org-infra', null, null),
    ('rack', 'demo-rack-n1-02', 'active', '{"height_u": 42}', 'demo-org-infra', null, null),
    ('power_source', 'demo-ups-north', 'active', '{"source_kind": "ups", "capacity_kva": 120}', 'demo-org-infra', null,
     null),
    ('pdu', 'demo-pdu-n1-01-a', 'active', '{"outlet_count": 24, "capacity_kva": 22}', 'demo-org-infra', null, null),
    ('pdu', 'demo-pdu-n1-01-b', 'active', '{"outlet_count": 24, "capacity_kva": 22}', 'demo-org-infra', null, null),
    -- Network
    ('network_switch', 'demo-sw-core-north-01', 'active',
     '{"network_role": "core", "management_ip": "10.0.0.2", "firmware_version": "9.3.12", "port_count": 48}',
     'demo-org-infra', null, 'NS-9000'),
    ('network_firewall', 'demo-fw-edge-01', 'active',
     '{"network_role": "edge", "management_ip": "10.0.0.3", "firmware_version": "7.2.8", "port_count": 16}',
     'demo-org-infra', null, null),
    ('load_balancer', 'demo-lb-web-01', 'active',
     '{"network_role": "distribution", "management_ip": "10.0.0.4", "port_count": 8}', 'demo-org-infra', null, null),
    ('subnet', 'demo-net-prod-north', 'active', '{"network": "10.10.0.0/24", "gateway": "10.10.0.1", "vlan_id": 110}',
     'demo-org-infra', null, null),
    ('subnet', 'demo-net-mgmt', 'active', '{"network": "10.0.0.0/24", "gateway": "10.0.0.1", "vlan_id": 10}',
     'demo-org-infra', null, null),
    ('ip_address', 'demo-ip-10.10.0.11', 'active',
     '{"address": "10.10.0.11", "allocation": "static", "dns_name": "demo-vm-billing-01.demo.invalid"}',
     'demo-org-infra', null, null),
    ('ip_address', 'demo-ip-10.10.0.12', 'active',
     '{"address": "10.10.0.12", "allocation": "static", "dns_name": "demo-vm-billing-02.demo.invalid"}',
     'demo-org-infra', null, null),
    ('ip_address', 'demo-ip-10.10.0.21', 'active',
     '{"address": "10.10.0.21", "allocation": "static", "dns_name": "demo-vm-portal-01.demo.invalid"}',
     'demo-org-infra', null, null),
    ('ip_address', 'demo-ip-10.0.0.2', 'active', '{"address": "10.0.0.2", "allocation": "static"}', 'demo-org-infra',
     null, null),
    -- Storage
    ('storage_array', 'demo-san-north-01', 'active', '{"capacity_tb": 240, "firmware_version": "6.1.0"}',
     'demo-org-infra', null, 'SA-500'),
    ('logical_volume', 'demo-lun-db-01', 'active', '{"raid_level": "raid10", "size_gb": 2048, "lun_id": "LUN-0101"}',
     'demo-org-infra', null, null),
    ('logical_volume', 'demo-lun-db-02', 'active', '{"raid_level": "raid10", "size_gb": 2048, "lun_id": "LUN-0102"}',
     'demo-org-infra', null, null),
    ('nas', 'demo-nas-01', 'active', '{"capacity_tb": 60}', 'demo-org-infra', null, null),
    ('file_share', 'demo-share-invoices', 'active',
     '{"share_protocol": "nfs", "share_path": "/exports/invoices", "size_gb": 500}', 'demo-org-finance', null, null),
    -- Servers in every lifecycle state (the class `server` gets allowed transitions below)
    ('server', 'demo-srv-app-01', 'active',
     '{"fqdn": "demo-srv-app-01.demo.invalid", "os_family": "linux", "cpu_count": 32, "memory_mb": 131072}',
     'demo-org-infra', null, 'DS-840'),
    ('server', 'demo-srv-spare-01', 'in_stock', '{"cpu_count": 32, "memory_mb": 131072}', 'demo-org-infra', null,
     'DS-840'),
    ('server', 'demo-srv-new-01', 'ordered', '{"cpu_count": 64, "memory_mb": 262144}', 'demo-org-infra', null,
     'DS-840'),
    ('server', 'demo-srv-new-02', 'planned', '{}', 'demo-org-infra', null, null),
    ('server', 'demo-srv-old-01', 'retired',
     '{"fqdn": "demo-srv-old-01.demo.invalid", "os_family": "linux", "cpu_count": 8, "memory_mb": 32768}',
     'demo-org-infra', null, 'DS-640'),
    ('server', 'demo-srv-old-02', 'disposed', '{"cpu_count": 8, "memory_mb": 32768}', 'demo-org-infra', null, 'DS-640'),
    ('virtual_machine', 'demo-vm-proxy-01', 'maintenance',
     '{"fqdn": "demo-vm-proxy-01.demo.invalid", "os_family": "linux", "cpu_count": 2, "memory_mb": 4096}',
     'demo-org-commerce', null, null),
    -- Containers
    ('container_platform', 'demo-ocp-prod', 'active',
     '{"distribution": "openshift", "platform_version": "4.18", "api_url": "https://api.demo-ocp-prod.demo.invalid:6443",
       "console_url": "https://console.demo-ocp-prod.demo.invalid"}', 'demo-org-infra', null, null),
    ('namespace', 'demo-ns-shop-prod', 'active', '{}', 'demo-org-commerce', null, null),
    ('openshift_workload', 'demo-wl-shop-web', 'active', '{"replicas": 3}', 'demo-org-commerce', null, null),
    ('openshift_workload', 'demo-wl-shop-api', 'active', '{"replicas": 2}', 'demo-org-commerce', null, null),
    ('container_image', 'demo-img-shop-web', 'active',
     '{"registry": "registry.demo.invalid", "repository": "shop/web", "tag": "3.4.1"}', 'demo-org-commerce', null,
     null),
    ('container_image', 'demo-img-shop-api', 'active',
     '{"registry": "registry.demo.invalid", "repository": "shop/api", "tag": "3.4.0"}', 'demo-org-commerce', null,
     null),
    -- The online shop and the payments API
    ('business_service', 'demo-svc-online-shop', 'active', '{}', 'demo-org-commerce', 'critical', null),
    ('business_service', 'demo-svc-reporting', 'active', '{}', 'demo-org-finance', 'low', null),
    ('application', 'demo-app-shop', 'active', '{}', 'demo-org-commerce', 'high', null),
    ('application_instance', 'demo-app-shop-prod', 'active', '{"environment": "production", "ha_mode": "container_replicas"}',
     'demo-org-commerce', null, null),
    ('application_instance', 'demo-app-shop-test', 'active', '{"environment": "test", "ha_mode": "none"}',
     'demo-org-commerce', null, null),
    ('component', 'demo-cmp-shop-web', 'active',
     '{"component_kind": "frontend", "language": "typescript", "build_tool": "npm", "repository_path": "web"}',
     'demo-org-commerce', null, null),
    ('component', 'demo-cmp-shop-api', 'active',
     '{"component_kind": "backend", "language": "java", "build_tool": "maven", "repository_path": "api"}',
     'demo-org-commerce', null, null),
    ('component', 'demo-cmp-shop-batch', 'active',
     '{"component_kind": "batch", "language": "python", "build_tool": "python"}', 'demo-org-commerce', null, null),
    ('component', 'demo-cmp-billing-core', 'active',
     '{"component_kind": "backend", "language": "java", "build_tool": "maven"}', 'demo-org-finance', null, null),
    ('component', 'demo-cmp-portal-web', 'active',
     '{"component_kind": "frontend", "language": "typescript", "build_tool": "npm"}', 'demo-org-commerce', null, null),
    ('component', 'demo-cmp-crm-server', 'active',
     '{"component_kind": "backend", "language": "csharp", "build_tool": "dotnet"}', 'demo-org-health', null, null),
    ('api', 'demo-api-payments-v1', 'maintenance',
     '{"style": "rest", "visibility": "internal", "version_major": 1, "base_path": "/payments/v1",
       "spec_url": "https://specs.demo.invalid/payments/v1/openapi.json"}', 'demo-org-finance', null, null),
    ('api', 'demo-api-payments-v2', 'active',
     '{"style": "rest", "visibility": "internal", "version_major": 2, "base_path": "/payments/v2",
       "spec_url": "https://specs.demo.invalid/payments/v2/openapi.json"}', 'demo-org-finance', null, null),
    -- Databases, software, licences
    ('database_schema', 'demo-schema-billing', 'active', '{"size_mb": 51200, "character_set": "UTF8",
       "schema_account": "billing_app"}', 'demo-org-finance', null, null),
    ('database_schema', 'demo-schema-portal', 'active', '{"size_mb": 10240, "character_set": "UTF8"}',
     'demo-org-commerce', null, null),
    ('software', 'demo-sw-reverse-proxy', 'active', '{"vendor": "Demo Software", "version": "2.4"}', 'demo-org-commerce',
     null, null),
    ('software_licence', 'demo-lic-db-support', 'active',
     '{"licence_kind": "support", "licence_metric": "core", "licence_quantity": 64, "publisher": "Demo Software",
       "contract_ref": "DEMO-CTR-0001", "licence_start": "2025-01-01", "licence_end": "2027-12-31"}', 'demo-org-infra',
     null, null),
    ('software_licence', 'demo-lic-hypervisor', 'active',
     '{"licence_kind": "subscription", "licence_metric": "socket", "licence_quantity": 8, "publisher": "Demo Software",
       "contract_ref": "DEMO-CTR-0002", "licence_start": "2024-06-01", "licence_end": "2026-12-31"}', 'demo-org-infra',
     null, null),
    -- End-user devices
    ('pc', 'demo-pc-0001', 'active', '{"form_factor": "laptop", "purchase_date": "2024-03-01", "warranty_end": "2027-03-01"}',
     'demo-org-it', null, 'Laptop L14'),
    ('pc', 'demo-pc-0002', 'in_stock', '{"form_factor": "laptop", "purchase_date": "2025-09-15"}', 'demo-org-it', null,
     'Laptop L14'),
    ('mobile_phone', 'demo-phone-0001', 'active', '{"phone_number": "+99 100 000 001"}', 'demo-org-it', null, null),
    ('peripheral', 'demo-printer-north-1', 'active', '{"peripheral_kind": "printer"}', 'demo-org-it', null, null),
    -- Groups
    ('ci_group', 'demo-grp-patch-wave-1', 'active',
     '{"group_kind": "patch_group", "purpose": "Linux VMs patched first, on the first Tuesday of the month"}',
     'demo-org-infra', null, null),
    ('ci_group', 'demo-grp-sunday-window', 'active',
     '{"group_kind": "maintenance_window", "purpose": "Items that may stop on Sunday from 02:00 to 06:00"}',
     'demo-org-infra', null, null)
) as v(class_code, name, lifecycle, attrs, org, crit, model)
join cmdb.ci_class k on k.code = v.class_code
join party.party o on o.kind = 'organization' and o.external_id = v.org
where not exists (select 1 from cmdb.ci c where c.class_id = k.id and c.name = v.name and c.deleted_at is null);

-- 3. Identifiers ------------------------------------------------------------------------------------------------------
-- The host names of the VMs let the endpoint agent (a sync source of the showcase) find them; the keys of the
-- components let the code hosting records point to them.

insert into cmdb.ci_identifier (ci_id, kind, value, normalized, source)
select c.id, v.kind, v.value, '', 'demo-data'
from (values
    ('demo-esx-01', 'serial_number', 'DEMO-SN-ESX-01'),
    ('demo-esx-02', 'serial_number', 'DEMO-SN-ESX-02'),
    ('demo-esx-03', 'serial_number', 'DEMO-SN-ESX-03'),
    ('demo-esx-04', 'serial_number', 'DEMO-SN-ESX-04'),
    ('demo-srv-db-01', 'serial_number', 'DEMO-SN-DB-01'),
    ('demo-srv-db-02', 'serial_number', 'DEMO-SN-DB-02'),
    ('demo-srv-app-01', 'serial_number', 'DEMO-SN-APP-01'),
    ('demo-srv-spare-01', 'serial_number', 'DEMO-SN-SPARE-01'),
    ('demo-srv-old-01', 'serial_number', 'DEMO-SN-OLD-01'),
    ('demo-srv-app-01', 'hostname', 'demo-srv-app-01.demo.invalid'),
    ('demo-vm-billing-01', 'hostname', 'demo-vm-billing-01.demo.invalid'),
    ('demo-vm-billing-02', 'hostname', 'demo-vm-billing-02.demo.invalid'),
    ('demo-vm-portal-01', 'hostname', 'demo-vm-portal-01.demo.invalid'),
    ('demo-vm-portal-02', 'hostname', 'demo-vm-portal-02.demo.invalid'),
    ('demo-vm-crm-01', 'hostname', 'demo-vm-crm-01.demo.invalid'),
    ('demo-vm-crm-02', 'hostname', 'demo-vm-crm-02.demo.invalid'),
    ('demo-vm-proxy-01', 'hostname', 'demo-vm-proxy-01.demo.invalid'),
    ('demo-vm-billing-01', 'smbios_uuid', '4200d3e0-0000-4000-8000-000000000001'),
    ('demo-vm-billing-02', 'smbios_uuid', '4200d3e0-0000-4000-8000-000000000002'),
    ('demo-vm-portal-01', 'smbios_uuid', '4200d3e0-0000-4000-8000-000000000003'),
    ('demo-vm-portal-02', 'smbios_uuid', '4200d3e0-0000-4000-8000-000000000004'),
    ('demo-vm-crm-01', 'smbios_uuid', '4200d3e0-0000-4000-8000-000000000005'),
    ('demo-vm-crm-02', 'smbios_uuid', '4200d3e0-0000-4000-8000-000000000006'),
    ('demo-vm-proxy-01', 'smbios_uuid', '4200d3e0-0000-4000-8000-000000000007'),
    ('demo-vm-billing-01', 'mac_address', '02:00:00:00:01:01'),
    ('demo-sw-core-north-01', 'serial_number', 'DEMO-SN-SW-01'),
    ('demo-san-north-01', 'wwn', '50:00:00:00:00:00:01:01'),
    ('demo-pc-0001', 'asset_tag', 'DEMO-AT-0001'),
    ('demo-pc-0002', 'asset_tag', 'DEMO-AT-0002'),
    ('demo-phone-0001', 'imei', '990000000000001'),
    ('demo-cmp-shop-web', 'git_url', 'https://git.demo.invalid/shop/shop'),
    ('demo-cmp-shop-web', 'npm_package', '@demo-shop/web'),
    ('demo-cmp-shop-api', 'git_url', 'https://git.demo.invalid/shop/shop'),
    ('demo-cmp-shop-api', 'maven_coordinates', 'invalid.demo.shop:shop-api'),
    ('demo-cmp-shop-batch', 'git_url', 'https://git.demo.invalid/shop/shop-batch'),
    ('demo-cmp-billing-core', 'git_url', 'https://git.demo.invalid/finance/billing-core'),
    ('demo-cmp-billing-core', 'maven_coordinates', 'invalid.demo.billing:billing-core'),
    ('demo-cmp-portal-web', 'git_url', 'https://git.demo.invalid/portal/portal-web'),
    ('demo-cmp-crm-server', 'git_url', 'https://git.demo.invalid/health/crm-server'),
    ('demo-img-shop-web', 'image_digest', 'sha256:' || repeat('a1', 32)),
    ('demo-img-shop-api', 'image_digest', 'sha256:' || repeat('b2', 32)),
    ('demo-wl-shop-web', 'k8s_workload', 'demo-ocp-prod/demo-shop-prod/deployment/shop-web'),
    ('demo-wl-shop-api', 'k8s_workload', 'demo-ocp-prod/demo-shop-prod/deployment/shop-api'),
    ('demo-api-payments-v1', 'api_id', 'payments'),
    ('demo-api-payments-v2', 'api_id', 'payments')
) as v(ci, kind, value)
join cmdb.ci c on c.name = v.ci and c.deleted_at is null
where not exists (select 1 from cmdb.ci_identifier i where i.ci_id = c.id and i.kind = v.kind);

-- 4. Relationships ----------------------------------------------------------------------------------------------------
-- Attributes on some (ADR 0025): the position in a rack, the ports of a cable, the outlet of a power feed, a mount
-- point, the protocol of a data flow, the criticality of an API consumer.

insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id, attrs)
select t.id, s.id, g.id, v.attrs::jsonb
from (values
    -- Places
    ('located_in', 'demo-dc-north', 'demo-site-north', '{}'),
    ('located_in', 'demo-bldg-north-a', 'demo-site-north', '{}'),
    ('located_in', 'demo-room-north-1', 'demo-dc-north', '{}'),
    ('located_in', 'demo-rack-n1-01', 'demo-room-north-1', '{}'),
    ('located_in', 'demo-rack-n1-02', 'demo-room-north-1', '{}'),
    ('located_in', 'demo-sw-core-north-01', 'demo-rack-n1-01', '{"position_u": 40, "height_units": 1}'),
    ('located_in', 'demo-fw-edge-01', 'demo-rack-n1-01', '{"position_u": 38, "height_units": 1}'),
    ('located_in', 'demo-lb-web-01', 'demo-rack-n1-01', '{"position_u": 36, "height_units": 1}'),
    ('located_in', 'demo-srv-app-01', 'demo-rack-n1-01', '{"position_u": 10, "height_units": 2}'),
    ('located_in', 'demo-srv-spare-01', 'demo-rack-n1-01', '{"position_u": 14, "height_units": 2}'),
    ('located_in', 'demo-san-north-01', 'demo-rack-n1-02', '{"position_u": 1, "height_units": 8}'),
    ('located_in', 'demo-nas-01', 'demo-rack-n1-02', '{"position_u": 12, "height_units": 4}'),
    ('located_in', 'demo-pdu-n1-01-a', 'demo-rack-n1-01', '{}'),
    ('located_in', 'demo-pdu-n1-01-b', 'demo-rack-n1-01', '{}'),
    ('located_in', 'demo-ups-north', 'demo-room-north-1', '{}'),
    ('located_in', 'demo-pc-0001', 'demo-bldg-north-a', '{}'),
    -- Power: two feeds, so the switch survives the loss of one
    ('powered_by', 'demo-pdu-n1-01-a', 'demo-ups-north', '{}'),
    ('powered_by', 'demo-pdu-n1-01-b', 'demo-ups-north', '{}'),
    ('powered_by', 'demo-sw-core-north-01', 'demo-pdu-n1-01-a', '{"outlet": "A1"}'),
    ('powered_by', 'demo-sw-core-north-01', 'demo-pdu-n1-01-b', '{"outlet": "B1"}'),
    ('powered_by', 'demo-srv-app-01', 'demo-pdu-n1-01-a', '{"outlet": "A5"}'),
    ('powered_by', 'demo-srv-app-01', 'demo-pdu-n1-01-b', '{"outlet": "B5"}'),
    ('powered_by', 'demo-san-north-01', 'demo-ups-north', '{}'),
    -- Network
    ('cabled_to', 'demo-sw-core-north-01', 'demo-esx-01', '{"source_port": "Eth1/1", "target_port": "vmnic0",
      "cable": "DEMO-CBL-0001"}'),
    ('cabled_to', 'demo-sw-core-north-01', 'demo-esx-02', '{"source_port": "Eth1/2", "target_port": "vmnic0",
      "cable": "DEMO-CBL-0002"}'),
    ('cabled_to', 'demo-sw-core-north-01', 'demo-srv-app-01', '{"source_port": "Eth1/10", "target_port": "eno1"}'),
    ('cabled_to', 'demo-fw-edge-01', 'demo-sw-core-north-01', '{"source_port": "port1", "target_port": "Eth1/48"}'),
    ('cabled_to', 'demo-pc-0001', 'demo-sw-core-north-01', '{}'),
    ('in_subnet', 'demo-ip-10.10.0.11', 'demo-net-prod-north', '{}'),
    ('in_subnet', 'demo-ip-10.10.0.12', 'demo-net-prod-north', '{}'),
    ('in_subnet', 'demo-ip-10.10.0.21', 'demo-net-prod-north', '{}'),
    ('in_subnet', 'demo-ip-10.0.0.2', 'demo-net-mgmt', '{}'),
    ('assigned_to', 'demo-ip-10.10.0.11', 'demo-vm-billing-01', '{}'),
    ('assigned_to', 'demo-ip-10.10.0.12', 'demo-vm-billing-02', '{}'),
    ('assigned_to', 'demo-ip-10.10.0.21', 'demo-vm-portal-01', '{}'),
    ('assigned_to', 'demo-ip-10.0.0.2', 'demo-sw-core-north-01', '{}'),
    -- Storage
    ('contains', 'demo-san-north-01', 'demo-lun-db-01', '{}'),
    ('contains', 'demo-san-north-01', 'demo-lun-db-02', '{}'),
    ('contains', 'demo-nas-01', 'demo-share-invoices', '{}'),
    ('mounts', 'demo-srv-db-01', 'demo-lun-db-01', '{"mount_point": "/var/lib/pgsql", "access": "read-write"}'),
    ('mounts', 'demo-srv-db-02', 'demo-lun-db-02', '{"mount_point": "/var/lib/pgsql", "access": "read-write"}'),
    ('mounts', 'demo-vm-billing-01', 'demo-share-invoices', '{"mount_point": "/data/invoices", "access": "read-write"}'),
    ('mounts', 'demo-vm-billing-02', 'demo-share-invoices', '{"mount_point": "/data/invoices", "access": "read-only"}'),
    -- Hosts in clusters, the proxy VM
    ('member_of', 'demo-srv-app-01', 'demo-ocp-prod', '{}'),
    ('runs_on', 'demo-vm-proxy-01', 'demo-esx-02', '{}'),
    ('runs_on', 'demo-sw-reverse-proxy', 'demo-vm-proxy-01', '{}'),
    -- Containers
    ('runs_on', 'demo-ns-shop-prod', 'demo-ocp-prod', '{}'),
    ('runs_on', 'demo-wl-shop-web', 'demo-ns-shop-prod', '{}'),
    ('runs_on', 'demo-wl-shop-api', 'demo-ns-shop-prod', '{}'),
    ('uses_image', 'demo-wl-shop-web', 'demo-img-shop-web', '{"container": "web"}'),
    ('uses_image', 'demo-wl-shop-api', 'demo-img-shop-api', '{"container": "api"}'),
    -- The online shop: service, application, components, instances, workloads
    ('depends_on', 'demo-svc-online-shop', 'demo-app-shop', '{}'),
    ('depends_on', 'demo-svc-online-shop', 'demo-svc-invoicing', '{}'),
    ('depends_on', 'demo-svc-reporting', 'demo-app-billing', '{}'),
    ('contains', 'demo-app-shop', 'demo-app-shop-prod', '{}'),
    ('contains', 'demo-app-shop', 'demo-app-shop-test', '{}'),
    ('contains', 'demo-app-shop', 'demo-cmp-shop-web', '{}'),
    ('contains', 'demo-app-shop', 'demo-cmp-shop-api', '{}'),
    ('contains', 'demo-app-shop', 'demo-cmp-shop-batch', '{}'),
    ('contains', 'demo-app-billing', 'demo-cmp-billing-core', '{}'),
    ('contains', 'demo-app-portal', 'demo-cmp-portal-web', '{}'),
    ('contains', 'demo-app-crm', 'demo-cmp-crm-server', '{}'),
    ('instance_of', 'demo-wl-shop-web', 'demo-cmp-shop-web', '{}'),
    ('instance_of', 'demo-wl-shop-api', 'demo-cmp-shop-api', '{}'),
    ('instance_of', 'demo-app-shop-prod', 'demo-cmp-shop-api', '{}'),
    ('instance_of', 'demo-app-shop-prod', 'demo-cmp-shop-web', '{}'),
    ('instance_of', 'demo-app-shop-test', 'demo-cmp-shop-api', '{}'),
    ('instance_of', 'demo-app-billing-prod', 'demo-cmp-billing-core', '{}'),
    ('instance_of', 'demo-app-billing-test', 'demo-cmp-billing-core', '{}'),
    ('instance_of', 'demo-app-portal-prod', 'demo-cmp-portal-web', '{}'),
    ('instance_of', 'demo-app-crm-prod', 'demo-cmp-crm-server', '{}'),
    ('runs_on', 'demo-app-shop-prod', 'demo-wl-shop-web', '{}'),
    ('runs_on', 'demo-app-shop-prod', 'demo-wl-shop-api', '{}'),
    ('runs_on', 'demo-app-shop-test', 'demo-vm-portal-02', '{}'),
    ('depends_on', 'demo-app-shop-prod', 'demo-app-portal-prod', '{}'),
    ('depends_on', 'demo-app-shop-prod', 'demo-sw-reverse-proxy', '{}'),
    -- The payments API: provided by the billing core, consumed with three criticalities (roadmap 8.10)
    ('provides', 'demo-cmp-billing-core', 'demo-api-payments-v1', '{}'),
    ('provides', 'demo-cmp-billing-core', 'demo-api-payments-v2', '{}'),
    ('consumes', 'demo-cmp-shop-api', 'demo-api-payments-v2', '{"criticality": "blocking", "protocol": "https",
      "auth": "oauth2", "since_version": "3.0.0", "notes": "Card payments of the shop"}'),
    ('consumes', 'demo-cmp-crm-server', 'demo-api-payments-v1', '{"criticality": "degraded", "protocol": "https",
      "auth": "mtls", "notes": "Shows the payment state of a customer; the CRM works without it"}'),
    ('consumes', 'demo-cmp-shop-batch', 'demo-api-payments-v1', '{"criticality": "optional", "protocol": "https",
      "auth": "api_key", "notes": "Nightly reconciliation, can wait a day"}'),
    -- Databases and schemas, data flows
    ('runs_on', 'demo-schema-billing', 'demo-db-billing', '{}'),
    ('runs_on', 'demo-schema-portal', 'demo-db-portal', '{}'),
    ('depends_on', 'demo-app-billing', 'demo-schema-billing', '{}'),
    ('data_flow', 'demo-app-billing-prod', 'demo-db-billing', '{"protocol": "tcp", "port": 5432, "direction": "both ways"}'),
    ('data_flow', 'demo-app-portal-prod', 'demo-app-billing-prod', '{"protocol": "https", "port": 443,
      "direction": "one way"}'),
    -- Licences
    ('licensed_for', 'demo-lic-db-support', 'demo-db-billing', '{}'),
    ('licensed_for', 'demo-lic-db-support', 'demo-db-portal', '{}'),
    ('licensed_for', 'demo-lic-hypervisor', 'demo-esx-01', '{}'),
    ('licensed_for', 'demo-lic-hypervisor', 'demo-esx-02', '{}'),
    ('licensed_for', 'demo-lic-hypervisor', 'demo-esx-03', '{}'),
    ('licensed_for', 'demo-lic-hypervisor', 'demo-esx-04', '{}'),
    -- Groups
    ('in_group', 'demo-vm-portal-01', 'demo-grp-patch-wave-1', '{}'),
    ('in_group', 'demo-vm-crm-01', 'demo-grp-patch-wave-1', '{}'),
    ('in_group', 'demo-vm-proxy-01', 'demo-grp-patch-wave-1', '{}'),
    ('in_group', 'demo-esx-03', 'demo-grp-sunday-window', '{}'),
    ('in_group', 'demo-esx-04', 'demo-grp-sunday-window', '{}'),
    ('in_group', 'demo-srv-db-02', 'demo-grp-sunday-window', '{}')
) as v(rel, source, target, attrs)
join cmdb.rel_type t on t.code = v.rel
join cmdb.ci s on s.name = v.source and s.deleted_at is null
join cmdb.ci g on g.name = v.target and g.deleted_at is null
where not exists (
    select 1 from cmdb.ci_rel r
    where r.rel_type_id = t.id and r.source_ci_id = s.id and r.target_ci_id = g.id and r.deleted_at is null);

-- 5. Contacts ---------------------------------------------------------------------------------------------------------

insert into party.ci_contact (ci_id, party_id, role)
select c.id, p.id, v.role
from (values
    ('demo-svc-online-shop', 'demo-person-finn.mockup', 'business_owner'),
    ('demo-app-shop', 'demo-person-finn.mockup', 'owner'),
    ('demo-app-shop', 'demo-team-portal', 'support_team'),
    ('demo-cmp-shop-api', 'demo-team-portal', 'support_team'),
    ('demo-cmp-billing-core', 'demo-team-billing', 'support_team'),
    ('demo-api-payments-v2', 'demo-person-cleo.placeholder', 'owner'),
    ('demo-api-payments-v1', 'demo-person-cleo.placeholder', 'owner'),
    ('demo-app-crm', 'demo-person-gus.dummy', 'owner'),
    ('demo-ocp-prod', 'demo-team-linux', 'support_team'),
    ('demo-sw-core-north-01', 'demo-person-dan.testcase', 'owner'),
    ('demo-san-north-01', 'demo-team-linux', 'support_team'),
    ('demo-pc-0001', 'demo-person-ada.sample', 'owner')
) as v(ci, party, role)
join cmdb.ci c on c.name = v.ci and c.deleted_at is null
join party.party p on p.external_id = v.party
where not exists (
    select 1 from party.ci_contact k
    where k.ci_id = c.id and k.party_id = p.id and k.role = v.role and k.deleted_at is null);

-- 6. Allowed lifecycle transitions of servers (ADR 0027) -------------------------------------------------------------
-- Planned, ordered, in stock, active, maintenance, retired, disposed: in that order, with the way back from
-- maintenance. Other classes keep every change allowed.

insert into metamodel.lifecycle_transition (class_id, from_state, to_state)
select k.id, v.f, v.t
from (values
    ('planned', 'ordered'), ('ordered', 'in_stock'), ('in_stock', 'active'), ('planned', 'active'),
    ('active', 'maintenance'), ('maintenance', 'active'), ('active', 'retired'), ('maintenance', 'retired'),
    ('in_stock', 'retired'), ('retired', 'disposed')
) as v(f, t)
join cmdb.ci_class k on k.code = 'server'
on conflict do nothing;

-- 7. A dashboard (ADR 0059) -----------------------------------------------------------------------------------------
-- Shared with everyone, beside the seeded Overview: a count, bars, a line, a list and the data quality errors. Only
-- queries of its own (the saved searches come later, through the API). Its owner is the actor of the change set.

insert into reporting.dashboard (code, name, description, widgets, visibility, owner, owner_name, updated_by)
select v.code, v.name, v.description, v.widgets::jsonb, 'everyone', 'demo-data', 'demo-data', 'demo-data'
from (values
    ('demo-estate', 'demo-estate',
     'The demo estate at a glance: servers out of support, VMs by OS family, items by lifecycle state and by '
     'organization, server models, the most critical applications, items added per month, data quality.',
     '[{"title": "Servers out of support", "kind": "count",
        "query": {"v": 1, "class": "server", "where": {"field": "eol_status", "op": "eq", "value": "ended"}}},
       {"title": "Virtual machines by OS family", "kind": "groups", "query": {"v": 1, "class": "virtual_machine"},
        "group_by": "attr:os_family"},
       {"title": "Items by lifecycle state", "kind": "groups", "query": {"v": 1, "include_obsolete": true},
        "group_by": "lifecycle"},
       {"title": "Items by organization", "kind": "groups", "query": {"v": 1}, "group_by": "organization", "top": 8},
       {"title": "Servers by hardware model", "kind": "groups", "query": {"v": 1, "class": "server"},
        "group_by": "product_model", "top": 5},
       {"title": "The most critical applications", "kind": "list", "rows": 5,
        "query": {"v": 1, "class": "application", "columns": ["name", "organization", "criticality", "lifecycle"],
                  "sort": [{"field": "criticality", "dir": "desc"}, {"field": "name", "dir": "asc"}]}},
       {"title": "Items added per month", "kind": "groups", "query": {"v": 1, "include_obsolete": true},
        "group_by": "created_at", "top": 12, "chart": "line"},
       {"title": "Data quality errors by rule", "kind": "quality"}]')
) as v(code, name, description, widgets)
where not exists (select 1 from reporting.dashboard d where d.code = v.code);
