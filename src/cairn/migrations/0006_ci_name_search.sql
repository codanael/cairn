-- Search of CIs by part of the name (GET /cis?q=...): a trigram index serves `lower(name) like '%part%'`.
-- pg_trgm is a trusted extension (PostgreSQL 13+), so the database owner can create it. Where the migration role
-- lacks that privilege, the DBA runs `create extension pg_trgm;` in the Cairn database beforehand.
create extension if not exists pg_trgm;
create index ci_name_trgm_idx on cmdb.ci using gin (lower(name) gin_trgm_ops) where deleted_at is null;
