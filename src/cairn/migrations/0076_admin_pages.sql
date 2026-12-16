-- The Administration pages (UX plan step U17): two partial indexes, so two new filters stay cheap.
--
-- - jobs.job_attention_idx: the Jobs page opens, for an administrator, on the jobs that failed or are late
--   (`GET /jobs?attention=true`, LIST_ATTENTION_JOBS of cairn.jobs.store). The done jobs, nearly all of them, are not
--   in the index; the statement has the same condition on the state, so the planner uses it, newest first.
-- - audit.api_call_ci_idx: the link "API calls on this item" of the item page (`GET /audit/calls?ci_id=`, the filter
--   `ci_id` of cairn.audit.store). Only the calls whose address names an item are in the index.
--
-- No function, no policy, no data is changed.
--
-- Undo: drop index jobs.job_attention_idx, audit.api_call_ci_idx.

create index job_attention_idx on jobs.job (created_at desc, id desc) where state in ('queued', 'running', 'failed');

create index api_call_ci_idx on audit.api_call ((path_params ->> 'ci_id'), at desc, id desc) where path_params ? 'ci_id';
