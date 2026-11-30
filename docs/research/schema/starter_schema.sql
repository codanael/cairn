-- =====================================================================
-- CMDB starter schema  (PostgreSQL 16+; PG18 notes inline)
-- Pattern: metadata-driven class hierarchy + single CI supertable
--          + JSONB class attributes + typed relationship table
--          + identifiers / sources / provenance for reconciliation
--          + trigger-maintained system-time history
-- =====================================================================
CREATE EXTENSION IF NOT EXISTS ltree;      -- class & location hierarchies
CREATE EXTENSION IF NOT EXISTS pg_trgm;    -- fuzzy search on names
CREATE EXTENSION IF NOT EXISTS btree_gist; -- range/exclusion constraints on history

CREATE SCHEMA IF NOT EXISTS cmdb;
SET search_path = cmdb, public;

-- ---------------------------------------------------------------------
-- 1. METAMODEL : classes, attributes, lifecycle
-- ---------------------------------------------------------------------
CREATE TABLE ci_class (
  id           smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  code         text NOT NULL UNIQUE CHECK (code ~ '^[a-z][a-z0-9_]*$'),
  label        text NOT NULL,
  parent_id    smallint REFERENCES ci_class,
  path         ltree,                 -- e.g. ci.device.server (maintained by trigger)
  is_abstract  boolean NOT NULL DEFAULT false,
  description  text
);
CREATE INDEX ci_class_path_gist ON ci_class USING gist (path);

CREATE FUNCTION trg_ci_class_path() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.parent_id IS NULL THEN
    NEW.path := text2ltree(NEW.code);
  ELSE
    SELECT path || NEW.code INTO NEW.path FROM ci_class WHERE id = NEW.parent_id;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER ci_class_path BEFORE INSERT OR UPDATE OF parent_id, code ON ci_class
  FOR EACH ROW EXECUTE FUNCTION trg_ci_class_path();

-- Attribute definitions: inherited down the class tree (resolve via path @>)
CREATE TABLE attr_def (
  class_id     smallint NOT NULL REFERENCES ci_class,
  code         text NOT NULL CHECK (code ~ '^[a-z][a-z0-9_]*$'),
  label        text NOT NULL,
  data_type    text NOT NULL CHECK (data_type IN
               ('string','text','int','decimal','bool','date','timestamp',
                'enum','ip','cidr','mac','ci_ref','json')),
  enum_values  text[],
  ref_class_id smallint REFERENCES ci_class,     -- for ci_ref
  is_required  boolean NOT NULL DEFAULT false,
  is_indexed   boolean NOT NULL DEFAULT false,   -- app creates an expression index
  PRIMARY KEY (class_id, code)
);

CREATE TABLE lifecycle_state (
  code            text PRIMARY KEY,          -- planned, ordered, in_stock, active, maintenance, retired, disposed
  label           text NOT NULL,
  is_operational  boolean NOT NULL,          -- counts for impact analysis?
  sort_order      smallint NOT NULL
);

-- ---------------------------------------------------------------------
-- 2. REFERENCE DATA : tenants, locations, people/teams, product catalog
-- ---------------------------------------------------------------------
CREATE TABLE organization (
  id    int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name  text NOT NULL UNIQUE,
  parent_id int REFERENCES organization
);

CREATE TABLE location (
  id        int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  org_id    int REFERENCES organization,
  kind      text NOT NULL CHECK (kind IN ('region','site','building','floor','room','rack')),
  name      text NOT NULL,
  parent_id int REFERENCES location,
  path      ltree NOT NULL              -- app/trigger-maintained, like NetBox's ltree trees
);
CREATE INDEX location_path_gist ON location USING gist (path);

CREATE TABLE party (                      -- person or team (owner, support group...)
  id     int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind   text NOT NULL CHECK (kind IN ('person','team')),
  name   text NOT NULL,
  email  text,
  external_ref text                       -- LDAP DN / AD objectGUID
);

-- "Type object" pattern: the model is not the instance (iTop Brand/Model, NetBox DeviceType)
CREATE TABLE product_model (
  id            int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  class_id      smallint NOT NULL REFERENCES ci_class,
  manufacturer  text NOT NULL,
  name          text NOT NULL,
  attrs         jsonb NOT NULL DEFAULT '{}',   -- u_height, power_w, eol_date...
  UNIQUE (manufacturer, name)
);

-- ---------------------------------------------------------------------
-- 3. CONFIGURATION ITEMS : one supertable, real FK target for everything
-- ---------------------------------------------------------------------
CREATE TABLE ci (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),  -- PG18: uuidv7()
  class_id      smallint NOT NULL REFERENCES ci_class,
  name          text NOT NULL,
  org_id        int REFERENCES organization,
  location_id   int REFERENCES location,
  model_id      int REFERENCES product_model,
  lifecycle     text NOT NULL DEFAULT 'planned' REFERENCES lifecycle_state,
  owner_id      int REFERENCES party,
  support_group_id int REFERENCES party,
  attrs         jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(attrs) = 'object'),
  row_version   int NOT NULL DEFAULT 1,            -- optimistic locking
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  last_seen_at  timestamptz,                       -- last time ANY source reported it
  deleted_at    timestamptz                        -- soft delete
);
CREATE INDEX ci_class_idx    ON ci (class_id) WHERE deleted_at IS NULL;
CREATE INDEX ci_name_trgm    ON ci USING gin (name gin_trgm_ops);
CREATE INDEX ci_attrs_gin    ON ci USING gin (attrs jsonb_path_ops);
CREATE INDEX ci_location_idx ON ci (location_id);
CREATE INDEX ci_lastseen_idx ON ci (last_seen_at) WHERE deleted_at IS NULL;
-- example of a promoted hot attribute (driven by attr_def.is_indexed):
CREATE INDEX ci_attr_os_idx  ON ci ((attrs->>'os_family')) WHERE attrs ? 'os_family';

-- Abstract classes cannot be instantiated
CREATE FUNCTION trg_ci_concrete_class() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (SELECT is_abstract FROM ci_class WHERE id = NEW.class_id) THEN
    RAISE EXCEPTION 'class % is abstract', NEW.class_id;
  END IF;
  NEW.updated_at := now();
  IF TG_OP = 'UPDATE' THEN NEW.row_version := OLD.row_version + 1; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER ci_concrete_class BEFORE INSERT OR UPDATE ON ci
  FOR EACH ROW EXECUTE FUNCTION trg_ci_concrete_class();

-- ---------------------------------------------------------------------
-- 4. RELATIONSHIPS : typed, directed edges with allowed class pairs
-- ---------------------------------------------------------------------
CREATE TABLE rel_type (
  id              smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  code            text NOT NULL UNIQUE,      -- depends_on, runs_on, contains, connected_to
  forward_label   text NOT NULL,             -- "depends on"
  reverse_label   text NOT NULL,             -- "used by"
  is_containment  boolean NOT NULL DEFAULT false, -- composition (rack contains server)
  is_symmetric    boolean NOT NULL DEFAULT false, -- connected_to
  impact_flows    text NOT NULL DEFAULT 'to_source'
                  CHECK (impact_flows IN ('none','to_source','to_target','both'))
                  -- to_source: if target fails, source is impacted (A depends_on B)
);

CREATE TABLE rel_rule (                       -- which classes may be linked (subclasses inherit)
  rel_type_id     smallint REFERENCES rel_type,
  source_class_id smallint REFERENCES ci_class,
  target_class_id smallint REFERENCES ci_class,
  max_targets     int,                        -- NULL = unbounded (e.g. VM runs_on max 1 host)
  PRIMARY KEY (rel_type_id, source_class_id, target_class_id)
);

CREATE TABLE ci_rel (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  rel_type_id   smallint NOT NULL REFERENCES rel_type,
  source_ci_id  uuid NOT NULL REFERENCES ci,
  target_ci_id  uuid NOT NULL REFERENCES ci,
  attrs         jsonb NOT NULL DEFAULT '{}',   -- port, VLAN, weight, criticality
  asserted_by   smallint,                      -- data_source (FK added below)
  created_at    timestamptz NOT NULL DEFAULT now(),
  last_seen_at  timestamptz,
  deleted_at    timestamptz,
  CHECK (source_ci_id <> target_ci_id)
);
CREATE UNIQUE INDEX ci_rel_uniq ON ci_rel (rel_type_id, source_ci_id, target_ci_id)
  WHERE deleted_at IS NULL;
CREATE INDEX ci_rel_out ON ci_rel (source_ci_id, rel_type_id) WHERE deleted_at IS NULL;
CREATE INDEX ci_rel_in  ON ci_rel (target_ci_id, rel_type_id) WHERE deleted_at IS NULL;

-- ---------------------------------------------------------------------
-- 5. SOURCES, IDENTIFICATION & RECONCILIATION
-- ---------------------------------------------------------------------
CREATE TABLE data_source (
  id           smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  code         text NOT NULL UNIQUE,        -- manual, glpi_agent, vcenter, ad, netbox, csv_finance
  kind         text NOT NULL CHECK (kind IN ('manual','discovery','import','api')),
  priority     int  NOT NULL,               -- lower = more trusted (manual = 0)
  stale_after  interval                     -- not seen for this long => candidate for retirement
);
ALTER TABLE ci_rel ADD FOREIGN KEY (asserted_by) REFERENCES data_source;

CREATE TABLE identifier_scheme (
  code        text PRIMARY KEY,             -- serial, smbios_uuid, mac, fqdn, vcenter_moid, asset_tag
  is_unique   boolean NOT NULL,             -- MACs/hostnames are NOT reliably unique
  normalize   text NOT NULL DEFAULT 'lower_trim'
);

CREATE TABLE ci_identifier (
  ci_id       uuid NOT NULL REFERENCES ci ON DELETE CASCADE,
  scheme      text NOT NULL REFERENCES identifier_scheme,
  scope       text NOT NULL DEFAULT '',     -- manufacturer for serial, vCenter id for moid
  value       text NOT NULL,                -- normalised
  is_unique   boolean NOT NULL,             -- copied from scheme for the partial index
  source_id   smallint REFERENCES data_source,
  first_seen  timestamptz NOT NULL DEFAULT now(),
  last_seen   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (ci_id, scheme, scope, value)
);
CREATE UNIQUE INDEX ci_identifier_unique ON ci_identifier (scheme, scope, value) WHERE is_unique;
CREATE INDEX ci_identifier_lookup ON ci_identifier (scheme, value);

-- Identification rules: ordered list of identifier combinations per class (ServiceNow IRE style)
CREATE TABLE ident_rule (
  id        int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  class_id  smallint NOT NULL REFERENCES ci_class,  -- applies to subtree
  priority  int NOT NULL,                           -- try lowest first
  schemes   text[] NOT NULL,                        -- all must match (AND)
  UNIQUE (class_id, priority)
);

-- Per-source replica / staging (iTop synchro_data_* pattern): raw truth from each source
CREATE TABLE source_record (
  source_id     smallint NOT NULL REFERENCES data_source,
  external_key  text NOT NULL,                -- the source's own primary key
  class_code    text NOT NULL,
  ci_id         uuid REFERENCES ci,           -- NULL until identified
  payload       jsonb NOT NULL,
  payload_hash  bytea NOT NULL,               -- skip unchanged payloads cheaply
  status        text NOT NULL DEFAULT 'new'
                CHECK (status IN ('new','matched','created','conflict','ignored','gone')),
  first_seen    timestamptz NOT NULL DEFAULT now(),
  last_seen     timestamptz NOT NULL DEFAULT now(),
  last_error    text,
  PRIMARY KEY (source_id, external_key)
);
CREATE INDEX source_record_ci ON source_record (ci_id);
CREATE INDEX source_record_pending ON source_record (status) WHERE status IN ('new','conflict');

-- Who is authoritative for which attribute (attr_code '*' = class default)
CREATE TABLE recon_rule (
  class_id    smallint NOT NULL REFERENCES ci_class,   -- inherited down the tree
  attr_code   text NOT NULL,
  source_id   smallint NOT NULL REFERENCES data_source,
  priority    int NOT NULL,                            -- overrides data_source.priority
  allow_null  boolean NOT NULL DEFAULT false,          -- may this source blank the value?
  PRIMARY KEY (class_id, attr_code, source_id)
);

-- Every source's claim for every attribute: lets you recompute the winner and explain it
CREATE TABLE ci_attr_claim (
  ci_id        uuid NOT NULL REFERENCES ci ON DELETE CASCADE,
  attr_code    text NOT NULL,                 -- core column name or attrs key
  source_id    smallint NOT NULL REFERENCES data_source,
  value        jsonb,
  observed_at  timestamptz NOT NULL DEFAULT now(),
  is_winner    boolean NOT NULL DEFAULT false,
  PRIMARY KEY (ci_id, attr_code, source_id)
);
-- A manual "lock" (GLPI lockedfields) is simply a claim from source 'manual' (priority 0).

-- ---------------------------------------------------------------------
-- 6. AUDIT & HISTORY (system time)
-- ---------------------------------------------------------------------
CREATE TABLE change_set (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  at          timestamptz NOT NULL DEFAULT now(),
  actor       text NOT NULL,                 -- user or 'source:vcenter'
  source_id   smallint REFERENCES data_source,
  request_id  uuid,                          -- correlate one API call / one sync run
  reason      text,
  ticket_ref  text                           -- change request / incident number
);

CREATE TABLE ci_history (
  ci_id          uuid NOT NULL,
  row_version    int NOT NULL,
  valid_from     timestamptz NOT NULL,
  valid_to       timestamptz NOT NULL DEFAULT 'infinity',
  op             char(1) NOT NULL CHECK (op IN ('I','U','D')),
  change_set_id  bigint REFERENCES change_set,
  snapshot       jsonb NOT NULL,             -- full row as of this version
  diff           jsonb,                      -- {"attr": [old, new]} for fast UI
  PRIMARY KEY (ci_id, row_version),
  EXCLUDE USING gist (ci_id WITH =, tstzrange(valid_from, valid_to) WITH &&)
  -- PG18+: PRIMARY KEY (ci_id, valid WITHOUT OVERLAPS) on a tstzrange column
);
CREATE INDEX ci_history_time ON ci_history USING brin (valid_from);

CREATE TABLE ci_rel_history (
  rel_id         uuid NOT NULL,
  valid_from     timestamptz NOT NULL,
  valid_to       timestamptz NOT NULL DEFAULT 'infinity',
  op             char(1) NOT NULL,
  change_set_id  bigint REFERENCES change_set,
  snapshot       jsonb NOT NULL,
  PRIMARY KEY (rel_id, valid_from)
);
CREATE INDEX ci_rel_history_time ON ci_rel_history USING brin (valid_from);

-- jsonb diff helper (top-level keys + attrs keys)
CREATE FUNCTION jsonb_diff(o jsonb, n jsonb) RETURNS jsonb LANGUAGE sql IMMUTABLE AS $$
  SELECT coalesce(jsonb_object_agg(k, jsonb_build_array(o->k, n->k)), '{}')
  FROM (SELECT jsonb_object_keys(coalesce(o,'{}') || coalesce(n,'{}')) k) keys
  WHERE (o->k) IS DISTINCT FROM (n->k)
    AND k NOT IN ('updated_at','row_version','last_seen_at')
$$;

-- The app sets: SET LOCAL cmdb.change_set_id = '<id>' at the start of each transaction
CREATE FUNCTION trg_ci_history() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  cs bigint := nullif(current_setting('cmdb.change_set_id', true), '')::bigint;
  ts timestamptz := now();
BEGIN
  IF TG_OP IN ('UPDATE','DELETE') THEN
    UPDATE ci_history SET valid_to = ts
     WHERE ci_id = OLD.id AND valid_to = 'infinity';
  END IF;
  IF TG_OP = 'INSERT' THEN
    INSERT INTO ci_history VALUES (NEW.id, NEW.row_version, ts, 'infinity', 'I', cs, to_jsonb(NEW), NULL);
  ELSIF TG_OP = 'UPDATE' THEN
    -- ignore pure "heartbeat" updates (only last_seen_at changed)
    IF jsonb_diff(to_jsonb(OLD), to_jsonb(NEW)) = '{}' THEN
      UPDATE ci_history SET valid_to = 'infinity'
       WHERE ci_id = OLD.id AND row_version = OLD.row_version;
      UPDATE ci_history SET row_version = NEW.row_version, snapshot = to_jsonb(NEW)
       WHERE ci_id = OLD.id AND row_version = OLD.row_version;
      RETURN NULL;
    END IF;
    INSERT INTO ci_history VALUES (NEW.id, NEW.row_version, ts, 'infinity', 'U', cs, to_jsonb(NEW),
      jsonb_diff(to_jsonb(OLD) - 'attrs', to_jsonb(NEW) - 'attrs')
      || jsonb_diff(OLD.attrs, NEW.attrs));
  ELSE
    INSERT INTO ci_history VALUES (OLD.id, OLD.row_version + 1, ts, ts, 'D', cs, to_jsonb(OLD), NULL);
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER ci_history AFTER INSERT OR UPDATE OR DELETE ON ci
  FOR EACH ROW EXECUTE FUNCTION trg_ci_history();

CREATE FUNCTION trg_ci_rel_history() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  cs bigint := nullif(current_setting('cmdb.change_set_id', true), '')::bigint;
  ts timestamptz := clock_timestamp();
BEGIN
  IF TG_OP IN ('UPDATE','DELETE') THEN
    UPDATE ci_rel_history SET valid_to = ts WHERE rel_id = OLD.id AND valid_to = 'infinity';
  END IF;
  IF TG_OP = 'DELETE' THEN
    INSERT INTO ci_rel_history VALUES (OLD.id, ts, ts, 'D', cs, to_jsonb(OLD));
  ELSE
    INSERT INTO ci_rel_history VALUES (NEW.id, ts, 'infinity', left(TG_OP,1), cs, to_jsonb(NEW));
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER ci_rel_history AFTER INSERT OR UPDATE OR DELETE ON ci_rel
  FOR EACH ROW EXECUTE FUNCTION trg_ci_rel_history();

-- ---------------------------------------------------------------------
-- 7. QUERIES : impact analysis, as-of, effective attributes
-- ---------------------------------------------------------------------
-- Everything impacted if CI p_ci fails (walk "depends_on"-like edges backwards)
CREATE FUNCTION impacted_by(p_ci uuid, p_max_depth int DEFAULT 10)
RETURNS TABLE (ci_id uuid, depth int, via text[]) LANGUAGE sql STABLE AS $$
  WITH RECURSIVE walk(ci_id, depth, via) AS (
    SELECT p_ci, 0, ARRAY[]::text[]
    UNION ALL
    SELECT CASE WHEN t.impact_flows IN ('to_source','both') AND r.target_ci_id = w.ci_id
                THEN r.source_ci_id ELSE r.target_ci_id END,
           w.depth + 1, w.via || t.code
    FROM walk w
    JOIN ci_rel r  ON r.deleted_at IS NULL
                  AND (r.target_ci_id = w.ci_id OR r.source_ci_id = w.ci_id)
    JOIN rel_type t ON t.id = r.rel_type_id
    WHERE w.depth < p_max_depth
      AND (   (t.impact_flows IN ('to_source','both') AND r.target_ci_id = w.ci_id)
           OR (t.impact_flows IN ('to_target','both') AND r.source_ci_id = w.ci_id))
  ) CYCLE ci_id SET is_cycle USING path
  SELECT DISTINCT ON (ci_id) ci_id, depth, via
  FROM walk WHERE NOT is_cycle AND ci_id <> p_ci ORDER BY ci_id, depth
$$;

-- CI state as of a past instant
CREATE FUNCTION ci_as_of(p_at timestamptz)
RETURNS SETOF ci_history LANGUAGE sql STABLE AS $$
  SELECT * FROM ci_history
  WHERE valid_from <= p_at AND p_at < valid_to AND op <> 'D'
$$;

-- Effective attribute definitions of a class (own + inherited)
CREATE VIEW class_attr_effective AS
  SELECT c.id AS class_id, c.code AS class_code, a.code, a.data_type, a.is_required,
         a.class_id AS defined_on
  FROM ci_class c
  JOIN ci_class anc ON anc.path @> c.path
  JOIN attr_def a   ON a.class_id = anc.id;
