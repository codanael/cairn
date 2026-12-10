-- Reconciliation, step 9: the connector toolkit and the sync of people and teams (roadmap 4.5, part 1, ADR 0035).
--
-- 1. `party.sync_parties(rows)`, published by the party module: one set-based upsert of a batch of people, teams and
--    memberships from a directory. It runs as the caller, so every trigger of the party module runs (rights, rules,
--    the check of writes, versions and history with the change set of the transaction). A person or a team is found
--    by its external id, then (a person) by its username; never by its name. Nothing is deleted: `active: false`
--    deactivates a person or a team, `present: false` removes a membership (its history stays). The function never
--    writes the Keycloak subject. A row that a rule refuses is an error of that row: the batch goes on, one row at a
--    time. With the check of writes on, only an administrator changes the members of a team that holds access grants
--    (migration 0016, trg_grants_guard): for any other caller such a change is a refused row (owner question 7).
-- 2. Records of the types `person`, `team` and `membership` (recon.party_types) are not items: the steps that map,
--    match and plan items leave them out (recon.prepare_run), and once the run may apply (after the safety stop and
--    the approvals, as for items), the job `recon.run` sends them to party.sync_parties in batches
--    (recon.sync_party_batch), as the source, with change sets of origin `sync`. recon never writes the party tables
--    itself. Claims are not used for people and teams: the directory is the one source of the fields it gives. A
--    person or team record missing from full runs, after the grace of the source, deactivates its party; a missing
--    membership record removes the membership (the source's policy `nothing` leaves them). The organization of a
--    person or team: the first owner rule of the source that fits, else the organization the record names (a name or
--    a path), else, for a new one only, the source's own organization.
-- 3. A connector source runs on a schedule: the setting `schedule` of its settings (a 5-field cron expression, UTC)
--    keeps one row of jobs.job_schedule (`recon_collect_<code>`, kind `recon.collect`, the source code in its
--    payload), so the Jobs page shows it, turns it off and runs it now (ADR 0010). Clearing the setting deletes the
--    row (the jobs it made stay).
--
-- Replaces recon.prepare_run of migration 0038.
--
-- No function here is SECURITY DEFINER: everything runs as the caller (the run as its source).
--
-- Undo: drop the trigger source_config_schedule and the functions recon.trg_source_config_schedule,
-- recon.sync_party_batch, recon.party_pending, recon.party_due, recon.party_types, party.sync_parties and
-- party.sync_rows; delete the rows of jobs.job_schedule of kind `recon.collect`; create recon.prepare_run again from
-- migration 0038. People and teams written by syncs stay, with their history.

-- 1. The party module publishes a sync of people and teams ------------------------------------------------------------

set local search_path = party, public;

-- One batch of people, teams and memberships, set-based (the body of party.sync_parties; do not call it alone: a rule
-- that refuses one row fails the whole call). See sync_parties for the rows. Persons first, then teams, then
-- memberships, so a membership finds the people and teams of the same batch. Returns
-- `[{n, party_id, result, message}]`, in the order of `n`; `result` is created, updated, unchanged, deactivated,
-- removed or error. A message on a row that is not an error is a remark (a manager not known yet).
create function sync_rows(p_rows jsonb)
returns jsonb language plpgsql set search_path = party, public as $$
declare
    roles text[] := rights.current_roles();
    checked boolean := roles is not null and not 'admin' = any (roles) and rights.scope_checked();
    done jsonb;
begin
    if to_regclass('pg_temp.party_sync_row') is null then
        create temp table party_sync_row (
            n           int primary key,
            kind        text,
            ext         text,
            username    text,
            name        text,
            email       text,
            org         uuid,
            default_org uuid,
            manager_ext text,
            active      boolean not null,
            team_ext    text,
            person_ext  text,
            role        text not null,
            present     boolean not null,
            given       jsonb not null,
            party_id    uuid,
            team_id     uuid,
            person_id   uuid,
            manager_id  uuid,
            result      text,
            message     text
        ) on commit drop;
    end if;
    delete from party_sync_row;
    insert into party_sync_row (n, kind, ext, username, name, email, org, default_org, manager_ext, active, team_ext,
                                person_ext, role, present, given)
    select coalesce((e.v ->> 'n')::int, e.i::int), e.v ->> 'kind', nullif(btrim(e.v ->> 'external_id'), ''),
           nullif(btrim(e.v ->> 'username'), ''), nullif(btrim(e.v ->> 'name'), ''),
           nullif(btrim(e.v ->> 'email'), ''), (e.v ->> 'organization_id')::uuid,
           (e.v ->> 'default_organization_id')::uuid, nullif(btrim(e.v ->> 'manager_external_id'), ''),
           e.v -> 'active' is distinct from 'false'::jsonb, nullif(btrim(e.v ->> 'team_external_id'), ''),
           nullif(btrim(e.v ->> 'person_external_id'), ''), coalesce(nullif(btrim(e.v ->> 'role'), ''), 'member'),
           e.v -> 'present' is distinct from 'false'::jsonb, e.v
    from jsonb_array_elements(p_rows) with ordinality as e(v, i);

    -- 1. Rows that cannot be read. Messages name no one: names are personal data.
    update party_sync_row s set result = 'error', message = v.message
    from (select x.n,
                 case when x.kind is null or x.kind not in ('person', 'team', 'membership')
                          then 'unknown kind of row: person, team or membership'
                      when x.kind <> 'membership' and x.ext is null then 'a person or a team needs an external id'
                      when x.kind = 'membership' and (x.team_ext is null or x.person_ext is null)
                          then 'a membership names its team and its person'
                      when x.kind = 'membership' and x.role not in ('member', 'lead')
                          then 'the role of a member is member or lead'
                      when x.kind = 'person' and x.email is not null and x.email !~ '^[^@[:space:]]+@[^@[:space:]]+$'
                          then 'the email address is not valid'
                 end as message
          from party_sync_row x) v
    where s.n = v.n and v.message is not null;
    update party_sync_row s set result = 'error', message = 'the batch has this person, team or membership twice'
    where s.result is null
      and exists (select 1 from party_sync_row o
                  where o.n < s.n and o.result is null and o.kind = s.kind
                    and case when s.kind = 'membership' then (o.team_ext, o.person_ext) = (s.team_ext, s.person_ext)
                             else o.ext = s.ext end);

    -- 2. People and teams: by external id, then a person by username. Never by name.
    update party_sync_row s set party_id = p.id
    from party p
    where s.result is null and s.kind in ('person', 'team') and p.kind = s.kind and p.external_id = s.ext;
    update party_sync_row s set
        party_id = case when p.external_id is null then p.id end,
        result = case when p.external_id is not null then 'error' end,
        message = case when p.external_id is not null
                       then 'the username belongs to another person of the directory' end
    from party p
    where s.result is null and s.party_id is null and s.kind = 'person' and s.username is not null
      and p.kind = 'person' and lower(p.username) = lower(s.username);
    update party_sync_row s set result = 'error', party_id = null,
        message = 'two rows of the batch are the same person'
    where s.result is null and s.party_id is not null
      and exists (select 1 from party_sync_row o where o.n < s.n and o.result is null and o.party_id = s.party_id);

    -- 3. New people and teams. A row that deactivates a party that does not exist changes nothing.
    update party_sync_row s set
        result = case when not s.active then 'unchanged' else 'error' end,
        message = case when not s.active then null
                       when s.name is null then 'a new person or team needs a name'
                       else 'a team needs an organization' end
    where s.result is null and s.kind in ('person', 'team') and s.party_id is null
      and (not s.active or s.name is null or (s.kind = 'team' and coalesce(s.org, s.default_org) is null));
    with created as (
        insert into party (kind, name, parent_id, email, username, external_id)
        select s.kind, s.name, coalesce(s.org, s.default_org), case when s.kind = 'person' then s.email end,
               case when s.kind = 'person' then s.username end, s.ext
        from party_sync_row s
        where s.result is null and s.kind in ('person', 'team') and s.party_id is null
        order by s.n
        returning id, kind, external_id)
    update party_sync_row s set party_id = c.id, result = 'created'
    from created c
    where s.result is null and s.kind = c.kind and s.ext = c.external_id;

    -- 4. People and teams that exist: the fields the row gives (a field it leaves out keeps its value; the organization
    --    only when the row names one). An update that changes nothing writes no version (party.trg_version).
    with before as (
        select p.id, p.active, p.row_version
        from party p
        where p.id in (select s.party_id from party_sync_row s
                       where s.result is null and s.kind in ('person', 'team') and s.party_id is not null)),
    changed as (
        update party p set
            name = coalesce(s.name, p.name),
            parent_id = case when s.given ? 'organization_id' then s.org else p.parent_id end,
            email = case when s.kind = 'person' and s.given ? 'email' then s.email else p.email end,
            username = case when s.kind = 'person' and s.given ? 'username' then s.username else p.username end,
            external_id = s.ext,
            active = s.active
        from party_sync_row s
        where s.party_id = p.id and s.result is null and s.kind in ('person', 'team')
        returning p.id, p.active, p.row_version)
    update party_sync_row s set
        result = case when c.row_version = b.row_version then 'unchanged'
                      when b.active and not c.active then 'deactivated'
                      else 'updated' end
    from changed c
    join before b on b.id = c.id
    where s.party_id = c.id and s.result is null and s.kind in ('person', 'team');

    -- 5. Managers: a person, by external id. One not known yet (later in the list) is set by a later call.
    update party_sync_row s set manager_id = m.id
    from party m
    where s.kind = 'person' and s.result in ('created', 'updated', 'unchanged') and s.manager_ext is not null
      and m.kind = 'person' and m.external_id = s.manager_ext;
    update party_sync_row s set message = 'the manager is not known yet: a later sync sets it'
    where s.kind = 'person' and s.result in ('created', 'updated', 'unchanged') and s.manager_ext is not null
      and s.manager_id is null;
    with changed as (
        update party p set manager_id = s.manager_id
        from party_sync_row s
        where s.party_id = p.id and s.kind = 'person' and s.result in ('created', 'updated', 'unchanged')
          and s.given ? 'manager_external_id' and (s.manager_ext is null or s.manager_id is not null)
          and p.manager_id is distinct from s.manager_id
        returning p.id)
    update party_sync_row s set result = 'updated'
    from changed c
    where s.party_id = c.id and s.result = 'unchanged';

    -- 6. Memberships: the team and the person by external id.
    update party_sync_row s set
        team_id = (select t.id from party t where t.kind = 'team' and t.external_id = s.team_ext),
        person_id = (select p.id from party p where p.kind = 'person' and p.external_id = s.person_ext)
    where s.result is null and s.kind = 'membership';
    update party_sync_row s set
        result = case when s.present then 'error' else 'unchanged' end,
        message = case when not s.present then null
                       when s.team_id is null then 'the team of the membership is not known'
                       else 'the person of the membership is not known' end
    where s.result is null and s.kind = 'membership' and (s.team_id is null or s.person_id is null);
    -- With the check of writes on, the members of a team that holds access grants change only by an administrator
    -- (the trigger trg_grants_guard says the same): a refused row, not a refused batch. A new role is not a change of
    -- members.
    update party_sync_row s set result = 'error',
        message = 'only an administrator can change the members of a team with access grants'
    where checked and s.result is null and s.kind = 'membership'
      and s.present <> exists (select 1 from team_member m where m.team_id = s.team_id and m.person_id = s.person_id)
      and rights.party_has_grants(s.team_id);
    with removed as (
        delete from team_member m
        using party_sync_row s
        where s.result is null and s.kind = 'membership' and not s.present
          and m.team_id = s.team_id and m.person_id = s.person_id
        returning m.team_id, m.person_id)
    update party_sync_row s set result = 'removed'
    from removed g
    where s.result is null and s.kind = 'membership' and (s.team_id, s.person_id) = (g.team_id, g.person_id);
    with changed as (
        update team_member m set role = s.role
        from party_sync_row s
        where s.result is null and s.kind = 'membership' and s.present
          and m.team_id = s.team_id and m.person_id = s.person_id and m.role <> s.role
        returning m.team_id, m.person_id)
    update party_sync_row s set result = 'updated'
    from changed g
    where s.result is null and s.kind = 'membership' and (s.team_id, s.person_id) = (g.team_id, g.person_id);
    with added as (
        insert into team_member (team_id, person_id, role)
        select s.team_id, s.person_id, s.role
        from party_sync_row s
        where s.result is null and s.kind = 'membership' and s.present
          and not exists (select 1 from team_member m where m.team_id = s.team_id and m.person_id = s.person_id)
        order by s.n
        returning team_id, person_id)
    update party_sync_row s set result = 'created'
    from added g
    where s.result is null and s.kind = 'membership' and (s.team_id, s.person_id) = (g.team_id, g.person_id);
    update party_sync_row set result = 'unchanged' where result is null;

    select coalesce(jsonb_agg(jsonb_build_object('n', s.n, 'party_id', s.party_id, 'result', s.result,
                                                 'message', s.message) order by s.n), '[]')
    into done
    from party_sync_row s;
    return done;
end $$;

-- Sync a batch of people, teams and memberships from a directory (published by the party module for the recon module,
-- roadmap 4.5). Runs as the caller, inside a change set (cmdb.begin_change): the rights (admin or importer), the
-- rules, the check of writes and the history of the party module apply. p_rows is a JSON array of at most 5,000 rows,
-- each with a number `n` (unique in the batch; the position when left out) and a `kind`:
-- - `person`: `external_id` (required), `username`, `name`, `email`, `organization_id`, `manager_external_id`,
--   `active`, and `default_organization_id` (the organization of a new person who names none);
-- - `team`: `external_id` (required), `name`, `organization_id`, `active`, `default_organization_id`;
-- - `membership`: `team_external_id`, `person_external_id`, `role` (member or lead), `present` (false removes it).
-- A field left out keeps its value; `active` and `present` default to true. A `keycloak_subject` is never read.
-- The rows go set-based; when a rule refuses one of them, the batch is done again one row at a time (people, then
-- teams, then memberships), and each refused row says why. Returns `[{n, party_id, result, message}]` by `n`.
create function sync_parties(p_rows jsonb)
returns jsonb language plpgsql set search_path = party, public as $$
declare
    done jsonb := '[]';
    one jsonb;
begin
    if jsonb_typeof(p_rows) is distinct from 'array' then
        raise exception 'the rows of a sync are a JSON array' using errcode = 'CMD01';
    end if;
    if jsonb_array_length(p_rows) > 5000 then
        raise exception 'a sync takes at most 5000 rows per call' using errcode = 'CMD01';
    end if;
    begin
        return sync_rows(p_rows);
    exception
        when sqlstate 'CMD01' or sqlstate 'CMD03' or sqlstate 'CMD05' or insufficient_privilege or data_exception
             or integrity_constraint_violation then
            null;  -- one row was refused: the batch again, one row at a time
    end;
    for one in
        select e.v || jsonb_build_object('n', coalesce((e.v ->> 'n')::int, e.i::int))
        from jsonb_array_elements(p_rows) with ordinality as e(v, i)
        order by case e.v ->> 'kind' when 'person' then 1 when 'team' then 2 else 3 end, e.i
    loop
        begin
            done := done || sync_rows(jsonb_build_array(one));
        exception
            when sqlstate 'CMD01' or sqlstate 'CMD03' or sqlstate 'CMD05' or insufficient_privilege or data_exception
                 or integrity_constraint_violation then
                done := done || jsonb_build_array(jsonb_build_object(
                    'n', one -> 'n', 'party_id', null, 'result', 'error', 'message', left(sqlerrm, 500)));
        end;
    end loop;
    return (select coalesce(jsonb_agg(x order by (x ->> 'n')::int), '[]') from jsonb_array_elements(done) x);
end $$;

-- 2. Records of people and teams in a run ---------------------------------------------------------------------------

set local search_path = recon, public;

-- The record types that are people, teams and memberships, not items: party.sync_parties writes them.
create function party_types()
returns text[] language sql immutable set search_path = recon, public as $$
    select array['person', 'team', 'membership']
$$;

-- Does the record x of a party type, seen by run p_run, need a sync? It is new or changed since its last sync, its
-- last sync refused it or left a remark (a manager not known yet), or it was missing before (its party was
-- deactivated). A record the run synced already does not (the step is safe to run again).
create function party_due(x source_record, p_run bigint)
returns boolean language sql stable set search_path = recon, public as $$
    select x.processed_run is distinct from p_run
       and (x.processed_run is null or x.processed_run < x.last_changed_run or x.status in ('new', 'error')
            or x.message is not null or x.dropped_run is not null)
$$;

-- Has the applying run p_run people, teams or memberships left to sync: records it saw that need a sync, or missing
-- records whose grace is over and that the source does not keep (policy `nothing`)? Read by the worker before each
-- batch, so a run with nothing to sync opens no change set.
create function party_pending(p_run bigint)
returns boolean language sql stable set search_path = recon, public as $$
    select exists (select 1 from run r
                   join source_record x on x.source_id = r.source_id and x.last_seen_run = r.id
                   where r.id = p_run and r.state = 'applying' and x.record_type = any (party_types())
                     and party_due(x, r.id))
        or exists (select 1 from run r
                   join run_item i on i.run_id = r.id
                   join source_record x on x.id = i.record_id
                   where r.id = p_run and r.state = 'applying' and x.record_type = any (party_types())
                     and i.missing_policy is not null and i.missing_policy <> 'nothing' and i.result is null)
$$;

-- Sync the next batch of at most p_size people, teams and memberships of the applying run p_run with
-- party.sync_parties: first the records the run saw that need a sync (people, then teams, then memberships), then the
-- missing records whose grace is over (a person or a team is deactivated, a membership removed). Runs as the source, in
-- a change set of origin `sync` (the job opens it). The fields of a record keep the party module's names: `name`,
-- `username`, `email`, `external_id` (default: the key of the record), `manager` (the key of the person record of the
-- manager), `organization` (a name or a path), `active` (false: deactivated); a membership has `team` and `person`
-- (keys of records of the source) and `role`. The organization: the first owner rule of the source that fits, else
-- the one the record names, else (a new person or team only) the source's own. Each record keeps its party, its
-- status (created, matched or error) and a message; the run counts them (party_created, party_updated,
-- party_unchanged, party_deactivated, party_removed, party_error). Safe to run again. Returns
-- `{run_id, state, synced}`.
create function sync_party_batch(p_run bigint, p_size int)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := job_run(p_run);
    s source;
    size int := greatest(1, least(coalesce(p_size, 1000), 5000));
    v_rows jsonb;
    done jsonb;
    n int;
begin
    if r.state <> 'applying' then
        return jsonb_build_object('run_id', r.id, 'state', r.state, 'synced', 0);
    end if;
    select * into s from source where id = r.source_id;
    if to_regclass('pg_temp.recon_party_batch') is null then
        create temp table recon_party_batch (
            record_id   bigint primary key,
            n           int not null,
            record_type text not null,
            key         text not null,
            payload     jsonb not null,
            missing     boolean not null,
            org_id      uuid,
            org_text    text,
            org_given   boolean not null default false,
            sync_row    jsonb,
            party_id    uuid,
            result      text,
            message     text
        ) on commit drop;
    end if;
    delete from recon_party_batch;

    insert into recon_party_batch (record_id, n, record_type, key, payload, missing)
    with todo as (
        select x.id, x.record_type, x.external_key, x.payload, false as missing
        from source_record x
        where x.source_id = s.id and x.last_seen_run = r.id and x.record_type = any (party_types())
          and party_due(x, r.id)
        union all
        select x.id, x.record_type, x.external_key, x.payload, true
        from run_item i
        join source_record x on x.id = i.record_id
        where i.run_id = r.id and x.record_type = any (party_types())
          and i.missing_policy is not null and i.missing_policy <> 'nothing' and i.result is null)
    select t.id, row_number() over (order by t.missing, array_position(party_types(), t.record_type), t.id),
           t.record_type, t.external_key, t.payload, t.missing
    from todo t
    order by t.missing, array_position(party_types(), t.record_type), t.id
    limit size;
    get diagnostics n = row_count;
    if n = 0 then
        return jsonb_build_object('run_id', r.id, 'state', r.state, 'synced', 0);
    end if;

    -- The organization of a person or a team the run saw: owner rules first (as prepare_run), then the record.
    with hit as (
        select distinct on (b.record_id) b.record_id, o.match, o.org_id,
               nullif(btrim(b.payload #>> string_to_array(o.from_field, '.')), '') as field
        from recon_party_batch b
        join org_rule o on o.source_id = s.id
         and case o.match
                 when 'equals' then (b.payload #>> string_to_array(o.from_field, '.')) = o.value
                 when 'prefix' then starts_with(b.payload #>> string_to_array(o.from_field, '.'), o.value)
                 else nullif(btrim(b.payload #>> string_to_array(o.from_field, '.')), '') is not null end
        where not b.missing and b.record_type <> 'membership'
        order by b.record_id, o.priority)
    update recon_party_batch b set
        org_id = h.org_id,
        org_text = case when h.match = 'org_path' then h.field end,
        org_given = true
    from hit h
    where b.record_id = h.record_id;
    update recon_party_batch b set org_text = nullif(btrim(b.payload ->> 'organization'), ''), org_given = true
    where not b.org_given and not b.missing and b.record_type <> 'membership'
      and nullif(btrim(b.payload ->> 'organization'), '') is not null;
    -- A name or a path of an organization among those the source may read, as in prepare_run.
    if exists (select 1 from recon_party_batch where org_text is not null) then
        with recursive tree(id, name, path) as (
            select o.id, o.name, lower(o.name)
            from party.organization_info o
            where o.active
              and (o.parent_id is null
                   or not exists (select 1 from party.organization_info x where x.id = o.parent_id))
            union all
            select o.id, o.name, t.path || '/' || lower(o.name)
            from party.organization_info o join tree t on o.parent_id = t.id where o.active),
        asked as (
            select distinct b.org_text,
                   lower(array_to_string(array(select btrim(p) from unnest(string_to_array(b.org_text, '/')) p),
                                         '/')) as path
            from recon_party_batch b where b.org_text is not null),
        found as (
            select a.org_text,
                   (select array_agg(t.id) from tree t where t.path = a.path) as by_path,
                   (select array_agg(t.id) from tree t where lower(t.name) = lower(a.org_text)) as by_name
            from asked a)
        update recon_party_batch b set
            org_id = case when cardinality(f.by_path) = 1 then f.by_path[1]
                          when cardinality(f.by_name) = 1 then f.by_name[1] end,
            message = case
                when cardinality(f.by_path) = 1 or cardinality(f.by_name) = 1 then null
                when cardinality(f.by_name) > 1 then format(
                    'several active organizations are named "%s": give its path from the root', left(b.org_text, 200))
                else format('unknown organization "%s"', left(b.org_text, 200)) end
        from found f
        where b.org_text = f.org_text;
    end if;
    -- The source writes people and teams only in the organizations it may write.
    update recon_party_batch b set message = 'the source has no write access to this organization'
    where b.message is null and b.org_id is not null and not rights.scope_all() and not rights.may_write_org(b.org_id);

    -- The rows of party.sync_parties: the fields the record gives, in the party module's names.
    update recon_party_batch b set sync_row = case
        when b.record_type = 'membership' then jsonb_build_object(
            'n', b.n, 'kind', 'membership',
            'team_external_id', coalesce((select coalesce(nullif(btrim(t.payload ->> 'external_id'), ''),
                                                          t.external_key)
                                          from source_record t
                                          where t.source_id = s.id and t.record_type = 'team'
                                            and t.external_key = b.payload ->> 'team'), b.payload ->> 'team'),
            'person_external_id', coalesce((select coalesce(nullif(btrim(p.payload ->> 'external_id'), ''),
                                                            p.external_key)
                                            from source_record p
                                            where p.source_id = s.id and p.record_type = 'person'
                                              and p.external_key = b.payload ->> 'person'), b.payload ->> 'person'),
            'role', b.payload ->> 'role',
            'present', not b.missing)
        else jsonb_build_object(
            'n', b.n, 'kind', b.record_type,
            'external_id', coalesce(nullif(btrim(b.payload ->> 'external_id'), ''), b.key),
            'default_organization_id', s.org_id,
            'active', not b.missing and b.payload -> 'active' is distinct from 'false'::jsonb)
            || case when b.missing then '{}'::jsonb
                    else coalesce((select jsonb_object_agg(f.k, b.payload ->> f.k)
                                   from unnest(array['name', 'username', 'email']) f(k)
                                   where b.payload ? f.k), '{}') end
            || case when b.org_id is not null then jsonb_build_object('organization_id', b.org_id)
                    else '{}'::jsonb end
            || case when b.record_type = 'person' and not b.missing and b.payload ? 'manager'
                    then jsonb_build_object('manager_external_id', coalesce(
                             (select coalesce(nullif(btrim(m.payload ->> 'external_id'), ''), m.external_key)
                              from source_record m
                              where m.source_id = s.id and m.record_type = 'person'
                                and m.external_key = b.payload ->> 'manager'), b.payload ->> 'manager'))
                    else '{}'::jsonb end
        end
    where b.message is null;

    select coalesce(jsonb_agg(b.sync_row order by b.n), '[]') into v_rows
    from recon_party_batch b
    where b.sync_row is not null;
    done := case when jsonb_array_length(v_rows) > 0 then party.sync_parties(v_rows) else '[]'::jsonb end;
    update recon_party_batch b set
        party_id = (e ->> 'party_id')::uuid,
        result = e ->> 'result',
        message = e ->> 'message'
    from jsonb_array_elements(done) e
    where b.n = (e ->> 'n')::int and b.sync_row is not null;
    update recon_party_batch set result = 'error' where result is null;

    -- What the records keep: the party, the status, the message, and that this run synced them.
    update source_record x set
        party_id = case when b.record_type = 'membership' then null else coalesce(b.party_id, x.party_id) end,
        status = case b.result when 'error' then 'error' when 'created' then 'created' else 'matched' end,
        message = left(b.message, 2000),
        processed_run = r.id,
        processed_at = now(),
        dropped_run = null
    from recon_party_batch b
    where not b.missing and x.id = b.record_id;
    -- A missing record: the missing step then marks it `gone` (an error keeps it, to try again on the next run).
    update run_item i set
        result = case when b.result = 'error' then 'error' else 'gone' end,
        messages = i.messages || case when b.result = 'error' then array[left(b.message, 2000)] else '{}' end
    from recon_party_batch b
    where b.missing and i.run_id = r.id and i.record_id = b.record_id;

    update run set counts = counts || (
        select jsonb_object_agg('party_' || k.result,
                                coalesce((counts ->> ('party_' || k.result))::bigint, 0)
                                + (select count(*) from recon_party_batch b where b.result = k.result))
        from unnest(array['created', 'updated', 'unchanged', 'deactivated', 'removed', 'error']) k(result))
    where id = r.id;
    return jsonb_build_object('run_id', r.id, 'state', r.state, 'synced', n);
end $$;

-- 3. The schedule of a connector source -------------------------------------------------------------------------------

-- Keep the row of jobs.job_schedule of a connector source in step with the setting `schedule` of its settings (a
-- 5-field cron expression, UTC; checked again by the worker, which shows a bad one on the Jobs page): add it, change
-- its time (the next run is computed again), or delete it when the setting is cleared. The row is named
-- `recon_collect_<code>` (a `-` of the code becomes `_`) and runs the job `recon.collect` of the source.
create function trg_source_config_schedule()
returns trigger language plpgsql set search_path = recon, public as $$
declare
    s source;
    v_name text;
    v_cron text;
begin
    select * into s from source where id = new.source_id;
    v_name := 'recon_collect_' || replace(s.code, '-', '_');
    if new.settings ? 'schedule' and jsonb_typeof(new.settings -> 'schedule') <> 'null' then
        if jsonb_typeof(new.settings -> 'schedule') <> 'string' then
            raise exception 'the schedule is a cron expression of 5 fields (UTC), as text' using errcode = 'CMD01';
        end if;
        v_cron := btrim(new.settings ->> 'schedule');
    end if;
    if v_cron is null then
        -- Only its own row: another source may hold the name (`a-b` and `a_b`).
        delete from jobs.job_schedule
        where name = v_name and kind = 'recon.collect' and payload ->> 'source' = s.code;
        return null;
    end if;
    if s.kind <> 'connector' then
        raise exception 'only a connector source runs on a schedule' using errcode = 'CMD01';
    end if;
    if v_cron !~ '^\S+(\s+\S+){4}$' then
        raise exception 'the schedule is a cron expression of 5 fields (UTC), e.g. "0 2 * * *"' using errcode = 'CMD01';
    end if;
    if exists (select 1 from jobs.job_schedule j
               where j.name = v_name and (j.kind <> 'recon.collect' or j.payload ->> 'source' <> s.code)) then
        raise exception 'the schedule name % is taken: give the source another code', v_name using errcode = 'CMD01';
    end if;
    insert into jobs.job_schedule (name, kind, description, payload, cron, updated_by)
    values (v_name, 'recon.collect', format('Collect the records of the source %s', s.code),
            jsonb_build_object('source', s.code), v_cron, current_actor())
    on conflict (name) do update
    set cron = excluded.cron, next_run_at = null, updated_by = excluded.updated_by, updated_at = now()
    where jobs.job_schedule.cron is distinct from excluded.cron;
    return null;
end $$;
create trigger source_config_schedule after insert or update of settings on source_config
    for each row execute function trg_source_config_schedule();

-- 4. Items leave people and teams out --------------------------------------------------------------------------------

-- Replaces recon.prepare_run of migration 0038: the records of people, teams and memberships (party_types) are left
-- out: party.sync_parties writes them (sync_party_batch). Otherwise the same.
create or replace function prepare_run(p_run bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := job_run(p_run);
    s source;
    n bigint;
    grants uuid[];
    own_org uuid;
begin
    if r.state not in ('loaded', 'matching') then
        return jsonb_build_object('run_id', r.id, 'state', r.state);
    end if;
    select * into s from source where id = r.source_id;
    -- An import by hand: a new item without an organization gets the default organization for a person who may write
    -- everywhere, else the only write grant of the person, as in the CSV import (cmdb.import_cis; the import by hand
    -- has no organization of its own). With several grants or none, it gets none: match_file says why.
    if r.own_records then
        if rights.scope_all() then
            own_org := party.default_organization();
        else
            grants := rights.caller_write_grants();
            if cardinality(grants) = 1 then
                own_org := grants[1];
            end if;
        end if;
    end if;
    delete from run_item where run_id = r.id;

    insert into run_item (run_id, record_id, source_id, class_code, class_id, name, lifecycle, attrs, identifiers,
                          org_text, org_id, org_from, may_create, decision, prev_ci_id, mapping_version, messages)
    -- The mapping of the run (a file, migration 0038), else the mapping of the source.
    with maps as (
        select m.record_type, m.target, m.from_field, m.transform, m.transform_arg, m.class_code, m.may_create,
               m.version
        from run_mapping m
        where m.run_id = r.id
        union all
        select m.record_type, m.target, m.from_field, m.transform, m.transform_arg, m.class_code, m.may_create,
               m.version
        from source_mapping m
        where m.source_id = s.id and not exists (select 1 from run_mapping x where x.run_id = r.id)),
    types as (
        select m.record_type, max(m.version) as version, max(m.class_code) as class_code,
               bool_or(m.target = 'identity') as identity, bool_or(m.may_create) as may_create
        from maps m
        group by m.record_type),
    todo as (
        select x.id, x.record_type, x.payload, x.decision, x.ci_id, t.version, t.class_code,
               t.record_type is not null and not t.identity as mapped, coalesce(t.may_create, false) as may_create
        from source_record x
        left join types t on t.record_type = x.record_type
        left join run p on p.id = x.processed_run
        where x.source_id = s.id and x.last_seen_run = r.id and not x.record_type = any (party_types())
          and (x.last_changed_run = r.id
               or x.mapping_version is distinct from t.version
               or x.status in ('new', 'error', 'unmatched', 'ambiguous', 'conflict')
               or p.state in ('cancelled', 'failed')
               or x.processed_run = r.id
               or x.dropped_run is not null
               or (x.status = 'suppressed' and x.decision is null)
               or (x.decided_at is not null and x.decided_at > coalesce(x.processed_at, '-infinity'))
               or (x.ci_id is not null
                   and not exists (select 1 from cmdb.ci c where c.id = x.ci_id and c.deleted_at is null)))),
    field as (
        select t.id, m.target,
               mapped_value(case when m.from_field is not null
                                 then t.payload #> string_to_array(m.from_field, '.') end,
                            m.transform, m.transform_arg) as v
        from todo t
        join maps m on m.record_type = t.record_type
        where t.mapped),
    by_record as (
        select f.id,
               (array_agg(f.v) filter (where f.target = 'class' and f.v is not null))[1] as class_v,
               (array_agg(f.v) filter (where f.target = 'name' and f.v is not null))[1] as name_v,
               (array_agg(f.v) filter (where f.target = 'lifecycle' and f.v is not null))[1] as lifecycle_v,
               (array_agg(f.v) filter (where f.target = 'organization' and f.v is not null))[1] as org_v,
               coalesce(jsonb_object_agg(substr(f.target, 6), f.v)
                            filter (where f.target like 'attr:%' and f.v is not null), '{}') as attrs,
               coalesce(jsonb_object_agg(substr(f.target, 12), f.v)
                            filter (where f.target like 'identifier:%' and f.v is not null), '{}') as idents
        from field f
        group by f.id),
    -- The fields of each record: from its mapping, or from Cairn's own field names (the identity mapping). It may
    -- create items only when its `name` or `identity` row says so.
    rec as (
        select t.id, t.decision, t.ci_id, t.version, t.may_create,
               nullif(btrim(case when t.mapped then coalesce(b.class_v #>> '{}', t.class_code)
                                 else t.payload ->> 'class' end), '') as class_code,
               nullif(btrim(case when t.mapped then b.name_v #>> '{}' else t.payload ->> 'name' end), '') as name,
               nullif(btrim(case when t.mapped then b.lifecycle_v #>> '{}' else t.payload ->> 'lifecycle' end), '')
                   as lifecycle,
               nullif(btrim(case when t.mapped then b.org_v #>> '{}' else t.payload ->> 'organization' end), '')
                   as org_text,
               case when t.mapped then coalesce(b.attrs, '{}')
                    when jsonb_typeof(t.payload -> 'attrs') = 'object' then jsonb_strip_nulls(t.payload -> 'attrs')
                    else '{}' end as attrs,
               case when t.mapped then coalesce(b.idents, '{}')
                    when jsonb_typeof(t.payload -> 'identifiers') = 'object' then t.payload -> 'identifiers'
                    else '{}' end as idents
        from todo t
        left join by_record b on b.id = t.id)
    select r.id, x.id, s.id, x.class_code, k.id, x.name, x.lifecycle, av.attrs, idf.list, x.org_text,
           case when x.org_text is null then case when r.own_records then own_org else s.org_id end end,
           case when x.org_text is null then 'default' else 'record' end,
           x.may_create, x.decision, x.ci_id, x.version,
           case when x.class_code is null then array['the record has no class']
                when k.id is null then array[format('unknown class "%s"', left(x.class_code, 100))]
                else '{}' end
           || case when x.lifecycle is not null and not exists (select 1 from cmdb.lifecycle_state l
                                                                where l.code = x.lifecycle)
                   then array[format('unknown lifecycle "%s"', left(x.lifecycle, 100))] else '{}' end
           || idf.errors || av.errors
    from rec x
    left join cmdb.ci_class k on k.code = x.class_code
    -- Identifiers: one value or a list of values per kind, normalized as cmdb.ci_identifier does.
    cross join lateral (
        select coalesce(jsonb_agg(jsonb_build_object('kind', e.kind, 'value', e.val,
                                                     'normalized', cmdb.normalize_identifier(ik.normalize, e.val))
                                  order by e.kind, e.val), '[]') as list,
               coalesce(array_agg(format('unknown identifier kind "%s"', left(e.kind, 100)))
                            filter (where ik.code is null), '{}')
               || coalesce(array_agg(format('%s "%s" is not valid', ik.label, left(e.val, 100)))
                               filter (where ik.code is not null
                                         and cmdb.normalize_identifier(ik.normalize, e.val) is null), '{}') as errors
        from (select i.key as kind, btrim(v.val) as val
              from jsonb_each(x.idents) i
              cross join lateral jsonb_array_elements_text(case jsonb_typeof(i.value) when 'array' then i.value
                                                                else jsonb_build_array(i.value) end) v(val)
              where btrim(v.val) <> '') e
        left join cmdb.identifier_kind ik on ik.code = e.kind) idf
    -- Attributes: text turned into the type of the attribute as in the CSV import, then checked as a write would.
    cross join lateral (
        select coalesce(jsonb_object_agg(a.key, coalesce(cv.v, a.value)), '{}') as attrs,
               coalesce(array_agg(format('class %s has no attribute "%s"', k.label, left(a.key, 100)))
                            filter (where k.id is not null and d.code is null), '{}')
               || coalesce(array_agg(format('the value of %s is not valid', d.label))
                               filter (where d.code is not null
                                         and not cmdb.attr_value_ok(d.data_type, d.enum_values, d.ref_class_id,
                                                                    coalesce(cv.v, a.value), d.lookup_list_id)),
                           '{}') as errors
        from jsonb_each(x.attrs) a
        left join cmdb.class_attr_effective d on d.class_id = k.id and d.code = a.key
        cross join lateral (
            select case when jsonb_typeof(a.value) = 'string' and d.data_type in ('int', 'decimal', 'bool', 'json')
                        then cmdb.csv_value(d.data_type, a.value #>> '{}', r.decimal_comma) end as v) cv) av;
    get diagnostics n = row_count;

    -- Owner rules, first that fits by priority: equals and prefix give the organization, org_path a name or a path.
    if exists (select 1 from org_rule where source_id = s.id) then
        with hit as (
            select distinct on (i.record_id) i.record_id, o.match, o.org_id, o.on_existing,
                   nullif(btrim(x.payload #>> string_to_array(o.from_field, '.')), '') as field
            from run_item i
            join source_record x on x.id = i.record_id
            join org_rule o on o.source_id = s.id
             and case o.match
                     when 'equals' then (x.payload #>> string_to_array(o.from_field, '.')) = o.value
                     when 'prefix' then starts_with(x.payload #>> string_to_array(o.from_field, '.'), o.value)
                     else nullif(btrim(x.payload #>> string_to_array(o.from_field, '.')), '') is not null end
            where i.run_id = r.id
            order by i.record_id, o.priority)
        update run_item i set
            org_id = h.org_id,
            org_text = case when h.match = 'org_path' then h.field end,
            org_from = 'rule',
            org_move = h.on_existing = 'move'
        from hit h
        where i.run_id = r.id and i.record_id = h.record_id;
    end if;

    -- A name or a path of an organization, as the `organization` column of the CSV import, among the organizations
    -- the source may read.
    if exists (select 1 from run_item where run_id = r.id and org_text is not null) then
        with recursive tree(id, name, path, shown) as (
            select o.id, o.name, lower(o.name), o.name
            from party.organization_info o
            where o.active
              and (o.parent_id is null
                   or not exists (select 1 from party.organization_info x where x.id = o.parent_id))
            union all
            select o.id, o.name, t.path || '/' || lower(o.name), t.shown || '/' || o.name
            from party.organization_info o join tree t on o.parent_id = t.id where o.active),
        asked as (
            select distinct i.org_text,
                   lower(array_to_string(array(select btrim(p) from unnest(string_to_array(i.org_text, '/')) p),
                                         '/')) as path
            from run_item i where i.run_id = r.id and i.org_text is not null),
        found as (
            select a.org_text,
                   (select array_agg(t.id) from tree t where t.path = a.path) as by_path,
                   (select array_agg(t.id) from tree t where lower(t.name) = lower(a.org_text)) as by_name
            from asked a)
        update run_item i set
            org_id = case when cardinality(f.by_path) = 1 then f.by_path[1]
                          when cardinality(f.by_name) = 1 then f.by_name[1] end,
            messages = i.messages || case
                when cardinality(f.by_path) = 1 or cardinality(f.by_name) = 1 then '{}'::text[]
                when cardinality(f.by_name) > 1 then array[format(
                    'several active organizations are named "%s": give its path from the root', left(i.org_text, 200))]
                else array[format('unknown organization "%s"', left(i.org_text, 200))] end
        from found f
        where i.run_id = r.id and i.org_text = f.org_text;
    end if;

    -- A file: the person needs the right to import the class, as in the CSV import. In an import by hand, the
    -- organization a row names is the owner of the item, also of an item that exists (as in the CSV import).
    if s.kind = 'file' then
        update run_item i set messages = i.messages || format('your roles do not allow importing items of class %s',
                                                              k.label)
        from (select c.id, c.label
              from cmdb.ci_class c
              where c.id in (select x.class_id from run_item x where x.run_id = r.id)
                and not rights.may(c.id, 'import')) k
        where i.run_id = r.id and i.class_id = k.id;
    end if;
    if r.own_records then
        update run_item set org_move = true
        where run_id = r.id and org_from = 'record' and org_id is not null;
    end if;

    -- Temporary row counts for the planner of the next steps; a scoped caller does not own the table: autovacuum
    -- does it later.
    if not rights.read_isolated() then
        analyze run_item;
    end if;
    update run set state = 'matching' where id = r.id and state = 'loaded';
    return jsonb_build_object('run_id', r.id, 'state', 'matching', 'items', n);
end $$;
