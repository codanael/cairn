-- The shared search "My items" (UX plan step U4): the items where the signed-in person, or one of their teams, is the
-- owner, the business owner, the technical owner or the support team. It uses the value `me` of migration 0072, so
-- one search gives each person their own items; a person whose sign-in is linked to no person of Cairn finds none.
--
-- Shared with everyone and owned by Cairn, as the dashboard "Overview" of migration 0066: an administrator may change
-- or delete it, others read and star it. Written before any change set exists, so the triggers are off for this one
-- row (it has no version in reporting.history). Its own file, so that it can be left out without touching 0072.
--
-- Undo: `delete from reporting.saved_query where code = 'my-items' and owner = 'cairn';` (the stars on it go too).

set local search_path = reporting, public;

alter table saved_query disable trigger saved_query_0_rules;
alter table saved_query disable trigger saved_query_history;
insert into saved_query (code, name, description, query, owner, owner_name, visibility, updated_by)
values ('my-items', 'My items',
        'The items that you, or a team you are in, own or support: owner, business owner, technical owner or '
        'support team.',
        '{"v": 1, "where": {"or": [{"contact": "owner", "party": "me"},
                                   {"contact": "business_owner", "party": "me"},
                                   {"contact": "technical_owner", "party": "me"},
                                   {"contact": "support_team", "party": "me"}]},
          "sort": [{"field": "name", "dir": "asc"}]}',
        'cairn', 'Cairn', 'everyone', 'migration 0073');
alter table saved_query enable trigger saved_query_0_rules;
alter table saved_query enable trigger saved_query_history;
