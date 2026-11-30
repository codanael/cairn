SET search_path = cmdb, public;
INSERT INTO lifecycle_state VALUES ('planned','Planned',false,1),('active','Active',true,2),('retired','Retired',false,3);
INSERT INTO ci_class(code,label,is_abstract) VALUES ('ci','Configuration item',true);
INSERT INTO ci_class(code,label,parent_id,is_abstract) VALUES ('device','Device',1,true),('service','Service',1,true),('software','Software',1,true);
INSERT INTO ci_class(code,label,parent_id) VALUES ('server','Server',2),('vm','Virtual machine',2),('switch','Switch',2),
 ('business_service','Business service',3),('app_instance','Application instance',4),('db_instance','Database instance',4);
SELECT code, path FROM ci_class ORDER BY path;
INSERT INTO attr_def VALUES (2,'serial','Serial','string',NULL,NULL,false,true),(5,'cpu_cores','Cores','int',NULL,NULL,false,false),(6,'os_family','OS','enum','{linux,windows}',NULL,false,true);
SELECT class_code, code, defined_on FROM class_attr_effective WHERE class_code='vm';
INSERT INTO rel_type(code,forward_label,reverse_label,impact_flows) VALUES ('depends_on','depends on','used by','to_source'),('runs_on','runs on','hosts','to_source'),('connected_to','connected to','connected to','both');
INSERT INTO data_source(code,kind,priority) VALUES ('manual','manual',0),('vcenter','discovery',10);
INSERT INTO change_set(actor,reason) VALUES ('anael','seed');
SET cmdb.change_set_id = '1';
INSERT INTO ci(id,class_id,name,lifecycle,attrs) VALUES
 ('00000000-0000-0000-0000-000000000001',5,'esx01','active','{"cpu_cores":64}'),
 ('00000000-0000-0000-0000-000000000002',6,'vm-db01','active','{"os_family":"linux"}'),
 ('00000000-0000-0000-0000-000000000003',10,'pg-prod','active','{}'),
 ('00000000-0000-0000-0000-000000000004',9,'erp-app','active','{}'),
 ('00000000-0000-0000-0000-000000000005',8,'ERP','active','{}'),
 ('00000000-0000-0000-0000-000000000006',7,'sw-core1','active','{}');
INSERT INTO ci_rel(rel_type_id,source_ci_id,target_ci_id) VALUES
 (2,'00000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-000000000001'),
 (2,'00000000-0000-0000-0000-000000000003','00000000-0000-0000-0000-000000000002'),
 (1,'00000000-0000-0000-0000-000000000004','00000000-0000-0000-0000-000000000003'),
 (1,'00000000-0000-0000-0000-000000000005','00000000-0000-0000-0000-000000000004'),
 (3,'00000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000006'),
 (1,'00000000-0000-0000-0000-000000000003','00000000-0000-0000-0000-000000000004'); -- deliberate cycle
\echo '--- impact of sw-core1 failing'
SELECT c.name, i.depth, i.via FROM impacted_by('00000000-0000-0000-0000-000000000006') i JOIN ci c ON c.id=i.ci_id ORDER BY depth;
\echo '--- abstract class rejected'
DO $$ BEGIN INSERT INTO ci(class_id,name) VALUES (2,'x'); EXCEPTION WHEN others THEN RAISE NOTICE 'ok: %', SQLERRM; END $$;
SELECT pg_sleep(0.05);
UPDATE ci SET attrs = attrs || '{"cpu_cores":96}' WHERE name='esx01';
UPDATE ci SET last_seen_at = now() WHERE name='esx01';
\echo '--- history of esx01'
SELECT row_version, op, diff, valid_to='infinity' AS current FROM ci_history WHERE ci_id='00000000-0000-0000-0000-000000000001' ORDER BY row_version;
INSERT INTO identifier_scheme VALUES ('serial',true),('mac',false);
INSERT INTO ci_identifier(ci_id,scheme,scope,value,is_unique) VALUES ('00000000-0000-0000-0000-000000000001','serial','dell','abc123',true);
DO $$ BEGIN INSERT INTO cmdb.ci_identifier(ci_id,scheme,scope,value,is_unique) VALUES ('00000000-0000-0000-0000-000000000002','serial','dell','abc123',true); EXCEPTION WHEN unique_violation THEN RAISE NOTICE 'ok: duplicate serial rejected'; END $$;
