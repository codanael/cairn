-- Reconciliation, step 1: sources, runs and raw records (roadmap 4.1, part 1, ADR 0028), in the schema `recon` of the
-- module `recon`.
--
-- - `recon.source`: one row per origin of data (vCenter DC1, the directory, a finance file). An administrator adds and
--   changes sources (CMD03 for others). A source has a default owner organization (for the items it will create), the
--   Keycloak subject and the roles its runs write as, and the settings of later steps (missing policy, safety stop).
--   One source `manual` is seeded: the edits made by people (step 3). It has no runs.
-- - `recon.source_config`: the connection settings of a connector (URL, base DN, the name of the secret). Never a
--   password or a token: those stay in an OpenShift Secret of the worker. Only administrators read it.
-- - `recon.config_history`: every change of a source and of its settings, with the change set.
-- - `recon.run`: one delivery of records by a source (the push API: open, send batches, complete with counts).
--   `complete` compares the counts the source sent with what arrived: a difference fails the run, so a half-sent list
--   never looks like a full one. Nothing reads the records yet (step 2): a complete run waits in `loaded`, and it
--   blocks the next run of its source until step 2 takes it (or it is cancelled).
-- - `recon.run_record`: the records of a run while it is open (staging). Sending a batch twice changes nothing.
-- - `recon.source_record`: the latest state of each record of each source, from runs that completed only (not one copy
--   per run). `complete` moves the records of the run here when the counts match; a run that fails or is cancelled
--   while open leaves source_record as it was.
--
-- Who may send: an administrator, or a caller with the role `importer` whose Keycloak subject is the subject of the
-- source; with sign-in off, everyone (as for every write). The caller also needs write access to the source's
-- organization while the check of writes is on (migration 0015). Checked in the database (CMD03, 403).
--
-- Who reads what (ADR 0017, docs/data-access.md rule 13): every table has row level security. Sources hold no data of
-- an organization: every role reads them (their organization is shown only to those who may read it). Runs and records
-- are read only by those who may write the source's organization (raw records of a shared vCenter must not be
-- readable by every unit). Past runs and records follow the source's current organization; it cannot change while a
-- run of the source is open or loaded. Settings and history are for administrators, who are never scoped. No function
-- here is SECURITY DEFINER: everything runs as the caller.
--
-- Undo: `drop schema recon cascade;` (every source, run and record is lost).

create schema recon;
set local search_path = recon, public;

-- 1. Sources ---------------------------------------------------------------------------------------------------------

create table source (
    id                   smallint generated always as identity primary key,
    code                 text not null unique check (code ~ '^[a-z][a-z0-9_-]{1,62}$'),
    label                text not null check (btrim(label) <> '' and length(label) <= 200),
    kind                 text not null check (kind in ('manual', 'file', 'push', 'connector')),
    connector            text check (connector in ('ldap', 'vcenter', 'openshift')),
    priority             int not null check (priority between 0 and 1000),
    org_id               uuid,  -- a party.organization_info; no foreign key across modules (ADR 0003)
    subject              text check (btrim(subject) <> '' and length(subject) <= 200),
    roles                text[] not null default '{importer}'  -- never `admin`: a run writes as a normal client
                         check (roles <@ '{importer,product-owner,risk-manager,rssi,it-manager}'::text[]),
    enabled              boolean not null default true,
    on_missing           text not null default 'mark' check (on_missing in ('nothing', 'mark', 'retire', 'delete')),
    missing_grace_runs   int not null default 2 check (missing_grace_runs between 1 and 100),
    stale_after_hours    int check (stale_after_hours between 1 and 87600),
    stop_missing_pct     smallint default 10 check (stop_missing_pct between 0 and 100),
    stop_update_pct      smallint check (stop_update_pct between 0 and 100),
    stop_create_pct      smallint check (stop_create_pct between 0 and 100),
    stop_min_records_pct smallint default 50 check (stop_min_records_pct between 0 and 100),
    first_run_approved   boolean not null default false,
    row_version          int not null default 1,
    created_at           timestamptz not null default now(),
    updated_at           timestamptz not null default now(),
    check ((kind = 'connector') = (connector is not null)),
    check (kind = 'manual' or org_id is not null)
);
comment on table source is 'An origin of data: its runs deliver records (ADR 0028)';
comment on column source.org_id is 'Default owner organization of the items the source creates (party.organization_info)';
comment on column source.subject is 'Keycloak subject of the machine client that sends the records; the runs write as it';
comment on column source.roles is 'The roles the runs of the source write with (ADR 0013)';
comment on column source.priority is 'Lower wins when sources claim the same field (step 3): manual 0, files 50, others 100';
comment on column source.first_run_approved is 'False until a person approves the first run (step 6)';

-- One source of edits by hand.
create unique index source_one_manual on source ((true)) where kind = 'manual';

insert into source (code, label, kind, priority, roles, first_run_approved)
values ('manual', 'Edits by hand', 'manual', 0, '{}', true);

create table source_config (
    source_id   smallint primary key references source,
    settings    jsonb not null default '{}' check (jsonb_typeof(settings) = 'object'),
    secret_name text check (secret_name ~ '^[A-Za-z0-9_.-]{1,200}$'),
    updated_at  timestamptz not null default now()
);
comment on table source_config is
    'Connection settings of a source; never a password or a token, only the name of the secret (ADR 0028)';
comment on column source_config.secret_name is 'The name of the secret the worker reads (a mounted file or a variable)';

create table config_history (
    id            bigint generated always as identity primary key,
    change_set_id bigint,  -- a cmdb.change_set_info; no foreign key across modules (ADR 0003); null without one
    at            timestamptz not null default clock_timestamp(),
    source_id     smallint not null references source,
    kind          text not null check (kind in ('source', 'config')),
    op            char(1) not null check (op in ('I', 'U', 'D')),
    diff          jsonb not null
);
comment on table config_history is 'Every change of a source and of its settings, with its change set';
create index config_history_source on config_history (source_id, id desc);

-- 2. Runs and raw records --------------------------------------------------------------------------------------------

create table run (
    id             bigint generated always as identity primary key,
    uid            uuid not null unique default uuidv7(),
    source_id      smallint not null references source,
    state          text not null default 'open'
                   check (state in ('open', 'loaded', 'matching', 'planned', 'applying', 'done', 'held', 'failed',
                                    'cancelled')),
    is_full        boolean not null default false,
    record_types   text[] not null default '{}',
    mode           text not null default 'auto' check (mode in ('auto', 'review')),
    atomic         boolean not null default false,
    run_as_subject text,
    run_as_roles   text[] not null,
    expected       jsonb check (jsonb_typeof(expected) = 'object'),
    received       jsonb not null default '{}' check (jsonb_typeof(received) = 'object'),
    counts         jsonb not null default '{}' check (jsonb_typeof(counts) = 'object'),
    stop_reason    text,
    message        text,
    started_by     text not null,
    approved_by    text,
    change_set_id  bigint,  -- the change set that opened the run (cmdb.change_set_info); no foreign key (ADR 0003)
    started_at     timestamptz not null default now(),
    loaded_at      timestamptz,
    ended_at       timestamptz
);
comment on table run is 'One delivery of records by a source (ADR 0028)';
comment on column run.uid is 'The request id of every change set the run writes (step 4)';
comment on column run.is_full is 'The source sent its whole list of record_types: only such a run can find missing records';
comment on column run.expected is 'Records by type the source said it sent (complete)';
comment on column run.received is 'Records by type that arrived in this run';
comment on column run.counts is 'Numbers only: created, updated, unchanged, ... (later steps)';

-- One run of a source at a time in a working state. A run in `loaded` waits for the engine (step 2) and blocks the
-- next run too: its records are the latest state, and the next run must start after it is matched.
create unique index run_one_working on run (source_id)
    where state in ('open', 'loaded', 'matching', 'planned', 'applying', 'held');
create index run_source on run (source_id, id desc);

create table source_record (
    id               bigint generated always as identity primary key,
    source_id        smallint not null references source,
    record_type      text not null check (record_type ~ '^[a-z][a-z0-9_]{0,62}$'),
    external_key     text not null check (length(external_key) between 1 and 500),
    payload          jsonb not null check (jsonb_typeof(payload) = 'object'),
    links            jsonb not null default '[]' check (jsonb_typeof(links) = 'array'),
    payload_hash     bytea not null,
    first_seen_run   bigint not null references run,
    last_seen_run    bigint not null references run,
    last_changed_run bigint not null references run,
    last_seen_at     timestamptz not null default now(),
    missing_runs     int not null default 0,
    status           text not null default 'new'
                     check (status in ('new', 'matched', 'created', 'ambiguous', 'conflict', 'suppressed', 'unmatched',
                                       'error', 'gone')),
    ci_id            uuid references cmdb.ci,  -- the only foreign key across modules ADR 0003 allows
    party_id         uuid,  -- a party.party (LDAP, step 9); no foreign key across modules
    matched_by       text,
    decision         text check (decision in ('link', 'create', 'ignore')),
    decided_by       text,
    decided_at       timestamptz,
    message          text,
    mapping_version  int,
    unique (source_id, record_type, external_key)
);
comment on table source_record is 'The latest state of each record of each source, as the source gave it (ADR 0028)';
comment on column source_record.external_key is 'The id of the record in the source (vCenter MOID, LDAP entry UUID)';
comment on column source_record.payload_hash is 'sha256 of payload and links: a new hash moves last_changed_run';
comment on column source_record.ci_id is 'The item the record is linked to (step 2): the next run starts from it';

-- The records of an open run, before `complete` checks the counts (staging). `complete` moves them to source_record
-- when the counts match and deletes them; a failed or cancelled run deletes them. So source_record holds only records
-- of runs that completed.
create table run_record (
    run_id         bigint not null references run,
    source_id      smallint not null references source,
    record_type    text not null check (record_type ~ '^[a-z][a-z0-9_]{0,62}$'),
    external_key   text not null check (length(external_key) between 1 and 500),
    payload        jsonb not null check (jsonb_typeof(payload) = 'object'),
    links          jsonb not null default '[]' check (jsonb_typeof(links) = 'array'),
    payload_hash   bytea not null,
    primary key (run_id, record_type, external_key)
);
comment on table run_record is 'The records of an open run, moved to source_record when it completes (ADR 0028)';

-- The records a run received, by type (complete).
create index source_record_seen on source_record (source_id, last_seen_run, record_type);

-- 3. Rules and history of the sources ----------------------------------------------------------------------------------

-- {"field": [old, new]} for what changed; the bookkeeping columns do not count, and a missing field is null.
create function row_diff(o jsonb, n jsonb)
returns jsonb language sql immutable set search_path = recon, public as $$
    select coalesce(jsonb_object_agg(k, jsonb_build_array(coalesce(o -> k, 'null'), coalesce(n -> k, 'null'))), '{}')
    from (select jsonb_object_keys(coalesce(o, '{}') || coalesce(n, '{}')) as k) keys
    where coalesce(o -> k, 'null') is distinct from coalesce(n -> k, 'null')
      and k not in ('id', 'source_id', 'created_at', 'updated_at', 'row_version')
$$;

-- Raise CMD03 (403) unless the caller is an administrator. Callers without roles (sign-in off, migrations, the
-- database administrator) are trusted, as for the rights (migration 0011).
create function check_admin()
returns void language plpgsql stable set search_path = recon, public as $$
declare
    roles text[] := rights.current_roles();
begin
    if roles is not null and not 'admin' = any (roles) then
        raise exception 'only an administrator can change sources' using errcode = 'CMD03';
    end if;
end $$;

-- Is the caller an administrator, or trusted (no roles)? They read the settings and the history of the sources.
create function caller_is_admin()
returns boolean language sql stable set search_path = recon, public as $$
    select rights.current_roles() is null or 'admin' = any (rights.current_roles())
$$;

-- Only administrators change sources; the code and the kind never change; the owner organization must be active, and
-- it does not change while a run of the source is open or loaded (its runs and records follow the source's
-- organization). A real change gets the next row_version.
create function trg_source_rules()
returns trigger language plpgsql set search_path = recon, public as $$
begin
    perform check_admin();
    if tg_op = 'UPDATE' then
        if new.code <> old.code then
            raise exception 'the code of a source cannot change' using errcode = 'CMD01';
        end if;
        if new.kind <> old.kind then
            raise exception 'the kind of a source cannot change' using errcode = 'CMD01';
        end if;
        if row_diff(to_jsonb(old), to_jsonb(new)) = '{}' then
            return new;
        end if;
        new.row_version := old.row_version + 1;
        new.updated_at := now();
    end if;
    new.priority := coalesce(new.priority, case new.kind when 'manual' then 0 when 'file' then 50 else 100 end);
    if new.kind = 'manual' then
        if tg_op = 'INSERT' then
            raise exception 'there is only one source of edits by hand' using errcode = 'CMD01';
        end if;
    elsif new.org_id is null then
        raise exception 'a source needs an owner organization' using errcode = 'CMD01';
    elsif (tg_op = 'INSERT' or new.org_id is distinct from old.org_id)
          and not exists (select 1 from party.organization_info o where o.id = new.org_id and o.active) then
        raise exception 'the owner organization of a source must be an active organization' using errcode = 'CMD01';
    end if;
    if tg_op = 'UPDATE' and new.org_id is distinct from old.org_id
       and exists (select 1 from run r
                   where r.source_id = new.id
                     and r.state in ('open', 'loaded', 'matching', 'planned', 'applying', 'held')) then
        raise exception 'the owner organization of a source does not change while a run of it is open or loaded'
            using errcode = 'CMD01';
    end if;
    return new;
end $$;
create trigger source_0_rules before insert or update on source
    for each row execute function trg_source_rules();

-- The first key of the settings (at any depth) that looks like it holds a secret, or null. The words of a key are
-- split on `_`, `-`, `.`, spaces and camelCase. A key holds a secret when its last word is one of the secret words
-- (`admin_password`, `clientSecret`, `bearer`) or it ends with `api key`, `private key`, `access key` or `secret key`;
-- so `token_url`, `token_file` or `password_attribute` are allowed (they name where a secret is, not the secret). A
-- string value that is a URL with a password (`ldaps://user:pw@host`) is refused too. Never returns a value.
create function secret_setting(p jsonb)
returns text language sql immutable set search_path = recon, public as $$
    with recursive item(k, v) as (
        select e.key, e.value from jsonb_each(case when jsonb_typeof(p) = 'object' then p end) e
        union all
        select coalesce(c.key, i.k), c.value
        from item i
        cross join lateral (
            select o.key, o.value from jsonb_each(case when jsonb_typeof(i.v) = 'object' then i.v end) o
            union all
            select null, a.value from jsonb_array_elements(case when jsonb_typeof(i.v) = 'array' then i.v end) a
        ) c),
    word(k, v, w) as (
        select i.k, i.v,
               array(select x from regexp_split_to_table(
                         lower(regexp_replace(i.k, '([a-z0-9])([A-Z])', '\1_\2', 'g')), '[^a-z0-9]+') x
                     where x <> '')
        from item i)
    select w.k
    from word w
    where w.w[cardinality(w.w)] in ('password', 'passwd', 'pwd', 'passphrase', 'secret', 'token', 'apikey',
                                    'credential', 'credentials', 'bearer', 'privatekey')
       or (cardinality(w.w) >= 2 and w.w[cardinality(w.w)] = 'key'
           and w.w[cardinality(w.w) - 1] in ('api', 'private', 'access', 'secret'))
       or (jsonb_typeof(w.v) = 'string'
           and (w.v #>> '{}') ~* '^[a-z][a-z0-9+.-]*://[^/?#@[:space:]]*:[^/?#@[:space:]]*@')
    limit 1
$$;

-- Only administrators change the settings; a key that looks like a password or a token is refused (secret_setting):
-- secrets stay in the worker's Secret, the settings only name them.
create function trg_source_config_rules()
returns trigger language plpgsql set search_path = recon, public as $$
declare
    bad text;
begin
    perform check_admin();
    if exists (select 1 from source s where s.id = new.source_id and s.kind = 'manual') then
        raise exception 'the source of edits by hand has no settings' using errcode = 'CMD01';
    end if;
    bad := secret_setting(new.settings);
    if bad is not null then
        raise exception 'settings hold no password, token or secret (see %): give the name of the secret instead',
            left(bad, 100) using errcode = 'CMD01';
    end if;
    if tg_op = 'UPDATE' then
        new.updated_at := now();
    end if;
    return new;
end $$;
create trigger source_config_0_rules before insert or update on source_config
    for each row execute function trg_source_config_rules();

-- Keep every change of a source and of its settings in config_history, with the change set of the transaction.
create function trg_config_history()
returns trigger language plpgsql set search_path = recon, public as $$
declare
    v_diff jsonb := row_diff(case when tg_op = 'UPDATE' then to_jsonb(old) end, to_jsonb(new));
begin
    if v_diff <> '{}' then
        insert into config_history (change_set_id, source_id, kind, op, diff)
        values (nullif(current_setting('cmdb.change_set_id', true), '')::bigint,
                (to_jsonb(new) ->> case tg_table_name when 'source' then 'id' else 'source_id' end)::smallint,
                case tg_table_name when 'source' then 'source' else 'config' end, left(tg_op, 1), v_diff);
    end if;
    return null;
end $$;
create trigger source_history after insert or update on source
    for each row execute function trg_config_history();
create trigger source_config_history after insert or update on source_config
    for each row execute function trg_config_history();

-- 4. Reading ---------------------------------------------------------------------------------------------------------

-- A source as JSON, as the caller sees it: its organization only when the caller may read it, the last run only
-- when the caller may read the runs of the source, the settings only for administrators.
create function source_json(p_id smallint)
returns jsonb language sql stable set search_path = recon, public as $$
    select jsonb_build_object(
        'id', s.id, 'code', s.code, 'label', s.label, 'kind', s.kind, 'connector', s.connector,
        'priority', s.priority,
        'organization', (select jsonb_build_object('id', o.id, 'name', o.name)
                         from party.organization_info o where o.id = s.org_id),
        'subject', s.subject, 'roles', to_jsonb(s.roles), 'enabled', s.enabled, 'on_missing', s.on_missing,
        'missing_grace_runs', s.missing_grace_runs, 'stale_after_hours', s.stale_after_hours,
        'stop_missing_pct', s.stop_missing_pct, 'stop_update_pct', s.stop_update_pct,
        'stop_create_pct', s.stop_create_pct, 'stop_min_records_pct', s.stop_min_records_pct,
        'first_run_approved', s.first_run_approved, 'row_version', s.row_version, 'created_at', s.created_at,
        'updated_at', s.updated_at,
        'last_run', (select jsonb_build_object('id', r.id, 'state', r.state, 'started_at', r.started_at,
                                               'ended_at', r.ended_at)
                     from run r where r.source_id = s.id order by r.id desc limit 1),
        'config', case when caller_is_admin() then
                      (select jsonb_build_object('settings', c.settings, 'secret_name', c.secret_name)
                       from source_config c where c.source_id = s.id) end)
    from source s
    where s.id = p_id
$$;

-- A run as JSON, as the caller sees it; null when the caller may not read it.
create function run_json(p_id bigint)
returns jsonb language sql stable set search_path = recon, public as $$
    select jsonb_build_object(
        'id', r.id, 'uid', r.uid, 'source', s.code, 'source_label', s.label, 'state', r.state, 'full', r.is_full,
        'record_types', to_jsonb(r.record_types), 'mode', r.mode, 'expected', r.expected, 'received', r.received,
        'counts', r.counts, 'message', r.message, 'started_by', r.started_by, 'started_at', r.started_at,
        'loaded_at', r.loaded_at, 'ended_at', r.ended_at)
    from run r join source s on s.id = r.source_id
    where r.id = p_id
$$;

-- 5. Writing sources -------------------------------------------------------------------------------------------------

-- Add a source (administrators only, checked by the trigger), with its settings when given. `p` holds every field of
-- the API's SourceIn. Returns the source as JSON.
create function create_source(p jsonb)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    new_id smallint;
begin
    insert into source (code, label, kind, connector, priority, org_id, subject, roles, enabled, on_missing,
                        missing_grace_runs, stale_after_hours, stop_missing_pct, stop_update_pct, stop_create_pct,
                        stop_min_records_pct)
    values (p ->> 'code', p ->> 'label', p ->> 'kind', p ->> 'connector', (p ->> 'priority')::int,
            (p ->> 'organization_id')::uuid, p ->> 'subject', array(select jsonb_array_elements_text(p -> 'roles')),
            (p ->> 'enabled')::boolean, p ->> 'on_missing', (p ->> 'missing_grace_runs')::int,
            (p ->> 'stale_after_hours')::int, (p ->> 'stop_missing_pct')::smallint,
            (p ->> 'stop_update_pct')::smallint, (p ->> 'stop_create_pct')::smallint,
            (p ->> 'stop_min_records_pct')::smallint)
    returning id into new_id;
    if jsonb_typeof(p -> 'config') = 'object' then
        insert into source_config (source_id, settings, secret_name)
        values (new_id, coalesce(p -> 'config' -> 'settings', '{}'), p -> 'config' ->> 'secret_name');
    end if;
    return source_json(new_id);
end $$;

-- Change a source: only the fields in `p` change (a field set to null is cleared); `config`, when given, replaces its
-- settings. With p_row_version, only if the source is still at that version. Null for an unknown source;
-- `{"conflict": true}` when its version moved on.
create function update_source(p_code text, p jsonb, p_row_version int)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    s source;
    config_changed int := 0;
begin
    select * into s from source where code = p_code for update;
    if not found then
        return null;
    end if;
    if p_row_version is not null and s.row_version <> p_row_version then
        return jsonb_build_object('conflict', true);
    end if;
    update source set
        label = case when p ? 'label' then p ->> 'label' else label end,
        connector = case when p ? 'connector' then p ->> 'connector' else connector end,
        priority = case when p ? 'priority' then (p ->> 'priority')::int else priority end,
        org_id = case when p ? 'organization_id' then (p ->> 'organization_id')::uuid else org_id end,
        subject = case when p ? 'subject' then p ->> 'subject' else subject end,
        roles = case when p ? 'roles' then array(select jsonb_array_elements_text(p -> 'roles')) else roles end,
        enabled = case when p ? 'enabled' then (p ->> 'enabled')::boolean else enabled end,
        on_missing = case when p ? 'on_missing' then p ->> 'on_missing' else on_missing end,
        missing_grace_runs = case when p ? 'missing_grace_runs' then (p ->> 'missing_grace_runs')::int
                                  else missing_grace_runs end,
        stale_after_hours = case when p ? 'stale_after_hours' then (p ->> 'stale_after_hours')::int
                                 else stale_after_hours end,
        stop_missing_pct = case when p ? 'stop_missing_pct' then (p ->> 'stop_missing_pct')::smallint
                                else stop_missing_pct end,
        stop_update_pct = case when p ? 'stop_update_pct' then (p ->> 'stop_update_pct')::smallint
                               else stop_update_pct end,
        stop_create_pct = case when p ? 'stop_create_pct' then (p ->> 'stop_create_pct')::smallint
                               else stop_create_pct end,
        stop_min_records_pct = case when p ? 'stop_min_records_pct' then (p ->> 'stop_min_records_pct')::smallint
                                    else stop_min_records_pct end
    where id = s.id;
    if jsonb_typeof(p -> 'config') = 'object' then
        insert into source_config (source_id, settings, secret_name)
        values (s.id, coalesce(p -> 'config' -> 'settings', '{}'), p -> 'config' ->> 'secret_name')
        on conflict (source_id) do update set settings = excluded.settings, secret_name = excluded.secret_name
        where source_config.settings is distinct from excluded.settings
           or source_config.secret_name is distinct from excluded.secret_name;
        get diagnostics config_changed = row_count;
    end if;
    -- A change of the settings alone is a change of the source too: the next row_version, so that two administrators
    -- who change it at the same time do not overwrite each other (409). Not twice when the source changed as well.
    if config_changed > 0 then
        update source set row_version = s.row_version + 1, updated_at = now()
        where id = s.id and row_version = s.row_version;
    end if;
    return source_json(s.id);
end $$;

-- 6. The push API ----------------------------------------------------------------------------------------------------

-- May the caller send the records of source `s`? An administrator, or a caller with the role `importer` whose
-- Keycloak subject (the subject of the change set of the transaction) is the subject of the source; callers without
-- roles are trusted. The caller also needs write access to the source's organization (migration 0015). CMD03 (403)
-- otherwise.
create function check_sender(s source)
returns void language plpgsql stable set search_path = recon, public as $$
declare
    roles text[] := rights.current_roles();
    caller text;
begin
    if roles is not null and not 'admin' = any (roles) then
        select c.actor_subject into caller
        from cmdb.change_set_info c where c.id = nullif(current_setting('cmdb.change_set_id', true), '')::bigint;
        if not 'importer' = any (roles) or s.subject is null or caller is distinct from s.subject then
            raise exception 'only the client of this source or an administrator can send its records'
                using errcode = 'CMD03';
        end if;
    end if;
    if s.org_id is not null and not rights.may_write_org(s.org_id) then
        raise exception 'you have no write access to the organization of this source' using errcode = 'CMD03';
    end if;
end $$;

-- Who wrote the change set of the transaction; the database user without one.
create function current_actor()
returns text language sql stable set search_path = recon, public as $$
    select coalesce((select c.actor from cmdb.change_set_info c
                     where c.id = nullif(current_setting('cmdb.change_set_id', true), '')::bigint), current_user)
$$;

-- Refuse a new run while the source has one that is not finished: open, loaded (it waits for step 2) or in a later
-- working state (the states of the index run_one_working).
create function check_not_busy(p_source smallint)
returns void language plpgsql stable set search_path = recon, public as $$
declare
    busy run;
begin
    select * into busy from run r
    where r.source_id = p_source and r.state in ('open', 'loaded', 'matching', 'planned', 'applying', 'held')
    order by r.id desc limit 1;
    if busy.id is not null then
        raise exception 'the source has a run in progress (run %, %): wait for it or cancel it first',
            busy.id, busy.state using errcode = 'CMD01';
    end if;
end $$;

-- Open a run of the source p_code. Null for an unknown source. The run writes (later) as the subject and the roles of
-- the source, copied now. Two calls at the same time: the index run_one_working lets one through, and the other gets
-- the same answer as when it comes second (CMD01, 422).
create function open_run(p_code text, p_full boolean, p_record_types text[], p_mode text)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    s source;
    new_id bigint;
begin
    select * into s from source where code = p_code;
    if not found then
        return null;
    end if;
    perform check_sender(s);
    if s.kind = 'manual' then
        raise exception 'the source of edits by hand has no runs' using errcode = 'CMD01';
    end if;
    if not s.enabled then
        raise exception 'the source is turned off' using errcode = 'CMD01';
    end if;
    if not exists (select 1 from party.organization_info o where o.id = s.org_id and o.active) then
        raise exception 'the owner organization of the source is inactive' using errcode = 'CMD01';
    end if;
    perform check_not_busy(s.id);
    begin
        insert into run (source_id, is_full, record_types, mode, run_as_subject, run_as_roles, started_by,
                         change_set_id)
        values (s.id, p_full, coalesce(p_record_types, '{}'), p_mode, s.subject, s.roles, current_actor(),
                nullif(current_setting('cmdb.change_set_id', true), '')::bigint)
        returning id into new_id;
    exception when unique_violation then
        -- Another call opened a run of the source at the same time and committed first: it is visible now.
        perform check_not_busy(s.id);
        raise exception 'the source has a run in progress: wait for it or cancel it first' using errcode = 'CMD01';
    end;
    return run_json(new_id);
end $$;

-- The run p_run of source p_code, locked, after the check of the sender: so a batch and the completion of the same
-- run run one after the other. Null when the source or the run is unknown (or the caller may not read it).
create function sender_run(p_code text, p_run bigint)
returns run language plpgsql set search_path = recon, public as $$
declare
    s source;
    r run;
begin
    select * into s from source where code = p_code;
    if not found then
        return null;
    end if;
    perform check_sender(s);
    select * into r from run where id = p_run and source_id = s.id for update;
    if not found then
        return null;
    end if;
    return r;
end $$;

-- Refuse a write to a run that is not open.
create function check_open(r run)
returns void language plpgsql immutable set search_path = recon, public as $$
begin
    if r.state <> 'open' then
        raise exception 'the run is %: it takes no more records', replace(r.state, '_', ' ') using errcode = 'CMD01';
    end if;
end $$;

-- How the counts the source sent differ from the counts that arrived (`{"type": n}`), or null when they are equal. A
-- type with no record may be left out of either.
create function count_diff(sent jsonb, got jsonb)
returns text language sql immutable set search_path = recon, public as $$
    select string_agg(format('%s: %s sent, %s arrived', k.key, coalesce((sent ->> k.key)::bigint, 0),
                             coalesce((got ->> k.key)::bigint, 0)), '; ' order by k.key)
    from (select jsonb_object_keys(coalesce(sent, '{}')) as key
          union select jsonb_object_keys(coalesce(got, '{}'))) k
    where coalesce((sent ->> k.key)::bigint, 0) <> coalesce((got ->> k.key)::bigint, 0)
$$;

-- Store a batch of records of an open run: `[{type, key, payload, links}]`, in run_record (staging). One upsert on
-- (run, type, key): a record already stored by this run with the same payload is not touched, so a batch sent twice
-- changes nothing. `new` and `changed` compare with source_record (the last run that completed). Returns the counts of
-- the batch and of the run, or null for an unknown run.
create function send_records(p_code text, p_run bigint, p_records jsonb)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := sender_run(p_code, p_run);
    twice text;
    written bigint;
    created bigint;
    changed bigint;
begin
    if r.id is null then
        return null;
    end if;
    perform check_open(r);
    select format('%s %s', b.type, b.key) into twice
    from jsonb_to_recordset(p_records) as b(type text, key text)
    group by b.type, b.key having count(*) > 1
    limit 1;
    if twice is not null then
        raise exception 'the batch has the record % twice', twice using errcode = 'CMD01';
    end if;
    with batch as (
        select b.type, b.key, coalesce(b.payload, '{}') as payload, coalesce(b.links, '[]') as links
        from jsonb_to_recordset(p_records) as b(type text, key text, payload jsonb, links jsonb)),
    staged as (
        insert into run_record as t (run_id, source_id, record_type, external_key, payload, links, payload_hash)
        select r.id, r.source_id, b.type, b.key, b.payload, b.links,
               sha256(convert_to(jsonb_build_array(b.payload, b.links)::text, 'UTF8'))
        from batch b
        on conflict (run_id, record_type, external_key) do update
        set payload = excluded.payload, links = excluded.links, payload_hash = excluded.payload_hash
        where t.payload_hash <> excluded.payload_hash
        returning t.record_type, t.external_key, t.payload_hash)
    select count(*), count(*) filter (where x.id is null),
           count(*) filter (where x.id is not null and x.payload_hash <> g.payload_hash)
    into written, created, changed
    from staged g
    left join source_record x
           on x.source_id = r.source_id and x.record_type = g.record_type and x.external_key = g.external_key;
    return jsonb_build_object(
        'run_id', r.id, 'accepted', jsonb_array_length(p_records), 'written', written, 'new', created,
        'changed', changed, 'received', (select count(*) from run_record x where x.run_id = r.id));
end $$;

-- Close an open run with the counts by type the source says it sent. Equal to what arrived: the records of the run
-- move from run_record to source_record (a new payload moves last_changed_run, every record moves last_seen_run) and
-- the run is `loaded` (it waits for the engine, step 2). Different: the run is `failed` and says why, its records are
-- dropped and source_record does not change, so a half-sent list never counts as a full one. A type with no record may
-- be left out. The same call again after a success (a retry) returns the run. Returns the run, or null for an unknown
-- run.
create function complete_run(p_code text, p_run bigint, p_counts jsonb)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := sender_run(p_code, p_run);
    got jsonb;
    differs text;
begin
    if r.id is null then
        return null;
    end if;
    if r.state = 'loaded' and count_diff(p_counts, r.received) is null then
        return run_json(r.id);
    end if;
    perform check_open(r);
    select coalesce(jsonb_object_agg(x.record_type, x.n), '{}') into got
    from (select record_type, count(*) as n from run_record where run_id = r.id group by record_type) x;
    differs := count_diff(p_counts, got);
    if differs is null then
        insert into source_record as t (source_id, record_type, external_key, payload, links, payload_hash,
                                        first_seen_run, last_seen_run, last_changed_run)
        select g.source_id, g.record_type, g.external_key, g.payload, g.links, g.payload_hash, r.id, r.id, r.id
        from run_record g
        where g.run_id = r.id
        on conflict (source_id, record_type, external_key) do update
        set payload = excluded.payload, links = excluded.links, payload_hash = excluded.payload_hash,
            last_seen_run = excluded.last_seen_run, last_seen_at = now(),
            last_changed_run = case when t.payload_hash = excluded.payload_hash then t.last_changed_run
                                    else excluded.last_changed_run end;
    end if;
    delete from run_record where run_id = r.id;
    update run set
        expected = p_counts,
        received = got,
        state = case when differs is null then 'loaded' else 'failed' end,
        message = case when differs is not null
                       then format('the counts do not match (%s): nothing of this run is applied', differs) end,
        loaded_at = case when differs is null then now() end,
        ended_at = case when differs is not null then now() end
    where id = r.id;
    return run_json(r.id);
end $$;

-- Give up a run that is open or loaded: nothing of it is applied. The records of an open run are dropped; those of a
-- loaded run stay in source_record (they arrived complete). Returns the run, or null for an unknown run.
create function abort_run(p_code text, p_run bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := sender_run(p_code, p_run);
begin
    if r.id is null then
        return null;
    end if;
    if r.state not in ('open', 'loaded') then
        raise exception 'the run is %: it cannot be cancelled', r.state using errcode = 'CMD01';
    end if;
    delete from run_record where run_id = r.id;
    update run set state = 'cancelled', message = 'cancelled by ' || current_actor(), ended_at = now()
    where id = r.id;
    return run_json(r.id);
end $$;

-- 7. What cairn_scoped may touch -------------------------------------------------------------------------------------

-- Sources: every row (no data of an organization). Settings: no row (administrators are never scoped). History: no
-- grant at all (administrators only). Runs and records, also the records of open runs: the sources whose owner
-- organization the caller may write (`cairn.write_orgs`, migration 0015): a unit reads and sends the records of its own
-- sources only. Each `(select rights.x())` is computed once per statement.
grant usage on schema recon to cairn_scoped;
grant select on source, source_config to cairn_scoped;
grant select, insert, update on run, source_record to cairn_scoped;
grant select, insert, update, delete on run_record to cairn_scoped;

alter table source enable row level security;
create policy source_all on source for select to cairn_scoped using (true);

alter table source_config enable row level security;
create policy source_config_none on source_config for select to cairn_scoped using (false);

alter table config_history enable row level security;

alter table run enable row level security;
create policy run_scoped on run to cairn_scoped
    using (exists (select 1 from source s
                   where s.id = run.source_id and s.org_id = any ((select rights.write_orgs())::uuid[])))
    with check (exists (select 1 from source s
                        where s.id = run.source_id and s.org_id = any ((select rights.write_orgs())::uuid[])));

alter table source_record enable row level security;
create policy source_record_scoped on source_record to cairn_scoped
    using (exists (select 1 from source s
                   where s.id = source_record.source_id and s.org_id = any ((select rights.write_orgs())::uuid[])))
    with check (exists (select 1 from source s
                        where s.id = source_record.source_id
                          and s.org_id = any ((select rights.write_orgs())::uuid[])));

alter table run_record enable row level security;
create policy run_record_scoped on run_record to cairn_scoped
    using (exists (select 1 from source s
                   where s.id = run_record.source_id and s.org_id = any ((select rights.write_orgs())::uuid[])))
    with check (exists (select 1 from source s
                        where s.id = run_record.source_id
                          and s.org_id = any ((select rights.write_orgs())::uuid[])));
