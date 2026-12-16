-- The "To do" counts of Data care stay cheap (review of UX plan step U15): three partial indexes.
--
-- `GET /home/todo` counts, as the caller, the runs that need a person and the records to link. With no index for them,
-- PostgreSQL reads every run and every source record, and for a scoped caller it checks the policy of each row (the
-- policies run_scoped and source_record_scoped of migrations 0038 and 0041): on an estate of 300,000 records and 5,000
-- runs the plan cost was about 477,000, above `jit_above_cost`, on every load of Home and To do. Now only the few rows
-- that can count are read:
-- - run_needs_action: the runs that wait for approval or failed (the filter "needs action" of Sync runs,
--   `NEEDS_ACTION` of cairn.recon.store). The runs that are done or cancelled, nearly all of them, are not in it.
-- - source_record_to_link: the records with no item that are not ignored and are not people, teams, memberships or
--   software lists (the filter `to_link` of recon.source_records_json, migration 0054, and "Records to link"). The
--   records linked to an item, nearly all of them, are not in it. The list of types is the value of
--   recon.party_types() || recon.software_types() (migrations 0040 and 0043), written out: a test checks that they
--   are the same (tests/test_home_todo.py). If a type is added there, create the index again in a new migration.
-- - run_own_records: the file imports of each person (`own_records`, migration 0038). The policies of a scoped caller
--   look up the caller's own imports in every statement that reads runs or records; this index finds them without
--   reading every run.
-- The counts of records also stop at 1,001 (`TODO_BOUND` of cairn.reporting.store): a first import can leave many
-- thousands of records to review. The records to review already have their indexes (source_record_review of
-- migration 0033, source_record_suppressed of migration 0037).
--
-- No function, no policy, no SECURITY DEFINER function, no new extension. No data is changed.
--
-- Undo: drop index recon.run_needs_action, recon.source_record_to_link, recon.run_own_records.

set local search_path = recon, public;

create index run_needs_action on run (source_id, id) where state in ('planned', 'held', 'failed');

create index run_own_records on run (run_as_subject) where own_records;

create index source_record_to_link on source_record (source_id, id)
    where ci_id is null and decision is distinct from 'ignore'
      and record_type <> all (array['person', 'team', 'membership', 'sbom', 'packages']);
