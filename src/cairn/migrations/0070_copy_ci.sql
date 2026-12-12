-- Phase 6, step 15: copy an item (roadmap 6.7, part 3; design phase 6, section 3.6), in the schemas `cmdb` and
-- `party`.
--
-- `cmdb.copy_ci(item, name, organization, relationship types, contacts, attributes)` makes a new item from an item, in one
-- statement of the API (`POST /cis/{ci_id}/copy`). The rule of what is copied:
--
-- - Copied: the class, the attributes, the business criticality, the product model and the operating system model.
--   The organization is the one the caller chooses, else the one of the item.
-- - Set: the name the caller gives, and the lifecycle `planned` (a copy is a new item that is not live yet).
-- - Left out: every attribute that a uniqueness rule of the class (or of a parent class) covers, because the copy
--   would take a value that must be unique (ADR 0024); the answer names them (`left_out_attributes`).
-- - Given: the attributes the caller sends (p_attrs) replace or add to the copied ones, for example the new value of a
--   required attribute that a uniqueness rule covers (without it, such a copy is refused as a create without a
--   required attribute); a null removes an attribute. They are checked by the triggers as every attribute.
-- - Not copied: identifiers (serial numbers, host names, MAC addresses... must be unique), claims of the sources,
--   software lists, exposures, records linked from other tools, `last_seen_at` and the history (the copy starts its
--   own history with this change set).
-- - On request, the relationships of the chosen types in which the item is the source (where it runs, where it is,
--   what it depends on, what it is a member of), and for a symmetric type (`connected_to`) the relationships in both
--   directions: the copy takes the place of the item in each new relationship (a symmetric relationship stored with
--   the item as the target keeps that direction, so the rule of the metamodel that allowed it still does), with the
--   same attributes. A place in a rack
--   (`position_u`, `height_units` of `located_in`) is left out: two items cannot take the same units. Relationships
--   that point to the item (what runs on it, what depends on it) are not copied: they are facts of the other items,
--   and a rule such as "a virtual machine runs on one server" would refuse most of them.
-- - On request, the contacts: `party.copy_ci_contacts`, which the party module publishes below (ADR 0003). A contact
--   whose person or team is inactive, or whose role is no longer used, is not copied.
--
-- Rights stay in the triggers and the policies: the function runs as the caller (SECURITY INVOKER). The item must be
-- readable (read isolation: a hidden item is null, 404, as one that does not exist). The insert of the copy checks
-- the class right `create`, the write access to the organization, the attributes and the uniqueness rules, as a
-- normal create; each relationship checks the right `link`, the rules of the metamodel and the write scope; each
-- contact checks the right `update` of the copy. A relationship to an item the caller may not read is hidden, so it
-- is not copied. One refusal cancels the whole copy. A deleted item is refused (CMD01): restore it first.
--
-- The change set is the one of the request; its reason is "Copy of ..." unless the caller gives one (the API sets it).
--
-- New: the functions cmdb.copy_ci and party.copy_ci_contacts. No table, no policy, no SECURITY DEFINER function, no
-- grant (functions are executable by every role, and cairn_scoped already writes cmdb.ci, cmdb.ci_rel and
-- party.ci_contact).
--
-- Undo: drop function cmdb.copy_ci(uuid, text, uuid, text[], boolean, jsonb); drop function party.copy_ci_contacts(uuid,
-- uuid). The copies made stay: they are normal items.

set local search_path = party, public;

-- The live contacts of CI p_from, added to CI p_to; returns how many. Published for the cmdb module (ADR 0003), which
-- calls it when an item is copied with its contacts. A contact whose person or team is inactive, or whose role is no
-- longer used, is left out (the trigger would refuse it). Runs as the caller: the contacts the caller may not read
-- (read isolation) are not seen, and the triggers of party.ci_contact check that the caller may change the contacts
-- of p_to (class right `update`, write access to its organization), and write the history.
create function copy_ci_contacts(p_from uuid, p_to uuid)
returns int language plpgsql set search_path = party, public as $$
declare
    n int;
begin
    with added as (
        insert into ci_contact (ci_id, party_id, role)
        select p_to, k.party_id, k.role
        from ci_contact k
        join party p on p.id = k.party_id and p.active
        join contact_role r on r.code = k.role and r.active
        where k.ci_id = p_from and k.deleted_at is null
        order by k.id
        returning 1)
    select count(*) into n from added;
    return n;
end $$;

set local search_path = cmdb, public;

-- A copy of item p_ci named p_name, in organization p_org (null: the organization of the item), with its relationships
-- of the types p_rel_types (codes; empty: none), when p_contacts its contacts, and the attributes p_attrs (an object;
-- they replace or add to the copied ones, a null removes one). See the rule at the top of this file. Returns {id, name, organization_id, relationships, contacts, left_out_attributes}: the counts of what was
-- copied, and the attributes left out because a uniqueness rule covers them (and p_attrs gives no value). Null when the item does not exist or the
-- caller may not read it. An unknown relationship type and a deleted item are CMD01. Runs as the caller; every write
-- goes through the triggers of a normal create.
create function copy_ci(p_ci uuid, p_name text, p_org uuid, p_rel_types text[], p_contacts boolean, p_attrs jsonb)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    src ci;
    unknown_type text;
    left_out text[];
    new_attrs jsonb;
    new_id uuid;
    new_org uuid;
    n_rels int := 0;
    n_contacts int := 0;
begin
    select * into src from ci where id = p_ci;
    if src.id is null then
        return null;
    end if;
    if src.deleted_at is not null then
        raise exception 'a deleted item cannot be copied: restore it first' using errcode = 'CMD01';
    end if;
    select t.code into unknown_type
    from unnest(coalesce(p_rel_types, '{}')) as t(code)
    where not exists (select 1 from rel_type r where r.code = t.code)
    limit 1;
    if unknown_type is not null then
        raise exception 'unknown relationship type "%"', unknown_type using errcode = 'CMD01';
    end if;
    if jsonb_typeof(coalesce(p_attrs, '{}')) <> 'object' then
        raise exception 'the attributes of the copy must be a JSON object' using errcode = 'CMD01';
    end if;

    -- The attributes of the item that a uniqueness rule of its class or of a parent class covers.
    select coalesce(array_agg(distinct u.attribute order by u.attribute), '{}') into left_out
    from uniqueness_rule u
    join ci_class rk on rk.id = u.class_id
    join ci_class k on k.id = src.class_id
    where k.path <@ rk.path and u.attribute is not null and src.attrs ? u.attribute;

    -- The attributes given replace or add to the others; a null removes one.
    select coalesce(jsonb_object_agg(a.key, a.value), '{}') into new_attrs
    from jsonb_each((src.attrs - left_out) || coalesce(p_attrs, '{}')) a
    where jsonb_typeof(a.value) <> 'null';
    left_out := array(select x from unnest(left_out) x where not new_attrs ? x order by x);

    insert into ci (class_id, name, lifecycle, attrs, org_id, criticality, product_model_id, os_model_id)
    values (src.class_id, p_name, 'planned', new_attrs, coalesce(p_org, src.org_id), src.criticality,
            src.product_model_id, src.os_model_id)
    returning id, org_id into new_id, new_org;

    if cardinality(p_rel_types) > 0 then
        with own_links as (
            -- The item is the source.
            select r.rel_type_id, t.code, r.target_ci_id as other, true as item_is_source, r.attrs, r.id
            from ci_rel r join rel_type t on t.id = r.rel_type_id
            where r.source_ci_id = p_ci and r.deleted_at is null and t.code = any (p_rel_types)
            union all
            -- A symmetric type means the same in both directions: the item may be stored as the target. The copy is
            -- then the target too, so the rule of the metamodel that allowed the relationship (from the class of the
            -- other item to the class of the item) allows the new one.
            select r.rel_type_id, t.code, r.source_ci_id, false, r.attrs, r.id
            from ci_rel r join rel_type t on t.id = r.rel_type_id
            where r.target_ci_id = p_ci and r.deleted_at is null and t.is_symmetric and t.code = any (p_rel_types)),
        added as (
            insert into ci_rel (rel_type_id, source_ci_id, target_ci_id, attrs)
            select l.rel_type_id,
                   case when l.item_is_source then new_id else l.other end,
                   case when l.item_is_source then l.other else new_id end,
                   case when l.code = 'located_in' then l.attrs - array['position_u', 'height_units'] else l.attrs end
            from own_links l
            where l.other <> p_ci
            order by l.id
            returning 1)
        select count(*) into n_rels from added;
    end if;

    if p_contacts then
        n_contacts := party.copy_ci_contacts(p_ci, new_id);
    end if;

    return jsonb_build_object('id', new_id, 'name', p_name, 'organization_id', new_org, 'relationships', n_rels,
                              'contacts', n_contacts, 'left_out_attributes', to_jsonb(left_out));
end $$;
