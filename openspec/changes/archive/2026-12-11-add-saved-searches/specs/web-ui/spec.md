# Delta for web-ui

## ADDED Requirements

### Requirement: Saved searches in the web UI

The search screen SHALL offer "Save this search" (name, description, who
sees it: only me; the readers of an organization the user may write, for
writers; everyone, for administrators). The page "Saved searches" SHALL
list the searches of the user and those shared with them, with the class,
the owner, who sees it, a star and "Needs a fix". The page of a search
SHALL show its items, a download, the address of the export by URL, "Edit
the filter", a star, "Save a copy" for a search of someone else, and the
settings and delete for its owner. For its owner (or an administrator),
"Edit the filter" SHALL open the search screen with the search named in
the address, and the search screen SHALL offer to save the filter into
that search, so its code and the address of its export stay the same. The item list SHALL show the starred
searches under its search box ("My searches"), loaded after the list. The
new pages SHALL load on first use and the first download SHALL stay under
about 450 kB.

#### Scenario: AC8 save, star, find, export, rename and delete

- **WHEN** a person runs a search, saves it, opens it, downloads its file,
  stars it, opens the item list, then renames and deletes the search
- **THEN** the file holds the items of the search in its order, "My
  searches" links to it, the new name shows, and the search and its star
  are gone

#### Scenario: AC9 needs a fix

- **WHEN** a saved search names an attribute that is gone
- **THEN** the list says "Needs a fix" and its page says what is wrong
