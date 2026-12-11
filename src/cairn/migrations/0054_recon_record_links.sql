-- Application delivery sources, step 2: links from a record to an item, by hand (roadmap 8.2, ADR 0050), in the
-- schema `recon`.
--
-- A Git repository, a Sonar project or a package do not fail at run time: they stay raw records of their source
-- (`recon.source_record`), linked to an item, usually a component (design `application-sources-and-api-map.md`,
-- sections 3.1 and 3.3). Phase 4 gives a record one sticky item (`source_record.ci_id`); a repository that builds
-- several components needs several items, so links get a table of their own:
--
-- - `recon.record_link`: a record, an item, a role (what the record is for the item: data, the lookup list
--   `record_link_role`), how the link was made (`manual`; `suggestion`, `rule` and `chain` come with roadmap 8.4 and
--   8.9), the evidence of the link, who made it and when. A record may link to several items, an item to several
--   records. The source, the type and the key of the record are copied on the link (a record never changes them; a
--   foreign key keeps the copy right), so a caller who reads the item but not the records of the source still sees
--   which record is linked (ADR 0050).
-- - `recon.link_refusal`: a link a person said is wrong ("Not this one"), so that no suggestion offers it again
--   (roadmap 8.9). A link made by hand removes the refusal of the same record and item.
-- - `recon.record_link_history`: every version of a link and of a refusal, with the change set and the owner
--   organization of the item when it was written.
--
-- Rights (design 3.3): to link, unlink or refuse, the caller needs the right to change the item (class right `update`,
-- write access to its organization, ADR 0017), checked by triggers as for identifiers (CMD03; CMD01 for an unknown or
-- deleted item). To link a record, the caller must also read it: row level security of `recon.source_record` (the
-- records of the sources whose organization the caller may write: administrators and people with a grant on the
-- default organization of the source, design 9.1).
--
-- Read isolation: a link and a refusal are visible when their item is; their history by the owner of the item when it
-- was written. The record itself (when it was last seen, whether it is gone, its summary) only for those who read the
-- records of its source, as before; its payload summary only for those who may read the payload
-- (`recon.may_read_payload`, migration 0036). No policy of an earlier table changes.
--
-- Reads: `recon.ci_record_links_json` (the "Linked records" section of the item page; on an application, also the
-- links of its components and instances, read only) and `recon.source_records_json` (the search of the "Link a source"
-- dialog and the page "Records to link"). Writes: `recon.add_record_links`, `recon.remove_record_link`,
-- `recon.remove_link_refusal`. Each runs as the caller; no function here is SECURITY DEFINER.
--
-- Undo: drop the functions of this migration; drop the tables record_link_history, link_refusal and record_link;
-- delete the list `record_link_role` and its values (unless an administrator made it before). The links, the refusals
-- and their history are lost.
set local search_path = recon, public;

-- 1. The roles of a linked record: a lookup list ----------------------------------------------------------------------

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('record_link_role', 'Role of a linked record', 'What a record of a delivery tool is for the item it is linked to')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('source_code', 'Source code', 10), ('quality', 'Code quality', 20), ('package', 'Package', 30),
             ('scan', 'Security scan', 40), ('runtime', 'Run time', 50)) as v(code, label, sort_order)
cross join list;

-- 2. Tables ----------------------------------------------------------------------------------------------------------

create table record_link (
    record_id    bigint not null references source_record,
    ci_id        uuid not null references cmdb.ci,  -- the shared CI: the foreign key across modules ADR 0003 allows
    source_id    smallint not null,
    record_type  text not null,
    external_key text not null,
    role         text not null check (char_length(role) between 1 and 50),
    method       text not null default 'manual' check (method in ('manual', 'suggestion', 'rule', 'chain')),
    evidence     jsonb check (jsonb_typeof(evidence) = 'object'),
    linked_by    text not null,
    linked_at    timestamptz not null default now(),
    row_version  int not null default 1,
    primary key (record_id, ci_id),
    foreign key (source_id, record_type, external_key) references source_record (source_id, record_type, external_key)
);
create index record_link_ci on record_link (ci_id);
comment on table record_link is 'A link from a record of a source to an item, made by a person or a rule (ADR 0050)';
comment on column record_link.role is 'What the record is for the item: a code of the lookup list record_link_role';
comment on column record_link.method is
    '`manual` (by a person), `suggestion` (a suggestion a person accepted), `rule`, `chain` (an exact key)';
comment on column record_link.evidence is 'For `suggestion`, `rule` and `chain`: the keys that matched';
comment on column record_link.external_key is 'Copied from the record (with source_id and record_type): never changes';

create table link_refusal (
    record_id    bigint not null references source_record,
    ci_id        uuid not null references cmdb.ci,
    source_id    smallint not null,
    record_type  text not null,
    external_key text not null,
    refused_by   text not null,
    refused_at   timestamptz not null default now(),
    primary key (record_id, ci_id),
    foreign key (source_id, record_type, external_key) references source_record (source_id, record_type, external_key)
);
create index link_refusal_ci on link_refusal (ci_id);
comment on table link_refusal is 'A link a person said is wrong: no suggestion offers it again (ADR 0050)';

-- Every version of a link and of a refusal. Append-only.
create table record_link_history (
    id            bigint generated always as identity primary key,
    kind          text not null check (kind in ('link', 'refusal')),
    op            char(1) not null check (op in ('I', 'U', 'D')),
    record_id     bigint not null,
    ci_id         uuid not null,
    at            timestamptz not null default clock_timestamp(),
    change_set_id bigint not null,  -- a cmdb.change_set_info; no foreign key across modules (ADR 0003)
    org_id        uuid,
    snapshot      jsonb not null
);
create index record_link_history_ci on record_link_history (ci_id, id);
comment on column record_link_history.org_id is
    'The organization that owned the item when this version was written: read isolation (ADR 0017)';

-- 3. Rules ------------------------------------------------------------------------------------------------------------

-- May the caller change the links of item p_ci? As for its identifiers (cmdb.check_identifier_change): the class
-- right `update` and write access to the organization of the item (CMD03); an item the caller may not read is unknown
-- (CMD01), as one that does not exist; the links of a deleted item stay as they were (CMD01). Messages name no item
-- and no organization. Runs as the caller, so read isolation applies.
create function check_link_change(p_ci uuid)
returns void language plpgsql stable set search_path = recon, public as $$
declare
    cls smallint;
    org uuid;
    gone timestamptz;
begin
    select c.class_id, c.org_id, c.deleted_at into cls, org, gone from cmdb.ci c where c.id = p_ci;
    if cls is null then
        raise exception 'unknown configuration item' using errcode = 'CMD01';
    end if;
    perform rights.check_right(cls, 'update');
    if not rights.may_write_org(org) then
        raise exception 'you have no write access to the organization of this item' using errcode = 'CMD03';
    end if;
    if gone is not null then
        raise exception 'the item is deleted: its linked records cannot change' using errcode = 'CMD01';
    end if;
end $$;

-- The record p_record as the caller reads it (row level security of source_record); CMD01 when there is none, with a
-- message that says nothing of a record the caller may not read.
create function check_link_record(p_record bigint)
returns source_record language plpgsql stable set search_path = recon, public as $$
declare
    x source_record;
begin
    select * into x from source_record where id = p_record;
    if x.id is null then
        raise exception 'unknown record' using errcode = 'CMD01';
    end if;
    return x;
end $$;

-- The rights (check_link_change), then the rules of a link: a record the caller reads, whose source, type and key are
-- copied on the link; a role of the list record_link_role (an inactive value only when it does not change); who made
-- the link and when. The record and the item of a link never change; the evidence is a JSON object.
create function trg_record_link_rules() returns trigger
language plpgsql set search_path = recon, public as $$
declare
    x source_record;
begin
    if tg_op = 'DELETE' then
        perform check_link_change(old.ci_id);
        return old;
    end if;
    if tg_op = 'UPDATE' and (new.record_id, new.ci_id, new.source_id, new.record_type, new.external_key)
                            is distinct from (old.record_id, old.ci_id, old.source_id, old.record_type, old.external_key)
    then
        raise exception 'the record and the item of a link cannot change: remove the link and add another'
            using errcode = 'CMD01';
    end if;
    perform check_link_change(new.ci_id);
    if tg_op = 'UPDATE' then
        if (new.role, new.method, new.evidence) is not distinct from (old.role, old.method, old.evidence) then
            return new;
        end if;
        new.row_version := old.row_version + 1;
        new.linked_by := old.linked_by;
        new.linked_at := old.linked_at;
    else
        x := check_link_record(new.record_id);
        new.source_id := x.source_id;
        new.record_type := x.record_type;
        new.external_key := x.external_key;
        new.linked_by := current_actor();
        new.linked_at := now();
        new.row_version := 1;
    end if;
    if not exists (select 1 from catalog.lookup_value v join catalog.lookup_list l on l.id = v.list_id
                   where l.code = 'record_link_role' and v.code = new.role
                     and (v.active or (tg_op = 'UPDATE' and new.role = old.role))) then
        raise exception 'unknown role "%" of a linked record', coalesce(new.role, '') using errcode = 'CMD01';
    end if;
    if new.evidence is not null and jsonb_typeof(new.evidence) <> 'object' then
        raise exception 'the evidence of a link is a JSON object' using errcode = 'CMD01';
    end if;
    return new;
end $$;
create trigger record_link_0_rules before insert or update or delete on record_link
    for each row execute function trg_record_link_rules();

-- The rights (check_link_change), then a record the caller reads, or the record of a link of the same item (a unit
-- marks wrong a link someone else made to a record of a source it may not read: it sees the link, so it learns
-- nothing new), whose source, type and key are copied; who refused the link and when. A refusal never changes:
-- remove it.
create function trg_link_refusal_rules() returns trigger
language plpgsql set search_path = recon, public as $$
declare
    x source_record;
begin
    if tg_op = 'DELETE' then
        perform check_link_change(old.ci_id);
        return old;
    end if;
    perform check_link_change(new.ci_id);
    if tg_op = 'UPDATE' then
        raise exception 'a refusal cannot change: remove it' using errcode = 'CMD01';
    end if;
    select l.source_id, l.record_type, l.external_key into x.source_id, x.record_type, x.external_key
    from record_link l where l.record_id = new.record_id and l.ci_id = new.ci_id;
    if not found then
        x := check_link_record(new.record_id);
    end if;
    new.source_id := x.source_id;
    new.record_type := x.record_type;
    new.external_key := x.external_key;
    new.refused_by := current_actor();
    new.refused_at := now();
    return new;
end $$;
create trigger link_refusal_0_rules before insert or update or delete on link_refusal
    for each row execute function trg_link_refusal_rules();

-- 4. History ---------------------------------------------------------------------------------------------------------

-- Every version of a link (tg_argv[0] = 'link') or of a refusal ('refusal'), with the change set of the request and
-- the owner of the item. An update that changed nothing writes nothing. Runs as the caller, who has just passed
-- check_link_change, so it reads the item. A write without a change set is refused (cmdb.current_change_set).
create function trg_record_link_history() returns trigger
language plpgsql set search_path = recon, public as $$
declare
    r jsonb;
begin
    if tg_op = 'DELETE' then
        r := to_jsonb(old);
    else
        r := to_jsonb(new);
    end if;
    if tg_op = 'UPDATE' and to_jsonb(new) = to_jsonb(old) then
        return null;
    end if;
    insert into record_link_history (kind, op, record_id, ci_id, change_set_id, org_id, snapshot)
    values (tg_argv[0], left(tg_op, 1), (r ->> 'record_id')::bigint, (r ->> 'ci_id')::uuid, cmdb.current_change_set(),
            (select c.org_id from cmdb.ci c where c.id = (r ->> 'ci_id')::uuid), r);
    return null;
end $$;
create trigger record_link_9_history after insert or update or delete on record_link
    for each row execute function trg_record_link_history('link');
create trigger link_refusal_9_history after insert or delete on link_refusal
    for each row execute function trg_record_link_history('refusal');

-- 5. Reads -----------------------------------------------------------------------------------------------------------

-- A record of a source as the "Linked records" section and the search show it, or null when the caller may not read
-- it (row level security of source_record): its name (from the mapping), when it was last seen, whether it is gone
-- (marked gone by the missing step, missing in as many full runs as the grace of its source, or not seen for longer
-- than the source's `stale_after_hours`), and, only for a caller who may read its payload (may_read_payload), a
-- summary (the first 12 text, number and true/false fields of the payload, by key; a text cut at 200 characters) and
-- the address of the record in its tool (`web_url`, `html_url` or `url` of the payload, http or https only).
create function record_seen_json(p_record bigint)
returns jsonb language sql stable set search_path = recon, public as $$
    select jsonb_build_object(
        'name', x.name,
        'last_seen_at', x.last_seen_at,
        'gone', x.status = 'gone' or x.missing_runs >= s.missing_grace_runs
                or (s.stale_after_hours is not null
                    and x.last_seen_at < now() - make_interval(hours => s.stale_after_hours)),
        'summary', case when may_read_payload(s.org_id) then
            (select coalesce(jsonb_object_agg(f.key, f.value), '{}'::jsonb)
             from (select e.key,
                          case when jsonb_typeof(e.value) = 'string' and char_length(e.value #>> '{}') > 200
                               then to_jsonb(left(e.value #>> '{}', 200) || '…') else e.value end as value
                   from jsonb_each(x.payload) e
                   where jsonb_typeof(e.value) in ('string', 'number', 'boolean')
                   order by e.key
                   limit 12) f) end,
        'url', case when may_read_payload(s.org_id) then
            (select u.v from unnest(array[x.payload ->> 'web_url', x.payload ->> 'html_url', x.payload ->> 'url'])
                             with ordinality as u(v, n)
             where u.v ~* '^https?://[^\s<>"]+$' order by u.n limit 1) end)
    from source_record x
    join source s on s.id = x.source_id
    where x.id = p_record
$$;

-- The label of the role p_role (its code when the list has no such value).
create function link_role_label(p_role text)
returns text language sql stable set search_path = recon, public as $$
    select coalesce((select v.label from catalog.lookup_value v join catalog.lookup_list l on l.id = v.list_id
                     where l.code = 'record_link_role' and v.code = p_role), p_role)
$$;

-- The "Linked records" section of item p_ci, as the caller sees it. Null when the item does not exist or the caller
-- may not read it.
-- - `links`: the links of the item; for an application (or below) also, read only, the links of the live items it
--   contains (its components and instances) and of the live items that are an instance of one of its components.
--   Each link with the item it is on (`own`: this item), its record as record_seen_json gives it (null when the
--   caller may not read the records of the source), the role and how it was made. Links of items the caller may not
--   read are left out (row level security).
-- - `refusals`: the refused links of the item.
-- - `history`: the last 50 versions of the links and refusals of the item, newest first, with who and why.
-- - `roles`: the roles a new link may take; `may_change`: the caller may link and unlink records of this item.
create function ci_record_links_json(p_ci uuid)
returns jsonb language sql stable set search_path = recon, public as $$
    with item as (
        select c.id, c.name, c.class_id, c.org_id, c.deleted_at, k.code as class_code,
               cmdb.class_under(c.class_id, 'application') as is_app
        from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id
        where c.id = p_ci),
    parts as (
        select r.target_ci_id as id
        from item i
        join cmdb.ci_rel r on r.source_ci_id = i.id and r.deleted_at is null
        join cmdb.rel_type t on t.id = r.rel_type_id and t.code = 'contains'
        join cmdb.ci p on p.id = r.target_ci_id and p.deleted_at is null
        where i.is_app),
    instances as (
        select x.source_ci_id as id
        from parts
        join cmdb.ci_rel x on x.target_ci_id = parts.id and x.deleted_at is null
        join cmdb.rel_type xt on xt.id = x.rel_type_id and xt.code = 'instance_of'
        join cmdb.ci n on n.id = x.source_ci_id and n.deleted_at is null),
    items as (
        select id from item
        union
        select id from parts
        union
        select id from instances)
    select jsonb_build_object(
        'ci_id', i.id, 'name', i.name, 'class', i.class_code,
        'may_change', i.deleted_at is null and rights.may(i.class_id, 'update') and rights.may_write_org(i.org_id),
        'roles', (select coalesce(jsonb_agg(jsonb_build_object('code', v.code, 'label', v.label)
                                            order by v.sort_order, v.code), '[]'::jsonb)
                  from catalog.lookup_value v join catalog.lookup_list l on l.id = v.list_id
                  where l.code = 'record_link_role' and v.active),
        'links', (select coalesce(jsonb_agg(jsonb_build_object(
                         'record_id', l.record_id, 'source', s.code, 'source_label', s.label,
                         'record_type', l.record_type, 'key', l.external_key,
                         'role', l.role, 'role_label', link_role_label(l.role),
                         'method', l.method, 'evidence', l.evidence, 'linked_by', l.linked_by, 'linked_at', l.linked_at,
                         'item', item_ref(l.ci_id), 'own', l.ci_id = i.id,
                         'record', record_seen_json(l.record_id))
                         order by s.label, s.code, l.ci_id <> i.id, l.record_type, l.external_key, l.ci_id), '[]'::jsonb)
                  from record_link l
                  join items on items.id = l.ci_id
                  join source s on s.id = l.source_id),
        'refusals', (select coalesce(jsonb_agg(jsonb_build_object(
                            'record_id', f.record_id, 'source', s.code, 'source_label', s.label,
                            'record_type', f.record_type, 'key', f.external_key,
                            'refused_by', f.refused_by, 'refused_at', f.refused_at)
                            order by s.label, f.record_type, f.external_key), '[]'::jsonb)
                     from link_refusal f join source s on s.id = f.source_id
                     where f.ci_id = i.id),
        'history', (select coalesce(jsonb_agg(jsonb_build_object(
                           'kind', h.kind, 'op', h.op, 'at', h.at, 'record_id', h.record_id,
                           'source_label', s.label, 'record_type', h.snapshot ->> 'record_type',
                           'key', h.snapshot ->> 'external_key',
                           'role_label', case when h.kind = 'link' then link_role_label(h.snapshot ->> 'role') end,
                           'actor', cs.actor, 'reason', cs.reason, 'ticket', cs.ticket_ref)
                           order by h.id desc), '[]'::jsonb)
                    from (select * from record_link_history y where y.ci_id = i.id order by y.id desc limit 50) h
                    left join source s on s.id = (h.snapshot ->> 'source_id')::smallint
                    left join cmdb.change_set_info cs on cs.id = h.change_set_id))
    from item i
$$;

-- A page of the records of source p_source (its code; every source when null), as the caller reads them (row level
-- security of source_record), for the "Link a source" dialog and the page "Records to link". Null for an unknown
-- source.
-- - p_q: a part of the key, of the name the mapping gave, or (for a caller who may read the payload) of the `name` or
--   `url` of the payload; case is ignored.
-- - p_filter: `to_link`: the records with no item (no sticky item of phase 4, no link the caller sees) and not
--   ignored; `ignored`: the records a person ignored (review decision `ignore`); `all`.
-- Records of people and teams (LDAP) and software lists are left out: they are not linked by hand. Each record with
-- record_seen_json, its review decision, the item phase 4 linked it to and the links the caller sees (a record linked
-- to another item is marked, not hidden), by source, type and key.
create function source_records_json(p_source text, p_q text, p_filter text, p_limit int, p_offset int)
returns jsonb language sql stable set search_path = recon, public as $$
    with src as (
        select s.id from source s where s.code = p_source),
    hit as (
        select x.id, s.code, x.record_type, x.external_key
        from source_record x
        join source s on s.id = x.source_id
        where (p_source is null or x.source_id = (select src.id from src))
          and not x.record_type = any (party_types() || software_types())
          and (p_q is null
               or strpos(lower(x.external_key), lower(p_q)) > 0
               or strpos(lower(x.name), lower(p_q)) > 0
               or (may_read_payload(s.org_id)
                   and (strpos(lower(x.payload ->> 'name'), lower(p_q)) > 0
                        or strpos(lower(x.payload ->> 'url'), lower(p_q)) > 0)))
          and case p_filter
                  when 'to_link' then x.ci_id is null and x.decision is distinct from 'ignore'
                                      and not exists (select 1 from record_link l where l.record_id = x.id)
                  when 'ignored' then x.decision = 'ignore'
                  else true end
        order by s.code, x.record_type, x.external_key
        limit p_limit + 1 offset p_offset)
    select case when p_source is null or exists (select 1 from src) then jsonb_build_object(
        'source', p_source, 'limit', p_limit, 'offset', p_offset, 'more', (select count(*) from hit) > p_limit,
        'items', (select coalesce(jsonb_agg(jsonb_build_object(
                         'id', x.id, 'source', s.code, 'source_label', s.label, 'record_type', x.record_type,
                         'key', x.external_key, 'decision', x.decision,
                         'record', record_seen_json(x.id),
                         'item', item_ref(x.ci_id),
                         'links', (select coalesce(jsonb_agg(jsonb_build_object(
                                          'item', item_ref(l.ci_id), 'role', l.role,
                                          'role_label', link_role_label(l.role), 'method', l.method)
                                          order by l.linked_at, l.ci_id), '[]'::jsonb)
                                   from record_link l where l.record_id = x.id))
                         order by h.code, h.record_type, h.external_key), '[]'::jsonb)
                  from (select * from hit order by code, record_type, external_key limit p_limit) h
                  join source_record x on x.id = h.id
                  join source s on s.id = x.source_id)) end
$$;

-- 6. Writes ----------------------------------------------------------------------------------------------------------

-- POST /cis/{ci_id}/record-links: link the records p_records to item p_ci with role p_role, by hand. A record linked
-- already keeps its link (its role becomes p_role, also when the caller may not read the record: they see the link);
-- a refusal of the same record and item goes. The triggers check the rights, the records and the role. Returns
-- ci_record_links_json; null when the item does not exist or the caller may not read it.
create function add_record_links(p_ci uuid, p_records bigint[], p_role text)
returns jsonb language plpgsql set search_path = recon, public as $$
begin
    if not exists (select 1 from cmdb.ci c where c.id = p_ci) then
        return null;
    end if;
    delete from link_refusal where ci_id = p_ci and record_id = any (p_records);
    update record_link set role = p_role
    where ci_id = p_ci and record_id = any (p_records) and role is distinct from p_role;
    insert into record_link (record_id, ci_id, role, method, linked_by)
    select distinct r, p_ci, p_role, 'manual', current_actor() from unnest(p_records) r
    where not exists (select 1 from record_link l where l.ci_id = p_ci and l.record_id = r)
    on conflict (record_id, ci_id) do update set role = excluded.role
        where record_link.role is distinct from excluded.role;
    return ci_record_links_json(p_ci);
end $$;

-- DELETE /cis/{ci_id}/record-links/{record_id}: remove the link of record p_record and item p_ci; with p_wrong, also
-- refuse it (a suggestion never offers it again). A link found by a chain of exact keys is removed with its anchor,
-- or refused (CMD01). Returns ci_record_links_json; null when the item or the link does not exist or the caller may
-- not read it.
create function remove_record_link(p_ci uuid, p_record bigint, p_wrong boolean)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    l record_link;
begin
    select * into l from record_link where ci_id = p_ci and record_id = p_record;
    if l.record_id is null then
        return null;
    end if;
    if l.method = 'chain' and not p_wrong then
        raise exception 'this link was found from another link: remove that link, or mark this one as wrong'
            using errcode = 'CMD01';
    end if;
    -- The refusal first: its trigger takes the record from the link when the caller may not read the record.
    if p_wrong then
        insert into link_refusal (record_id, ci_id, refused_by) values (p_record, p_ci, current_actor())
        on conflict do nothing;
    end if;
    delete from record_link where ci_id = p_ci and record_id = p_record;
    return ci_record_links_json(p_ci);
end $$;

-- DELETE /cis/{ci_id}/record-refusals/{record_id}: remove the refusal of record p_record for item p_ci. Returns
-- ci_record_links_json; null when the item or the refusal does not exist or the caller may not read it.
create function remove_link_refusal(p_ci uuid, p_record bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
begin
    delete from link_refusal where ci_id = p_ci and record_id = p_record;
    if not found then
        return null;
    end if;
    return ci_record_links_json(p_ci);
end $$;

-- 7. What cairn_scoped may touch ------------------------------------------------------------------------------------

-- Links and refusals hold data of an organization: visible when their item is. The history by the owner of the item
-- when the version was written; a history row only from inside a trigger, with the change set of this transaction.
grant select, insert, update, delete on record_link to cairn_scoped;
grant select, insert, delete on link_refusal to cairn_scoped;
grant select, insert on record_link_history to cairn_scoped;
grant usage on sequence record_link_history_id_seq to cairn_scoped;

alter table record_link enable row level security;
create policy record_link_scoped on record_link to cairn_scoped
    using (exists (select 1 from cmdb.ci c where c.id = record_link.ci_id))
    with check (exists (select 1 from cmdb.ci c where c.id = record_link.ci_id));

alter table link_refusal enable row level security;
create policy link_refusal_scoped on link_refusal to cairn_scoped
    using (exists (select 1 from cmdb.ci c where c.id = link_refusal.ci_id))
    with check (exists (select 1 from cmdb.ci c where c.id = link_refusal.ci_id));

alter table record_link_history enable row level security;
create policy record_link_history_read on record_link_history for select to cairn_scoped
    using (org_id = any ((select rights.read_orgs())::uuid[]));
create policy record_link_history_write on record_link_history for insert to cairn_scoped
    with check (pg_trigger_depth() > 0
                and change_set_id = nullif(current_setting('cmdb.change_set_id', true), '')::bigint);
