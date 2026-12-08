-- Sign-in (roadmap 1.1, ADR 0011): a change set also records the Keycloak subject of its actor and where the change
-- comes from (`origin`: ui, api, csv, sync or job).
-- Replaces cmdb.begin_change of migration 0002. It gets two new parameters, so the old signature is dropped first
-- (otherwise a call with four arguments would match both functions).
-- Change sets written before this migration keep a null origin and subject: we do not know them, and history is not
-- rewritten. The `not valid` check makes the origin required for every new change set without checking old rows.
-- Undo: drop function cmdb.begin_change(text, text, uuid, text, text, text); create the 0002 version again;
--       alter table cmdb.change_set drop column origin, drop column actor_subject. The origins and subjects are lost.
set local search_path = cmdb, public;

alter table change_set
    add column origin text check (origin in ('ui', 'api', 'csv', 'sync', 'job')),
    add column actor_subject text check (actor_subject <> '');
alter table change_set add constraint change_set_origin_required check (origin is not null) not valid;

comment on column change_set.actor is
    'Who: the preferred username of the token (or the client id of a machine), or the declared name with sign-in off';
comment on column change_set.actor_subject is 'Keycloak subject (sub) of the actor; null with sign-in off';
comment on column change_set.origin is 'ui, api, csv, sync or job; null only for change sets older than 0010';

drop function begin_change(text, text, uuid, text);

-- Open the change set of the current transaction; every write to ci or ci_rel must follow it.
create function begin_change(p_actor text, p_reason text default null, p_request uuid default null,
                             p_ticket text default null, p_origin text default 'api',
                             p_actor_subject text default null)
returns bigint language plpgsql set search_path = cmdb, public as $$
declare
    cs bigint;
begin
    insert into change_set (actor, reason, request_id, ticket_ref, origin, actor_subject)
    values (p_actor, p_reason, p_request, p_ticket, p_origin, p_actor_subject) returning id into cs;
    perform set_config('cmdb.change_set_id', cs::text, true);
    return cs;
end $$;
