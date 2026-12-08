-- Log of API calls (roadmap 1.4, ADR 0014): one row per write call (POST, PUT, PATCH, DELETE) and per refused call
-- (401, 403), in its own schema `audit`. The API writes the rows after the response, in batches, in its own
-- transactions: never in the transaction of the request (docs/data-access.md rule 2).
-- A row holds what is needed to answer "who called what, when, with which result": never the body, the token or the
-- query string. `route` is the route template (`/cis/{ci_id}`), and the values of its parameters are in
-- `path_params`. `change_set_id` points to cmdb.change_set when the call wrote one; it has no foreign key, so the
-- log and the CMDB history keep their own retention.
-- A daily job (`cleanup_api_log`, module `audit`) deletes the rows older than `days` of its payload (default 365).
-- Undo: `drop schema audit cascade; delete from jobs.job_schedule where name = 'cleanup_api_log';` (only the log of
-- API calls is lost).
create schema audit;
set local search_path = audit, public;

create table api_call (
    id            bigint generated always as identity primary key,
    at            timestamptz not null,
    method        text not null check (method in ('GET', 'HEAD', 'OPTIONS', 'POST', 'PUT', 'PATCH', 'DELETE')),
    route         text not null check (route like '/%' and char_length(route) <= 200),
    path_params   jsonb not null default '{}' check (jsonb_typeof(path_params) = 'object'),
    status        smallint not null check (status between 100 and 599),
    actor         text check (char_length(actor) <= 200),
    actor_subject text check (char_length(actor_subject) <= 200),
    roles         text[] not null default '{}',
    origin        text not null check (origin in ('ui', 'api')),
    client_id     text check (char_length(client_id) <= 200),
    request_id    uuid not null,
    trace_id      text check (trace_id ~ '^[0-9a-f]{32}$'),
    duration_ms   integer not null check (duration_ms >= 0),
    change_set_id bigint
);
comment on table api_call is 'Write calls and refused calls to the API (ADR 0014); no body, token or query string';
comment on column api_call.route is 'The route template, e.g. /cis/{ci_id}; the values are in path_params';
comment on column api_call.actor is
    'The preferred username of the token (or the client id of a machine); the declared X-Actor with sign-in off';
comment on column api_call.actor_subject is 'Keycloak subject (sub); null with sign-in off or when the token was refused';
comment on column api_call.origin is 'ui when the web UI made the call (X-Cairn-Origin), else api';
comment on column api_call.request_id is 'Also the request_id of the change set the call wrote, if any';
comment on column api_call.change_set_id is 'The cmdb.change_set the call wrote and committed; no foreign key';

-- The page of the API: newest first, optionally of one actor or of some statuses (a rare status such as 500 must not
-- read the whole table); and the retention job (oldest first).
create index api_call_at_idx on api_call (at desc, id desc);
create index api_call_actor_idx on api_call (actor, at desc, id desc);
create index api_call_status_idx on api_call (status, at desc, id desc);

-- Built-in schedule: delete entries older than 365 days, every day at 03:30 UTC. Change `days` in the payload to
-- keep them longer or shorter.
insert into jobs.job_schedule (name, kind, description, payload, cron, updated_by)
values ('cleanup_api_log', 'audit.cleanup_api_log', 'Delete entries of the API log older than 365 days',
        '{"days": 365}', '30 3 * * *', 'migration 0012');
