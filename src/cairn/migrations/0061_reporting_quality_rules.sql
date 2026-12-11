-- Phase 6, step 7: data quality rules and their run (roadmap 6.4, part 1; design
-- docs/design/phase6-search-quality-reporting.md, sections 3.0 and 3.3; ADR 0056), in the schema `reporting`.
--
-- A rule answers: which items of this kind are wrong? It has a scope (a query of the filter engine, ADR 0052: the
-- items it checks, such as "active applications") and a test (a filter of the same engine). With `test_finds =
-- errors`, the items of the scope that match the test are wrong; with `valid`, the items that do not match it are
-- wrong ("an active application with no owner contact").
--
-- - `reporting.quality_rule`: the rules. Global: every role reads them. Only an administrator (or a caller without
--   roles: sign-in off) creates, changes or deletes one (the trigger `quality_rule_0_rules`, CMD03). Each write needs
--   a change set and is a version in `reporting.history` (kind `quality_rule`).
-- - `reporting.quality_finding`: one row per rule and item while the item breaks the rule, with the organization of
--   the item and `since` (when the run first found it). A fixed item loses its row at the next run.
-- - `reporting.quality_daily`: per day (UTC, the day the run started), rule and organization: the items checked and
--   the items in error. Kept for ever (design question 17): one small row per day, rule and organization.
-- - `reporting.quality_run`: one run of the rules: start, end, state, the number of rules run and broken. No count of
--   items (those belong to organizations).
--
-- The run (job kind `reporting.quality_run`, schedule `reporting_quality_run` every night, and "Run now"): for each
-- rule that is on, one call of `reporting.quality_run_rule`, in its own transaction, with a time limit of 60 seconds.
-- The call builds two statements with the engine (the items checked and the items in error) and runs them with
-- `execute ... using` inside one set-based statement that inserts the new findings, deletes the fixed ones, moves the
-- findings of an item that changed organization and writes the counts of the day. Nothing is looped item by item. A
-- finding that stays is not written again, so its `since` stays and a second run with no change writes only the
-- counts of the day. A rule that fails (a field the model no longer has, a hostile stored query) is marked `broken`
-- with a plain message, and the run goes on with the next rule.
--
-- Whose view (ADR 0056): the worker connects as the Cairn database user, the owner of the tables, without
-- `rights.set_caller`. The tables do not FORCE row level security, so the owner reads every organization: a finding
-- is true for the whole CMDB, not for what one caller may see. No function here is SECURITY DEFINER; the engine
-- functions stay SECURITY INVOKER and run with the rights of the worker. Each finding and each count carries the
-- organization of its item, and the policies below filter them for `cairn_scoped` as the items themselves.
--
-- How a rule becomes SQL (ADR 0052 stays whole): the rule is stored as JSON. `reporting.rule_query` puts the scope
-- and the test together in one query: `where = {"and": [<scope where>, <test>]}` (or `{"not": <test>}` for `valid`).
-- `cmdb.filter_sql(query, 'ids')` builds its text, which reads every value from `$1` by its path. The items checked
-- are the same query with `where = {"and": [<scope where>]}`: its paths (`where.and[0]...`) are the same as in the
-- full query, so both texts run with the full query as `$1`. No value of a rule is ever written into the text.
--
-- The engine gets a third mode, `ids` (the id and the organization of each item, no order, no limit): replaces
-- cmdb.filter_sql of migration 0059, otherwise the same.
--
-- Extends the check of reporting.history.kind (migration 0060) with `quality_rule`.
--
-- Undo: delete from jobs.job_schedule where name = 'reporting_quality_run'; drop the tables
-- reporting.quality_daily, reporting.quality_finding, reporting.quality_run and reporting.quality_rule and the
-- functions of section 3 to 6 of this file; delete from reporting.history where kind = 'quality_rule' and set the
-- check of history.kind back to ('saved_query'); create cmdb.filter_sql of migration 0059 again. The findings and
-- the daily counts are lost; nothing else refers to them.
set local search_path = reporting, public;

-- 1. The engine: the mode `ids` --------------------------------------------------------------------------------------

-- Replaces cmdb.filter_sql of migration 0059: a third mode, `ids`. Otherwise the same.
-- The full statement of a query, for a mode:
-- - `page`: parameters $1 the query (jsonb), $2 the limit and $3 the offset (int); one JSON document with the total,
--   the page and the columns. For plan checks: `prepare q(jsonb, int, int) as <text>; explain analyze execute
--   q('<query>', 50, 0)`.
-- - `rows`: parameters $1 the query (jsonb) and $2 the number of rows (int); one row per item, a JSON array of texts
--   (cmdb.filter_column), in the order of the query. `op` is the path of the organization of the item, from the first
--   organization the caller sees, as the CSV import reads it (cmdb.import_cis_organization of migration 0016).
-- - `ids`: parameter $1 the query (jsonb); one row per item: `id` and `org_id`, in no order and without a limit. The
--   columns and the sort of the query are not read. For the data quality rules (reporting.quality_run_rule).
-- The text holds no value of the query: only fixed words, paths into $1, codes and ids read from the metamodel.
create or replace function cmdb.filter_sql(p_query jsonb, p_mode text default 'page') returns text
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_where text;
    v_classes smallint[];
    v_cols record;
    v_ord record;
    v_from text;
    v_hit text;
begin
    if p_mode is null or p_mode not in ('page', 'rows', 'ids') then
        perform filter_error('{}', 'the mode of the statement is page, rows or ids');
    end if;
    v_where := filter_where(p_query);
    v_classes := filter_classes(p_query);
    v_from := format($sql$ from cmdb.ci c
    where c.deleted_at is null%s%s
      and %s$sql$,
        case when p_query -> 'include_obsolete' = 'true'::jsonb then ''
             else E'\n      and c.lifecycle not in (select s.code from cmdb.lifecycle_state s where s.is_obsolete)' end,
        case when v_classes is null then ''
             else format(E'\n      and c.class_id = any (%L::smallint[])', v_classes::text) end,
        v_where);
    if p_mode = 'ids' then
        return E'\n    select c.id, c.org_id' || v_from;
    end if;
    v_hit := E'\n    select c.*' || v_from;
    select * into v_cols from filter_column_set(p_query, v_classes);
    select * into v_ord from filter_order(p_query, v_classes);
    if p_mode = 'rows' then
        return format($sql$
with recursive org_path(id, path) as (
    select o.id, o.name from party.organization_info o
    where o.active
      and (o.parent_id is null or not exists (select 1 from party.organization_info x where x.id = o.parent_id))
    union all
    select o.id, p.path || '/' || o.name from party.organization_info o join org_path p on o.parent_id = p.id
    where o.active),
hit as (%s)
select jsonb_build_array(%s)
from (select c.*%s from hit c) c
left join org_path op on op.id = c.org_id
order by %s
limit $2
$sql$, v_hit, v_cols.f_texts, v_ord.f_select, v_ord.f_order);
    end if;
    return format($sql$
with hit as (%s),
page as (
    select c.* from (select c.*%s from hit c) c
    order by %s
    limit $2 offset $3)
select jsonb_build_object(
    'total', (select count(*) from hit), 'limit', $2, 'offset', $3, 'columns', %L::jsonb,
    'items', coalesce((select jsonb_agg(jsonb_build_object('id', c.id, 'cells', jsonb_build_object(%s)) order by %s)
                       from page c), '[]'::jsonb))
$sql$,
        v_hit, v_ord.f_select, v_ord.f_order, v_cols.f_names::text, v_cols.f_cells, v_ord.f_order);
end $$;

-- 2. Tables ----------------------------------------------------------------------------------------------------------

create table quality_rule (
    id          bigint generated always as identity primary key,
    code        text not null unique check (code ~ '^[a-z0-9]+(-[a-z0-9]+)*$' and length(code) <= 80),
    name        text not null check (length(btrim(name)) between 1 and 200),
    description text check (length(description) <= 2000),
    category    text not null default 'other' check (length(btrim(category)) between 1 and 50),
    scope       jsonb not null check (jsonb_typeof(scope) = 'object' and octet_length(scope::text) <= 32768),
    test        jsonb not null check (jsonb_typeof(test) = 'object' and octet_length(test::text) <= 32768),
    test_finds  text not null default 'errors' check (test_finds in ('errors', 'valid')),
    severity    text not null default 'medium' check (severity in ('low', 'medium', 'high')),
    enabled     boolean not null default true,
    state       text not null default 'ok' check (state in ('ok', 'broken')),
    problem     text check (length(problem) <= 1000),
    row_version int not null default 1,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now(),
    updated_by  text not null,
    constraint quality_rule_problem check ((state = 'broken') = (problem is not null))
);
comment on table quality_rule is
    'A data quality rule (ADR 0056): the items of `scope` that match `test` (test_finds errors) or that do not '
    '(test_finds valid) are wrong. Global: every role reads the rules; only an administrator writes them';
comment on column quality_rule.description is 'What is wrong and how to fix the item, for people';
comment on column quality_rule.category is 'Free text for grouping: ownership, lifecycle, model, sources...';
comment on column quality_rule.scope is
    'A query of the filter engine (v, class, where, text, include_obsolete): the items the rule checks';
comment on column quality_rule.test is 'A filter of the filter engine (a condition), applied inside the scope';
comment on column quality_rule.severity is 'low, medium or high: only for sorting';
comment on column quality_rule.state is
    'ok, or broken when the last run could not run it (problem says why, in words); a broken rule keeps its findings';

create table quality_finding (
    rule_id bigint not null references quality_rule (id) on delete cascade,
    ci_id   uuid not null,  -- a cmdb.ci; no foreign key across modules (ADR 0003)
    org_id  uuid not null,  -- the organization of the item at the last run (party.organization_info)
    since   timestamptz not null default now(),
    primary key (rule_id, ci_id)
);
comment on table quality_finding is
    'An item that breaks a rule, while it does: deleted by the run that finds it right again. Data of the '
    'organization of the item';
comment on column quality_finding.since is 'When a run first found the item wrong: how long it has been wrong';
create index quality_finding_ci on quality_finding (ci_id);
create index quality_finding_org on quality_finding (org_id, rule_id);

create table quality_daily (
    rule_id bigint not null references quality_rule (id) on delete cascade,
    day     date not null,
    org_id  uuid not null,
    checked int not null check (checked >= 0),
    errors  int not null check (errors between 0 and checked),
    primary key (rule_id, day, org_id)
);
comment on table quality_daily is
    'Per day (UTC, the day the run started), rule and organization: the items the rule checked and those in error. '
    'Kept for ever. Data of the organization';
create index quality_daily_day on quality_daily (day, org_id);

create table quality_run (
    id          bigint generated always as identity primary key,
    job_id      bigint,  -- a jobs.job; no foreign key across modules (ADR 0003)
    state       text not null default 'running' check (state in ('running', 'done', 'stopped')),
    started_at  timestamptz not null default now(),
    finished_at timestamptz,
    rules       int not null default 0 check (rules >= 0),
    broken      int check (broken >= 0)
);
comment on table quality_run is
    'One run of the data quality rules: the rules run and broken, never a count of items (those belong to '
    'organizations). `stopped`: its job ended before the run did';
create index quality_run_started on quality_run (started_at desc, id desc);

alter table history drop constraint history_kind_check;
alter table history add constraint history_kind_check check (kind in ('saved_query', 'quality_rule'));

-- 3. Rules -----------------------------------------------------------------------------------------------------------

-- The query of a rule for the engine. With p_errors: the scope and the test together, `where = {"and": [<scope
-- where>, <test>]}` (`{"not": <test>}` when the test finds the valid items; `not` of a test that is not set is true,
-- so an item without the field is wrong). Without p_errors: the items checked, `where = {"and": [<scope where>]}`, so
-- that the scope keeps the same paths in both queries. The columns and the sort of a scope are never read.
create function reporting.rule_query(p_scope jsonb, p_test jsonb, p_test_finds text, p_errors boolean) returns jsonb
language sql immutable as $$
    select (p_scope - array['columns', 'sort', 'where'])
        || case when not p_errors and coalesce(p_scope -> 'where', 'null'::jsonb) = 'null'::jsonb then '{}'::jsonb
                else jsonb_build_object('where', jsonb_build_object('and',
                    case when coalesce(p_scope -> 'where', 'null'::jsonb) = 'null'::jsonb then '[]'::jsonb
                         else jsonb_build_array(p_scope -> 'where') end
                    || case when not p_errors then '[]'::jsonb
                            when p_test_finds = 'errors' then jsonb_build_array(p_test)
                            else jsonb_build_array(jsonb_build_object('not', p_test)) end)) end
$$;

-- What is wrong with a rule, in words (the first error of the engine for the scope, the test, then both together);
-- null when it runs. A rule the engine cannot read at all gives a plain message, never an error.
create function reporting.rule_problem(p_scope jsonb, p_test jsonb, p_test_finds text) returns text
language plpgsql stable as $$
declare
    v_problem text;
begin
    if p_scope ?| array['columns', 'sort'] then
        return 'the scope: a rule has no columns and no sort order';
    end if;
    v_problem := cmdb.filter_check(p_scope) ->> 0;
    if v_problem is not null then
        return 'the scope: ' || v_problem;
    end if;
    v_problem := cmdb.filter_check(jsonb_build_object('v', 1, 'class', p_scope -> 'class', 'where', p_test)) ->> 0;
    if v_problem is not null then
        return 'the test: ' || v_problem;
    end if;
    return cmdb.filter_check(reporting.rule_query(p_scope, p_test, p_test_finds, true)) ->> 0;
exception when others then
    return 'the rule cannot be read';
end $$;

-- The bookkeeping, the rights and the check of a rule. Only an administrator (or a caller without roles: sign-in off)
-- writes rules (CMD03); every write needs a change set (cmdb.current_change_set raises CMD01 without one). The code
-- never changes. A new or changed scope or test must pass the engine's check (CMD01). The run writes only `state`
-- and `problem`: that bookkeeping needs no change set and is not a version (cairn_scoped has no grant to write here).
-- Only the run may do it: the owner with no caller (no roles, no subject) and no change set, as the worker connects.
-- Anyone else who writes only `state` and `problem` must be an administrator and change nothing (a PATCH with no
-- field), else CMD03: a caller who runs as the owner (read isolation off) cannot hide or fake a broken rule.
create function reporting.trg_quality_rule_rules() returns trigger
language plpgsql as $$
declare
    v_actor text;
    v_problem text;
begin
    if tg_op = 'UPDATE'
       and to_jsonb(new) - array['state', 'problem'] = to_jsonb(old) - array['state', 'problem'] then
        if rights.current_roles() is null and rights.caller_subject() is null
           and nullif(current_setting('cmdb.change_set_id', true), '') is null then
            return new;
        end if;
        if not reporting.may_manage() or (new.state, new.problem) is distinct from (old.state, old.problem) then
            raise exception 'only the run of the rules sets the state of a data quality rule' using errcode = 'CMD03';
        end if;
        return new;
    end if;
    select i.actor into v_actor from cmdb.change_set_info i where i.id = cmdb.current_change_set();
    if not reporting.may_manage() then
        raise exception 'only an administrator changes the data quality rules' using errcode = 'CMD03';
    end if;
    if tg_op = 'DELETE' then
        return old;
    end if;
    if tg_op = 'INSERT' then
        new.row_version := 1;
        new.created_at := now();
    else
        if new.id <> old.id or new.code <> old.code or new.created_at <> old.created_at then
            raise exception 'the code of a data quality rule never changes' using errcode = 'CMD01';
        end if;
        new.row_version := old.row_version + 1;
    end if;
    new.updated_at := now();
    new.updated_by := v_actor;
    if tg_op = 'INSERT' or (new.scope, new.test, new.test_finds) is distinct from (old.scope, old.test, old.test_finds)
    then
        v_problem := reporting.rule_problem(new.scope, new.test, new.test_finds);
        if v_problem is not null then
            raise exception 'the rule is not valid: %', v_problem using errcode = 'CMD01';
        end if;
        new.state := 'ok';
        new.problem := null;
    end if;
    return new;
end $$;

create trigger quality_rule_0_rules before insert or update or delete on quality_rule
    for each row execute function reporting.trg_quality_rule_rules();

-- A version of a rule for each write (not for the bookkeeping of the run), in reporting.history. A rule that is
-- turned off, or whose scope or test changed, loses its findings: they were the answers of another rule. Its daily
-- counts stay.
create function reporting.trg_quality_rule_history() returns trigger
language plpgsql as $$
declare
    r reporting.quality_rule;
    v_owner text;
begin
    if tg_op = 'UPDATE' and new.row_version = old.row_version then
        return null;
    end if;
    if tg_op = 'DELETE' then
        r := old;
    else
        r := new;
    end if;
    select coalesce(i.actor_subject, i.actor) into v_owner
    from cmdb.change_set_info i where i.id = cmdb.current_change_set();
    insert into reporting.history (kind, code, row_version, op, change_set_id, owner, visibility, org_id, snapshot)
    values ('quality_rule', r.code, r.row_version, lower(tg_op), cmdb.current_change_set(), v_owner, 'everyone', null,
            jsonb_build_object('name', r.name, 'description', r.description, 'category', r.category,
                               'scope', r.scope, 'test', r.test, 'test_finds', r.test_finds, 'severity', r.severity,
                               'enabled', r.enabled, 'updated_by', r.updated_by));
    if tg_op = 'UPDATE' and ((old.enabled and not new.enabled)
                             or (new.scope, new.test, new.test_finds) is distinct from
                                (old.scope, old.test, old.test_finds)) then
        delete from reporting.quality_finding f where f.rule_id = new.id;
    end if;
    return null;
end $$;

create trigger quality_rule_history after insert or update or delete on quality_rule
    for each row execute function reporting.trg_quality_rule_history();

-- 4. The run (the job reporting.quality_run, as the owner) -----------------------------------------------------------

-- Start a run: a run that still says `running` but whose job is no longer running (or is this job, an earlier
-- attempt) is `stopped`. Returns the new run and the ids of the rules that are on, in order.
create function reporting.quality_start(p_job bigint) returns jsonb
language plpgsql as $$
declare
    v_run bigint;
    v_rules jsonb;
begin
    update reporting.quality_run q set state = 'stopped', finished_at = now()
    where q.state = 'running'
      and (q.job_id is null or q.job_id = p_job
           or not exists (select 1 from jobs.job j where j.id = q.job_id and j.state = 'running'));
    select coalesce(jsonb_agg(r.id order by r.id), '[]'::jsonb) into v_rules
    from reporting.quality_rule r where r.enabled;
    insert into reporting.quality_run (job_id, rules) values (p_job, jsonb_array_length(v_rules))
    returning id into v_run;
    return jsonb_build_object('run_id', v_run, 'rules', v_rules);
end $$;

-- Run one rule for a run: one set-based statement that reads the items checked and the items in error (the two
-- statements of the engine, with the query of the rule as $1), then inserts the new findings (`since` is now), moves
-- the findings of an item whose organization changed, deletes the findings of items that are right again (or deleted,
-- or out of the scope) and writes the counts of the day of the run per organization. A finding that stays is not
-- written. A rule that fails is marked broken with a plain message (the message of the engine, which names a place
-- in the rule and never a value; else only the SQLSTATE), and its findings stay. Two runs of one rule wait for each
-- other (an advisory lock per rule). Each data-modifying part of the statement runs to its end, also when the result
-- does not read it (`uncounted`). Null when the rule is gone or off. The caller sets the time limit
-- (statement_timeout): a rule stopped by it raises query_canceled, which the job notes with quality_rule_failed.
create function reporting.quality_run_rule(p_run bigint, p_rule bigint) returns jsonb
language plpgsql set jit = off as $$
declare
    r reporting.quality_rule;
    v_day date;
    v_query jsonb;
    v_answer jsonb;
    v_state text;
    v_message text;
begin
    perform pg_advisory_xact_lock(1366256964, p_rule::int);  -- 0x516F7564: "Qual"
    select * into r from reporting.quality_rule where id = p_rule and enabled;
    if not found then
        return null;
    end if;
    select (q.started_at at time zone 'UTC')::date into v_day from reporting.quality_run q where q.id = p_run;
    v_day := coalesce(v_day, (now() at time zone 'UTC')::date);
    v_query := reporting.rule_query(r.scope, r.test, r.test_finds, true);
    begin
        execute format($sql$
with checked as materialized (%s),
bad as materialized (%s),
added as (
    insert into reporting.quality_finding (rule_id, ci_id, org_id)
    select $2, b.id, b.org_id from bad b
    on conflict (rule_id, ci_id) do nothing
    returning 1),
moved as (
    update reporting.quality_finding f set org_id = b.org_id
    from bad b
    where f.rule_id = $2 and f.ci_id = b.id and f.org_id <> b.org_id
    returning 1),
fixed as (
    delete from reporting.quality_finding f
    where f.rule_id = $2 and not exists (select 1 from bad b where b.id = f.ci_id)
    returning 1),
per_org as (
    select c.org_id, count(*) as checked, count(b.id) as errors
    from checked c left join bad b on b.id = c.id
    group by c.org_id),
counted as (
    insert into reporting.quality_daily (rule_id, day, org_id, checked, errors)
    select $2, $3, p.org_id, p.checked, p.errors from per_org p
    on conflict (rule_id, day, org_id) do update set checked = excluded.checked, errors = excluded.errors
    returning 1),
uncounted as (
    delete from reporting.quality_daily d
    where d.rule_id = $2 and d.day = $3 and not exists (select 1 from per_org p where p.org_id = d.org_id)
    returning 1)
select jsonb_build_object(
    'rule', $2, 'checked', (select coalesce(sum(p.checked), 0) from per_org p), 'errors', (select count(*) from bad),
    'added', (select count(*) from added), 'moved', (select count(*) from moved),
    'fixed', (select count(*) from fixed), 'organizations', (select count(*) from counted))
$sql$, cmdb.filter_sql(reporting.rule_query(r.scope, r.test, r.test_finds, false), 'ids'),
       cmdb.filter_sql(v_query, 'ids'))
        into v_answer using v_query, p_rule, v_day;
    exception when others then
        get stacked diagnostics v_state = returned_sqlstate, v_message = message_text;
        v_message := case when v_state = 'CMD01' then left(v_message, 900)
                          else 'the rule could not run (error ' || v_state || ')' end;
        update reporting.quality_rule set state = 'broken', problem = v_message
        where id = p_rule and (state, problem) is distinct from ('broken', v_message);
        return jsonb_build_object('rule', p_rule, 'broken', true);
    end;
    update reporting.quality_rule set state = 'ok', problem = null where id = p_rule and state <> 'ok';
    return v_answer;
end $$;

-- A rule that the time limit stopped: broken, with a plain message. Its findings stay.
create function reporting.quality_rule_failed(p_rule bigint, p_message text) returns void
language sql as $$
    update reporting.quality_rule set state = 'broken', problem = left(p_message, 900)
    where id = p_rule and (state, problem) is distinct from ('broken', left(p_message, 900))
$$;

-- End a run: done, with the number of rules that are on and broken now.
create function reporting.quality_finish(p_run bigint) returns jsonb
language sql as $$
    update reporting.quality_run q
    set state = 'done', finished_at = now(),
        broken = (select count(*) from reporting.quality_rule r where r.enabled and r.state = 'broken')
    where q.id = p_run
    returning jsonb_build_object('run_id', q.id, 'rules', q.rules, 'broken', q.broken)
$$;

-- "Run now": queue a job of the run, unless one waits already (then that one). Administrators only (CMD03); needs a
-- change set (who asked). The job belongs to the schedule reporting_quality_run when it exists.
create function reporting.request_quality_run() returns jsonb
language plpgsql as $$
declare
    v_actor text;
    v_job bigint;
begin
    select i.actor into v_actor from cmdb.change_set_info i where i.id = cmdb.current_change_set();
    if not reporting.may_manage() then
        raise exception 'only an administrator runs the data quality rules' using errcode = 'CMD03';
    end if;
    select j.id into v_job from jobs.job j
    where j.kind = 'reporting.quality_run' and j.state = 'queued' order by j.id limit 1;
    if v_job is not null then
        return jsonb_build_object('job_id', v_job, 'queued_already', true);
    end if;
    insert into jobs.job (kind, payload, schedule_name, created_by)
    values ('reporting.quality_run', '{}'::jsonb,
            (select s.name from jobs.job_schedule s where s.name = 'reporting_quality_run'), v_actor)
    returning id into v_job;
    return jsonb_build_object('job_id', v_job, 'queued_already', false);
end $$;

-- 5. Policies and grants ---------------------------------------------------------------------------------------------

-- Rules and runs: global, every role reads them; only the owner writes them (the API as an administrator, the
-- worker). Findings and daily counts: data of the organization of the item, read as the items are.
alter table quality_rule enable row level security;
alter table quality_run enable row level security;
alter table quality_finding enable row level security;
alter table quality_daily enable row level security;
create policy quality_rule_read on quality_rule for select to cairn_scoped using (true);
create policy quality_run_read on quality_run for select to cairn_scoped using (true);
create policy quality_finding_read on quality_finding for select to cairn_scoped
    using (org_id = any ((select rights.read_orgs())::uuid[]));
create policy quality_daily_read on quality_daily for select to cairn_scoped
    using (org_id = any ((select rights.read_orgs())::uuid[]));
grant select on quality_rule, quality_run, quality_finding, quality_daily to cairn_scoped;

-- 6. What the API calls ----------------------------------------------------------------------------------------------

-- The day of the counts: the day (UTC) of the last run that ended.
create function reporting.quality_day() returns date
language sql stable as $$
    select (max(q.started_at) at time zone 'UTC')::date from reporting.quality_run q where q.state = 'done'
$$;

-- The share of items in error, in percent with one decimal; null when nothing was checked.
create function reporting.quality_percent(p_checked numeric, p_errors numeric) returns numeric
language sql immutable as $$
    select case when p_checked > 0 then round(100 * p_errors / p_checked, 1) end
$$;

-- One rule as the API gives it, with its counts of the day of the last run among the items the caller reads (null
-- before the first run).
create function reporting.quality_rule_json(r reporting.quality_rule, p_checked numeric, p_errors numeric)
returns jsonb language sql stable as $$
    select jsonb_build_object(
        'code', r.code, 'name', r.name, 'description', r.description, 'category', r.category, 'scope', r.scope,
        'test', r.test, 'test_finds', r.test_finds, 'severity', r.severity, 'enabled', r.enabled, 'state', r.state,
        'problem', r.problem, 'checked', p_checked, 'errors', p_errors,
        'percent', reporting.quality_percent(p_checked, p_errors),
        'row_version', r.row_version, 'created_at', r.created_at, 'updated_at', r.updated_at,
        'updated_by', r.updated_by)
$$;

-- The counts per rule of the day of the last run, of the organizations the caller reads (the policy of
-- quality_daily) and, with p_orgs, of these only.
create function reporting.quality_counts(p_orgs uuid[]) returns table (rule_id bigint, checked numeric, errors numeric)
language sql stable as $$
    select d.rule_id, sum(d.checked), sum(d.errors)
    from reporting.quality_daily d
    where d.day = reporting.quality_day() and (p_orgs is null or d.org_id = any (p_orgs))
    group by d.rule_id
$$;

-- Every rule, by category and name, with its counts (0 for a rule with no item of these organizations at the last
-- run; null before the first run).
create function reporting.quality_rules_json(p_orgs uuid[]) returns jsonb
language sql stable as $$
    with counts as materialized (select * from reporting.quality_counts(p_orgs))
    select jsonb_build_object(
        'day', reporting.quality_day(),
        'items', coalesce(jsonb_agg(reporting.quality_rule_json(
                              r, case when reporting.quality_day() is not null then coalesce(c.checked, 0) end,
                              case when reporting.quality_day() is not null then coalesce(c.errors, 0) end)
                          order by lower(r.category), lower(r.name), r.code), '[]'::jsonb))
    from reporting.quality_rule r left join counts c on c.rule_id = r.id
$$;

-- One rule with its counts; null when there is no such rule.
create function reporting.quality_rule_get(p_code text, p_orgs uuid[]) returns jsonb
language sql stable as $$
    select reporting.quality_rule_json(
        r, case when reporting.quality_day() is not null then coalesce(c.checked, 0) end,
        case when reporting.quality_day() is not null then coalesce(c.errors, 0) end)
    from reporting.quality_rule r
    left join reporting.quality_counts(p_orgs) c on c.rule_id = r.id
    where r.code = p_code
$$;

-- Create a rule from the fields of p_rule (code, name, description, category, scope, test, test_finds, severity,
-- enabled). The trigger checks the rights (CMD03) and the queries (CMD01); a code that is taken is CMD05 (409).
create function reporting.create_quality_rule(p_rule jsonb) returns jsonb
language plpgsql as $$
declare
    r reporting.quality_rule;
begin
    insert into reporting.quality_rule (code, name, description, category, scope, test, test_finds, severity, enabled,
                                        updated_by)
    values (p_rule ->> 'code', p_rule ->> 'name', p_rule ->> 'description', coalesce(p_rule ->> 'category', 'other'),
            p_rule -> 'scope', p_rule -> 'test', coalesce(p_rule ->> 'test_finds', 'errors'),
            coalesce(p_rule ->> 'severity', 'medium'), coalesce((p_rule ->> 'enabled')::boolean, true), '')
    returning * into r;
    return reporting.quality_rule_json(r, null, null);
exception when unique_violation then
    raise exception 'a data quality rule with this code exists already' using errcode = 'CMD05';
end $$;

-- Change a rule: p_changes holds the keys to change. Null when there is no such rule; `{"stale": true}` when
-- p_row_version is given and the rule changed since; CMD03 for a caller who is not an administrator (the trigger).
create function reporting.update_quality_rule(p_code text, p_changes jsonb, p_row_version int) returns jsonb
language plpgsql as $$
declare
    r reporting.quality_rule;
begin
    select * into r from reporting.quality_rule q where q.code = p_code;
    if not found then
        return null;
    end if;
    if not reporting.may_manage() then
        raise exception 'only an administrator changes the data quality rules' using errcode = 'CMD03';
    end if;
    if p_row_version is not null and p_row_version <> r.row_version then
        return jsonb_build_object('stale', true);
    end if;
    update reporting.quality_rule q
    set name = coalesce(p_changes ->> 'name', q.name),
        description = case when p_changes ? 'description' then p_changes ->> 'description' else q.description end,
        category = coalesce(p_changes ->> 'category', q.category),
        scope = coalesce(p_changes -> 'scope', q.scope),
        test = coalesce(p_changes -> 'test', q.test),
        test_finds = coalesce(p_changes ->> 'test_finds', q.test_finds),
        severity = coalesce(p_changes ->> 'severity', q.severity),
        enabled = coalesce((p_changes ->> 'enabled')::boolean, q.enabled)
    where q.id = r.id;
    return reporting.quality_rule_get(p_code, null);
end $$;

-- Delete a rule with its findings and its daily counts. Null when there is no such rule; CMD03 for a caller who is
-- not an administrator (the trigger).
create function reporting.delete_quality_rule(p_code text) returns boolean
language plpgsql as $$
begin
    delete from reporting.quality_rule where code = p_code;
    if not found then
        return null;
    end if;
    return true;
end $$;

-- The summary of the data quality, among the items the caller reads (the policies of quality_daily) and, with
-- p_orgs, of these organizations: the counts of the day of the last run in total and per rule, per organization
-- with p_by_org, and with p_days > 0 the counts per day of the last p_days days with a run (in total, and per rule).
-- `checked` counts an item once per rule that checks it.
create function reporting.quality_summary_json(p_orgs uuid[], p_by_org boolean, p_days int) returns jsonb
language sql stable as $$
    with last as (select reporting.quality_day() as day),
    run_days as (
        select distinct (q.started_at at time zone 'UTC')::date as day
        from reporting.quality_run q, last l
        where q.state = 'done' and p_days > 0 and (q.started_at at time zone 'UTC')::date > l.day - p_days),
    chosen as materialized (
        select d.* from reporting.quality_daily d
        where (p_orgs is null or d.org_id = any (p_orgs))
          and (d.day = (select l.day from last l) or d.day in (select y.day from run_days y))),
    today as (select c.* from chosen c where c.day = (select l.day from last l)),
    per_rule as (
        select r.id, r.code, r.name, r.category, r.severity, r.enabled, r.state,
               case when (select l.day from last l) is not null
                    then coalesce((select sum(t.checked) from today t where t.rule_id = r.id), 0) end as checked,
               case when (select l.day from last l) is not null
                    then coalesce((select sum(t.errors) from today t where t.rule_id = r.id), 0) end as errors
        from reporting.quality_rule r),
    trend as (
        select y.day, c.rule_id, coalesce(sum(c.checked), 0) as checked, coalesce(sum(c.errors), 0) as errors
        from run_days y left join chosen c on c.day = y.day
        group by y.day, c.rule_id)
    select jsonb_build_object(
        'day', (select l.day from last l),
        'last_run', (select jsonb_build_object('id', q.id, 'state', q.state, 'started_at', q.started_at,
                                               'finished_at', q.finished_at, 'rules', q.rules, 'broken', q.broken)
                     from reporting.quality_run q order by q.started_at desc, q.id desc limit 1),
        'checked', (select coalesce(sum(t.checked), 0) from today t),
        'errors', (select coalesce(sum(t.errors), 0) from today t),
        'rules', (select coalesce(jsonb_agg(jsonb_build_object(
                      'code', p.code, 'name', p.name, 'category', p.category, 'severity', p.severity,
                      'enabled', p.enabled, 'state', p.state, 'checked', p.checked, 'errors', p.errors,
                      'percent', reporting.quality_percent(p.checked, p.errors),
                      'trend', (select coalesce(jsonb_agg(jsonb_build_object(
                                    'day', y.day,
                                    'checked', coalesce((select t.checked from trend t
                                                         where t.day = y.day and t.rule_id = p.id), 0),
                                    'errors', coalesce((select t.errors from trend t
                                                        where t.day = y.day and t.rule_id = p.id), 0))
                                    order by y.day), '[]'::jsonb)
                                from run_days y))
                      order by lower(p.category), lower(p.name), p.code), '[]'::jsonb)
                  from per_rule p),
        'organizations', case when p_by_org then
            (select coalesce(jsonb_agg(jsonb_build_object(
                         'id', o.org_id, 'name', party.organization_name(o.org_id), 'checked', o.checked,
                         'errors', o.errors, 'percent', reporting.quality_percent(o.checked, o.errors))
                     order by o.errors desc, o.org_id), '[]'::jsonb)
             from (select t.org_id, sum(t.checked) as checked, sum(t.errors) as errors
                   from today t group by t.org_id) o) end,
        'trend', (select coalesce(jsonb_agg(jsonb_build_object('day', s.day, 'checked', s.checked,
                                                               'errors', s.errors) order by s.day), '[]'::jsonb)
                  from (select t.day, sum(t.checked) as checked, sum(t.errors) as errors
                        from trend t group by t.day) s))
$$;

-- The last runs, newest first.
create function reporting.quality_runs_json(p_limit int) returns jsonb
language sql stable as $$
    select coalesce(jsonb_agg(jsonb_build_object(
               'id', q.id, 'state', q.state, 'started_at', q.started_at, 'finished_at', q.finished_at,
               'rules', q.rules, 'broken', q.broken) order by q.started_at desc, q.id desc), '[]'::jsonb)
    from (select * from reporting.quality_run q order by q.started_at desc, q.id desc limit p_limit) q
$$;

-- 7. Seeded rules and the schedule -----------------------------------------------------------------------------------

-- Six example rules (design question 9): on, severity medium. Written before any change set exists, so they have no
-- version in reporting.history. A rule whose model is not here (an administrator removed a type or a role) is
-- stored as broken, with the message of the engine.
alter table quality_rule disable trigger quality_rule_0_rules;
alter table quality_rule disable trigger quality_rule_history;
insert into quality_rule (code, name, description, category, scope, test, test_finds, updated_by)
values
    ('application-without-owner', 'Active application with no owner',
     'An active application must have an owner contact. Add the person or team who owns it.', 'ownership',
     '{"v": 1, "class": "application", "where": {"field": "lifecycle", "op": "eq", "value": "active"}}',
     '{"contact": "owner"}', 'valid', 'migration 0061'),
    ('critical-service-without-support', 'Critical business service with no support team',
     'A business service of criticality critical must have a support team. Add the team that supports it.',
     'ownership',
     '{"v": 1, "class": "business_service", "where": {"field": "criticality", "op": "eq", "value": "critical"}}',
     '{"contact": "support_team"}', 'valid', 'migration 0061'),
    ('server-without-location', 'Active server with no location',
     'An active server must be located in a place (a datacenter, a room or a rack). Link it with "located in".',
     'location',
     '{"v": 1, "class": "server", "where": {"field": "lifecycle", "op": "eq", "value": "active"}}',
     '{"rel": "located_in", "direction": "out"}', 'valid', 'migration 0061'),
    ('active-past-end-of-support', 'Active item past its end of support',
     'The model or the operating system of this active item is no longer supported. Plan an upgrade or retire it.',
     'model',
     '{"v": 1, "where": {"field": "lifecycle", "op": "eq", "value": "active"}}',
     '{"field": "eol_status", "op": "eq", "value": "ended"}', 'errors', 'migration 0061'),
    ('not-seen-for-30-days', 'Item of a source not seen for 30 days',
     'A source reported this item before, but not in the last 30 days. Check that it still exists, or retire it.',
     'sources',
     '{"v": 1, "where": {"field": "last_seen_at", "op": "is_set", "value": true}}',
     '{"field": "last_seen_at", "op": "older_than", "value": "P30D"}', 'errors', 'migration 0061'),
    ('virtual-machine-without-host', 'Virtual machine that runs on no host',
     'An active virtual machine must run on a host. Link it to its host with "runs on".', 'relationships',
     '{"v": 1, "class": "virtual_machine", "where": {"field": "lifecycle", "op": "eq", "value": "active"}}',
     '{"rel": "runs_on", "direction": "out"}', 'valid', 'migration 0061');
update quality_rule r set state = 'broken', problem = p.problem
from (select q.id, reporting.rule_problem(q.scope, q.test, q.test_finds) as problem from quality_rule q) p
where p.id = r.id and p.problem is not null;
alter table quality_rule enable trigger quality_rule_0_rules;
alter table quality_rule enable trigger quality_rule_history;

-- Every night at 02:30 UTC, after the nightly jobs of the sources and before the working day.
insert into jobs.job_schedule (name, kind, description, payload, cron, updated_by)
values ('reporting_quality_run', 'reporting.quality_run',
        'Run the data quality rules on the whole CMDB and keep the counts of the day', '{}', '30 2 * * *',
        'migration 0061');
