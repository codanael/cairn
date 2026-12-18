"""SQL of the party module (schema `party`, migration 0013): one statement per operation, rows come back as JSON.

The rules (tree without cycles, kinds, rights, history) live in the database. The transaction, its change set and the
mapping of database errors to HTTP statuses come from the cmdb module (`cairn.cmdb.api.session`).
"""


def _ref(alias: str) -> str:
    """A party as a short reference (`PartyRef`). `alias` is a constant table alias, never input."""
    return f"jsonb_build_object('id', {alias}.id, 'name', {alias}.name, 'active', {alias}.active)"


def _seen(column: str) -> str:
    """The party id in `column`, or null when the caller may not read that party (read isolation, ADR 0017): the
    policies of migration 0016 hide it from the subquery. `column` is a constant column reference, never input."""
    return f"(select v.id from party.party v where v.id = {column})"  # noqa: S608 (constant fragment, no values)


def _columns(alias: str) -> str:
    """Every column of a party. A team or a person shows its organization (`parent_id`) as `organization_id`. A parent
    or manager the caller may not read is null."""
    return f"""jsonb_build_object(
        'id', {alias}.id, 'kind', {alias}.kind, 'name', {alias}.name, 'parent_id', {_seen(f"{alias}.parent_id")},
        'organization_id', {_seen(f"{alias}.parent_id")}, 'manager_id', {_seen(f"{alias}.manager_id")},
        'email', {alias}.email,
        'username', {alias}.username, 'keycloak_subject', {alias}.keycloak_subject,
        'external_id', {alias}.external_id, 'active', {alias}.active, 'row_version', {alias}.row_version,
        'created_at', {alias}.created_at, 'updated_at', {alias}.updated_at)"""


# `q` as a LIKE pattern for "contains", with %, _ and \ taken literally.
_CONTAINS = "'%%' || replace(replace(replace(lower(%(q)s::text), '\\', '\\\\'), '%%', '\\%%'), '_', '\\_') || '%%'"
# `q` as a LIKE pattern for "starts with", the same way.
_STARTS = "replace(replace(replace(lower(%(q)s::text), '\\', '\\\\'), '%%', '\\%%'), '_', '\\_') || '%%'"

# --- Writes ------------------------------------------------------------------------------------------------------

# A new party of `kind`. The fields a kind does not have are null (the API does not send them).
CREATE_PARTY = f"""
with new as (
    insert into party.party (kind, name, parent_id, manager_id, email, username, keycloak_subject, external_id)
    values (%(kind)s, %(name)s, %(parent_id)s, %(manager_id)s, %(email)s, %(username)s, %(keycloak_subject)s,
            %(external_id)s)
    returning *)
select {_columns("p")} from new p
"""  # noqa: S608 (constant fragments only, no values)

# `patch` holds only the fields to change (a field set to null clears it). With `row_version`, the party changes only
# if it is still at that version. Null when no party of that kind has this id; `{"conflict": true}` when its version
# moved on.
UPDATE_PARTY = f"""
with upd as (
    update party.party p set
        name = case when %(patch)s::jsonb ? 'name' then %(patch)s::jsonb ->> 'name' else p.name end,
        parent_id = case when %(patch)s::jsonb ? 'parent_id' then (%(patch)s::jsonb ->> 'parent_id')::uuid
                         else p.parent_id end,
        manager_id = case when %(patch)s::jsonb ? 'manager_id' then (%(patch)s::jsonb ->> 'manager_id')::uuid
                          else p.manager_id end,
        email = case when %(patch)s::jsonb ? 'email' then %(patch)s::jsonb ->> 'email' else p.email end,
        username = case when %(patch)s::jsonb ? 'username' then %(patch)s::jsonb ->> 'username' else p.username end,
        keycloak_subject = case when %(patch)s::jsonb ? 'keycloak_subject' then %(patch)s::jsonb ->> 'keycloak_subject'
                                else p.keycloak_subject end,
        external_id = case when %(patch)s::jsonb ? 'external_id' then %(patch)s::jsonb ->> 'external_id'
                           else p.external_id end,
        active = case when %(patch)s::jsonb ? 'active' then (%(patch)s::jsonb ->> 'active')::boolean else p.active end
    where p.id = %(id)s and p.kind = %(kind)s
      and (%(row_version)s::int is null or p.row_version = %(row_version)s::int)
    returning p.*)
select coalesce(
    (select {_columns("p")} from upd p),
    case when exists (select 1 from party.party where id = %(id)s and kind = %(kind)s)
         then jsonb_build_object('conflict', true) end)
"""  # noqa: S608

# Soft delete: the party stays, inactive, with its history. Deactivating an inactive party changes nothing.
DEACTIVATE_PARTY = """
update party.party set active = false where id = %(id)s and kind = %(kind)s returning id
"""

_MEMBER_COLUMNS = """jsonb_build_object(
    'id', m.id, 'team_id', m.team_id, 'person_id', m.person_id, 'role', m.role, 'row_version', m.row_version,
    'created_at', m.created_at, 'updated_at', m.updated_at)"""

# Null when no team has this id (404). An inactive team, or a person that is unknown or inactive, is a rule broken
# (CMD01, 422): the trigger checks them.
ADD_MEMBER = f"""
with new as (
    insert into party.team_member (team_id, person_id, role)
    select %(team_id)s::uuid, %(person_id)s::uuid, %(role)s::text
    where exists (select 1 from party.party t where t.id = %(team_id)s::uuid and t.kind = 'team')
    returning *)
select {_MEMBER_COLUMNS} from new m
"""  # noqa: S608

# Null when the person is not in the team; `{"conflict": true}` when the membership changed since `row_version`.
UPDATE_MEMBER = f"""
with upd as (
    update party.team_member set role = %(role)s
    where team_id = %(team_id)s and person_id = %(person_id)s
      and (%(row_version)s::int is null or row_version = %(row_version)s::int)
    returning *)
select coalesce(
    (select {_MEMBER_COLUMNS} from upd m),
    case when exists (select 1 from party.team_member where team_id = %(team_id)s and person_id = %(person_id)s)
         then jsonb_build_object('conflict', true) end)
"""  # noqa: S608

REMOVE_MEMBER = """
delete from party.team_member where team_id = %(team_id)s and person_id = %(person_id)s returning id
"""

# --- Reads -------------------------------------------------------------------------------------------------------

# The organization tree, depth first, siblings by name: each organization with its parent, depth, number of
# sub-organizations shown, and of active teams and people. Inactive organizations only with `all`. With read isolation
# (ADR 0017), an organization whose parent the caller may not read is shown as a root, without its parent.
ORGANIZATION_TREE = """
with recursive tree as (
    select o.id, o.name, null::uuid as parent_id, o.active, 0 as depth, array[lower(o.name), o.id::text] as sort_key
    from party.party o
    where o.kind = 'organization' and (%(all)s or o.active)
      and (o.parent_id is null or not exists (select 1 from party.party x where x.id = o.parent_id))
    union all
    select o.id, o.name, o.parent_id, o.active, t.depth + 1, t.sort_key || array[lower(o.name), o.id::text]
    from party.party o join tree t on o.parent_id = t.id
    where o.kind = 'organization' and (%(all)s or o.active)),
children as (select parent_id, count(*) as n from tree where parent_id is not null group by parent_id),
members as (
    select parent_id, count(*) filter (where kind = 'team') as teams, count(*) filter (where kind = 'person') as people
    from party.party
    where kind in ('team', 'person') and active and parent_id is not null
    group by parent_id)
select coalesce(jsonb_agg(jsonb_build_object(
    'id', t.id, 'name', t.name, 'parent_id', t.parent_id, 'depth', t.depth, 'active', t.active,
    'children', coalesce(c.n, 0), 'teams', coalesce(m.teams, 0), 'people', coalesce(m.people, 0))
    order by t.sort_key), '[]'::jsonb)
from tree t
left join children c on c.parent_id = t.id
left join members m on m.parent_id = t.id
"""

# An organization with its ancestors (root first), sub-organizations, teams and number of active people. Null when
# there is no organization with this id.
GET_ORGANIZATION = f"""
with recursive org as (select * from party.party where id = %(id)s and kind = 'organization'),
above(id, depth) as (
    select parent_id, 1 from org where parent_id is not null
    union all
    select p.parent_id, a.depth + 1 from party.party p join above a on p.id = a.id
    where p.parent_id is not null and a.depth < 1000)
select {_columns("o")} || jsonb_build_object(
    'ancestors', (select coalesce(jsonb_agg({_ref("x")} order by a.depth desc), '[]'::jsonb)
                  from above a join party.party x on x.id = a.id),
    'children', (select coalesce(jsonb_agg({_ref("c")} order by lower(c.name), c.id), '[]'::jsonb)
                 from party.party c where c.parent_id = o.id and c.kind = 'organization'),
    'teams', (select coalesce(jsonb_agg({_ref("c")} order by lower(c.name), c.id), '[]'::jsonb)
              from party.party c where c.parent_id = o.id and c.kind = 'team'),
    'people_count', (select count(*) from party.party c where c.parent_id = o.id and c.kind = 'person' and c.active))
from org o
"""  # noqa: S608

# One page of teams sorted by name, with their organization and number of members, and the total count. `q` is a
# case-insensitive part of the name; `organization` keeps the teams of one organization.
LIST_TEAMS = f"""
with hit as (
    select t.id, t.name, t.active, t.parent_id
    from party.party t
    where t.kind = 'team' and (%(all)s or t.active)
      and (%(q)s::text is null or lower(t.name) like {_CONTAINS})
      and (%(organization)s::uuid is null or t.parent_id = %(organization)s::uuid)),
page as (select * from hit order by lower(name), name, id limit %(limit)s offset %(offset)s)
select jsonb_build_object(
    'total', (select count(*) from hit), 'limit', %(limit)s::int, 'offset', %(offset)s::int,
    'items', (select coalesce(jsonb_agg(jsonb_build_object(
        'id', p.id, 'name', p.name, 'active', p.active, 'organization', {_ref("o")},
        'members', (select count(*) from party.team_member m where m.team_id = p.id))
        order by lower(p.name), p.name, p.id), '[]'::jsonb)
              from page p join party.party o on o.id = p.parent_id))
"""  # noqa: S608

# A team with its organization and members (leads first, then by name). Null when there is no team with this id.
GET_TEAM = f"""
select {_columns("t")} || jsonb_build_object(
    'organization', (select {_ref("o")} from party.party o where o.id = t.parent_id),
    'members', (select coalesce(jsonb_agg(jsonb_build_object(
                    'id', m.id, 'person', {_ref("p")}, 'role', m.role, 'row_version', m.row_version)
                    order by m.role = 'lead' desc, lower(p.name), p.id), '[]'::jsonb)
                from party.team_member m join party.party p on p.id = m.person_id
                where m.team_id = t.id))
from party.party t where t.id = %(id)s and t.kind = 'team'
"""  # noqa: S608

# One page of people sorted by name, with their organization, and the total count. `q` is a case-insensitive part of
# the name (served by party_name_trgm); `organization` keeps the people of one organization.
LIST_PEOPLE = f"""
with hit as (
    select p.id, p.name, p.email, p.active, p.parent_id, p.username
    from party.party p
    where p.kind = 'person' and (%(all)s or p.active)
      and (not %(with_username)s or p.username is not null)
      and (%(q)s::text is null or lower(p.name) like {_CONTAINS}
           or (%(with_username)s and lower(p.username) like {_STARTS}))
      and (%(organization)s::uuid is null or p.parent_id = %(organization)s::uuid)),
page as (select * from hit order by lower(name), name, id limit %(limit)s offset %(offset)s)
select jsonb_build_object(
    'total', (select count(*) from hit), 'limit', %(limit)s::int, 'offset', %(offset)s::int,
    'items', (select coalesce(jsonb_agg(jsonb_build_object(
        'id', p.id, 'name', p.name, 'email', p.email, 'active', p.active, 'username', p.username,
        'organization', case when o.id is not null then {_ref("o")} end)
        order by lower(p.name), p.name, p.id), '[]'::jsonb)
              from page p left join party.party o on o.id = p.parent_id))
"""  # noqa: S608

# A person with their organization, manager, teams (with the team's organization and the person's role) and the
# active people they manage. Null when there is no person with this id.
GET_PERSON = f"""
select {_columns("p")} || jsonb_build_object(
    'organization', (select {_ref("o")} from party.party o where o.id = p.parent_id),
    'manager', (select {_ref("b")} from party.party b where b.id = p.manager_id),
    'teams', (select coalesce(jsonb_agg(jsonb_build_object(
                  'team', {_ref("t")}, 'organization', {_ref("o")}, 'role', m.role)
                  order by lower(t.name), t.id), '[]'::jsonb)
              from party.team_member m
              join party.party t on t.id = m.team_id
              join party.party o on o.id = t.parent_id
              where m.person_id = p.id),
    'reports', (select coalesce(jsonb_agg({_ref("r")} order by lower(r.name), r.id), '[]'::jsonb)
                from party.party r where r.manager_id = p.id and r.active))
from party.party p where p.id = %(id)s and p.kind = 'person'
"""  # noqa: S608

# Versions of the party and of the memberships it is part of (not of its contacts on CIs), oldest first, each with its
# change set (read through `cmdb.change_set_info`, the view the cmdb module publishes for other modules, ADR 0003).
# `refs` names the parties whose ids appear in the diff (parent, manager, team, person), so a client can show names.
# Null when the party does not exist. With read isolation (ADR 0017), the policies keep the versions whose parties and
# organizations (when written) the caller may read, and the ids of parties the caller may not read are null in the diff.
# The version that moved a party in from an organization the caller cannot see shows no old values.
HISTORY = """
select case when exists (select 1 from party.party where id = %(id)s) then
    (select coalesce(jsonb_agg(jsonb_build_object(
        'entity', h.entity, 'entity_id', h.entity_id, 'version', h.row_version, 'op', h.op, 'at', h.valid_from,
        'diff', (select coalesce(jsonb_object_agg(d.key, case
                     when h.diff -> 'parent_id' ->> 0 is not null
                          and not exists (select 1 from party.party r where r.id::text = h.diff -> 'parent_id' ->> 0)
                     then jsonb_build_array(null, m.value -> 1) else m.value end), '{}'::jsonb)
                 from jsonb_each(h.diff) d
                 cross join lateral (select case
                     when d.key in ('parent_id', 'manager_id', 'team_id', 'person_id') then
                         (select jsonb_agg(case when exists (select 1 from party.party r where r.id::text = v.value)
                                                then to_jsonb(v.value) else 'null'::jsonb end order by v.n)
                          from jsonb_array_elements_text(d.value) with ordinality as v(value, n))
                     else d.value end as value) m),
        'refs', (select coalesce(jsonb_object_agg(r.id, r.name), '{}'::jsonb)
                 from party.party r
                 where r.id in (select v.value::uuid
                                from jsonb_each(h.diff) d, jsonb_array_elements_text(d.value) v
                                where d.key in ('parent_id', 'manager_id', 'team_id', 'person_id')
                                  and v.value is not null)),
        'change_set', jsonb_build_object('id', cs.id, 'actor', cs.actor, 'actor_subject', cs.actor_subject,
                                         'origin', cs.origin, 'reason', cs.reason, 'ticket_ref', cs.ticket_ref,
                                         'request_id', cs.request_id))
        order by h.valid_from, h.entity_id, h.row_version), '[]'::jsonb)
     from party.history h join cmdb.change_set_info cs on cs.id = h.change_set_id
     where h.parties @> array[%(id)s::uuid] and h.entity in ('party', 'team_member'))
end
"""


# --- Contacts on CIs (migration 0017) ------------------------------------------------------------------------------
# The CIs are read through `cmdb.ci_info`, the view the cmdb module publishes for other modules (ADR 0003). With read
# isolation (ADR 0017), the policies keep the contacts whose CI and person or team the caller may read.

# The roles of contacts, in their order.
CONTACT_ROLES = """
select coalesce(jsonb_agg(jsonb_build_object('code', r.code, 'label', r.label, 'active', r.active)
                          order by r.sort_order, r.code), '[]'::jsonb)
from party.contact_role r
"""

# A contact with its role and its person or team. `k` is the contact, `p` its party, `r` its role.
_CONTACT_COLUMNS = """jsonb_build_object(
    'id', k.id, 'ci_id', k.ci_id, 'role', k.role, 'role_label', r.label,
    'party', jsonb_build_object('id', p.id, 'kind', p.kind, 'name', p.name, 'active', p.active),
    'row_version', k.row_version, 'created_at', k.created_at, 'updated_at', k.updated_at)"""
_CONTACT_JOINS = """
    join party.party p on p.id = k.party_id
    join party.contact_role r on r.code = k.role"""

# The live contacts of a CI, by role then name. Null when the CI does not exist or the caller may not read it.
CI_CONTACTS = f"""
select case when exists (select 1 from cmdb.ci_info c where c.id = %(ci)s) then
    (select coalesce(jsonb_agg({_CONTACT_COLUMNS} order by r.sort_order, r.code, lower(p.name), k.id), '[]'::jsonb)
     from party.ci_contact k {_CONTACT_JOINS}
     where k.ci_id = %(ci)s and k.deleted_at is null)
end
"""  # noqa: S608 (constant fragments only, no values)

# A new contact. Null (404) when the CI does not exist or the caller may not read it. The triggers check the rights,
# the role and the person or team; the same live contact twice is a duplicate (409).
ADD_CONTACT = f"""
with k as (
    insert into party.ci_contact (ci_id, party_id, role)
    select %(ci)s::uuid, %(party)s::uuid, %(role)s::text
    where exists (select 1 from cmdb.ci_info c where c.id = %(ci)s::uuid)
    returning *)
select {_CONTACT_COLUMNS} from k {_CONTACT_JOINS}
"""  # noqa: S608

# A new role. Null when the CI has no live contact with this id; `{"conflict": true}` when it changed since
# `row_version`.
UPDATE_CONTACT = f"""
with k as (
    update party.ci_contact set role = %(role)s
    where id = %(id)s and ci_id = %(ci)s and deleted_at is null
      and (%(row_version)s::int is null or row_version = %(row_version)s::int)
    returning *)
select coalesce(
    (select {_CONTACT_COLUMNS} from k {_CONTACT_JOINS}),
    case when exists (select 1 from party.ci_contact where id = %(id)s and ci_id = %(ci)s and deleted_at is null)
         then jsonb_build_object('conflict', true) end)
"""  # noqa: S608

# Soft delete: the contact and its history stay.
REMOVE_CONTACT = """
update party.ci_contact set deleted_at = now() where id = %(id)s and ci_id = %(ci)s and deleted_at is null returning id
"""

# The versions of the contacts of a CI, oldest first, each with its change set (cmdb.change_set_info). `refs` names the
# people and teams in the diff. Null when the CI does not exist or the caller may not read it. With read isolation,
# the policies keep the versions whose person or team the caller may read and whose organizations (of the CI and of
# the person or team, when written) are in the read scope.
CONTACT_HISTORY = """
select case when exists (select 1 from cmdb.ci_info c where c.id = %(ci)s) then
    (select coalesce(jsonb_agg(jsonb_build_object(
        'contact_id', h.entity_id, 'version', h.row_version, 'op', h.op, 'at', h.valid_from,
        'diff', h.diff - 'id' - 'ci_id' - 'created_at',
        'refs', (select coalesce(jsonb_object_agg(r.id, r.name), '{}'::jsonb)
                 from party.party r where r.id = (h.snapshot ->> 'party_id')::uuid),
        'change_set', jsonb_build_object('id', cs.id, 'actor', cs.actor, 'actor_subject', cs.actor_subject,
                                         'origin', cs.origin, 'reason', cs.reason, 'ticket_ref', cs.ticket_ref,
                                         'request_id', cs.request_id))
        order by h.valid_from, h.entity_id, h.row_version), '[]'::jsonb)
     from party.history h join cmdb.change_set_info cs on cs.id = h.change_set_id
     where h.entity = 'ci_contact' and h.snapshot ->> 'ci_id' = %(ci)s::text)
end
"""

# The live contacts of a person or a team on live CIs ("what do I own"), by role, then CI name. For a person, with
# `teams`, also those of the active teams they are in (`via_team`). `role` keeps one role. Null when no party of that
# kind has this id, or the caller may not read it.
PARTY_CONTACTS = """
with me as (select p.id from party.party p where p.id = %(id)s and p.kind = %(kind)s),
holders as (
    select me.id, null::uuid as team_id from me
    union all
    select m.team_id, m.team_id
    from party.team_member m join me on m.person_id = me.id join party.party t on t.id = m.team_id and t.active
    where %(teams)s::boolean)
select case when exists (select 1 from me) then
    (select coalesce(jsonb_agg(jsonb_build_object(
        'id', k.id, 'role', k.role, 'role_label', r.label,
        'ci', jsonb_build_object('id', c.id, 'name', c.name, 'class', c.class, 'class_label', c.class_label,
                                 'organization_id', c.org_id, 'organization_name', o.name,
                                 'criticality', c.criticality),
        'via_team', case when t.id is not null then
            jsonb_build_object('id', t.id, 'name', t.name, 'active', t.active) end)
        order by r.sort_order, r.code, lower(c.name), c.id, k.id), '[]'::jsonb)
     from holders h
     join party.ci_contact k on k.party_id = h.id and k.deleted_at is null
     join party.contact_role r on r.code = k.role
     join cmdb.ci_info c on c.id = k.ci_id and c.deleted_at is null
     left join party.organization_info o on o.id = c.org_id
     left join party.party t on t.id = h.team_id
     where %(role)s::text is null or k.role = %(role)s::text)
end
"""

# The person of the signed-in user (UX plan step U4): the active person whose Keycloak subject is theirs, the same rule
# as the grants (`party.parties_of_subject`, migration 0015). Null when there is none. With read isolation on, the
# caller sees their own person through the policy of migration 0016 (`rights.caller_parties`).
MY_PERSON = """
select jsonb_build_object('person_id', (
    select p.id from party.party p
    where p.keycloak_subject = %(subject)s and p.kind = 'person' and p.active))
"""
