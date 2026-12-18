-- The organization scope of the top bar (UX plan step U18): one function that turns the filters of a read into the
-- organizations it keeps.
--
-- party.organization_filter(organization, subtree, scope) gives the organizations a list keeps:
-- - null when there is neither `organization` nor `scope`: every organization the caller reads (no filter);
-- - `organization` (the filter of the page): that organization, and with `subtree` the organizations under it;
-- - `scope` (the organizations chosen in the top bar): each of them with the organizations under it, and always the
--   shared organizations (`shared_read`, the shared IT infrastructure), as the read rules of migration 0016 add them;
-- - both: the organizations in both sets (the filter of the page narrows the scope).
-- An id that names no organization keeps nothing. Row level security still decides what the caller reads: the
-- function only narrows. It runs as the caller (no SECURITY DEFINER) and reads one statement's snapshot.
--
-- No table, policy or data is changed.
--
-- Undo: drop function party.organization_filter(uuid, boolean, uuid[]).

set local search_path = party, public;

create function organization_filter(p_organization uuid, p_subtree boolean, p_scope uuid[])
returns uuid[] language sql stable set search_path = party, public as $$
    with chosen as (
        select s.id from organization_subtree(p_organization) s(id) where p_subtree
        union
        select o.id from organization_info o where o.id = p_organization and not p_subtree),
    scoped as (
        select s.id from unnest(p_scope) x(id) cross join lateral organization_subtree(x.id) s(id)
        union
        select o.id from organization_info o where o.shared_read and p_scope is not null)
    select case
        when p_organization is null and p_scope is null then null
        when p_scope is null then array(select id from chosen)
        when p_organization is null then array(select id from scoped)
        else array(select id from chosen intersect select id from scoped) end
$$;

comment on function organization_filter(uuid, boolean, uuid[]) is
    'The organizations a read keeps: null for no filter; else the organization of the page (with its subtree), '
    'the scope of the top bar (each with its subtree, plus the shared organizations), or both sets in common';
