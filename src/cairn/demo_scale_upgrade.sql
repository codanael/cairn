-- A framework upgrade run on the scale seed: the first demo.scale_upgrade_lists_pct percent of the lists (30) each move
-- demo.scale_upgrade_items_pct percent of their libraries (80) up by two versions (at most version 9). It leaves the
-- old versions behind, some of them used by no list: they are what docs/sizing.md counts. Deterministic, one statement.
select cmdb.begin_change('demo-data', 'Upgrade libraries of the scale seed', gen_random_uuid(), null);
update vuln.software_item i set package_version_id = nv.id, item_key = 'v' || nv.id
from (select s.id, row_number() over (order by s.id) - 1 as rn from vuln.software_list s where s.received_by = 'demo-data') l,
     vuln.package_version ov, vuln.package_version nv
where i.list_id = l.id and ov.id = i.package_version_id
  and l.rn * 100 < current_setting('demo.scale_upgrade_lists_pct')::int * (select count(*) from vuln.software_list where received_by = 'demo-data')
  and abs(hashtext(i.item_key)) % 100 < current_setting('demo.scale_upgrade_items_pct')::int
  and nv.package_id = ov.package_id and nv.version = '1.' || least(9, substr(ov.version, 3)::int + 2)
  and nv.id <> ov.id;
