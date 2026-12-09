-- Identifiers of CIs, uniqueness rules and the data for a duplicates report (roadmap 3.3, ADR 0023).
--
-- Identifiers (docs/data-model.md principle 5, "identity is separate from attributes"): `cmdb.ci_identifier` holds the
-- serial numbers, asset tags, host names, MAC addresses, cloud resource ids and keys in other tools of each CI. A row
-- has a kind (`cmdb.identifier_kind`, data, like the contact roles), the value as written, its normalized form, and an
-- optional source (free text until sources exist, roadmap 4.1). The kind says how a value is normalized
-- (`cmdb.normalize_identifier`): `upper` (serial numbers, asset tags), `lower` (SMBIOS UUID), `fqdn` (lower case, no
-- trailing dot), `mac` (12 hex digits, written aa:bb:cc:dd:ee:ff, any separator accepted) or `exact` (spaces around
-- removed). The identification rules of reconciliation (roadmap 4.1) will read this table.
--
-- Uniqueness rules (`cmdb.uniqueness_rule`): an administrator says that, for the live items of a class and of its
-- subclasses, the values of one identifier kind, or of one attribute (`name` for the name of the item), must be
-- different, over all organizations (`global`) or within each organization (`organization`). The database keeps the
-- rule without a race: every value a rule covers is a row of `cmdb.ci_unique_key` (rule, scope, value, CI), whose
-- primary key is the rule itself. Triggers on CIs and identifiers keep these rows in step (`cmdb.unique_keys_sync`);
-- the insert waits for a transaction that writes the same value, so two items written at the same time cannot both
-- take it. A value already taken is refused with SQLSTATE CMD05 (the API answers 409), with a message that names the
-- other item only when the caller may read it (read isolation, ADR 0017): "already used by another item" otherwise.
-- Deleted items hold no value; retired items do. A new rule is refused while live items share a value: the message
-- names up to 3 values (administrators read every organization). Rules never change: delete one and add another.
--
-- Rights: changing the identifiers of a CI is changing the CI (class right `update`, write access to its organization,
-- as for contacts), and it raises the row_version of the CI once per transaction (no lost update of a full list); only
-- administrators change rules (CMD03). Only the triggers write the keys. Read isolation: an identifier is visible when its CI is;
-- the versions of identifiers by the owner of the CI when they were written, as the versions of CIs.
--
-- History: every version of an identifier goes to `cmdb.ci_identifier_history` (with the change set; the CI history
-- of the API shows them), every added or deleted rule to `cmdb.uniqueness_rule_history`.
--
-- CSV import: a column `identifier:<kind>` (for example `identifier:serial_number`) adds that identifier to the item
-- of the row; an identifier the item has already changes nothing. The dry run checks the values of every rule.
--
-- Replaces cmdb.import_cis of migration 0020 (same signature; the latest definition).
--
-- Undo: drop the triggers ci_8_unique on cmdb.ci; drop the tables cmdb.ci_unique_key, cmdb.uniqueness_rule_history,
-- cmdb.uniqueness_rule, cmdb.ci_identifier_history, cmdb.ci_identifier and cmdb.identifier_kind, and the new
-- functions; create cmdb.import_cis of migration 0020 again. The identifiers, the rules and their history are lost.
set local search_path = cmdb, public;

-- 1. Kinds of identifier ---------------------------------------------------------------------------------------------

create table identifier_kind (
    code        text primary key check (code ~ '^[a-z][a-z0-9_]*$' and char_length(code) <= 50),
    label       text not null check (btrim(label) <> '' and char_length(label) <= 200),
    normalize   text not null check (normalize in ('upper', 'lower', 'fqdn', 'mac', 'exact')),
    description text check (char_length(description) <= 2000),
    sort_order  int not null default 100
);
comment on table identifier_kind is
    'Kinds of identifier (ADR 0023): data, extended with an insert. `normalize` says how values compare';

insert into identifier_kind (code, label, normalize, description, sort_order) values
    ('serial_number', 'Serial number', 'upper', 'Serial number of the hardware, as the manufacturer gives it', 10),
    ('asset_tag', 'Asset tag', 'upper', 'Inventory label the organization sticks on the item', 20),
    ('hostname', 'Host name', 'fqdn', 'Host name or fully qualified domain name', 30),
    ('mac_address', 'MAC address', 'mac', 'MAC address of a network interface', 40),
    ('smbios_uuid', 'SMBIOS UUID', 'lower', 'UUID of the machine in its firmware (SMBIOS)', 50),
    ('cloud_resource_id', 'Cloud resource ID', 'exact',
     'ID of the item in a cloud or virtualization platform (vCenter MOID, OpenShift UID, ARN)', 60),
    ('external_key', 'External key', 'exact', 'Key of the item in another tool (Jira Assets, Tanium, Qualys)', 70);

-- The normalized form of an identifier value, for mode p_mode (identifier_kind.normalize); null when the value is not
-- valid for that mode (empty, a MAC address without 12 hex digits, a host name with spaces). No `set search_path`: it
-- reads no table, so PostgreSQL inlines it.
create function normalize_identifier(p_mode text, p_value text)
returns text language sql immutable as $$
    select nullif(case p_mode
        when 'upper' then upper(v)
        when 'lower' then lower(v)
        when 'fqdn' then case when v !~ '\s' then lower(rtrim(v, '.')) end
        when 'mac' then case when h ~ '^[0-9a-f]{12}$'
                             then regexp_replace(h, '^(..)(..)(..)(..)(..)(..)$', '\1:\2:\3:\4:\5:\6') end
        when 'exact' then v
    end, '')
    from (select btrim(p_value, E' \t\r\n') as v) t,
         lateral (select lower(regexp_replace(t.v, '[\s:.-]', '', 'g')) as h) m
$$;

-- A label inside a sentence: "Serial number" becomes "serial number", "MAC address" and "SMBIOS UUID" stay.
create function label_noun(p_label text)
returns text language sql immutable as $$
    select case when p_label ~ '^[A-Z]{2}' then p_label else lower(left(p_label, 1)) || substr(p_label, 2) end
$$;

-- 2. Identifiers of CIs ----------------------------------------------------------------------------------------------

create table ci_identifier (
    id          uuid primary key default uuidv7(),
    ci_id       uuid not null references ci,
    kind        text not null references identifier_kind,
    value       text not null check (char_length(value) between 1 and 500),
    normalized  text not null,
    source      text check (char_length(source) <= 100),
    row_version int not null default 1,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now(),
    constraint ci_identifier_once unique (ci_id, kind, normalized)
);
-- Who else has this value: the duplicates report and the identification rules of roadmap 4.1.
create index ci_identifier_value on ci_identifier (kind, normalized);
comment on table ci_identifier is
    'Identifiers of a CI (docs/data-model.md principle 5, ADR 0023): kind, value as written, normalized value, source';
comment on column ci_identifier.normalized is 'The value as it compares (cmdb.normalize_identifier of its kind)';
comment on column ci_identifier.source is 'Where the value comes from (free text until sources exist, roadmap 4.1)';

-- May the caller change the identifiers of CI p_ci? As for its contacts (cmdb.check_contact_change): the class right
-- `update` and write access to the organization of the CI (CMD03); a CI the caller may not read is unknown (CMD01), as
-- one that does not exist; a deleted CI keeps its identifiers as they were (CMD01). Messages name no item and no
-- organization. Runs as the caller, so read isolation applies. The CI row is locked (FOR NO KEY UPDATE) until the end
-- of the transaction, so it is not deleted or moved at the same time, and two writers of the identifiers of one CI take
-- turns (ci_identifier_touch raises its row_version: with a weaker lock, both would wait for each other). Not STABLE: a
-- STABLE function may not lock rows.
create function check_identifier_change(p_ci uuid)
returns void language plpgsql set search_path = cmdb, public as $$
declare
    cls smallint;
    org uuid;
    gone timestamptz;
begin
    select c.class_id, c.org_id, c.deleted_at into cls, org, gone from ci c where c.id = p_ci for no key update;
    if cls is null then
        raise exception 'unknown configuration item' using errcode = 'CMD01';
    end if;
    perform rights.check_right(cls, 'update');
    if not rights.may_write_org(org) then
        raise exception 'you have no write access to the organization of this item' using errcode = 'CMD03';
    end if;
    if gone is not null then
        raise exception 'the item is deleted: its identifiers cannot change' using errcode = 'CMD01';
    end if;
end $$;

-- The rights (check_identifier_change), then the rules of a row: a known kind, a value valid for it (normalized here),
-- a source of at most 100 characters, each identifier once per item. The item and the kind of an identifier never
-- change. Raised as CMD01 (CMD05 for an identifier the item has already), before the checks of the table, so the API
-- gives a plain message.
create function trg_ci_identifier_rules() returns trigger
language plpgsql set search_path = cmdb, public as $$
declare
    k identifier_kind;
begin
    if tg_op = 'DELETE' then
        perform check_identifier_change(old.ci_id);
        return old;
    end if;
    perform check_identifier_change(new.ci_id);
    if tg_op = 'UPDATE' and (new.ci_id <> old.ci_id or new.kind <> old.kind) then
        raise exception 'the item and the kind of an identifier cannot change: remove it and add another'
            using errcode = 'CMD01';
    end if;
    select * into k from identifier_kind where code = new.kind;
    if k.code is null then
        raise exception 'unknown identifier kind "%"', coalesce(new.kind, '') using errcode = 'CMD01';
    end if;
    new.value := btrim(new.value, E' \t\r\n');
    if coalesce(new.value, '') = '' then
        raise exception 'the value of the % is empty', label_noun(k.label) using errcode = 'CMD01';
    end if;
    if char_length(new.value) > 500 then
        raise exception 'the value of the % is too long (at most 500 characters)', label_noun(k.label)
            using errcode = 'CMD01';
    end if;
    new.normalized := normalize_identifier(k.normalize, new.value);
    if new.normalized is null then
        raise exception '"%" is not a valid %', new.value, label_noun(k.label) using errcode = 'CMD01';
    end if;
    new.source := nullif(btrim(new.source), '');
    if char_length(new.source) > 100 then
        raise exception 'the source is too long (at most 100 characters)' using errcode = 'CMD01';
    end if;
    if exists (select 1 from ci_identifier i
               where i.ci_id = new.ci_id and i.kind = new.kind and i.normalized = new.normalized and i.id <> new.id) then
        raise exception 'the item has this % already: "%"', label_noun(k.label), new.value using errcode = 'CMD05';
    end if;
    if tg_op = 'UPDATE' then
        if (new.value, new.source) is not distinct from (old.value, old.source) then
            return new;
        end if;
        new.row_version := old.row_version + 1;
        new.updated_at := now();
    end if;
    return new;
end $$;
create trigger ci_identifier_0_rules before insert or update or delete on ci_identifier
    for each row execute function trg_ci_identifier_rules();

-- The identifiers are part of the CI: a change of them raises the row_version of the CI, so a client that sends a full
-- list read before (PATCH /cis/{id} with `row_version`) gets 409 instead of undoing the change of someone else (lost
-- update). Once per transaction. Not when this transaction has already given the CI a new version: written in its
-- history with this change set, or not yet written there because the statement that changes the CI is still running
-- (the create or the update of a CI with its identifiers, in one statement: the row is from this transaction, and the
-- history has no row for its row_version yet). An update of the CI that changed nothing (a CSV row that only adds
-- identifiers) does not count: its row_version is in the history already. The new version of the CI has an empty diff;
-- the history of the API shows the identifiers instead (store.HISTORY leaves such versions out). Runs as the caller,
-- who has just passed check_identifier_change (the same rights as a change of the CI) and holds the row lock.
create function ci_identifier_touch(p_ci uuid)
returns void language plpgsql set search_path = cmdb, public as $$
declare
    c ci;
    mine boolean;
begin
    select * into c from ci where id = p_ci and deleted_at is null;
    if c.id is null then
        return;
    end if;
    mine := (select x.xmin = pg_current_xact_id_if_assigned()::xid from ci x where x.id = p_ci);
    if exists (select 1 from ci_history h
               where h.ci_id = p_ci and h.row_version = c.row_version and h.change_set_id = current_change_set())
       or (mine and not exists (select 1 from ci_history h where h.ci_id = p_ci and h.row_version = c.row_version))
    then
        return;
    end if;
    update ci set row_version = row_version + 1 where id = p_ci;
end $$;

create function trg_ci_identifier_touch() returns trigger
language plpgsql set search_path = cmdb, public as $$
begin
    if tg_op = 'UPDATE' and new.row_version = old.row_version then
        return null;  -- nothing changed
    end if;
    perform ci_identifier_touch(coalesce(new.ci_id, old.ci_id));
    return null;
end $$;
create trigger ci_identifier_7_touch after insert or update or delete on ci_identifier
    for each row execute function trg_ci_identifier_touch();

-- The identifiers of CI p_ci as the API gives them, by kind then value. Runs as the caller.
create function ci_identifier_list(p_ci uuid)
returns jsonb language sql stable set search_path = cmdb, public as $$
    select coalesce(jsonb_agg(jsonb_build_object(
        'id', i.id, 'kind', i.kind, 'kind_label', k.label, 'value', i.value, 'normalized', i.normalized,
        'source', i.source, 'row_version', i.row_version, 'created_at', i.created_at, 'updated_at', i.updated_at)
        order by k.sort_order, k.code, i.normalized), '[]'::jsonb)
    from ci_identifier i join identifier_kind k on k.code = i.kind
    where i.ci_id = p_ci
$$;

-- POST /cis/{id}/identifiers: add an identifier to CI p_ci and return it as ci_identifier_list gives it; null when
-- the CI does not exist or the caller may not read it. DELETE /cis/{id}/identifiers/{identifier}: remove identifier
-- p_id of CI p_ci and return its id; null when there is none. Both lock cmdb.ci (ROW EXCLUSIVE) before they write
-- cmdb.ci_identifier, the order of every other writer of identifiers (the create and the update of a CI, the CSV
-- import): a change of identifiers raises the row_version of the CI (ci_identifier_touch), and a new uniqueness rule
-- locks the two tables in that order too (unique_keys_fill), so the two cannot wait for each other. Run as the caller.
create function ci_identifier_add(p_ci uuid, p_kind text, p_value text, p_source text)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    r ci_identifier;
begin
    lock table ci in row exclusive mode;
    if not exists (select 1 from ci c where c.id = p_ci) then
        return null;
    end if;
    insert into ci_identifier (ci_id, kind, value, source) values (p_ci, p_kind, p_value, p_source) returning * into r;
    return (select jsonb_build_object(
        'id', r.id, 'kind', r.kind, 'kind_label', k.label, 'value', r.value, 'normalized', r.normalized,
        'source', r.source, 'row_version', r.row_version, 'created_at', r.created_at, 'updated_at', r.updated_at)
        from identifier_kind k where k.code = r.kind);
end $$;

create function ci_identifier_remove(p_ci uuid, p_id uuid)
returns uuid language plpgsql set search_path = cmdb, public as $$
declare
    gone uuid;
begin
    lock table ci in row exclusive mode;
    delete from ci_identifier where id = p_id and ci_id = p_ci returning id into gone;
    return gone;
end $$;

-- The entries of a list of identifiers ([{kind, value, source}]) with their normalized value (null for an unknown
-- kind or a value that is not valid), each kind and normalized value once (the first one wins).
create function identifier_entries(p_list jsonb)
returns table (kind text, value text, source text, has_source boolean, normalized text)
language sql stable set search_path = cmdb, public as $$
    select distinct on (e ->> 'kind', coalesce(normalize_identifier(k.normalize, e ->> 'value'), e ->> 'value'))
           e ->> 'kind', e ->> 'value', e ->> 'source', e ? 'source', normalize_identifier(k.normalize, e ->> 'value')
    from jsonb_array_elements(p_list) with ordinality as x(e, n)
    left join identifier_kind k on k.code = e ->> 'kind'
    order by e ->> 'kind', coalesce(normalize_identifier(k.normalize, e ->> 'value'), e ->> 'value'), x.n
$$;

-- Make the identifiers of CI p_ci the list p_list ([{kind, value, source}]) and return {"identifiers": the identifiers
-- (ci_identifier_list), "row_version": the row_version of the CI now} (a change of the identifiers may raise it).
-- An identifier of the list that the item has (same kind and normalized value) stays, with the new value as written
-- and the new source when the entry has one; the item's other identifiers are removed; the others are added. With a
-- null list, nothing changes. Used by the create and the update of a CI, in the same statement: it is VOLATILE, so it
-- sees the CI that statement has just written. The triggers check the rights and the values.
create function set_ci_identifiers(p_ci uuid, p_list jsonb)
returns jsonb language plpgsql set search_path = cmdb, public as $$
begin
    if p_list is not null and p_list <> 'null'::jsonb then
        if jsonb_typeof(p_list) <> 'array' then
            raise exception 'identifiers must be a list' using errcode = 'CMD01';
        end if;
        delete from ci_identifier i
        where i.ci_id = p_ci
          and not exists (select 1 from identifier_entries(p_list) w
                          where w.kind = i.kind and w.normalized = i.normalized);
        update ci_identifier i set value = w.value, source = case when w.has_source then w.source else i.source end
        from identifier_entries(p_list) w
        where i.ci_id = p_ci and w.kind = i.kind and w.normalized = i.normalized
          and (i.value is distinct from btrim(w.value, E' \t\r\n')
               or (w.has_source and i.source is distinct from nullif(btrim(w.source), '')));
        -- A value that is not valid (normalized is null) is inserted too: the trigger refuses it with its reason.
        insert into ci_identifier (ci_id, kind, value, source)
        select p_ci, w.kind, w.value, w.source
        from identifier_entries(p_list) w
        where w.normalized is null
           or not exists (select 1 from ci_identifier i
                          where i.ci_id = p_ci and i.kind = w.kind and i.normalized = w.normalized);
    end if;
    return jsonb_build_object('identifiers', ci_identifier_list(p_ci),
                              'row_version', (select c.row_version from ci c where c.id = p_ci));
end $$;

-- 3. History of identifiers ------------------------------------------------------------------------------------------

-- Every version of an identifier, with the change set of the request and the owner of its CI when it was written.
-- Append-only. `diff` is {"field": [old, new]} over kind, value and source.
create table ci_identifier_history (
    id            bigint generated always as identity primary key,
    identifier_id uuid not null,
    ci_id         uuid not null,
    row_version   int not null,
    op            char(1) not null check (op in ('I', 'U', 'D')),
    at            timestamptz not null default clock_timestamp(),
    change_set_id bigint not null references change_set,
    org_id        uuid,
    snapshot      jsonb not null,
    diff          jsonb not null
);
create index ci_identifier_history_ci on ci_identifier_history (ci_id, id);
comment on column ci_identifier_history.org_id is
    'The organization that owned the CI when this version was written: read isolation (ADR 0017)';

-- Runs as the caller (not SECURITY DEFINER: the tenancy tests keep a short list of those). The caller has just passed
-- check_identifier_change, so it reads the CI. A write without a change set is refused (cmdb.current_change_set).
create function trg_ci_identifier_history() returns trigger
language plpgsql set search_path = cmdb, public as $$
declare
    v_old jsonb;
    v_new jsonb;
    v_diff jsonb;
    r ci_identifier;
begin
    if tg_op = 'DELETE' then
        r := old;
    else
        r := new;
    end if;
    if tg_op <> 'INSERT' then
        v_old := jsonb_build_object('kind', old.kind, 'value', old.value, 'source', old.source);
    end if;
    if tg_op <> 'DELETE' then
        v_new := jsonb_build_object('kind', new.kind, 'value', new.value, 'source', new.source);
    end if;
    v_diff := row_diff(v_old, v_new);
    if tg_op = 'UPDATE' and v_diff = '{}'::jsonb then
        return null;
    end if;
    insert into ci_identifier_history (identifier_id, ci_id, row_version, op, change_set_id, org_id, snapshot, diff)
    values (r.id, r.ci_id, case when tg_op = 'DELETE' then r.row_version + 1 else r.row_version end, left(tg_op, 1),
            current_change_set(), (select c.org_id from ci c where c.id = r.ci_id), to_jsonb(r), v_diff);
    return null;
end $$;
create trigger ci_identifier_9_history after insert or update or delete on ci_identifier
    for each row execute function trg_ci_identifier_history();

-- 4. Uniqueness rules ------------------------------------------------------------------------------------------------

create table uniqueness_rule (
    id              int generated always as identity primary key,
    class_id        smallint not null references ci_class on delete cascade,
    identifier_kind text references identifier_kind,
    attribute       text check (attribute ~ '^[a-z][a-z0-9_]*$'),
    scope           text not null check (scope in ('global', 'organization')),
    created_at      timestamptz not null default now(),
    constraint uniqueness_rule_one_field check ((identifier_kind is null) <> (attribute is null))
);
create unique index uniqueness_rule_once
    on uniqueness_rule (class_id, coalesce(identifier_kind, ''), coalesce(attribute, ''), scope);
comment on table uniqueness_rule is
    'The live items of a class and its subclasses must have different values of an identifier kind or of an '
    'attribute (`name`: the name), over all organizations or within each (ADR 0023)';

-- The value that every uniqueness rule takes the place of: one row per rule and live CI with a value for it. The
-- primary key keeps the rule. `scope_org` is the organization of the CI for a rule per organization, the nil uuid for
-- a global rule. Kept by unique_keys_sync and unique_keys_fill; never written by the API.
create table ci_unique_key (
    rule_id   int not null references uniqueness_rule on delete cascade,
    scope_org uuid not null,
    value     text not null,
    ci_id     uuid not null references ci on delete cascade,
    primary key (rule_id, scope_org, value)
);
create index ci_unique_key_ci on ci_unique_key (ci_id);
comment on table ci_unique_key is
    'One row per uniqueness rule and live CI with a value for it: its primary key keeps the rule (ADR 0023)';

-- The key of a value: as it is, or, past 1,000 characters, its SHA-256 (an index entry has a size limit).
create function unique_key_value(p_value text)
returns text language sql immutable as $$
    select case when char_length(p_value) > 1000
                then 'sha256:' || encode(sha256(convert_to(p_value, 'UTF8')), 'hex') else p_value end
$$;

-- The value of attribute p_attribute (of type p_type) of a CI as a rule compares it: case and spaces around ignored;
-- a MAC address as the identifier kind `mac` writes it (00-50-56-AB-CD-EF is 00:50:56:ab:cd:ef); a number without its
-- trailing zeros (1.50 is 1.5). `name` is the name of the CI. Null when it has none. A value that does not fit its
-- type (only in a CSV dry run: the CI triggers refuse it) compares as text.
create function unique_attr_value(p_type text, p_attribute text, p_name text, p_attrs jsonb)
returns text language sql immutable as $$
    select case
        when p_type = 'mac' then coalesce(cmdb.normalize_identifier('mac', t.v), lower(t.v))
        when p_type in ('int', 'decimal') and t.v ~ '^-?[0-9]+(\.[0-9]+)?([eE][-+]?[0-9]+)?$'
            then trim_scale(t.v::numeric)::text
        else lower(t.v) end
    from (select nullif(btrim(case when p_attribute = 'name' then p_name else p_attrs ->> p_attribute end), '') as v) t
$$;

-- The type of the attribute of rule p_rule (null for an identifier kind or the name).
create function uniqueness_rule_type(p_rule uniqueness_rule)
returns text language sql stable set search_path = cmdb, public as $$
    select e.data_type from class_attr_effective e where e.class_id = p_rule.class_id and e.code = p_rule.attribute
$$;

-- What a rule is about, in words, for messages: "serial number", "attribute FQDN", "name".
create function uniqueness_rule_field(p_rule uniqueness_rule)
returns text language sql stable set search_path = cmdb, public as $$
    select case
        when p_rule.identifier_kind is not null
            then (select label_noun(k.label) from identifier_kind k where k.code = p_rule.identifier_kind)
        when p_rule.attribute = 'name' then 'name'
        else coalesce((select 'attribute ' || e.label from class_attr_effective e
                       where e.class_id = p_rule.class_id and e.code = p_rule.attribute), p_rule.attribute)
    end
$$;

-- The keys the rules give CI c: one per rule of its class (or of a class above it) for which it has a value, with
-- that value (`shown`, for messages). None for a deleted CI.
create function unique_keys_wanted(c ci)
returns table (rule_id int, scope_org uuid, value text, shown text)
language sql stable set search_path = cmdb, public as $$
    select distinct r.id,
           case r.scope when 'global' then '00000000-0000-0000-0000-000000000000'::uuid else c.org_id end,
           unique_key_value(v.val), v.val
    from uniqueness_rule r
    join ci_class rk on rk.id = r.class_id
    join ci_class k on k.id = c.class_id and k.path <@ rk.path
    cross join lateral (
        select i.normalized as val from ci_identifier i
        where r.identifier_kind is not null and i.ci_id = c.id and i.kind = r.identifier_kind
        union all
        select unique_attr_value(uniqueness_rule_type(r), r.attribute, c.name, c.attrs)
        where r.attribute is not null) v
    where c.deleted_at is null and v.val is not null
$$;

-- Keep the keys of CI p_ci in step with its values and the rules of its class: remove those it no longer has, add the
-- new ones. A new key that another CI holds (the insert waits for a transaction that writes the same key) is refused
-- with CMD05; the message names that CI only when the caller may read it (read isolation, ADR 0017), and cuts a value
-- past 100 characters. Runs as the caller: the policies show it the keys of the CIs it may read, and the primary key
-- sees every row.
-- The rules of the class are locked first (FOR KEY SHARE): a rule deleted at the same time is either gone when the
-- lock is granted (the statements after it, with a new snapshot, no longer see it) or waits for this transaction and
-- then removes its keys. Without the lock, a key of a rule deleted meanwhile failed its foreign key (23503, a 422).
create function unique_keys_sync(p_ci uuid)
returns void language plpgsql set search_path = cmdb, public as $$
declare
    c ci;
    taken record;
    rule uniqueness_rule;
    field text;
    holder text;
begin
    select * into c from ci where id = p_ci;
    -- Most classes have no rule, and a CI keeps its class: nothing to do.
    if c.id is null then
        return;
    end if;
    perform 1 from uniqueness_rule r join ci_class rk on rk.id = r.class_id join ci_class k on k.id = c.class_id
    where k.path <@ rk.path
    for key share of r;
    if not found then
        return;
    end if;

    delete from ci_unique_key u
    where u.ci_id = p_ci
      and not exists (select 1 from unique_keys_wanted(c) w
                      where w.rule_id = u.rule_id and w.scope_org = u.scope_org and w.value = u.value);

    with wanted as materialized (select * from unique_keys_wanted(c)),
    added as (
        insert into ci_unique_key (rule_id, scope_org, value, ci_id)
        select w.rule_id, w.scope_org, w.value, p_ci
        from wanted w
        where not exists (select 1 from ci_unique_key u
                          where u.ci_id = p_ci and u.rule_id = w.rule_id and u.scope_org = w.scope_org
                            and u.value = w.value)
        on conflict do nothing
        returning rule_id, scope_org, value)
    select w.* into taken
    from wanted w
    where not exists (select 1 from added a
                      where a.rule_id = w.rule_id and a.scope_org = w.scope_org and a.value = w.value)
      and not exists (select 1 from ci_unique_key u
                      where u.ci_id = p_ci and u.rule_id = w.rule_id and u.scope_org = w.scope_org
                        and u.value = w.value)
    order by w.rule_id, w.value
    limit 1;
    if taken.rule_id is null then
        return;
    end if;
    select * into rule from uniqueness_rule where id = taken.rule_id;
    field := uniqueness_rule_field(rule);
    -- As the caller: a CI of an organization it may not read is not named.
    select o.name into holder
    from ci_unique_key u join ci o on o.id = u.ci_id
    where u.rule_id = taken.rule_id and u.scope_org = taken.scope_org and u.value = taken.value;
    raise exception '% "%" is already used by %: items of class % must have different values%',
        upper(left(field, 1)) || substr(field, 2),
        case when char_length(taken.shown) > 100 then left(taken.shown, 100) || '...' else taken.shown end,
        case when holder is null then 'another item' else format('the item "%s"', holder) end,
        (select k.label from ci_class k where k.id = rule.class_id),
        case rule.scope when 'organization' then ' within an organization' else '' end
        using errcode = 'CMD05';
end $$;

create function trg_ci_unique_keys() returns trigger
language plpgsql set search_path = cmdb, public as $$
begin
    if tg_table_name = 'ci' then
        perform unique_keys_sync(new.id);
    elsif tg_op = 'DELETE' then
        perform unique_keys_sync(old.ci_id);
    else
        perform unique_keys_sync(new.ci_id);
        if tg_op = 'UPDATE' and new.ci_id <> old.ci_id then
            perform unique_keys_sync(old.ci_id);
        end if;
    end if;
    return null;
end $$;
-- After the other triggers of the row (name order): the row is valid and has its organization.
create trigger ci_8_unique after insert or update of name, attrs, org_id, deleted_at on ci
    for each row execute function trg_ci_unique_keys();
create trigger ci_identifier_8_unique after insert or update or delete on ci_identifier
    for each row execute function trg_ci_unique_keys();

-- The keys rule r gives every live CI of its class and subclasses, with the name of the CI and the value (`shown`).
create function unique_keys_of_rule(r uniqueness_rule)
returns table (scope_org uuid, value text, ci_id uuid, name text, shown text)
language sql stable set search_path = cmdb, public as $$
    select case r.scope when 'global' then '00000000-0000-0000-0000-000000000000'::uuid else c.org_id end,
           unique_key_value(v.val), c.id, c.name, v.val
    from ci_class rk
    join ci_class k on k.path <@ rk.path
    join ci c on c.class_id = k.id and c.deleted_at is null
    cross join lateral (
        select i.normalized as val from ci_identifier i
        where r.identifier_kind is not null and i.ci_id = c.id and i.kind = r.identifier_kind
        union all
        select unique_attr_value(uniqueness_rule_type(r), r.attribute, c.name, c.attrs)
        where r.attribute is not null) v
    where rk.id = r.class_id and v.val is not null
$$;

-- Write the keys of a new rule p_rule for every live CI of its class (and subclasses). Refused (CMD01) while live
-- items share a value: the message gives how many values and up to 3 of them (cut past 100 characters) with their
-- items, so the administrator can fix the data first (the duplicates report lists them). `lock table ... in share
-- mode` waits for the transactions that write items or identifiers and holds new writes until this one ends (as for
-- the metamodel, ADR 0020), so an item written at the same time is counted. Run by administrators, who read every
-- organization.
create function unique_keys_fill(p_rule int)
returns void language plpgsql set search_path = cmdb, public as $$
declare
    r uniqueness_rule;
    n bigint;
    examples text;
begin
    lock table ci in share mode;
    lock table ci_identifier in share mode;
    select * into r from uniqueness_rule where id = p_rule;
    select count(*), string_agg(format('"%s" (%s)', d.shown, d.names), ', ' order by d.value)
                     filter (where d.rn <= 3)
    into n, examples
    from (select f.value, string_agg(f.name, ', ' order by f.name) as names,
                 case when char_length(min(f.shown)) > 100 then left(min(f.shown), 100) || '...'
                      else min(f.shown) end as shown,
                 row_number() over (order by f.value) as rn
          from unique_keys_of_rule(r) f
          group by f.scope_org, f.value
          having count(*) > 1) d;
    if n > 0 then
        raise exception '% value(s) of % are shared by several live items, so they cannot be unique: %',
            n, uniqueness_rule_field(r), examples using errcode = 'CMD01';
    end if;
    insert into ci_unique_key (rule_id, scope_org, value, ci_id)
    select p_rule, f.scope_org, f.value, f.ci_id from unique_keys_of_rule(r) f;
end $$;

-- A rule as the API gives it.
create function uniqueness_rule_json(p_rule uniqueness_rule)
returns jsonb language sql stable set search_path = cmdb, public as $$
    select jsonb_build_object(
        'id', p_rule.id, 'class', k.code, 'class_label', k.label, 'identifier_kind', p_rule.identifier_kind,
        'attribute', p_rule.attribute, 'field_label', uniqueness_rule_field(p_rule), 'scope', p_rule.scope,
        'created_at', p_rule.created_at)
    from ci_class k where k.id = p_rule.class_id
$$;

-- Add a rule (administrators only): the items of class p_class must have different values of identifier kind p_kind,
-- or of attribute p_attribute (`name` for the name of the item), within p_scope (`global` or `organization`). The
-- attribute must be one the class has (its own or inherited) and of a type whose values compare as text. Refused
-- (CMD01) while live items share a value. Null when the class does not exist.
create function uniqueness_rule_create(p_class text, p_kind text, p_attribute text, p_scope text)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    k ci_class;
    a_type text;
    r uniqueness_rule;
begin
    perform metamodel_check_admin();
    select * into k from ci_class where code = p_class;
    if k.id is null then
        return null;
    end if;
    if (p_kind is null) = (p_attribute is null) then
        raise exception 'a rule is about one identifier kind or one attribute' using errcode = 'CMD01';
    end if;
    if p_scope is null or p_scope not in ('global', 'organization') then
        raise exception 'the scope of a rule is global or organization' using errcode = 'CMD01';
    end if;
    if p_kind is not null and not exists (select 1 from identifier_kind where code = p_kind) then
        raise exception 'unknown identifier kind "%"', p_kind using errcode = 'CMD01';
    end if;
    if p_attribute is not null and p_attribute <> 'name' then
        select e.data_type into a_type from class_attr_effective e where e.class_id = k.id and e.code = p_attribute;
        if a_type is null then
            raise exception 'class % has no attribute "%"', k.code, p_attribute using errcode = 'CMD01';
        end if;
        if a_type in ('bool', 'json', 'text', 'markdown') then
            raise exception 'the values of an attribute of type % cannot be unique', a_type using errcode = 'CMD01';
        end if;
    end if;
    if exists (select 1 from uniqueness_rule u
               where u.class_id = k.id and u.identifier_kind is not distinct from p_kind
                 and u.attribute is not distinct from p_attribute and u.scope = p_scope) then
        raise exception 'this rule exists already' using errcode = 'unique_violation';
    end if;
    insert into uniqueness_rule (class_id, identifier_kind, attribute, scope)
    values (k.id, p_kind, p_attribute, p_scope)
    returning * into r;
    perform unique_keys_fill(r.id);
    return uniqueness_rule_json(r);
end $$;

-- Only administrators change rules (trg_metamodel_admin, migration 0019); a rule never changes.
create function trg_uniqueness_rule_final() returns trigger
language plpgsql set search_path = cmdb, public as $$
begin
    raise exception 'a uniqueness rule cannot change: delete it and add another' using errcode = 'CMD01';
end $$;
create trigger uniqueness_rule_0_admin before insert or update or delete on uniqueness_rule
    for each row execute function trg_metamodel_admin();
create trigger uniqueness_rule_1_final before update on uniqueness_rule
    for each row execute function trg_uniqueness_rule_final();

-- Every rule added or deleted, with the change set of the transaction (null when written without one: a migration, the
-- database administrator, or a class deleted with its rules). Append-only.
create table uniqueness_rule_history (
    id            bigint generated always as identity primary key,
    change_set_id bigint references change_set,
    at            timestamptz not null default clock_timestamp(),
    rule_id       int not null,
    op            char(1) not null check (op in ('I', 'D')),
    rule          jsonb not null
);
create index uniqueness_rule_history_rule on uniqueness_rule_history (rule_id);

-- The rule as JSON with codes; a deleted rule takes the codes its insert recorded (its class may be gone already, when
-- a class is deleted with its rules).
create function trg_uniqueness_rule_history() returns trigger
language plpgsql set search_path = cmdb, public as $$
declare
    v_rule jsonb;
begin
    if tg_op = 'INSERT' then
        v_rule := uniqueness_rule_json(new) - 'id' - 'created_at';
    else
        v_rule := coalesce((select h.rule from uniqueness_rule_history h where h.rule_id = old.id and h.op = 'I'
                            order by h.id limit 1),
                           jsonb_build_object('identifier_kind', old.identifier_kind, 'attribute', old.attribute,
                                              'scope', old.scope));
    end if;
    insert into uniqueness_rule_history (change_set_id, rule_id, op, rule)
    values (nullif(current_setting('cmdb.change_set_id', true), '')::bigint,
            case when tg_op = 'INSERT' then new.id else old.id end, left(tg_op, 1), v_rule);
    return null;
end $$;
create trigger uniqueness_rule_9_history after insert or delete on uniqueness_rule
    for each row execute function trg_uniqueness_rule_history();

-- The latest changes of rules, newest first, with their change set (null when written without one).
create function uniqueness_rule_history_list(p_limit int)
returns jsonb language sql stable set search_path = cmdb, public as $$
    select coalesce(jsonb_agg(jsonb_build_object(
        'id', h.id, 'at', h.at, 'rule_id', h.rule_id, 'op', h.op, 'rule', h.rule,
        'change_set', case when cs.id is not null then jsonb_build_object(
            'id', cs.id, 'actor', cs.actor, 'actor_subject', cs.actor_subject, 'origin', cs.origin,
            'reason', cs.reason, 'ticket_ref', cs.ticket_ref, 'request_id', cs.request_id) end)
        order by h.id desc), '[]'::jsonb)
    from (select * from uniqueness_rule_history order by id desc limit p_limit) h
    left join change_set cs on cs.id = h.change_set_id
$$;

-- 5. CSV import ------------------------------------------------------------------------------------------------------

-- The identifiers of the rows of import_cis() (columns `identifier:<kind>`, in `idents` as {kind: value}): an unknown
-- kind or a value not valid for its kind is an error; `new_idents` gets those the item does not have yet. The
-- uniqueness rules are checked by import_cis_unique.
create function import_cis_identifiers()
returns void language plpgsql set search_path = cmdb, public as $$
begin
    create temp table imp_ident on commit drop as
    select i.line, i.ci_id, e.key as kind, k.label, btrim(e.value) as value,
           normalize_identifier(k.normalize, e.value) as normalized, k.code is not null as known
    from imp i
    cross join lateral jsonb_each_text(i.idents) e
    left join identifier_kind k on k.code = e.key
    where i.class_id is not null and btrim(e.value) <> '';
    analyze imp_ident;

    -- Unknown kinds and values that do not fit their kind.
    update imp i set messages = i.messages || m.problems
    from (select line, array_agg(case when not known then format('unknown identifier kind "%s"', kind)
                                      else format('"%s" is not a valid %s', value, label_noun(label)) end
                                 order by kind) as problems
          from imp_ident where not known or normalized is null
          group by line) m
    where i.line = m.line;
    delete from imp_ident where not known or normalized is null;

    -- The identifiers each item does not have yet.
    update imp i set new_idents = n.list
    from (select x.line, jsonb_agg(jsonb_build_object('kind', x.kind, 'value', x.value) order by x.kind) as list
          from imp_ident x
          where x.ci_id is null
             or not exists (select 1 from ci_identifier ci
                            where ci.ci_id = x.ci_id and ci.kind = x.kind and ci.normalized = x.normalized)
          group by x.line) n
    where i.line = n.line;
end $$;

-- The uniqueness rules over the rows of import_cis(), for a dry run as for an import: the keys each row gives (its
-- identifiers, its name and its attributes after the import: the attributes of the item with those of the row over
-- them), in the organization of the row, else of the item, else, for a new item of a caller who writes every
-- organization, the default organization, which the insert gives it. A value that the file gives to several items,
-- or that another live item the caller may read holds, is an error. Values held by items the caller may not read are
-- found when the rows are written (CMD05, the API answers 409). Messages cut a value past 100 characters.
create function import_cis_unique()
returns void language plpgsql set search_path = cmdb, public as $$
declare
    fallback uuid;
begin
    if rights.scope_all() and exists (select 1 from imp where class_id is not null and ci_id is null and org_id is null)
       and exists (select 1 from uniqueness_rule where scope = 'organization') then
        fallback := party.default_organization();
    end if;
    create temp table imp_key on commit drop as
    select i.line, i.ci_id, r.id as rule_id, uniqueness_rule_field(r) as field, v.given,
           case when char_length(v.shown) > 100 then left(v.shown, 100) || '...' else v.shown end as shown,
           case r.scope when 'global' then '00000000-0000-0000-0000-000000000000'::uuid
                else coalesce(i.org_id, i.old_org_id, fallback) end as scope_org,
           unique_key_value(v.val) as value
    from imp i
    join ci_class k on k.id = i.class_id
    join uniqueness_rule r on r.class_id in (select rk.id from ci_class rk where k.path <@ rk.path)
    cross join lateral (
        select btrim(e.value) as shown, normalize_identifier(ik.normalize, e.value) as val, true as given
        from jsonb_each_text(i.idents) e join identifier_kind ik on ik.code = e.key
        where r.identifier_kind = e.key
        union all
        select a.v, a.v, i.ci_id is null or (r.attribute <> 'name' and i.attrs ? r.attribute)
        from (select unique_attr_value(uniqueness_rule_type(r), r.attribute, i.name,
                                       coalesce(i.old_attrs, '{}'::jsonb) || i.attrs) as v) a
        where r.attribute is not null) v
    where v.val is not null;
    analyze imp_key;

    -- A value the file gives to several items, under one rule: a value of a cell, or any value of a new item (not one
    -- an existing item keeps, such as its name: the next check finds those).
    update imp i set messages = i.messages || d.problems
    from (select a.line, array_agg(distinct format('the file gives the %s "%s" to several items (lines %s)',
                                                   a.field, a.shown,
                                                   least(a.line, b.line) || ', ' || greatest(a.line, b.line)))
                 as problems
          from imp_key a
          join imp_key b on b.rule_id = a.rule_id and b.scope_org = a.scope_org and b.value = a.value
                         and b.line <> a.line and (a.ci_id is null or b.ci_id is distinct from a.ci_id)
                         and a.given and b.given
          group by a.line) d
    where i.line = d.line;

    -- A value another live item the caller may read holds, under a rule of the class of the row.
    update imp i set messages = i.messages || t.problems
    from (select x.line, array_agg(distinct format('the %s "%s" is already used by the item "%s"',
                                                   x.field, x.shown, o.name)) as problems
          from imp_key x
          join ci_unique_key u on u.rule_id = x.rule_id and u.scope_org = x.scope_org and u.value = x.value
                               and u.ci_id is distinct from x.ci_id
          join ci o on o.id = u.ci_id
          group by x.line) t
    where i.line = t.line;
end $$;

-- Replaces cmdb.import_cis of migration 0020: a row may give identifiers of the item (columns `identifier:<kind>`, in
-- `identifiers` of the row); those the item does not have are added, with the source `csv`. A row that only adds
-- identifiers is an update. Otherwise the same.
create or replace function cmdb.import_cis(p_rows jsonb, p_apply boolean, p_decimal_comma boolean)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    failed boolean;
    grants uuid[];
begin
    create temp table imp (
        line int primary key, class_code text, class_id smallint, name text, lifecycle text, cells jsonb,
        attrs jsonb not null default '{}', ci_id uuid, old_attrs jsonb, old_lifecycle text, action text,
        messages text[] not null default '{}', org_text text, org_id uuid, old_org_id uuid, criticality text,
        old_criticality text, model_text text, model_id uuid, old_model_id uuid, os_text text, os_id uuid,
        old_os_id uuid, idents jsonb not null default '{}', new_idents jsonb not null default '[]'
    ) on commit drop;

    insert into imp (line, class_code, class_id, name, lifecycle, cells, org_text, criticality, model_text, os_text,
                     idents, messages)
    select (r ->> 'line')::int, btrim(r ->> 'class'), k.id, btrim(r ->> 'name'), nullif(btrim(r ->> 'lifecycle'), ''),
           coalesce(r -> 'attrs', '{}'), nullif(btrim(r ->> 'organization'), ''),
           nullif(lower(btrim(r ->> 'criticality')), ''),
           nullif(btrim(r ->> 'product_model'), ''), nullif(btrim(r ->> 'os'), ''),
           case when jsonb_typeof(r -> 'identifiers') = 'object' then r -> 'identifiers' else '{}' end,
           case when r ->> 'error' is not null then array[r ->> 'error'] else '{}' end
           || case when coalesce(btrim(r ->> 'class'), '') = '' then array['the class is empty']
                   when k.id is null then array[format('unknown class "%s"', btrim(r ->> 'class'))]
                   when k.is_abstract then array[format('class "%s" groups other classes and cannot hold items',
                                                        k.code)]
                   else '{}' end
           || case when coalesce(btrim(r ->> 'name'), '') = '' then array['the name is empty'] else '{}' end
           || case when nullif(btrim(r ->> 'lifecycle'), '') is not null
                        and not exists (select 1 from lifecycle_state s where s.code = btrim(r ->> 'lifecycle'))
                   then array[format('unknown lifecycle "%s"', btrim(r ->> 'lifecycle'))] else '{}' end
           || case when nullif(btrim(r ->> 'criticality'), '') is not null
                        and criticality_rank(lower(btrim(r ->> 'criticality'))) is null
                   then array[format('criticality: "%s" is not one of: critical, high, medium, low',
                                     btrim(r ->> 'criticality'))] else '{}' end
    from jsonb_array_elements(p_rows) r
    left join ci_class k on k.code = btrim(r ->> 'class');
    analyze imp;  -- temp tables are never analyzed on their own: give the planner row counts

    perform import_cis_organization();
    perform import_cis_check(p_decimal_comma);
    if exists (select 1 from imp where model_text is not null or os_text is not null) then
        perform import_cis_models();
    end if;
    update imp i set old_org_id = c.org_id, old_criticality = c.criticality, old_model_id = c.product_model_id,
                     old_os_id = c.os_model_id
    from ci c where c.id = i.ci_id;

    -- A new item without an organization, for a caller with a scope: their only write grant.
    if not rights.scope_all() then
        grants := rights.caller_write_grants();
        if cardinality(grants) = 1 then
            update imp set org_id = grants[1] where ci_id is null and org_id is null and org_text is null;
        end if;
    end if;

    if exists (select 1 from imp where idents <> '{}'::jsonb) then
        perform import_cis_identifiers();
    end if;
    if exists (select 1 from uniqueness_rule) then
        perform import_cis_unique();
    end if;

    update imp set action = case
        when cardinality(messages) > 0 then 'error'
        when ci_id is null then 'create'
        when old_attrs || attrs <> old_attrs or coalesce(lifecycle, old_lifecycle) <> old_lifecycle
             or coalesce(org_id, old_org_id) <> old_org_id
             or coalesce(criticality, old_criticality) is distinct from old_criticality
             or coalesce(model_id, old_model_id) is distinct from old_model_id
             or coalesce(os_id, old_os_id) is distinct from old_os_id
             or new_idents <> '[]'::jsonb then 'update'
        else 'unchanged' end;

    -- Rights, once per class (few classes, many rows): importing the class, then creating or changing its items.
    update imp i set action = 'error',
        messages = i.messages || format('your roles do not allow %s items of class %s',
                                        case when not k.may_import then 'importing'
                                             when i.action = 'create' then 'creating' else 'changing' end, k.label)
    from (select id, label, rights.may(id, 'import') as may_import, rights.may(id, 'create') as may_create,
                 rights.may(id, 'update') as may_update
          from ci_class where id in (select class_id from imp)) k
    where i.class_id = k.id
      and (not k.may_import
           or (i.action = 'create' and not k.may_create)
           or (i.action = 'update' and not k.may_update));

    -- Write scope (ADR 0017): the organization of the item, old and new.
    if not rights.scope_all() then
        update imp set action = 'error', messages = messages || case
            when action = 'create' and org_id is null and cardinality(grants) = 0
                then 'you have no write access to any organization'
            when action = 'create' and org_id is null
                then 'you have write access to several organizations: choose the organization of the new item '
                     '(column organization)'
            when action = 'update' and not rights.may_write_org(old_org_id)
                then 'you have no write access to the organization of this item'
            else format('you have no write access to organization "%s"', org_text) end
        where (action = 'create' and (org_id is null or not rights.may_write_org(org_id)))
           or (action = 'update' and (not rights.may_write_org(old_org_id)
                                      or (org_id is not null and not rights.may_write_org(org_id))));
    end if;

    failed := exists (select 1 from imp where action = 'error');
    if p_apply and not failed then
        -- Fresh row counts: with the counts of the first analyze (no action yet) the planner expects one new item
        -- and matches the new items to their rows with a nested loop, which grows with the square of the rows.
        analyze imp;
        with made as (
            insert into ci (class_id, name, lifecycle, attrs, org_id, criticality, product_model_id, os_model_id)
            select class_id, name, coalesce(lifecycle, 'planned'), attrs, org_id, criticality, model_id, os_id
            from imp
            where action = 'create'
            order by line
            returning id, class_id, name)
        update imp i set ci_id = m.id from made m
        where i.action = 'create' and i.class_id = m.class_id and i.name = m.name;

        update ci c set attrs = c.attrs || i.attrs, lifecycle = coalesce(i.lifecycle, c.lifecycle),
                        org_id = coalesce(i.org_id, c.org_id), criticality = coalesce(i.criticality, c.criticality),
                        product_model_id = coalesce(i.model_id, c.product_model_id),
                        os_model_id = coalesce(i.os_id, c.os_model_id)
        from imp i where i.action = 'update' and c.id = i.ci_id;

        insert into ci_identifier (ci_id, kind, value, source)
        select i.ci_id, n ->> 'kind', n ->> 'value', 'csv'
        from imp i cross join lateral jsonb_array_elements(i.new_idents) n
        where i.action in ('create', 'update')
        order by i.line, n ->> 'kind';
    end if;

    return (select jsonb_build_object(
        'applied', p_apply and not failed,
        'total', count(*),
        'created', count(*) filter (where action = 'create'),
        'updated', count(*) filter (where action = 'update'),
        'unchanged', count(*) filter (where action = 'unchanged'),
        'errors', count(*) filter (where action = 'error'),
        'rows', coalesce(jsonb_agg(jsonb_build_object(
            'line', line, 'action', action, 'id', ci_id,
            'item', concat_ws(' ', class_code, name), 'messages', to_jsonb(messages)) order by line), '[]'::jsonb))
    from imp);
end $$;

-- 6. Who reads and writes (ADR 0017) ---------------------------------------------------------------------------------

-- Identifiers, their history and the keys hold data of an organization: visible when the CI is (its owner when the
-- version was written, for the history). Kinds, rules and the history of rules hold none: every role reads them, and
-- the policies let every row through (the tenancy tests require row level security on every table cairn_scoped reads).
grant select on identifier_kind, uniqueness_rule, uniqueness_rule_history to cairn_scoped;
grant select, insert, update, delete on ci_identifier to cairn_scoped;
-- The keys are written by the triggers only (cmdb.unique_keys_sync): the policies below let a write through only from
-- inside a trigger, as for the history tables.
grant select, insert, delete on ci_unique_key to cairn_scoped;
-- Writes of rules are granted too, so that the trigger refuses a non-administrator with a plain message (CMD03).
-- `update` is needed by the FOR KEY SHARE lock of cmdb.unique_keys_sync; an update itself is always refused
-- (uniqueness_rule_0_admin, uniqueness_rule_1_final).
grant insert, update, delete on uniqueness_rule to cairn_scoped;
-- The history triggers run as the caller (they are not security definer: the tenancy tests keep a short list of
-- those), so cairn_scoped needs the insert privilege; the policies below limit it to those triggers.
grant select, insert on ci_identifier_history to cairn_scoped;
grant insert on uniqueness_rule_history to cairn_scoped;
grant usage on sequence ci_identifier_history_id_seq, uniqueness_rule_history_id_seq, uniqueness_rule_id_seq
    to cairn_scoped;

alter table ci_identifier enable row level security;
create policy ci_identifier_scoped on ci_identifier to cairn_scoped
    using (exists (select 1 from cmdb.ci c where c.id = ci_id))
    with check (exists (select 1 from cmdb.ci c where c.id = ci_id));

alter table ci_unique_key enable row level security;
create policy ci_unique_key_read on ci_unique_key for select to cairn_scoped
    using (exists (select 1 from cmdb.ci c where c.id = ci_id));
create policy ci_unique_key_insert on ci_unique_key for insert to cairn_scoped
    with check (pg_trigger_depth() > 0 and exists (select 1 from cmdb.ci c where c.id = ci_id));
create policy ci_unique_key_delete on ci_unique_key for delete to cairn_scoped
    using (pg_trigger_depth() > 0 and exists (select 1 from cmdb.ci c where c.id = ci_id));

alter table ci_identifier_history enable row level security;
create policy ci_identifier_history_read on ci_identifier_history for select to cairn_scoped
    using (org_id = any ((select rights.read_orgs())::uuid[]));
-- A history row only from inside a trigger (trg_ci_identifier_history), with the change set of this transaction.
create policy ci_identifier_history_write on ci_identifier_history for insert to cairn_scoped
    with check (pg_trigger_depth() > 0
                and change_set_id = nullif(current_setting('cmdb.change_set_id', true), '')::bigint);

alter table identifier_kind enable row level security;
create policy identifier_kind_all on identifier_kind for select to cairn_scoped using (true);
alter table uniqueness_rule enable row level security;
create policy uniqueness_rule_all on uniqueness_rule for all to cairn_scoped using (true) with check (true);
alter table uniqueness_rule_history enable row level security;
create policy uniqueness_rule_history_read on uniqueness_rule_history for select to cairn_scoped using (true);
create policy uniqueness_rule_history_write on uniqueness_rule_history for insert to cairn_scoped
    with check (pg_trigger_depth() > 0
                and change_set_id is not distinct from nullif(current_setting('cmdb.change_set_id', true), '')::bigint);
