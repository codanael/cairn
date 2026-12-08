-- Organizations, teams and people (roadmap 2.1 and 2.2, ADR 0015), in the schema `party` of the module `party`.
-- People are not CIs: they have no class, no lifecycle and no impact, and they are personal data. A person keeps only
-- what Cairn needs: a display name, an email, the directory account (AD / LDAP) and the Keycloak subject (to map a
-- signed-in user to a person later). Names and emails never go to logs, spans or error messages.
--
-- One table `party.party` holds the three kinds, as `cmdb.ci` holds every class: a later `party.ci_contact (ci_id,
-- party_id, role)` (roadmap 2.3) then needs one foreign key for an owner that is a person or a team.
-- - An organization may belong to a parent organization (`parent_id`): the organizations form a tree. A trigger
--   refuses a cycle; an advisory lock (taken before any row lock on another party) makes two moves at the same time
--   run one after the other.
-- - A team belongs to one organization (`parent_id`, required).
-- - A person may belong to one organization (`parent_id`) and have a manager (`manager_id`, a person, no cycle).
-- - `party.team_member` says who is in a team, as a member or a lead.
-- Nothing is deleted: a party is deactivated (`active` false). Removing a member deletes the row; its history stays.
--
-- History: every insert, update and delete writes a version to `party.history`, with the change set of the request
-- (cmdb.begin_change, docs/data-access.md rule 11): who, when, why, from where. The change set table belongs to the
-- cmdb module, so (ADR 0003) `party.history.change_set_id` has no foreign key, as `audit.api_call.change_set_id`
-- (migration 0012), and the party module reads change sets only through the view `cmdb.change_set_info` that the
-- cmdb module publishes below (section 0).
-- Rights: with sign-in on (transaction setting `cairn.roles`, ADR 0013), only `admin` and `importer` may write here;
-- other roles get SQLSTATE CMD03 (403). Without roles (sign-in off, migrations, demo loader) nothing is checked.
-- Rule violations raise CMD01 (422).
--
-- Undo: `drop schema party cascade; drop view cmdb.change_set_info;` (every organization, team, person and their
-- history is lost).

-- 0. Published by the cmdb module ------------------------------------------------------------------------------------

-- The change sets as other modules may read them (ADR 0003: other modules read a module's tables only through its
-- interface or the views it publishes). This view is part of the public interface of the cmdb module, like
-- `cairn.cmdb.api`: its columns only grow, and a change to `cmdb.change_set` keeps them.
create view cmdb.change_set_info as
select cs.id, cs.at, cs.actor, cs.actor_subject, cs.origin, cs.reason, cs.ticket_ref, cs.request_id
from cmdb.change_set cs;
comment on view cmdb.change_set_info is
    'Published interface of the cmdb module: who, when, why and from where of a change set, for other modules';

create schema party;
set local search_path = party, public;

-- 1. Tables ----------------------------------------------------------------------------------------------------------

create table party (
    id               uuid primary key default uuidv7(),
    kind             text not null check (kind in ('organization', 'team', 'person')),
    name             text not null check (btrim(name) <> '' and char_length(name) <= 200),
    parent_id        uuid references party,
    manager_id       uuid references party,
    email            text check (char_length(email) <= 320 and email ~ '^[^@[:space:]]+@[^@[:space:]]+$'),
    username         text check (btrim(username) <> '' and char_length(username) <= 200),
    keycloak_subject text check (btrim(keycloak_subject) <> '' and char_length(keycloak_subject) <= 200),
    external_id      text check (btrim(external_id) <> '' and char_length(external_id) <= 500),
    active           boolean not null default true,
    row_version      int not null default 1,
    created_at       timestamptz not null default now(),
    updated_at       timestamptz not null default now(),
    constraint party_team_in_organization check (kind <> 'team' or parent_id is not null),
    constraint party_person_fields check (
        kind = 'person' or (manager_id is null and email is null and username is null and keycloak_subject is null)),
    constraint party_not_own_parent check (parent_id <> id),
    constraint party_not_own_manager check (manager_id <> id)
);
comment on table party is 'Organizations (a tree), teams and people. Not CIs (ADR 0015). Never deleted: deactivated';
comment on column party.parent_id is
    'The organization this party belongs to: for an organization its parent, for a team its organization';
comment on column party.manager_id is 'Only for a person: their manager, a person';
comment on column party.email is 'Only for a person. Personal data: never logged';
comment on column party.username is 'Only for a person: the directory account (AD / LDAP), e.g. the sAMAccountName';
comment on column party.keycloak_subject is 'Only for a person: the Keycloak subject (sub), to map a signed-in user';
comment on column party.external_id is 'The id of the party in its source directory, for imports (roadmap 4.5)';

create unique index party_external_id on party (kind, external_id) where external_id is not null;
create unique index party_keycloak_subject on party (keycloak_subject) where keycloak_subject is not null;
create unique index party_username on party (lower(username)) where username is not null;
-- Two active organizations under one parent (or two roots), or two active teams of one organization, may not share a
-- name. People may: two people can have the same name.
create unique index party_organization_name on party (parent_id, lower(name)) nulls not distinct
    where kind = 'organization' and active;
create unique index party_team_name on party (parent_id, lower(name)) where kind = 'team' and active;
create index party_parent on party (parent_id) where parent_id is not null;
create index party_manager on party (manager_id) where manager_id is not null;
-- Search of people (and teams) by part of the name, as for CIs (migration 0006, which created pg_trgm).
create index party_name_trgm on party using gin (lower(name) gin_trgm_ops);

create table team_member (
    id          uuid primary key default uuidv7(),
    team_id     uuid not null references party,
    person_id   uuid not null references party,
    role        text not null default 'member' check (role in ('member', 'lead')),
    row_version int not null default 1,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now(),
    unique (team_id, person_id)
);
comment on table team_member is 'Who is in a team, as a member or a lead. Removing a member deletes the row';
create index team_member_person on team_member (person_id);

create table history (
    entity        text not null check (entity in ('party', 'team_member')),
    entity_id     uuid not null,
    parties       uuid[] not null,  -- the parties this version is about: the party, or the team and the person
    row_version   int not null,
    valid_from    timestamptz not null,
    valid_to      timestamptz not null default 'infinity',
    op            char(1) not null check (op in ('I', 'U', 'D')),
    change_set_id bigint not null,  -- a cmdb.change_set_info; no foreign key across modules (ADR 0003)
    snapshot      jsonb not null,
    diff          jsonb not null,
    primary key (entity_id, row_version)
);
comment on table history is 'Every version of a party or a membership, with its change set (who, when, why)';
create index history_parties on history using gin (parties);

-- 2. Rights ----------------------------------------------------------------------------------------------------------

-- Raise CMD03 (the API answers 403) unless the roles of this transaction (`cairn.roles`, set by cmdb.begin_change,
-- ADR 0013) include `admin` or `importer`. No roles set (sign-in off, trusted callers): no check. The rights per class
-- of ADR 0013 do not apply: organizations, teams and people are not CIs and have no class.
create function trg_rights()
returns trigger language plpgsql set search_path = party, public as $$
declare
    roles text := nullif(current_setting('cairn.roles', true), '');
begin
    if roles is not null and not (roles::jsonb ?| array['admin', 'importer']) then
        raise exception 'your roles do not allow changing organizations, teams and people' using errcode = 'CMD03';
    end if;
    return coalesce(new, old);
end $$;

-- 3. Rules -----------------------------------------------------------------------------------------------------------

-- The key of the advisory lock taken while a move in the organization tree or in the manager chain is checked, so two
-- moves at the same time cannot build a cycle together.
create function tree_lock_key() returns bigint language sql immutable as $$ select 7061727479::bigint $$;

-- Check a party before it is written: the kind never changes; the parent is an active organization (when set,
-- changed or when the party becomes active again), and no organization goes under itself; the manager is an active
-- person, and no one manages, directly or not, their own manager; an organization with active parties under it
-- cannot be deactivated. Messages name no party: names are personal data for people.
create function trg_party_validate()
returns trigger language plpgsql set search_path = party, public as $$
declare
    is_insert boolean := tg_op = 'INSERT';
    waking boolean := false;  -- an inactive party becomes active again
    moving_org boolean := false;  -- an organization gets another parent
    ref_kind text;
    ref_active boolean;
begin
    if not is_insert then
        if new.kind <> old.kind then
            raise exception 'an organization, a team or a person cannot change its kind' using errcode = 'CMD01';
        end if;
        waking := new.active and not old.active;
    end if;
    new.name := btrim(new.name);

    if new.parent_id is not null and (is_insert or waking or new.parent_id is distinct from old.parent_id) then
        moving_org := not is_insert and new.kind = 'organization' and new.parent_id is distinct from old.parent_id;
        if moving_org then
            -- A move in the tree takes the tree lock first, then reads the parent without a row lock: the read has a
            -- fresh snapshot, so it sees what a move or a deactivation that held the lock before has committed. A
            -- row lock on the parent here would wait for a move of that parent, which may itself wait for this row:
            -- two opposite moves at the same time would deadlock (40P01) instead of one of them seeing the cycle.
            perform pg_advisory_xact_lock(tree_lock_key());
            select p.kind, p.active into ref_kind, ref_active from party p where p.id = new.parent_id;
        else
            -- `for share`: waits for a deactivation of that organization running at the same time, then sees it.
            select p.kind, p.active into ref_kind, ref_active from party p where p.id = new.parent_id for share;
        end if;
        if ref_kind is null then
            raise exception 'unknown organization' using errcode = 'CMD01';
        elsif ref_kind <> 'organization' then
            raise exception 'a % can only belong to an organization', new.kind using errcode = 'CMD01';
        elsif new.active and not ref_active then
            raise exception 'the organization is inactive' using errcode = 'CMD01';
        end if;
        if moving_org then
            if exists (
                with recursive above(id) as (
                    select new.parent_id
                    union
                    select o.parent_id from party o join above a on o.id = a.id where o.parent_id is not null)
                select 1 from above where above.id = new.id) then
                raise exception 'an organization cannot be placed under itself or under one of its sub-organizations'
                    using errcode = 'CMD01';
            end if;
        end if;
    end if;

    if new.manager_id is not null and (is_insert or waking or new.manager_id is distinct from old.manager_id) then
        select p.kind, p.active into ref_kind, ref_active from party p where p.id = new.manager_id;
        if ref_kind is null then
            raise exception 'unknown manager' using errcode = 'CMD01';
        elsif ref_kind <> 'person' then
            raise exception 'a manager must be a person' using errcode = 'CMD01';
        elsif new.active and not ref_active then
            raise exception 'the manager is inactive' using errcode = 'CMD01';
        end if;
        if not is_insert and new.manager_id is distinct from old.manager_id then
            perform pg_advisory_xact_lock(tree_lock_key());
            if exists (
                with recursive bosses(id) as (
                    select new.manager_id
                    union
                    select p.manager_id from party p join bosses b on p.id = b.id where p.manager_id is not null)
                select 1 from bosses where bosses.id = new.id) then
                raise exception 'a person cannot be managed by someone they manage, directly or not'
                    using errcode = 'CMD01';
            end if;
        end if;
    end if;

    if not is_insert and new.kind = 'organization' and old.active and not new.active then
        -- The tree lock first: a move of an organization under this one, running at the same time, has then committed
        -- (and the check below sees it) or waits and then sees this organization inactive.
        perform pg_advisory_xact_lock(tree_lock_key());
        if exists (select 1 from party c where c.parent_id = new.id and c.active) then
            raise exception 'the organization still has active sub-organizations, teams or people: move or deactivate '
                            'them first' using errcode = 'CMD01';
        end if;
    end if;
    return new;
end $$;

-- Check a membership before it is written: the team is an active team, the person an active person, and a
-- membership never moves to another team or person (remove it and add a new one).
create function trg_team_member_validate()
returns trigger language plpgsql set search_path = party, public as $$
declare
    ref_kind text;
    ref_active boolean;
begin
    if tg_op = 'UPDATE' then
        if (new.team_id, new.person_id) is distinct from (old.team_id, old.person_id) then
            raise exception 'a membership cannot move: remove it and add a new one' using errcode = 'CMD01';
        end if;
        return new;
    end if;
    select p.kind, p.active into ref_kind, ref_active from party p where p.id = new.team_id for share;
    if ref_kind is distinct from 'team' then
        raise exception 'unknown team' using errcode = 'CMD01';
    elsif not ref_active then
        raise exception 'the team is inactive' using errcode = 'CMD01';
    end if;
    select p.kind, p.active into ref_kind, ref_active from party p where p.id = new.person_id for share;
    if ref_kind is distinct from 'person' then
        raise exception 'unknown person' using errcode = 'CMD01';
    elsif not ref_active then
        raise exception 'the person is inactive' using errcode = 'CMD01';
    end if;
    return new;
end $$;

-- 4. Versions and history --------------------------------------------------------------------------------------------

-- {"field": [old, new]} for what changed; the bookkeeping columns do not count, and a missing field is null (so a new
-- party does not list its empty fields).
create function row_diff(o jsonb, n jsonb)
returns jsonb language sql immutable set search_path = party, public as $$
    select coalesce(jsonb_object_agg(k, jsonb_build_array(coalesce(o -> k, 'null'), coalesce(n -> k, 'null'))), '{}')
    from (select jsonb_object_keys(coalesce(o, '{}') || coalesce(n, '{}')) as k) keys
    where coalesce(o -> k, 'null') is distinct from coalesce(n -> k, 'null') and k not in ('updated_at', 'row_version')
$$;

-- A real change gets the next row_version and a new updated_at; an update that changes nothing keeps both.
create function trg_version()
returns trigger language plpgsql set search_path = party, public as $$
begin
    if row_diff(to_jsonb(old), to_jsonb(new)) <> '{}' then
        new.row_version := old.row_version + 1;
        new.updated_at := now();
    end if;
    return new;
end $$;

-- Write the version to party.history with the change set of the transaction (cmdb.current_change_set raises CMD01
-- when there is none: every write needs one). An update that changed nothing writes no version.
create function trg_history()
returns trigger language plpgsql set search_path = party, public as $$
declare
    cs bigint := cmdb.current_change_set();
    ts timestamptz := clock_timestamp();
    entity text := case tg_table_name when 'party' then 'party' else 'team_member' end;
    snap jsonb;
begin
    if tg_op = 'UPDATE' and new.row_version = old.row_version then
        return null;
    end if;
    if tg_op <> 'INSERT' then
        update history h set valid_to = ts where h.entity_id = old.id and h.valid_to = 'infinity';
    end if;
    snap := to_jsonb(case when tg_op = 'DELETE' then old else new end);
    insert into history (entity, entity_id, parties, row_version, valid_from, valid_to, op, change_set_id, snapshot,
                         diff)
    values (entity, (snap ->> 'id')::uuid,
            case entity when 'party' then array[(snap ->> 'id')::uuid]
                        else array[(snap ->> 'team_id')::uuid, (snap ->> 'person_id')::uuid] end,
            case tg_op when 'DELETE' then old.row_version + 1 else new.row_version end,
            ts, case tg_op when 'DELETE' then ts else 'infinity' end,
            left(tg_op, 1), cs, snap,
            case tg_op when 'INSERT' then row_diff(null, to_jsonb(new))
                       when 'UPDATE' then row_diff(to_jsonb(old), to_jsonb(new))
                       else row_diff(to_jsonb(old), null) end);
    return null;
end $$;

-- Triggers of one event run in name order: rights, then rules, then the version.
create trigger party_0_rights before insert or update or delete on party
    for each row execute function trg_rights();
create trigger party_1_validate before insert or update on party
    for each row execute function trg_party_validate();
create trigger party_2_version before update on party
    for each row execute function trg_version();
create trigger party_history after insert or update or delete on party
    for each row execute function trg_history();

create trigger team_member_0_rights before insert or update or delete on team_member
    for each row execute function trg_rights();
create trigger team_member_1_validate before insert or update on team_member
    for each row execute function trg_team_member_validate();
create trigger team_member_2_version before update on team_member
    for each row execute function trg_version();
create trigger team_member_history after insert or update or delete on team_member
    for each row execute function trg_history();
