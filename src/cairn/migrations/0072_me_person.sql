-- "Me" as a person (UX plan step U4): the signed-in user is a person of the party module, and a search can name them.
--
-- - The caller's person and teams. `rights.set_caller` already resolved them for a scoped caller with read isolation
--   on (`cairn.parties`, read by the policies of migration 0016). It now resolves them for every signed-in caller:
--   the active person whose Keycloak subject is the caller's (`party.parties_of_subject`, the rule of the grants) and
--   the active teams that person is in. A caller with no such person (no party row, a machine client, sign-in off)
--   gets none. The policies apply to `cairn_scoped` only, so the setting changes nothing for a caller who keeps the
--   owner role.
-- - The value `me` in a contact test of the filter engine (ADR 0052): `{"contact": "owner", "party": "me"}` is true
--   when the caller's person, or one of their teams, has that role on the item. The built statement reads the
--   parties with `rights.caller_parties()`, a fixed text: no value goes into the text. A caller with no person finds
--   nothing (an empty answer, not an error). `members` is refused with `me` (it already counts the caller's teams).
--   A quality rule that holds `me` finds nothing: the job that runs the rules has no caller.
-- - No search is seeded: the block "My items" of Home (UX plan step U5) runs its query with `me` through the search API.
--
-- Replaces rights.set_caller of migration 0016 (same signature) and cmdb.filter_contact of migration 0065 (same
-- signature). No table, no index, no policy, no SECURITY DEFINER function, no new extension.
--
-- Undo: create or replace rights.set_caller of migration 0016 and cmdb.filter_contact of migration 0065 again. No data
-- is changed. A saved search that holds `me` is then refused (its problem says so), and so is the search of the block
-- "My items" of Home (it shows its error).

-- 1. The caller's parties, for every signed-in caller ------------------------------------------------------------------

set local search_path = rights, cmdb, public;

-- Replaces rights.set_caller of migration 0016: `cairn.parties` (the caller's person and teams) is set for every
-- signed-in caller, first, not only with read isolation on. Otherwise the same.
create or replace function set_caller(p_roles text[], p_subject text)
returns void language plpgsql set search_path = rights, cmdb, public as $$
declare
    write_orgs uuid[];
    read_orgs uuid[];
    covered uuid[];
    grant_orgs uuid[];
begin
    if p_roles is null then
        return;
    end if;
    perform set_roles(p_roles);
    perform set_config('cairn.parties', array(select party.parties_of_subject(p_subject))::text, true);
    if 'admin' = any (p_roles) or not scope_checked() then
        perform set_config('cairn.write_orgs', '*', true);
        perform set_config('cairn.read_orgs', '*', true);
        perform set_config('cairn.write_grants', '{}', true);
        return;
    end if;
    select coalesce(array_agg(distinct c.org_id) filter (where c.level in ('write', 'overseer')), '{}'),
           coalesce(array_agg(distinct c.org_id), '{}'),
           coalesce(array_agg(distinct c.grant_org_id) filter (where c.level in ('write', 'overseer') and o.active),
                    '{}')
    into write_orgs, covered, grant_orgs
    from covered_by_grants(p_subject) c
    left join party.organization_info o on o.id = c.grant_org_id;
    read_orgs := covered || array(select o.id from party.organization_info o where o.shared_read);
    grant_orgs := top_organizations(grant_orgs);
    perform set_config('cairn.write_orgs', write_orgs::text, true);
    perform set_config('cairn.read_orgs', read_orgs::text, true);
    perform set_config('cairn.covered_orgs', covered::text, true);
    perform set_config('cairn.write_grants', grant_orgs::text, true);
    if read_scope_checked() then
        perform set_config('cairn.subject', coalesce(p_subject, ''), true);
        perform set_config('cairn.read_isolated', 'on', true);
        perform set_config('role', 'cairn_scoped', true);
    end if;
end $$;

-- 2. The value `me` in a contact test ----------------------------------------------------------------------------------

set local search_path = cmdb, public;

-- A contact test (`{"contact": "<role>", "party": "<id>" or "me", "members": true}` at p_path) as a condition on the
-- alias `c`. The role is read from party.contact_role and written as read there; the id of the person or team is read
-- from the parameter. Its existence is not checked: an id the caller may not read just finds nothing (ADR 0052). `me`
-- is the caller's person and their teams (`rights.caller_parties()`, set by rights.set_caller); none for a caller
-- with no person. Refused with p_past: the history of contacts is in the module party, not kept by date for a search
-- (design section 5.4). Replaces cmdb.filter_contact of migration 0065 (same signature): the value `me` is new.
create or replace function cmdb.filter_contact(p_node jsonb, p_path text[], p_past boolean default false) returns text
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_role text;
    v_party text := filter_cast('id', format('($1 #> %L::text[])', (p_path || '{party}'::text[])::text));
    v_me boolean := p_node -> 'party' = '"me"'::jsonb;
    v_sql text;
begin
    if p_past then
        perform filter_error(p_path, 'contacts are not kept as of a date: remove this contact test, or remove the '
                                     'date (at)');
    end if;
    if exists (select 1 from jsonb_object_keys(p_node) k where k not in ('contact', 'party', 'members')) then
        perform filter_error(p_path, 'a contact test has the keys contact, party and members only');
    end if;
    if jsonb_typeof(p_node -> 'contact') is distinct from 'string' then
        perform filter_error(p_path || '{contact}'::text[], 'must be the code of a contact role');
    end if;
    select r.code into v_role from party.contact_role r where r.code = p_node ->> 'contact';
    if v_role is null then
        perform filter_error(p_path || '{contact}'::text[],
                             format('there is no contact role %s', filter_name(p_node ->> 'contact')));
    end if;
    if p_node ? 'party' and p_node -> 'party' <> 'null'::jsonb and not v_me
       and not filter_value_ok('id', p_node -> 'party', null) then
        perform filter_error(p_path || '{party}'::text[], 'must be the id of a person or a team (a UUID)');
    end if;
    if p_node ? 'members' and jsonb_typeof(p_node -> 'members') <> 'boolean' then
        perform filter_error(p_path || '{members}'::text[], 'must be true or false');
    elsif p_node -> 'members' = 'true'::jsonb and coalesce(p_node -> 'party', 'null'::jsonb) = 'null'::jsonb then
        perform filter_error(p_path || '{members}'::text[], 'members needs a party: the id of a team');
    elsif p_node -> 'members' = 'true'::jsonb and v_me then
        perform filter_error(p_path || '{members}'::text[], 'members is not used with me: me already counts your teams');
    end if;
    v_sql := format('exists (select 1 from party.ci_contact ct where ct.ci_id = c.id and ct.role = %L '
                    'and ct.deleted_at is null', v_role);
    if v_me then
        v_sql := v_sql || ' and ct.party_id = any ((select rights.caller_parties())::uuid[])';
    elsif p_node -> 'members' = 'true'::jsonb then
        v_sql := v_sql || format(' and (ct.party_id = %1$s or ct.party_id in '
                                 '(select tm.person_id from party.team_member tm where tm.team_id = %1$s))', v_party);
    elsif coalesce(p_node -> 'party', 'null'::jsonb) <> 'null'::jsonb then
        v_sql := v_sql || format(' and ct.party_id = %s', v_party);
    end if;
    return format('(%s))', v_sql);
end $$;
