# web-ui Specification

## Purpose

The web UI: an Angular app served by the API, built on the design system, plain and accessible, that shows and edits the CMDB through the API only.

## Requirements

### Requirement: CI list page

`/ui/` SHALL show the CI list: a search box by name, a class filter, a table (name, class, lifecycle, last update)
and paging. `/` SHALL redirect to `/ui/`.

#### Scenario: AC4 list

- **WHEN** a user opens `/ui/`
- **THEN** the table, the search box and the class filter are shown, and `/` redirects to `/ui/`

### Requirement: CI detail page

`/ui/cis/{id}` SHALL show the name, class, lifecycle, dates, attributes as a key/value list, relationships grouped by
type and direction with each related CI linked to its own page, and the history (when, what, by whom, reason).

#### Scenario: AC5 attributes

- **WHEN** a user opens the detail page of a CI
- **THEN** name, class, lifecycle, dates and attributes are shown

#### Scenario: AC6 relationships

- **WHEN** the detail page is shown
- **THEN** relationships are grouped under labels such as "runs on" and "is used by", each related CI a link

#### Scenario: AC7 history

- **WHEN** the detail page is shown
- **THEN** each version lists when, what changed, by whom and the reason

### Requirement: Deep links and errors

Any `/ui/...` URL SHALL show the same page after a browser reload. An unknown CI id or an API failure SHALL show a
clear message, never a blank page.

#### Scenario: AC8 reload

- **WHEN** a browser reloads `/ui/cis/{id}`
- **THEN** the server answers with `index.html` and the same page appears

#### Scenario: AC9 messages

- **WHEN** the CI does not exist or the API fails
- **THEN** a message says so

### Requirement: Create and edit configuration items

`/ui/cis/new` SHALL create a CI: class (concrete classes only), name, lifecycle, and one field per attribute of the
class with a control that fits its type. `/ui/cis/{id}/edit` SHALL change the name, lifecycle and attributes, send
only what changed, and send the version it read. Each change SHALL ask for a reason and a ticket, both optional.
With sign-in off it SHALL also ask for the person's name (optional, remembered in the browser); with sign-in on the
name comes from the token and is not asked. Adding or removing a relationship and deleting a CI ask for the same.

#### Scenario: AC14 create

- **WHEN** a user fills the form of a new CI and saves
- **THEN** the CI is created with its attributes and its page opens

#### Scenario: AC15 field errors

- **WHEN** a field has a value of the wrong type, or the name is empty
- **THEN** the field says what is wrong and nothing is sent

#### Scenario: AC16 someone else changed the item

- **WHEN** the CI changed since the edit form was opened
- **THEN** the API answers 409, nothing is overwritten and the form says so

### Requirement: Delete a configuration item

The detail page SHALL delete a CI after a confirmation. The CI and its history stay in the database.

#### Scenario: AC17 delete

- **WHEN** a user confirms the deletion
- **THEN** the CI is deleted with the given reason and the list opens

### Requirement: Add and remove relationships

The detail page SHALL add a relationship of a type that a rule allows for the class of the CI, to a CI found by
name in the allowed class, and SHALL remove a relationship after a confirmation.

#### Scenario: AC18 add a relationship

- **WHEN** a user chooses a relationship type, finds a CI and adds it
- **THEN** the relationship is created in the right direction and the page shows it; items already linked by that
  type are not offered

#### Scenario: AC19 remove a relationship

- **WHEN** a user confirms the removal of a relationship
- **THEN** it is deleted and its history is kept

### Requirement: Writes in one place

Only the API service of the UI SHALL call the write operations of the API.

#### Scenario: AC20 writes in one place

- **WHEN** the UI sources are scanned
- **THEN** no file other than the API service calls a write operation

### Requirement: Import from a CSV file

`/ui/import` SHALL send a CSV file of CIs or of relationships to be checked, show what each row would do with the
errors first, and offer to import only after a check without errors. The import SHALL ask for the change details like
any other change.

#### Scenario: AC29 check then import

- **WHEN** a user chooses a file and checks it, and no row has an error
- **THEN** the page shows what each row does and an import button; after the import, each new item links to its page

#### Scenario: AC30 errors

- **WHEN** the check finds errors
- **THEN** they are listed first, by line, and nothing can be imported

### Requirement: Jobs page

`/ui/jobs` SHALL list the schedules (name, description, how often, on or off, next run, last job) with buttons to
turn each one on or off and to run it now, and the recent jobs (number, kind, state, attempts, who started it,
created, finished, error), filtered by state and kind in the URL. All times SHALL be shown in UTC, like the cron
expressions, and the column headers SHALL say so. A main navigation SHALL link the list of
configuration items and the Jobs page.

#### Scenario: AC10 Jobs page

- **WHEN** a user opens Jobs from the navigation, runs a schedule now and turns it off
- **THEN** the new job is listed as waiting, the schedule shows Off, and a failed job shows its error

### Requirement: Sign-in with the code flow and PKCE

The UI SHALL read `GET /config` at start. With `auth_mode` `oidc` it SHALL read the issuer's discovery document
(its `issuer` must be the configured one and its endpoints on the issuer's scheme, host and port), and sign in with
the authorization code flow and PKCE: S256 challenge made with WebCrypto, random `state` and `nonce`. The callback
page `/ui/signed-in` SHALL accept only our `state` (and our `iss` when given), change the code for tokens with the
verifier, check the ID token's issuer, audience and nonce, and open the page the user asked for. The API SHALL serve
`/ui/signed-in` and `/ui/signed-out` like any other UI page, without a token. No sign-in library SHALL be added.

#### Scenario: AC1 sign in

- **WHEN** a user opens a page of the UI with sign-in on
- **THEN** the browser goes to the issuer with `code_challenge_method=S256`, a state and a nonce, comes back to
  `/ui/signed-in`, the code is changed for tokens with the verifier, and the page asked for opens; a callback with
  another state is refused and no token is asked for

### Requirement: Tokens in memory

The UI SHALL keep tokens in memory only: never in localStorage or cookies. The session storage SHALL hold only the
sign-in in progress (verifier, state, nonce, page to return to) during the redirect, removed on return.

#### Scenario: AC2 nothing stored

- **WHEN** a user has signed in
- **THEN** the local storage and the session storage of the UI are empty

### Requirement: Refresh

The UI SHALL refresh the access token with the refresh token 30 seconds before it expires, or at half its life
when it lives less than a minute, and before an API call when the token is about to expire. Calls at the same time
SHALL share one refresh. A failed refresh SHALL start the sign-in again.

#### Scenario: AC3 refresh

- **WHEN** the access token is about to expire
- **THEN** the UI gets a new one with the refresh token and the next API calls send the new one

### Requirement: Bearer token and 401

Every API call SHALL send `Authorization: Bearer <access token>`, added by an interceptor of the API client in the
API service. A 401 SHALL start the sign-in again and come back to the same page; a second 401 within 60 seconds of
such a sign-in SHALL show an error, not a new redirect.

#### Scenario: AC4 401 signs in again

- **WHEN** the API answers 401 to a call of the UI
- **THEN** the UI signs in again and the page opens with the new token, and a 401 right after that shows an error

### Requirement: Who is signed in, and sign-out

With sign-in on, the header SHALL show the user's name (else username) and Cairn roles from `GET /me`, and a "Sign
out" action. Sign-out SHALL forget the tokens and send the browser to the issuer's `end_session_endpoint` with
`id_token_hint`, `post_logout_redirect_uri` (`/ui/signed-out`) and `client_id`. `/ui/signed-out` SHALL say "You
are signed out" and offer to sign in again, without signing in by itself.

#### Scenario: AC5 sign out

- **WHEN** a signed-in user clicks "Sign out"
- **THEN** the issuer gets the ID token and the signed-out page, and the UI shows "You are signed out" and a "Sign
  in" button

### Requirement: No role

A signed-in user whose `GET /me` has no role SHALL see only a plain page "You have no role in Cairn" that tells
them to ask a Cairn administrator, with no navigation, and "Sign out".

#### Scenario: AC6 no role

- **WHEN** a user with none of Cairn's roles signs in
- **THEN** the page "You have no role in Cairn" shows, and no data page

### Requirement: Writes by role

With sign-in on, the change forms SHALL NOT ask for a name (the API takes it from the token). Users without
`admin`, `importer`, `product-owner` or `operator` SHALL NOT see the write actions (new item, CSV import, edit, delete, add or
remove a relationship, run or turn a schedule on or off), and the write pages SHALL send them to the list. With
sign-in off, everything SHALL stay as before.

#### Scenario: AC7 reader and writer

- **WHEN** a user with only `risk-manager` opens the list, a CI and the Jobs page, and a product owner creates a CI
- **THEN** the reader sees no write action, and the product owner's CI shows their username in the history, with
  origin `ui` and their subject in the change set

### Requirement: Rights page

The UI SHALL have a "Rights" page for every role: one table per role that may write, with a row per class (parents
first) and a column per action. For an administrator (or with sign-in off) each cell SHALL be a choice "Inherited"
(with the inherited value), "Yes" or "No", saved together with a reason; for the others the cells SHALL be read-only.
The page SHALL list the roles that only read, and the recent changes (when, role, class, action, change, by, reason).

#### Scenario: AC7 admin edits the matrix

- **WHEN** an admin sets "Importer, Server, Delete" to "Yes" and saves with a reason
- **THEN** the page says the rights are saved and the recent changes show the admin and the reason; a risk manager
  sees the matrix without choices and without a save button

### Requirement: Buttons per class

The UI SHALL read `GET /me/rights` after sign-in and show Edit, Delete, relationship and import actions only when the
user's rights allow them for the class of the item. While the rights load nothing is shown; if they cannot be read,
the writer roles decide as before. Opening `/cis/:id/edit` without the right to change items of that class SHALL lead
to the item page. The Rights page SHALL send the version it read and, on 409, say plainly that someone else changed
the rights and that the page must be reloaded.

#### Scenario: AC8 product owner and server

- **WHEN** product owners may not change hosts, and a product owner opens a server, then an application
- **THEN** the server page shows no Edit and no Delete; the application page shows both and the edit is saved; a risk
  manager sees no edit buttons

### Requirement: API log page

The UI SHALL have an "API log" page and a navigation link to it for administrators and the RSSI (and for everyone
with sign-in off); other users SHALL NOT see the link, and opening the page SHALL lead them to the home page. The page
SHALL list the calls newest first (time in UTC, who and their roles, method and route with its parameters, result,
web UI or API, change set, duration), with filters for who, route, result ("Refused (401 or 403)" or one status) and a
range of days, kept in the URL, and buttons for newer and older pages.

#### Scenario: AC7 an admin reads the log

- **WHEN** an admin creates an item, a call without a token is refused, and the admin opens the API log, then shows
  only refused calls, then only their own calls
- **THEN** the page shows the creation with the admin, 201, Web UI and its change set; then only the refused call;
  then only the admin's calls; a product owner sees no link and lands on the list of items

### Requirement: Organizations tree

The UI SHALL have an "Organizations" page with the organizations as a tree view (WAI-ARIA tree): the roots open at
first; a branch opens and closes with a click or the arrow keys; Up, Down, Home and End move between the
organizations shown; Enter opens the organization; one organization is in the tab order. A choice SHALL show inactive
organizations too. Each row SHALL show the number of active teams and people.

#### Scenario: AC9 keyboard

- **WHEN** a risk manager opens Organizations, presses End, Right, Right and Enter
- **THEN** the last root child opens, the focus moves to its first sub-organization, and its page opens with its
  parents, teams and no write actions

### Requirement: Team and person pages

The UI SHALL have Teams and People pages (search by name, organization filter from a link, inactive on request,
paging), detail pages for an organization, a team and a person with their history, and forms to create and edit
them. The team page SHALL add a member found by name, as member or lead, change the role and remove a member. Write
actions and forms SHALL be shown to `admin` and `importer` only (and to everyone with sign-in off); typing the
address of a form without that right SHALL lead to the Organizations page. A 409 SHALL say whether someone else
changed the item or the name or account is taken.

#### Scenario: AC10 admin and product owner

- **WHEN** an admin creates a sub-organization, a team in it and a person with a manager, adds the person to the team
  as lead, then deactivates the person; and a product owner opens a person and a team
- **THEN** the admin sees each new page, the member as lead, "Added to a team" in the history by the admin, and the
  person again with "Show inactive"; the product owner sees no Edit, no buttons and no member form

### Requirement: Owner organization on CI screens

The CI form SHALL offer the active organizations, indented as a tree, to choose the owner; when creating, a first
choice "The default organization" SHALL leave the default to the API; when editing, the current owner SHALL be
chosen and SHALL be sent only when it changed. The CI page SHALL show the organization as a link to its page. The
list SHALL have an Organization column and filter (with "Include sub-organizations", on by default) when more than
one active organization exists; the filter SHALL be kept in the address. A filter set in the address SHALL always be
shown, even with one organization or for an organization that is not in the list (inactive or unknown).

#### Scenario: AC8 create and filter

- **WHEN** a user creates an item in Demo Health, then filters the list by Demo Finance, then by Demo IT with and
  without its sub-organizations
- **THEN** the item page links to Demo Health; the Finance list shows its items only, with the organization column;
  Demo IT with sub-organizations shows the shared infrastructure, and without them says no items match

### Requirement: Access by organization

An "Access" page SHALL list the grants (who, kind, organization, level), the overseers with the organizations they
oversee, whether the check is on, and the recent changes. Administrators SHALL give access to a person, a team or a
machine client, change a level, remove a grant and turn the check on or off; others SHALL read only. A change of
level and a removal SHALL each ask for a confirmation in a form of its own, with its own reason and ticket; when a
change of level is cancelled or refused, the page SHALL show the stored level again. The person page
SHALL say "Overseer of" with the organizations the person oversees.

#### Scenario: AC7 admin page

- **WHEN** an administrator opens the Access page, chooses Overseer for Una on Demo Finance and confirms it with a
  reason
- **THEN** the overseers list Otto with "Demo Commerce, Demo Finance" and then Una; the recent changes show
  "Write → Overseer" with the reason; the change set is from `ada`, origin `ui`

### Requirement: CI screens follow the write scope

With sign-in on and the check on, the CI form SHALL offer only the organizations the user may write, chosen at first
when the user has one write grant, and SHALL ask "Choose an organization." otherwise. The CI page SHALL hide Edit,
Delete and the relationship actions on items of organizations the user may not write, and the edit form SHALL lead
back to the item page. The list SHALL hide "New configuration item" and the CSV import from users who write nowhere.
When the scope cannot be read, the screens SHALL show the actions and let the API decide.

#### Scenario: AC7 unit user and overseer

- **WHEN** a unit user of Demo Finance opens an item of Demo Commerce and one of Demo Finance, and creates an item;
  an overseer of both creates an item without choosing, then chooses Demo Commerce
- **THEN** only the Finance item has Edit; the form offers Demo Finance only, chosen; the overseer is asked to choose,
  then the item belongs to Demo Commerce

### Requirement: Reading by organization in the web UI

The Access page SHALL show whether reading by organization is on, and SHALL let an administrator turn it on (only
while the check of changes is on) or off. The history of access SHALL name these changes. With it on, a unit user
SHALL not see the items of other units in the list, in the search or by a direct link (the item is "not found").

#### Scenario: AC9 a unit user

- **WHEN** a product owner of Demo Finance opens the list, searches for an item of Demo Commerce, and opens its link
- **THEN** the list shows the items of Demo Finance and of the shared infrastructure only, the search finds nothing,
  and the detail says "This configuration item was not found."

### Requirement: Contacts and criticality on screen

The item page SHALL show the criticality as plain text, the effective criticality and the item it comes from when it
comes from another item, "Items of other organizations are not counted (N)" when N impacted items are hidden from
the user, and a Contacts section: each person or team with their role, linked to their page. A user who
may change the item SHALL add a person or a team found by name, with a role, and remove a contact after a
confirmation. Contact changes SHALL be in the history of the item. The form SHALL have a criticality field; the list
SHALL filter on criticality and show it. The person and team pages SHALL list their owned items.

#### Scenario: AC7 add a contact

- **WHEN** an importer opens an application, adds a person as technical owner, and removes it
- **THEN** the Contacts section lists the person with the role, then no longer lists it

#### Scenario: AC8 owned items

- **WHEN** a user opens the page of a team that supports two servers
- **THEN** the "Owned items" section lists the two servers with the role

### Requirement: Locations page and location of an item

The main navigation SHALL have a Locations entry. The Locations page SHALL show the places as a tree view (WAI-ARIA
tree, keyboard included), each with its class and its number of items, linked to its page. The item page SHALL show
the location path of the item ("Site > Building > Room"), each place linked to its page, and update it after a
relationship is added or removed.

#### Scenario: AC6 tree

- **WHEN** a user opens Locations and opens a building with the keyboard
- **THEN** the places in it are shown with their class, and a room shows its number of items

#### Scenario: AC7 location of an item

- **WHEN** a user opens a server located in a room, then links a new VM to that room
- **THEN** the server page shows the full path with links, and the VM page shows its path after the link is added

### Requirement: Data model page

The main navigation SHALL have a Data model entry. The page SHALL show the
class tree, the chosen class with its own and inherited attributes and the
relationship rules that concern it, the relationship types and the recent
changes. Administrators SHALL add and change classes, attributes, rules and
relationship types there; other roles SHALL only read.

#### Scenario: AC6 an administrator adds a class

- **WHEN** an administrator adds a class with a web address attribute on
  the Data model page, then creates an item of it
- **THEN** the item form shows the attribute with its help text, refuses
  `javascript:alert(1)`, and the item page shows the address as a link

### Requirement: Markdown shown safely

A Markdown attribute SHALL be shown as Markdown without any HTML of its own:
tags are shown as text, and only http, https and mailto links are links.

#### Scenario: AC7 no script

- **WHEN** an item has a Markdown value with an image that runs a script
  and a `javascript:` link
- **THEN** the page shows both as text, and no script runs

### Requirement: Lists page

The main navigation SHALL have a Lists entry. The page SHALL show each list
with its values and the attributes that use it. Administrators SHALL add
lists and values, change labels and order, and make a value inactive;
other roles SHALL only read.

#### Scenario: AC6 an administrator adds a value

- **WHEN** an administrator adds a value to the OS families and then makes
  it inactive
- **THEN** the list shows it, then shows it as inactive

### Requirement: Product models page and model pickers

The main navigation SHALL have a Product models entry. The page SHALL list
the models with their end of support and a link to the items that use
each; administrators and importers SHALL create and change models. The
item form SHALL offer the models whose kind the class allows.

#### Scenario: AC7 a new model on a new server

- **WHEN** a user creates a model, gives it to a new server and follows the
  link of the model to its items
- **THEN** the server page shows the model and its end of support, and the
  list shows the server with the model filter visible

### Requirement: End of support shown as plain text

The item page and the list SHALL show the end of support as plain text
with its date. Only an end of support that has passed SHALL use the error
colour.

#### Scenario: AC8 ended and ending soon

- **WHEN** a user opens an item whose support has ended and one whose
  support ends soon
- **THEN** the first is shown in the error colour and the second as plain
  text

### Requirement: Impact and dependencies on the item page

The impact part of the item page SHALL open on two questions, kept in the
address: "What breaks if this stops?" (`?view=impact`, also without a view)
and "What does this need?" (`?view=dependencies`). The answer SHALL be a
list by class, the business services first, each class with its count and a
table sortable by depth and by name, with criticality and owners. A sentence
SHALL give the numbers and the hidden items of other organizations. The
graph SHALL show only after "Show the graph".

#### Scenario: AC7 open an item from the impact graph

- **WHEN** a user opens a server, chooses "What breaks if this stops?",
  presses "Show the graph" and clicks a VM in the graph
- **THEN** the page of the VM opens

#### Scenario: AC8 dependencies list

- **WHEN** a user opens a business service and chooses "What does this
  need?"
- **THEN** the list shows its application first (depth 1) and the
  datacenter last

#### Scenario: AC8b the list first, the graph on demand

- **WHEN** a user opens the tab Relations of an item
- **THEN** the impact list shows, by class, the business services first,
  and no graph is drawn until the user presses "Show the graph"
- **AND** the numbers of the sentence and of the classes equal the items
  and the hidden count of the API

### Requirement: Print a CI page

The item page SHALL have a Print button that opens the browser's print
dialog. On paper the page SHALL show the facts, attributes, relationships,
contacts, the open view (list and the whole graph as SVG) and the history,
without the navigation, buttons and forms. A PDF file is the browser's
"Save as PDF".

#### Scenario: AC9 print layout

- **WHEN** the page of an application with the Impact view is printed
- **THEN** the headings, the impact list and the graph are shown and the
  header, buttons and forms are not

### Requirement: Identifiers on the item screens

The item page SHALL list the identifiers (kind, value, source). The item form SHALL let the user add, change and
remove identifiers (a kind and a value per row) and SHALL send them only when they changed. A value refused by a rule
SHALL show the message of the server.

#### Scenario: AC9 item form and page

- **WHEN** a user creates a server with a serial number, then creates a second server with the same number in lower
  case
- **THEN** the item page lists the identifier; the duplicates page pairs the two servers with "Same serial number"

### Requirement: Uniqueness rules and duplicates pages

A "Uniqueness rules" page SHALL list the rules (class, value, scope) and the latest changes; administrators SHALL add
a rule (class, value, scope) and remove one, each with a reason. A "Possible duplicates" page, in the main menu, SHALL
list the pairs with their reasons, filtered by class, a page at a time. Both pages SHALL load with the catalog pages,
not in a chunk of their own.

#### Scenario: AC10 rules page

- **WHEN** an administrator adds a rule on the serial number of servers while two servers share one, then after one
  changes, adds it again, and a user then creates a third server with that number
- **THEN** the first try shows the shared value and the items; the second adds the rule; the third server is refused
  with "Serial number "..." is already used by the item ..."

### Requirement: Attributes on the relationships of an item

The relationships of the item page SHALL show the attributes of each relationship on its line, with the labels and the
list values of its type (`Port: 443 · Protocol: HTTPS`). A user who may link the items SHALL change them with a form of
the fields of the type (the controls and checks of the item form), which sends only the changed values and the
version of the relationship; a change made by someone else in the meantime SHALL be said. The form that adds a
relationship SHALL show the fields of the attributes of the chosen type. The tooltip of a graph edge SHALL give the
attributes of its relationship. No new lazy chunk.

#### Scenario: AC7 item page

- **WHEN** a user opens an application instance that sends data to another one with HTTPS on port 443, changes the
  port to a text, then to 8443 with the protocol TCP, then adds a data flow to a database with TCP, 5432 and "both
  ways"
- **THEN** the line shows the values; the text is refused in the form with "Port must be a whole number."; after the
  save the line and the database have the new values and the history has `attrs.port: 443 → 8443`; the new
  relationship has its three values

### Requirement: Attributes of relationship types on the data model page

The relationship types of the data model page SHALL list their attributes (label, type, required). An administrator
SHALL add an attribute to a type and change one, with the attribute form of classes, without the type "Link to an
item" and without a value to fill.

#### Scenario: AC8 data model page

- **WHEN** an administrator adds a yes-or-no attribute `encrypted` to "sends data to"
- **THEN** the type lists it, the database has it, and the recent changes show "Relationship attribute added:
  data_flow.encrypted"

### Requirement: Members on the page of a group

The page of a CI group SHALL have a "Members" section: the number of members, and a table with a row per class (the
largest class first) with its count and links to its members sorted by name. It SHALL follow the relationships of the
page after a change. An empty group SHALL say that it has no members yet.

#### Scenario: AC6 members

- **WHEN** a user opens a group with two VMs, follows a VM, then puts a third VM in the group from its page
- **THEN** the group shows "2 members" and one row "Virtual machine"; the VM shows the group under "is in group"; the
  group then shows "3 members" with the third VM

### Requirement: Addresses on the page of a subnet

The page of a subnet SHALL have an "Addresses" section: how many addresses are recorded, out of the size of the
network when it is known, and a table of the addresses by address with their name, DNS name, the item they are
assigned to (a link), their allocation and lifecycle. It SHALL be read again after a relationship of the subnet is
added or removed. Other items SHALL NOT show it.

#### Scenario: AC8 addresses

- **WHEN** a user opens a subnet with two addresses, follows the item of one, then links an address outside the
  network and one inside it from their pages
- **THEN** the page says "2 of 256 addresses recorded" with the addresses in numeric order; the item page lists the
  address; the outside address is refused with a message that names it and the network; the subnet then shows 3
  addresses in order

### Requirement: Units on the page of a rack

The page of a rack SHALL have a "Units" section: how many units are taken out of the height, and a table of the units
from the top, each with the item that takes it (a link over the units it takes) or an empty mark, and the items in the
rack with no position. It SHALL follow the relationships of the page after a change. Without a height, it SHALL say
that the height is not recorded.

#### Scenario: AC5 units

- **WHEN** a user opens a 12-unit rack with a server in units 3-4 and a PDU with no position, follows the server, then
  places a switch in unit 4 and then in unit 7 from its page
- **THEN** the rack shows "2 of 12 units taken", 12 rows from 12 down, the server over 2 units and the PDU below; the
  server shows its location path; unit 4 is refused with the name of the server; the rack then shows the switch in
  unit 7 and "3 of 12 units taken"

### Requirement: Retired items in the list

The list of items SHALL leave retired and disposed items out, and a "Show retired items" box SHALL show them, kept in
the URL (`retired=show`).

#### Scenario: AC7 show retired

- **WHEN** a user searches items, one of them retired, then checks "Show retired items" and opens the retired one
- **THEN** it is first hidden, then listed, and its page shows "Retired"

### Requirement: Retired items in the relationship picker

The picker of "Add a relationship" SHALL leave retired and disposed items out, and a "Show retired items" box SHALL
offer them with their lifecycle state, so that a link to a retired item stays possible.

#### Scenario: AC7b pick a retired item

- **WHEN** a user chooses a relationship type, then checks "Show retired items" and picks a retired item
- **THEN** the retired item is first not offered, then offered as "Retired", and the relationship is added

### Requirement: Deleted items page and restore

A "Deleted items" page SHALL list the deleted items with class, organization, date, who and why, linked from the list
for users who may delete. The page of a deleted item SHALL offer "Restore" with a confirmation to those who may delete
items of its class in its organization, then say "The item is restored." and list the relationships the rules refused.
The history SHALL say "Restored".

#### Scenario: AC8 restore

- **WHEN** a user deletes an item with a reason, finds it on the "Deleted items" page and restores it
- **THEN** the row shows the reason, the item page says it is restored and offers Delete again

### Requirement: Lifecycle choices follow the rules

The item form SHALL offer, for an existing item, its current state and the states the rules of its class allow from
it; all states when there are no rules.

#### Scenario: AC9 form

- **WHEN** a class allows Active to Maintenance and to Retired, and a user edits an active item of it
- **THEN** the lifecycle choices are Active, Maintenance and Retired

### Requirement: Lifecycle rules on the data model page

The data model page SHALL show, for the selected class, its lifecycle rules or the class it follows, or that every
change is allowed; an administrator SHALL be able to set them with one box per change and remove them.

#### Scenario: AC10 data model

- **WHEN** an administrator sets rules on a class, then removes them
- **THEN** the page shows the rules and "The lifecycle rules are saved.", the history names the transitions added, and
  after the removal no rule is left

### Requirement: Sources page

A "Sources" page SHALL list the sources with their kind, owner organization, on or off and last run; a failed last run
SHALL be marked. Administrators SHALL see "Add a source".

#### Scenario: AC7 list

- **WHEN** a user opens "Sources" from the navigation
- **THEN** the sources are listed, the source of edits by hand among them

### Requirement: Source page

The page of a source SHALL show its settings (the connection settings to administrators only), its latest runs with
state, times, records by type and the message of a failed run, and to administrators its history.

#### Scenario: AC8 runs

- **WHEN** a client sends a complete run and a run with wrong counts
- **THEN** the page shows the first as "Received" with its counts and the second as "Failed" with the counts

### Requirement: Add and change a source

Administrators SHALL add a source with a form (code, kind, name, connector, owner organization, client subject, roles,
on, priority, missing policy, secret name and settings) and change it; only the fields changed SHALL be sent, with the
version read.

#### Scenario: AC9 add and turn off

- **WHEN** an administrator adds a connector source, then turns it off
- **THEN** its page shows it, its history has both changes, the list says "Off", and the source opens no more runs

### Requirement: Mapping page

The page of a source SHALL link to "Mapping and owner rules". Administrators SHALL edit the mapping rows and the owner
rules there, each saved with the change fields; a wrong row SHALL be named before anything is sent. Other users SHALL
read them.

#### Scenario: An administrator maps a record type

- **WHEN** an administrator adds a `name` row that creates items and an identifier row, and saves
- **THEN** the page says the mapping is saved, and after a reload shows the rows in order

### Requirement: Identification rules page

An "Identification rules" page SHALL list the rules by class with their order, kinds and scope in words.
Administrators SHALL change the rules of one class.

#### Scenario: An administrator adds a rule

- **WHEN** an administrator picks a class, adds a rule "name" and saves
- **THEN** the page says the rules are saved, and the list shows the class with "Class and name"

### Requirement: Records to review page

A "Records to review" page SHALL list the records that wait for a person, with why and the items found. A person SHALL
link a record to a picked item, make it a new item, or ignore it.

#### Scenario: A person links a record

- **WHEN** a record matches two items and a person picks one and presses "Link"
- **THEN** the row shows the decision and who made it

### Requirement: Which source wins page

A "Which source wins" page, linked from the Sources page and loaded on first use, SHALL list the priority of each
source and the rules by class, field and source. Administrators SHALL add, change and remove rules and save them with
the change fields; a wrong rule SHALL be named before anything is sent. Other users SHALL read them.

#### Scenario: An administrator puts a source before edits by hand

- **WHEN** an administrator adds a rule "Edits by hand 200 for the attribute cpu_count of virtual machines" and a rule
  "vCenter 150 for every field of every item", and saves
- **THEN** the page says the rules are saved and lists them; an edit of the CPU count of an item vCenter claims is
  then refused with a message that names vCenter

### Requirement: Approve and cancel runs

The runs of a source on the Sources page SHALL show why a run waits and how many batches are applied. A person who
may manage the runs of the source SHALL see an Approve button on a planned run (only an administrator for the first
run of a source) and a Cancel button, with a confirmation, on a run that is not ended. The page SHALL stay loaded on
first use.

#### Scenario: An administrator approves the first run

- **WHEN** an administrator opens the runs of a new source and presses "Approve" on its first run
- **THEN** the page says the run is approved and the run shows its new state

#### Scenario: A person cancels a run that waits for review

- **WHEN** a person presses "Cancel" on a run that waits for review and confirms
- **THEN** the run shows the state `cancelled`

### Requirement: Sources section of the item page

The item page SHALL have a "Sources" section that shows, for each field, the value, the source that gives it (or who
set it by hand), since when and the run. The claims that lost, with why they lost, SHALL be shown on demand. A user
who may change the item SHALL see Unlock on a field set by hand; after a confirmation, the field takes the value of the
next source and the page shows it. The section SHALL list the records of the sources linked to the item, with the raw
record on demand when the user may see it. The section SHALL be loaded on first use and SHALL not make the first
download grow beyond its budget.

#### Scenario: A field shows its source and the claims that lost

- **WHEN** an administrator opens an item whose CPU count is set by hand and claimed by a source
- **THEN** the section shows "Set by hand by olga" for the field, and on demand the claim of the source, its value and
  "priority 100 against 0"

#### Scenario: Unlock gives the value of the source

- **WHEN** the administrator presses Unlock on that field and confirms
- **THEN** the item shows the value of the source, and the field comes from the source

#### Scenario: A reader sees no Unlock and no raw record

- **WHEN** a user whose roles only read opens the item
- **THEN** the section shows the sources and the records, without Unlock and without raw record

### Requirement: Set by hand marks in the edit form

The edit form SHALL mark each field set by hand that a source also claims, say who set it and when, and name the
value the next source gives. A field that only people set SHALL get no mark, so the form stays quiet.
A user who may change the item SHALL see Unlock there; the field then takes the new value, and the other changes of
the form stay as typed.

#### Scenario: The form marks a field set by hand

- **WHEN** an administrator edits an item whose CPU count is set by hand and claimed by a source
- **THEN** the field shows "Set by hand by olga on" with the date, and "vCenter gives 16"

### Requirement: Missing records and safety stop on the source form

The source form SHALL let a person set the missing policy, the grace in runs, the hours before a record is stale and
the limits of the safety stop (missing, creates and updates in %, and the records of a full run against the last
one). A value that is not a whole number in range SHALL show an error next to its field and nothing SHALL be saved.
The source page SHALL show the limits in words, and when a source has had no successful run for a while.

#### Scenario: A person changes the limits of a source

- **WHEN** a person sets "Missing records above (%)" to 20 and saves
- **THEN** the source page says that a run waits with "more than 20% missing"

### Requirement: A held run shows its plan

On the Sources page, a source with a run that waits for a person SHALL offer to show the plan of that run, loaded
only when asked: its records, its counts (create, update, missing, retire, delete) and why it waits, with Approve and
Cancel for a person who may manage the runs of the source.

#### Scenario: A person approves a held run

- **WHEN** a run with 1 of 9 records missing waits for a limit of 10%, and a person opens its plan and presses Approve
- **THEN** the page says the run is approved, the run is applied, and the item page of the missing record says "Not
  seen by" the source "since" a date

### Requirement: Import a CSV file with a column mapping

The page "Import a CSV file with a column mapping" SHALL let a person choose a file source (the import by hand by
default), send a file, see each column with its first values and the proposed field, change the fields or choose a
class for every row, check the file, read what the import changes (errors first), and import it all or nothing
(default) or in batches. A plan with errors SHALL not offer to import. The run SHALL be in the address, so the page can
be opened again. The old import page SHALL link to it.

#### Scenario: A person maps and imports a file

- **WHEN** a person sends a file with the columns `Host` and `CPUs`, maps them to `name` and `cpu_count`, chooses the
  class, checks the file and presses "Import 2 rows"
- **THEN** the page says "Imported" and links to the new items

#### Scenario: A file with a bad row

- **WHEN** the plan of a file has an error
- **THEN** the row with the error is listed first with its message, and the import button is disabled

### Requirement: The Sync runs page

The page "Sync runs" (`/sync-runs`, loaded on first use, linked from the Sources page) SHALL list the runs the user may
read, newest first, with their source, start time, state, records, result and why a run waits; it SHALL filter by
source and state through the address, and list the sources with no recent successful run. The page of one run
(`/sync-runs/:id`) SHALL show its facts, Approve and Cancel for those who may manage it (only an administrator
approves the first run of a source; the run of a file links to its import page), its records with their action,
item and messages, the records with an error alone on request, and the change sets it wrote with links to the items
that each changed.

#### Scenario: AC8 a person approves a held run with an error

- **WHEN** a person filters the runs by source and "Waiting for approval", opens the run, shows the records with an
  error, and approves it, and the worker applies it
- **THEN** the run page says what it created, and its change set links to the created item, whose page shows its
  history

### Requirement: Licences on the software screens

The Software section of the item page and the Software page SHALL show a
"Licences" column when a row names a licence. The page of a package SHALL
say its licences, or that no SBOM gives one. The Software page SHALL have a
licence filter that offers the licences seen.

#### Scenario: filter by licence

- **WHEN** a user writes `MIT` in the licence filter
- **THEN** only the packages whose components name MIT stay, and the page
  says which licence it filters on

### Requirement: Clear texts in the Fixes section

When the feeds give fixed versions for the vulnerabilities of a package but
no upgrade is recommended, the Fixes section SHALL say that each known fixed
version brings another known vulnerability or is still affected, so none
is recommended. When open vulnerabilities come only from packages listed
without a version, it SHALL NOT say that no package has an open
vulnerability: it SHALL say that they come from packages without a version
and that no upgrade can be computed.

#### Scenario: open vulnerabilities from packages without a version

- **WHEN** an item has 1 open vulnerability, from a package listed without a
  version
- **THEN** the Fixes section says "This item has 1 vulnerability open, but
  none comes from a package with a known version"

### Requirement: Components on the application page

The page of an application SHALL have a "Components" section, loaded on
first use, that lists each component with its kind, language and build
tool, its keys in the delivery tools and its instances (linked to their
pages, with their environment), and the instances of the application that
are linked to no component. With no component, it SHALL say so in plain
words and offer "New component" to a person who may create one.

#### Scenario: make a component and see it

- **WHEN** a person opens "New component" from an application, creates
  the component, adds it to the application and links an instance to it
- **THEN** the Components section of the application shows the component,
  its kind and its instance with its environment

#### Scenario: gaps

- **WHEN** an instance of the application is linked to no component
- **THEN** the section lists it under the instances not linked to one of
  its components

### Requirement: Linked records of an item

The pages of applications, components, application instances and
workloads SHALL have a "Linked records" section, loaded on first use, that
lists the linked records by source with their role, when they were last
seen (or that the source no longer sends them), how the link was made and
a link to open them in the tool. A person who may change the item SHALL
link records with "Link a source" (tool, search, records, role) and
unlink them, marking a link wrong if needed. On an application the section
SHALL list the links of its components and instances, read only.

#### Scenario: link a repository

- **WHEN** a person opens "Link a source" on a component, picks the tool,
  searches, picks a record and links it
- **THEN** the section shows the record with the role guessed from its
  type and who linked it, and the application page shows it read only

### Requirement: Records to link

A page "Records to link", loaded on first use, SHALL list the records with
no item, by source, so that a person links one to an item they find, or
ignores it, and can list the ignored records to stop ignoring them.

#### Scenario: bulk work

- **WHEN** a person links one record to an item and ignores another
- **THEN** both leave the list, and the ignored one is in the ignored list

### Requirement: APIs on the item page

The page of a component, an API or an application SHALL have an "APIs"
section, loaded on first use. On a component it SHALL list the APIs it
provides and consumes (with the attributes of each consumer link), with a
form to add one and a "Remove" on each row for a person who may link. On
an API it SHALL list the providers, the consumers with the attributes of
each link, and the other versions. On all three it SHALL draw the API map
on demand, with the graph drawing of the impact view; an optional
consumer SHALL be a dashed arrow.

#### Scenario: declare and remove a consumed API

- **WHEN** a person adds "consumes · API" with a criticality and a
  protocol on the page of a component, then removes it
- **THEN** the section lists the API with its attributes, then says that
  the component consumes no API

#### Scenario: the page of an API

- **WHEN** a person opens an API with a provider, a blocking and an
  optional consumer and another version, and shows the API map
- **THEN** the section lists them, the map draws the three components
  with one dashed arrow, and the impact of the API lists the blocking
  consumer, not the optional one

### Requirement: Search the item list everywhere

The search box of the item list SHALL offer "Search in: Name" (the default,
as before) and "Everywhere". With "Everywhere", the words SHALL be found in
the names, the attribute values and the identifiers. The choice SHALL stay
in the address of the page.

#### Scenario: AC5 Name or Everywhere

- **WHEN** a person types the engine of a database, or a part of a serial
  number, with "Everywhere"
- **THEN** the items that hold it are listed, the choice and the words stay
  after a reload, "Name" finds nothing for them, and more than 5 words show
  a plain message

### Requirement: Search screen

The UI SHALL have a page `/search`, loaded on first use and linked from the
main navigation. A person SHALL build a query of the filter engine with
controls only: a class, words to find, conditions on fields with a test and a
value that fit the field, groups that match all, any or none of their
conditions, linked items up to 3 levels deep, and contacts. The page SHALL
read the query back in one plain sentence, and SHALL show the result table
with columns to choose, sort by a click on a header, the total and pages.

#### Scenario: AC1 build the example of the design without JSON

- **WHEN** a person chooses the class Server, adds "Lifecycle is Active", a
  linked item "hosts" whose linked item "is contained in" has the Billing
  team as owner, and the columns name, organization, OS family and end of
  support, then sorts by name
- **THEN** the address holds the query of design section 2.1 (with the id
  of the team), the sentence reads it back, and only the matching server is
  listed

### Requirement: The search stays in the address

The query of the search screen SHALL be kept in the address of the page.
Opening that address SHALL fill the form and run the same search. A change of
the columns or of the sort SHALL keep the conditions being built.

#### Scenario: AC2 reload

- **WHEN** a person reloads the page of a search, or opens its address
- **THEN** the class, the conditions, the sentence, the columns, the sort and
  the results are the same

### Requirement: Errors where they are, and the read scope

Before a search runs, the page SHALL say which condition is not complete, and
SHALL show the errors of `POST /search/check` on the condition, the class,
the text or the columns they are about. The results SHALL hold only the items
the user may read.

#### Scenario: AC3 a user of one unit

- **WHEN** a user of one unit searches by class, by words, or by linked items
  that belong to another unit
- **THEN** only their items and the shared ones are listed, and a shared item
  does not match through items of another unit

#### Scenario: AC4 errors and the keyboard

- **WHEN** a condition has no field, or a value the field does not take, and
  a person uses only the keyboard
- **THEN** the message shows under that condition, the focus goes to it, a
  new condition gets the focus, a removed one gives it to "Add a condition",
  and Enter in the text box runs the search

#### Scenario: AC5 the first download

- **WHEN** the UI is built
- **THEN** the search page is a separate chunk and the first download stays
  at or under 450 kB

### Requirement: Export panel of the search screen

The search screen SHALL have an "Export" button that opens a small panel:
the format (CSV or Excel), the separator (CSV only: comma or semicolon),
the column names (codes, to import the file again, or labels) and
"Download". The browser SHALL save the file of the search that ran, with
the user's token and the file name the server gives. An error SHALL show
in words in the panel.

#### Scenario: AC7 download a search

- **WHEN** a person opens a search of servers, opens the Export panel,
  chooses CSV with semicolons, then Excel with labels, and clicks Download
- **THEN** the browser saves `cairn-server-<date>.csv` with the servers of
  the search in its order, then an Excel file with the labels, the panel
  says what was downloaded, and a refused export shows its reason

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
that search, so its code and the address of its export stay the same. Home SHALL show the starred
searches ("Starred searches"); the item list SHALL NOT show them under its
search box (its view picker lists the saved searches). The
new pages SHALL load on first use and the first download SHALL stay under
about 450 kB.

#### Scenario: AC8 save, star, find, export, rename and delete

- **WHEN** a person runs a search, saves it, opens it, downloads its file,
  stars it, opens Home, then renames and deletes the search
- **THEN** the file holds the items of the search in its order, "Starred
  searches" on Home links to it, the item list has no "My searches", the new name shows, and the search and its star
  are gone

#### Scenario: AC9 needs a fix

- **WHEN** a saved search names an attribute that is gone
- **THEN** the list says "Needs a fix" and its page says what is wrong

### Requirement: The page "Item at a date"

The page "Item at a date" (`/cis/{id}/at?at=...`) SHALL be loaded on first
use. It SHALL show, read only, the item as it was at that date: a line
such as "The item as it was on 1 June 2026 at
08:00:00 (GMT+02:00)", the fields, the version
(when, by whom, until when), the attributes, the identifiers and the
relationships (each related item opens at the same date), a field "Date and
time" with "Show", a link "See this item today", and what is not shown at a
date (contacts, software, vulnerabilities, impact, location, last seen; the
names of today). A date before the item, or a period when the user could
not see it, SHALL say "This item did not exist at that date, or you could
not see it then." The history section of the item page SHALL link each
line to the item at its date ("See the item at this date").

#### Scenario: AC6 from the history to the past and back

- **WHEN** a user opens the oldest line of the history of a renamed item,
  then the newest, then "See this item today"
- **THEN** the page shows the old name, then the new name with its
  identifiers and attributes, then the item page; a date before the item
  shows the message

### Requirement: The field "As of" of the search page

The search page SHALL have a field "As of" (date and time, empty means
now), kept in the address with the query. When the search has a date, a
line above the results SHALL say "The CMDB as it was on 1 June 2026 at
08:00:00 (GMT+02:00)" with a button "Back to today", the sentence that
reads the query back SHALL end with "as they were on ...", each item of
the results SHALL open the page "Item at a date" at that date, and "Last
seen" SHALL not be offered as a column. An error of the engine on `at`
SHALL show under the field.

#### Scenario: AC8 a search as of a date and back

- **WHEN** a user sets "As of" to a date when an item had its old name,
  searches, reloads the page, opens the item, comes back and presses
  "Back to today"
- **THEN** the list shows the old name with the line "The CMDB as it was
  on", the reload keeps it, the item opens at that date, and "Back to
  today" shows the new name with an empty field

#### Scenario: AC9 export as of a date

- **WHEN** the user exports such a search
- **THEN** the file holds the items of that date and carries the date in
  its name

### Requirement: Dashboards in the web UI

The page "Dashboards" SHALL list the dashboards of the user and those
shared with them, with the owner, who sees it, the number of widgets and
"Needs a fix". The page of a dashboard SHALL show its widgets in a grid of
two columns: a count as a number; groups as horizontal bars in one colour
with the number at the end of each bar (or a line for counts per month),
with the same numbers in a table; the first rows as a table; the data
quality errors per rule as bars; a link "See the items" to the search or
the saved search; and "Needs a fix" with the message for a widget that does
not run. Charts SHALL be plain SVG, with no new dependency. The pages SHALL
load on first use and the first download SHALL stay under about 450 kB.

#### Scenario: AC7 open the Overview

- **WHEN** a person opens "Dashboards" from the menu, then the Overview
- **THEN** the number of items, the bars by class with their numbers and
  their table match the estate, and "See the items" opens the search with
  the same total

#### Scenario: AC8 a widget to fix

- **WHEN** a dashboard has a widget whose attribute is gone
- **THEN** the list says "Needs a fix", the widget says what is wrong, and
  the other widgets show their numbers

### Requirement: The dashboard editor

The page "Edit" of a dashboard (also "New dashboard" and "Save a copy")
SHALL let the user give a name, a description and who sees it, and add,
change, move up or down and remove widgets (12 at most). A widget SHALL
have a title and a kind (a count, items per value of a field, the first
items, the data quality errors per rule); its items SHALL be those of a
saved search or of conditions built with the condition builder of the
search screen; groups SHALL take a field that groups, the number of groups,
and a line for a date. "Show the numbers" SHALL show the numbers of the
widgets before a save. A save that the server refuses SHALL show its words.
The list and a dashboard SHALL offer a star; the starred dashboards SHALL
show under "Starred dashboards" on Home, and the item list SHALL NOT show
them. The editor SHALL load on first
use and the first download SHALL stay under about 450 kB.

#### Scenario: AC6 make, change and delete a dashboard

- **WHEN** a person makes a dashboard with a count and the groups per
  organization, moves a widget up, shows the numbers, saves, stars it,
  removes a widget and deletes it
- **THEN** the numbers before and after the save match the estate, the
  order is kept, the dashboard shows under "Starred dashboards" on Home, and it is gone
  after the delete

#### Scenario: AC7 save a copy

- **WHEN** a person opens "Save a copy" on the Overview and saves
- **THEN** a private dashboard "Copy of Overview" with the same widgets
  opens

### Requirement: Delete items in bulk after a preview

For users who may delete items, the search page SHALL have a tick box on
each row, "Tick every item of this page", "Delete the ticked items (N)"
and "Delete all N results" (at most 2,000). They SHALL open the page
"Delete items", loaded on first use, in three steps: the items (also ids
pasted by the user), the preview (what the delete does; the items that
may not be deleted block "Continue"), and the delete with a required
reason and a button that names the count ("Delete 37 items"). When the
items changed since the preview, the page SHALL show the new preview and
say that nothing was deleted. Deleting one item from its page SHALL show
the same preview before the user confirms. The first download SHALL stay
under about 450 kB.

#### Scenario: AC7 tick, preview and delete

- **WHEN** a user ticks two results of a search, previews them and deletes
  them with a reason
- **THEN** the page shows the two items, then "2 items deleted.", and both
  are deleted in one change set with that reason

#### Scenario: AC8 the set changed

- **WHEN** another user deletes one of the items before the delete
- **THEN** the page says that nothing was deleted and shows the preview of
  the item that is left

#### Scenario: AC9 one item from its page

- **WHEN** a user asks to delete an item that is contained in an
  application
- **THEN** the confirmation shows the relationship and that one item
  depends on it, before the user confirms

### Requirement: Change items in bulk after a preview

For users who may change items, the search page SHALL have "Change the
ticked items (N)" and "Change all N results" (at most 2,000). They SHALL
open the page "Change items", loaded on first use, in three steps: the
items and the fields to change with their new values, the preview (the
items that change from what to what, the items refused with the reason,
which block "Continue", and the lock warning), and the change with a
required reason and a button that names the count ("Change 37 items").
When the items changed since the preview, the page SHALL show the new
preview and say that nothing was changed. The first download SHALL stay
under about 450 kB.

#### Scenario: AC8 tick, choose, preview and change

- **WHEN** a user ticks two results, chooses a new criticality, previews
  and changes them with a reason
- **THEN** the page shows the two items and the lock warning, then
  "2 items changed.", and both are changed in one change set with that
  reason

#### Scenario: AC9 a refused item

- **WHEN** a user changes every result of a search and the rules refuse
  the lifecycle change of one item
- **THEN** the preview names the item with the reason, and "Continue" is
  disabled

#### Scenario: AC10 the set changed

- **WHEN** another user deletes one of the items before the change
- **THEN** the page says that nothing was changed and shows the preview
  of the item that is left

### Requirement: The action "Copy"

The item page SHALL show "Copy" to a user who may create items of its
class, unless the item is deleted. It SHALL open the page "Copy"
(`/cis/{id}/copy`), loaded on first use, with: what is copied and what is
not, the name (the name of the item with " (copy)"), the organization, a
field for each required attribute of the item that a uniqueness rule
covers (empty, required), "Also copy" with the contacts (only for a user
who may change items of the class) and each relationship type the copy
can take (with their numbers, not checked), and the reason
(`Copy of <name>`). The
button "Copy" SHALL make the copy and open the edit form of the copy. A
refusal SHALL be shown in words, and the page SHALL stay.

#### Scenario: AC4 copy a virtual machine with its host

- **WHEN** a user opens a virtual machine that runs on a server, chooses
  "Copy", gives a new name, checks "runs on" and confirms
- **THEN** the edit form of the copy opens; the copy is planned, has the
  attributes of the virtual machine, runs on the same server, has no
  identifier, and its history says `Copy of <name>`

### Requirement: Templates in the UI

The page "Templates", loaded on first use, SHALL list the templates the
user may read with their class, who they are for and what needs a fix,
with "New item" (for those who may create items of the class) and "Edit"
(for those who may change it). The form of a template SHALL show the
values of a new item, all optional. The item page SHALL offer "Save as
template" to users who may create items of its class in its
organization; the form then starts from the values of the item that
describe a kind of item (lifecycle, criticality, models, and attributes of
types enum, lookup, bool, int, decimal and duration), and leaves names,
addresses, texts, dates and references empty. The form of a new
item SHALL offer "Start from a template" with the templates of the chosen
class, and SHALL accept `?template=<code>`; choosing one SHALL fill the
lifecycle, the criticality, the organization (when the user may write
it), the models and the attributes. The item SHALL be created by the
normal create. The first download SHALL stay under about 450 kB.

#### Scenario: AC6 save an item as a template, then use it

- **WHEN** a user saves a server as a template (its host name is not
  copied),
  then uses "New item" on the template
- **THEN** the form of a new server is filled from the template, and the
  item created has the values of the template

#### Scenario: AC7 templates of the chosen class

- **WHEN** a user chooses a class on the form of a new item
- **THEN** "Start from a template" lists the templates of that class
  only, and is not shown for a class without templates

### Requirement: The UI uses the tokens of the design system

The UI SHALL take its colours, sizes, spacing and fonts from
`ui/src/tokens.css`, the output of
`docs/design-system/handoff/build-tokens-css.py`, imported first by
`ui/src/styles.css`. The dark theme SHALL be set only by
`data-theme="dark"` on `<html>`. Until every page is moved, `<html>` SHALL
have `data-theme="light"`. The shared components in `ui/src/app/ui/`
SHALL hold no literal colour and no style over 4 kB, and
`ui/src/styles.css` SHALL stay under 32 kB.

#### Scenario: AC1 the committed tokens are the build output

- **WHEN** the build script runs on `docs/design-system/tokens.json`
- **THEN** its output equals `ui/src/tokens.css`, and it has no
  `prefers-color-scheme` block

#### Scenario: AC2 every page gets the new colours

- **WHEN** a person opens any page
- **THEN** the page uses the colours of the light theme of the design
  system, with the same texts, roles and links as before

### Requirement: Icons, one file each

The UI SHALL draw Lucide icons with `ui/src/app/ui/icon.ts`, from one file
per icon under `ui/src/app/ui/icons/`, hidden from screen readers. The
Lucide ISC notice SHALL be served with the UI.

#### Scenario: AC8 an icon in a button

- **WHEN** a button holds `<app-icon [icon]="x" />` and has an `aria-label`
- **THEN** the button shows the SVG in the text colour, and its name is the
  `aria-label` only

### Requirement: Display choices kept only on change

The UI SHALL keep theme, table density and closed navigation groups in
localStorage, and SHALL write them only when the person changes a value.

#### Scenario: AC7 nothing is stored by itself

- **WHEN** a person signs in and opens pages without changing a display
  choice
- **THEN** localStorage and sessionStorage stay empty

### Requirement: The app shell has a side navigation in groups and a top bar

The UI SHALL show, to a person who may see its pages, a side navigation
named "Main" with the links of `ui/src/app/nav-items.ts` in the groups
Inventory, Security, People, Reports, Sources and Administration, and a
top bar (`header`) with the button "Navigation", "Find an item", the
person's name and roles, and "Sign out". Every route that has no
parameter SHALL have a navigation link that stands for it, except the
sign-in pages and "Page not found". The shell SHALL write nothing to the
browser storage until the person closes or opens a group.

#### Scenario: AC1 each link opens its page

- **WHEN** an administrator clicks a link of the navigation
- **THEN** its page opens and the link has `aria-current="page"`; on a page
  under it (an item, a rule) the same link is current

#### Scenario: AC2 groups open and close

- **WHEN** a person closes a group and reloads the page
- **THEN** the group is still closed, and the group of the current page is
  open whatever they chose; before that, the browser storage is empty

#### Scenario: AC3 links by role

- **WHEN** a reader signs in
- **THEN** the navigation has no "Import" and no "API log"; a writer sees
  "Import"

#### Scenario: AC4 find an item

- **WHEN** a person types words in "Find an item" and presses Enter
- **THEN** the item list opens at `/?in=everywhere&q=<words>`

#### Scenario: AC5 keyboard order

- **WHEN** a person presses Tab from the top of the page
- **THEN** the focus goes to the skip link, the navigation, the top bar,
  then the page; the skip link moves the focus to the page

#### Scenario: AC6 narrow window

- **WHEN** the window is narrower than 1024 px
- **THEN** the navigation is hidden; the button "Navigation" opens it, and
  Escape closes it and puts the focus back on the button; Tab after its
  last link closes it too; a link closes it, opens its page and puts the
  focus on the page

#### Scenario: AC7 print

- **WHEN** a page is printed
- **THEN** the navigation and the top bar are not printed

### Requirement: The item list uses the page header and the data table of the design system

The item list SHALL show a page header (`header` inside `main`, not a
banner) with the `h1` "Configuration items" and the actions the person may
use, then the filters, then a line with the count and the row height, then
the table in a scroll region named "Configuration items", then the
navigation "Pages". The labels, texts, links and names of the list SHALL
stay the same. The first page of a list of 60 items SHALL have exactly 51
rows (the header row and 50 items).

#### Scenario: AC1 the header row stays in view

- **WHEN** a person scrolls the rows of the list, with the keyboard in the
  scroll region or by scrolling the page to its end
- **THEN** the header row of the table stays in view, under the top bar
- **AND** the rows scroll with the page: the region has no scroll bar of
  its own, and a row link reached with the keyboard is not hidden under
  the header row

#### Scenario: AC7 a table wider than the window

- **WHEN** the table is wider than its region (a narrow window)
- **THEN** the region scrolls both ways and fits in the window, the page
  has no sideways scroll, and the header row stays at the top of the
  region

#### Scenario: AC2 the row height is remembered

- **WHEN** a person opens the list
- **THEN** the rows are compact (32 px) and the browser storage is empty
- **WHEN** the person chooses "Comfortable" and reloads the page
- **THEN** the rows are 40 px high and "Comfortable" is still chosen

#### Scenario: AC3 usable at 1024 px

- **WHEN** the window is 1024 px wide
- **THEN** the page has no sideways scroll, the title, the actions, the
  filters and the row height are in view, a table wider than the window
  scrolls sideways in its region, and Next opens the next page at its
  first row

#### Scenario: AC4 nothing matches

- **WHEN** no item matches the search and the filters
- **THEN** the count says "No configuration items match.", and a link
  "Clear the search and the filters" opens the whole list

### Requirement: Shared components of the design system for pages

`ui/src/app/ui/` SHALL have a page header, a breadcrumb, a data table
(with a scroll region and sort headers), a table toolbar with the row
height, a pagination, an inline message, an empty state, a loading state,
a fact list and the status marks (pill, criticality, end of support,
organization tag, hidden item). Each SHALL keep the native element of the
page (and its role), have a style of at most 4 kB, and use only colours of
the tokens.

#### Scenario: AC5 loading shows only when it lasts

- **WHEN** a page shows its loading state
- **THEN** it has `role="status"` and stays hidden for the first 300 ms

#### Scenario: AC6 the status marks say it in words

- **WHEN** a criticality, an end of support or a hidden item is shown
- **THEN** the words say it ("Critical", "Ended (2026-01-31)", "Hidden
  item"); bars, colours and icons only repeat them

### Requirement: The item page uses the page header, two columns and a section navigation

The item page SHALL show a page header with the name of the item alone in
the `h1`, a meta line with the class, the organization and the
criticality, and the actions the person may use. Below it, the tabs of the
page. In the tab "All sections", a section navigation named "Sections"
SHALL link to each section of the page that shows a heading, and every
section SHALL be in the main column, in the same order as before, with the
same headings, and the history last. In the tabs Overview and All sections
the key facts (organization, location, criticality, effective criticality,
end of support, lifecycle, created, last update) SHALL be in a side column
named "Key facts".

#### Scenario: AC1 the side facts beside the main column, or above it

- **WHEN** the window is 1280 px wide
- **THEN** the side column (at most 320 px) is on the right of the main
  column, both start at the same height, and the page has no sideways
  scroll
- **WHEN** the window is 1000 px wide
- **THEN** the side column is above the main column

#### Scenario: AC2 a section link moves the focus to its heading

- **WHEN** a person clicks a link of the section navigation, or presses
  Enter on it
- **THEN** the heading of that section has the focus, it is not hidden
  under the top bar or the section navigation, and the section
  navigation stays in view under the top bar
- **AND** the links follow the order of the sections; a panel that shows
  its heading later gets its link then

#### Scenario: AC3 the printed page

- **WHEN** the item page is printed with its Print action
- **THEN** the page shows the tab "All sections", waits until every section
  has its data, and every section prints, in one column with the side
  facts first, under the line "Printed from Cairn on (date and time) by
  (name)"
- **WHEN** a person prints another tab with the browser (Ctrl+P)
- **THEN** the paper says "This is the tab (name). To print the whole item,
  use More > Print."
- **AND** the side navigation, the top bar, the tabs, the section
  navigation, the back link and the buttons do not print

#### Scenario: AC4 the item at a date

- **WHEN** a person opens an item at a date
- **THEN** the page has the same header, columns and section navigation,
  and a banner says the date of the version shown

### Requirement: Forms use the fields, sections and action bar of the design system

A form SHALL show each label above its field, in one column of at most
720 px. A field with a wrong value SHALL show what is wrong under it, and
its control SHALL have `aria-invalid="true"` and an `aria-describedby`
that names the error. The item form SHALL show the class first, then its
sections, and end with a bar that holds Create or Save, then Cancel. The
words of the labels SHALL not change.

#### Scenario: AC1 labels above the fields

- **WHEN** a person opens the form of a new item
- **THEN** each label is above its field and starts at the same left edge
- **AND** the form is at most 720 px wide

#### Scenario: AC2 an invalid field says what is wrong

- **WHEN** a person types "many" in a number attribute and presses Create
- **THEN** the message "Some fields need a fix before saving." shows, the
  field has `aria-invalid="true"`, and its `aria-describedby` names the
  error under it, with the class `field-error`
- **AND** the focus is on that field
- **AND** nothing is saved

#### Scenario: AC3 Save stays in view on a long form

- **WHEN** the form of a class with many attributes is longer than the
  window
- **THEN** the button Create (or Save) is in view at the top of the form
  and after scrolling
- **AND** a field that gets the focus is not hidden under the bar

### Requirement: The Administration pages use the design system

The pages Data model, Lists, Uniqueness rules, Rights, Access, Jobs and API
log SHALL each have one `h1`, in a page header inside the content (not a
second banner). They SHALL use the tables, messages and fields of the
design system, keep the words of their labels, buttons and messages, and
fit a window of 1280 px without scrolling sideways.

#### Scenario: AC1 one h1 in the page header (The Administration pages use the design system)

- **WHEN** a person opens one of these pages
- **THEN** the page has one `h1`, inside `header.c-page-header` in the
  content, and only one banner (the top bar)

#### Scenario: AC2 no sideways scroll at 1280 px

- **WHEN** a person opens one of these pages in a window 1280 px wide
- **THEN** nothing goes past the right edge of the window
- **AND** in a window 1024 px wide the page does not scroll sideways either:
  a wider table scrolls in its own named region
- **AND** the actions of a row (Run now, Delete the rule) are in view at
  1280 px

#### Scenario: AC3 a visible focus (The Administration pages use the design system)

- **WHEN** the keyboard reaches the first control of one of these pages
- **THEN** it shows the focus ring (2 px)

#### Scenario: AC4 the class tree beside the class

- **WHEN** a person opens the data model page at a class
- **THEN** the navigation "Classes" lists the classes, indented by level,
  with the current one marked (`aria-current="page"`), beside the class
- **AND** after adding a class the message "The class is added." shows

#### Scenario: AC5 the same words

- **WHEN** an administrator saves a value of a list, the rights, or gives
  access
- **THEN** the message says "The value is saved.", "The rights are
  saved." or "The access is given." as before

#### Scenario: AC6 the sticky Save bar never hides the focus

- **WHEN** an administrator moves through the rights with the keyboard
- **THEN** "Save the rights" stays in view at the bottom of the window
- **AND** the bar never covers the focused choice

### Requirement: The People and Inventory pages use the design system

Each page of organizations, teams, people, locations, software, product
models, end of support, possible duplicates, deleted items and templates
SHALL have one `h1`, inside its page header. At 1280 px, the page SHALL not
scroll sideways. The first control of the page SHALL show the focus ring
when the keyboard reaches it. The pages SHALL keep their names, roles and
texts.

#### Scenario: AC1 one h1 in the page header (The People and Inventory pages use the design system)

- **WHEN** a person opens one of these pages
- **THEN** the page has one `h1`, inside `header.c-page-header` in `main`

#### Scenario: AC2 no sideways scroll (The People and Inventory pages use the design system)

- **WHEN** the window is 1280 px wide
- **THEN** the page is not wider than the window

#### Scenario: AC3 the focus is visible

- **WHEN** a person presses Tab from the start of the content
- **THEN** the focus is on a control of the page, with a ring of at least
  2 px

#### Scenario: AC4 trees keep their keyboard and names

- **WHEN** a person opens Organizations or Locations
- **THEN** the tree is named "Organizations" or "Locations", one item is
  in the tab order, and the arrow keys move and open or close a branch
- **AND** a branch shows a chevron that turns when it is open

#### Scenario: AC5 an organization shows where it sits

- **WHEN** a person opens an organization under another one
- **THEN** the navigation "Belongs to" lists the organizations above it,
  as links, then this one
- **AND** the key facts are beside the sections Sub-organizations, Teams
  and History

### Requirement: The Reports pages use the design system

The pages Search, Saved searches, a saved search, Data quality, a data
quality rule and its editor, Dashboards, a dashboard and its editor,
Delete items, Change items and Copy an item SHALL each have one `h1`, in
a page header inside the content (not a second banner). They SHALL use
the tables, messages, fields and charts of the design system, keep the
words of their labels, buttons and messages, and fit a window of 1280 px
and of 1024 px without scrolling sideways.

#### Scenario: AC1 one h1 in the page header (The Reports pages use the design system)

- **WHEN** a person opens one of these pages
- **THEN** the page has one `h1`, inside `header.c-page-header` in the
  content, and only one banner (the top bar)

#### Scenario: AC2 no sideways scroll (The Reports pages use the design system)

- **WHEN** a person opens one of these pages in a window 1280 px or
  1024 px wide
- **THEN** nothing goes past the right edge of the window: a wide table
  scrolls in its own named region

#### Scenario: AC3 a visible focus (The Reports pages use the design system)

- **WHEN** the keyboard reaches the first control of one of these pages
- **THEN** it shows the focus ring (2 px)

#### Scenario: AC4 a search at a past date

- **WHEN** a person runs a search as of a past date
- **THEN** a banner under the page header says "The CMDB as it was on …"
  and has the button "Back to today"

#### Scenario: AC5 the steps of a bulk change

- **WHEN** a person opens Delete items or Change items
- **THEN** the three steps show on one line, each with its number, and
  the current one is marked `aria-current="step"`

#### Scenario: AC6 charts in the data colours

- **WHEN** a person opens a dashboard
- **THEN** the bars are drawn in the colour of the token `--data-1`, a
  count keeps the class `number`, and each widget is a region named by its
  title

### Requirement: The Security and Sources pages use the design system

The pages Vulnerabilities, the page of a vulnerability, Patches, the page
of an advisory, Feeds, Sources, the page and form of a source, the mapping
of a source, Identification rules, Which source wins, Sync runs, the page
of a run, Records to review, Records to link and the two imports SHALL each
have one `h1`, in a page header inside the content (not a second banner).
They SHALL use the tables, messages and fields of the design system, keep
the words of their labels, buttons and messages, and fit a window of
1280 px and of 1024 px without scrolling sideways.

#### Scenario: AC1 one h1 in the page header (The Security and Sources pages use the design system)

- **WHEN** a person opens one of these pages
- **THEN** the page has one `h1`, inside `header.c-page-header` in the
  content, and only one banner (the top bar)

#### Scenario: AC2 no sideways scroll (The Security and Sources pages use the design system)

- **WHEN** a person opens one of these pages in a window 1280 px or
  1024 px wide
- **THEN** nothing goes past the right edge of the window: a wider table
  scrolls in its own named region

#### Scenario: AC3 a visible focus (The Security and Sources pages use the design system)

- **WHEN** the keyboard reaches the first control of one of these pages
- **THEN** it shows the focus ring (2 px)

#### Scenario: AC4 the page of a vulnerability answers on one screen

- **WHEN** a person opens the page of a vulnerability that items match
- **THEN** the page header shows the pill "N items affected"
- **AND** the first screen shows why it ranks, the business services at
  risk with their criticality (word and meter), and the owners of the
  exposed items

#### Scenario: AC5 the page of a vulnerability on paper

- **WHEN** a person prints the page of a vulnerability
- **THEN** the paper shows the line "Printed from Cairn on …", the
  services at risk and the exposed items with their owner
- **AND** no button, check box, choice, back link or navigation
- **AND** the tables fit the width of the paper

#### Scenario: AC6 pills only where action is needed

- **WHEN** a sync run failed, a run waits after the safety stop, the last
  import of a feed failed or its data is out of date, or a vulnerability
  matches items
- **THEN** a pill says so ("Failed", "Safety stop", "Import failed",
  "Data out of date", "N items affected")
- **AND** no other state of these pages has a pill

#### Scenario: AC7 the steps of an import

- **WHEN** a person imports a CSV file, with or without a column mapping
- **THEN** a numbered line shows the steps, the current one marked with
  `aria-current="step"`
- **AND** the buttons keep their words: "Check the file", "Send the file",
  "Import N rows"

### Requirement: Confirmations open in a dialog that stops the page

A confirmation (delete, restore, remove, deactivate, change of access)
SHALL open in a modal dialog that holds the same form as before, with the
same title, fields and buttons. The focus SHALL go into the dialog and
stay in it. Escape SHALL cancel. A click on the backdrop SHALL do nothing.
When the dialog closes, the focus SHALL go back to the button that opened
it.

#### Scenario: AC1 the focus goes in and stays in

- **WHEN** a person presses Delete on the page of an item
- **THEN** a dialog named "Delete web-01?" (the name of the item) opens
  with the form `form.confirm`, and the focus is on its title
- **AND** Tab and Shift+Tab never move the focus out of the dialog

#### Scenario: AC2 Escape cancels

- **WHEN** the dialog is open and the person presses Escape
- **THEN** the dialog closes, nothing is deleted, and the focus is on the
  Delete button again

#### Scenario: AC3 a click on the backdrop does nothing

- **WHEN** the person has typed a reason and clicks beside the dialog
- **THEN** the dialog stays open with the reason, and the page does not
  take the click

### Requirement: Where a value comes from opens in a side panel

On the page of an item, each attribute that a source feeds (it has a claim
of a source that is not "by hand", also when it is set by hand over that
source) SHALL have a button named by the attribute: "Where does the value
of CPU count come from". An attribute that no source feeds SHALL have no
such button. The button SHALL open a side panel from the right, named by
the attribute, with the value on the item, every claim of the sources (the
shown one first) and what to do to change the value. Escape and the close
button SHALL close it, and the focus SHALL go back to the button.

#### Scenario: AC4 the side panel of an attribute

- **WHEN** a person presses "Where does the value of CPU count come from"
  on the page of an item whose CPU count a source gives
- **THEN** a panel named "CPU count" opens on the right edge of the window,
  says "On the item: 4" and names the source
- **AND** Escape closes it and the focus is back on the button

#### Scenario: AC4b no button where no source feeds the value

- **WHEN** an attribute of an item was only ever set by hand
- **THEN** it has no button "Where does the value of … come from"

### Requirement: A toast is not a status message

The region of the toasts SHALL be a polite live region without
`role="status"`, so a page keeps one `role="status"` message for a
finished action.

#### Scenario: AC5 the toast region

- **WHEN** a flow shows a toast
- **THEN** it is in a region with `aria-live="polite"` and no role

### Requirement: Find an item suggests items by name

"Find an item" in the top bar SHALL list items whose name matches the
words, from the item list API, as a combobox with a listbox. The focus
SHALL stay in the field. Enter with no chosen suggestion SHALL open the
item list searched everywhere. The suggestions SHALL not be in the first
download.

#### Scenario: AC1 a suggestion chosen with the keyboard

- **WHEN** a person types "demo-app-bill" in "Find an item", presses Down,
  then Enter
- **THEN** the field is a combobox with `aria-expanded="true"`, the first
  option is selected (`aria-activedescendant`), and Enter opens the page
  of that item

#### Scenario: AC2 Enter without a suggestion

- **WHEN** a person types "billing", presses Escape, then Enter
- **THEN** the list closes, and Enter opens `/?in=everywhere&q=billing`

### Requirement: The Display menu keeps the choices of the person

The top bar SHALL have a button "Display" that opens a panel with the theme
(Light, Dark, System), the row height (Compact rows, Comfortable rows) and
a switch for the "/" key. The theme SHALL set `data-theme` on `<html>`;
"System" SHALL follow the operating system. A printed page SHALL be light.
A choice SHALL be written to the browser storage only when the person
changes it.

#### Scenario: AC3 a theme applied and remembered only after a choice

- **WHEN** a person signs in, opens "Display" and chooses Dark
- **THEN** the browser storage was empty before the choice, `<html>` has
  `data-theme="dark"`, and it still has it after a reload
- **AND** while the page prints, `<html>` has `data-theme="light"`

#### Scenario: AC4 the "/" key

- **WHEN** the focus is on the page and the person presses "/"
- **THEN** nothing happens, until the person turns on "The / key goes to
  “Find an item”" in "Display"; then "/" puts the focus on "Find an item"
- **AND** in a text field, "/" is typed

### Requirement: The past-date control opens Search at a date

The top bar SHALL have a button "Past date" that opens a day field. Open
(or Enter) SHALL open Search with the items as they were at the end of
that day.

#### Scenario: AC5 Search at a past date

- **WHEN** a person presses "Past date", types 2026-01-31 and presses Open
- **THEN** Search opens with `"at":"2026-01-31"` in its address and the
  banner of a past date

### Requirement: The design system is complete

No page or style SHALL use the old variable names (`--ink`, `--muted`,
`--line`, `--link`, `--error`, `--soft`), and no page SHALL hold a literal
colour. `ui/src/styles.css` SHALL be under 24 kB.

#### Scenario: AC6 static checks

- **WHEN** `tests/test_ui_design_system_final.py` runs
- **THEN** it finds no use of the old names, no literal colour in
  `ui/src/app/`, and `styles.css` under 24 kB

### Requirement: The navigation follows the profile of the person

The UI SHALL derive profiles from the roles of the person who signed in
(`product-owner`, `operator`: Editor; `rssi`, `risk-manager`: Security;
`it-manager`: Reader; `importer`: Data care; `admin`: Administrator) and show in the side
navigation only the links of these profiles, in the groups and order of
the full navigation, among the links the person may see. With sign-in off,
or with no known role, the profile SHALL be "Everything": every link, as
before. A profile SHALL give no right and remove none. A switch "All
pages" at the bottom of the navigation SHALL show every link the person
may see; the browser storage SHALL keep it only once the person uses it.
The link of the page shown SHALL always be in the navigation.

#### Scenario: AC1 each role sees the links of its profile

- **WHEN** a person with one role signs in
- **THEN** the navigation has the links of the profile of that role and no
  other; the set-up pages are only in the navigation of an administrator;
  a person with two roles sees the links of both profiles

#### Scenario: AC2 "All pages"

- **WHEN** a person turns "All pages" on and reloads the page
- **THEN** the navigation has every link they may see and the switch is
  still on; before they used it, the browser storage is empty; off, the
  short navigation is back

#### Scenario: AC3 the page shown keeps its link

- **WHEN** a person opens a page outside their profile by its address
- **THEN** its link is in the navigation and marked current; every page
  still opens by its address

#### Scenario: AC4 open mode (The navigation follows the profile of the person)

- **WHEN** sign-in is off
- **THEN** the navigation has every link and no switch, and the browser
  storage stays empty

#### Scenario: AC5 keyboard and narrow window

- **WHEN** a person moves with Tab past the last link of the navigation
- **THEN** the switch "All pages" gets the focus, Space and Enter turn it
  on and off with the focus kept on it, and the next Tab goes to the top
  bar; in the overlay of a narrow window, Tab after the switch closes the
  overlay; the switch is at least 24 by 24 px

### Requirement: Set-up pages are in an Administration area

The UI SHALL give the set-up pages a second navigation, the Administration
area, opened from a link "Administration" at the bottom of the work
navigation, and an index page `/administration` that lists the set-up
pages in groups (Data model, Sources, Quality, Access, System), each with
one line on what it is for. The link SHALL show for the profiles
Administrator, Data care and "Everything", and with "All pages". The area
navigation SHALL have a link "Back to Cairn" to the item list. Every page
SHALL keep its address and title. In the area, the links SHALL be named
"Rights by role" and "Access by organization". The short work navigation
of an administrator SHALL have no set-up page. With sign-in off, the work
navigation SHALL be the full one of today, plus the link.

#### Scenario: AC1 an administrator opens the area

- **WHEN** an administrator follows the link "Administration"
- **THEN** the index page shows the groups and each link with its line,
  the area navigation has "Back to Cairn", the index and the pages, and
  the work navigation of the administrator has no set-up page

#### Scenario: AC2 each page opens from the area

- **WHEN** a person follows a link of the index page or of the area
  navigation
- **THEN** the page opens at its address with its title, the area
  navigation stays and marks its link current; "Back to Cairn" opens the
  item list with the work navigation

#### Scenario: AC3 who sees the area

- **WHEN** a person with the role `product-owner`, `rssi`, `risk-manager`
  or `it-manager` signs in
- **THEN** there is no link "Administration", and a set-up page opened by
  its address keeps the work navigation with its link; a person with the
  role `importer` sees the area without the Access group

#### Scenario: AC4 open mode (Set-up pages are in an Administration area)

- **WHEN** sign-in is off
- **THEN** the work navigation has every link of today and the link
  "Administration"; a set-up page opened from it keeps the work
  navigation; the area works as for an administrator

#### Scenario: AC5 keyboard

- **WHEN** a person moves with Tab past the last link of the work
  navigation
- **THEN** the link "Administration" gets the focus before the switch "All
  pages"; Enter on it, or on "Back to Cairn", puts the focus on the current
  link of the other navigation; in the area Tab goes from "Back to Cairn" to
  the index and the pages, and Enter follows them

### Requirement: The UI gives no surprises

While a person uses the UI, it SHALL NOT log a console error or throw an
uncaught script exception; the server SHALL NOT answer with a 5xx status;
every page SHALL have a non-empty title; the UI SHALL NOT show a broken
image or an internal object dump (`[object Object]`).

#### Scenario: AC1 a seeded walk of the demo estate

- **WHEN** a seeded, weighted random walk opens pages of the demo estate,
  follows same-origin links, searches and presses the visible buttons
- **THEN** none of these surprises is logged at any step, and the walk's
  recorded trace names the step where a surprise appears

#### Scenario: AC2 the same seed replays the same walk

- **WHEN** the walk runs twice over the read-only actions with the same seed
- **THEN** it performs the same actions in the same order

### Requirement: Home per profile

The UI SHALL have a page `/home`, loaded on first use, with the blocks of
the profile of the person: "My items" (for a person who signed in),
starred dashboards ("Overview" when none is starred), starred searches,
and data quality by organization, as the UX plan section 5.1 gives them per profile. Each
block SHALL be its own request, show its own error, and say the next step
when it is empty. A person with a role who signs in on the start page
SHALL land on Home; a sign-in that started on another page SHALL go back
to it. With sign-in off, the item list SHALL stay the start page. A person
who signed in SHALL have a link "Home" at the top of the work navigation.

#### Scenario: AC1 each role lands on Home

- **WHEN** a person with a role signs in on the start page
- **THEN** Home opens with the blocks of their profile, and the link
  "Home" is the first link of the navigation and the current one

#### Scenario: AC2 open mode keeps the item list

- **WHEN** a person opens the UI with sign-in off
- **THEN** the item list opens, and there is no link "Home"

#### Scenario: AC3 empty blocks say the next step

- **WHEN** a person has starred no dashboard and no search, or their
  sign-in is linked to no person
- **THEN** each block says so with one link to the page where they can
  act, and "My items" says why it finds nothing

#### Scenario: AC5 "My items"

- **WHEN** a person whose sign-in is linked to a person of Cairn opens Home
- **THEN** the block "My items" asks `GET /me/person` (Home only, so the
  sign-in never waits on it), then runs the search where they or one of their
  teams is owner, business owner, technical owner or support team, lists
  the first items with their number, and links to the search screen with
  that query; with sign-in off there is no such block

#### Scenario: AC4 keyboard

- **WHEN** a person uses only the keyboard
- **THEN** "Home" comes right after the brand link, and every link of the
  blocks opens its page with Enter

### Requirement: Home for the Security profile

Home SHALL show to a person with the role `rssi` or `risk-manager`,
before the other blocks: the line of the feeds, the counts of the
Vulnerabilities page as tiles, the business services at risk, and the
open exposures over time, and a "Print" button. It SHALL use existing
APIs only. Each block SHALL be its own request, show its own error, and
say the next step when it is empty. Other profiles SHALL not show them.

#### Scenario: AC1 the numbers equal the Vulnerabilities page

- **WHEN** the person opens a tile
- **THEN** the Vulnerabilities page opens with the filter of the tile,
  and shows the same number

#### Scenario: AC2 a late feed shows the banner

- **WHEN** a feed that is on is late (no successful import for 48 hours)
  or its last import failed
- **THEN** a warning Banner names the feed and why, with a link to the
  Feeds page; when every feed is fresh only the line of the dates shows

#### Scenario: AC3 business services at risk

- **WHEN** the most urgent vulnerabilities reach business services
- **THEN** a table with a caption lists each service once, the most
  critical first, with its criticality in words and its most urgent
  vulnerability, each a link

#### Scenario: AC4 print

- **WHEN** the person prints Home
- **THEN** the tiles, the services and the line of the feeds print,
  with the line of who printed it and when, without the controls, the
  navigation or the top bar

#### Scenario: AC5 empty states

- **WHEN** no vulnerability is open, no service is at risk, or no feed
  is on
- **THEN** the block says so with one link to the page where to look

### Requirement: Home for the Editor profile

Home SHALL show to a person with the role `product-owner`, before the
other blocks: "Needs your action" (number tiles of their items, then a
table of the items that need an action, with why, criticality and since)
and "Recent changes to your items" (a table of the newest changes). Each
block SHALL be its own request, show its own error, and say the next
step when it is empty. Other profiles, and sign-in off, SHALL not show
them. The tables SHALL have a caption, column headers and the item as
the row header.

#### Scenario: AC1 the owner sees only their own items

- **WHEN** an owner opens Home
- **THEN** the tiles and the table count and list their items only; the
  items of another person never show

#### Scenario: AC2 the tiles open the search

- **WHEN** the owner opens the tile "Your items" or "Past end of
  support"
- **THEN** the search opens with the same items

#### Scenario: AC3 recent changes open the history

- **WHEN** the owner opens an item of "Recent changes to your items"
- **THEN** the item page opens on its history

#### Scenario: AC4 empty states

- **WHEN** the sign-in is no person of Cairn, the person has no item,
  nothing needs an action, or no change is there
- **THEN** the block says so and gives the next step

### Requirement: Find an item suggests in groups

"Find an item" SHALL list its suggestions in groups: items, vulnerabilities,
people and teams, pages and actions, as a combobox with a grouped listbox
named "Suggestions" whose groups are labelled. The focus SHALL stay in the
field. A polite live region SHALL say the count of each kind found. The
code SHALL not be in the first download.

#### Scenario: AC1 the keyboard alone opens a team

- **WHEN** a person presses Ctrl+K, types "Demo Portal", presses Down
  until "Demo Portal team" of the group "People and teams" is chosen, then
  Enter
- **THEN** the page of that team opens, and the field is empty

#### Scenario: AC2 an exact match opens on Enter

- **WHEN** a person types the whole name of one page, item, team or CVE id,
  and no other suggestion has that name
- **THEN** the live region says "Enter opens" and the name, and Enter opens it
- **AND** with two exact matches, Enter opens the item list searched
  everywhere

### Requirement: Pages and actions follow the rights

The pages suggested SHALL be those the person may open (the check of the
route), the pages of the profile first. The actions SHALL be those the
person may do.

#### Scenario: AC3 a reader and a writer

- **WHEN** a product-owner types "new"
- **THEN** the group "Actions" has "New item", not "New team"
- **AND** for a risk-manager it has "New dashboard", not "New item", and
  "rights" offers the page "Rights", outside her profile
- **AND** "API log" is offered to an rssi, not to a product-owner

### Requirement: A CVE id opens the CVE page

A CVE id typed in "Find an item" SHALL open the page of that CVE on Enter,
in any case of letters, with or without waiting for the suggestions.

#### Scenario: AC4 a CVE id

- **WHEN** a person types "cve-2099-7101" in "Find an item" and presses
  Enter, with or without waiting for the suggestions
- **THEN** `/vulnerabilities/CVE-2099-7101` opens, with the id as heading

### Requirement: Ctrl+K goes to Find an item

Ctrl+K and Cmd+K SHALL put the focus on "Find an item" from anywhere on the
page, except Ctrl+K in a text field on a Mac, which stays with the field.

#### Scenario: AC5 Ctrl+K and Cmd+K

- **WHEN** the focus is on the page or in a field, and the person presses
  Ctrl+K or Cmd+K
- **THEN** the focus is on "Find an item" (`aria-keyshortcuts="Control+K
  Meta+K"`); "k" alone is typed
- **AND** on a Mac, Ctrl+K in a text field stays with the field (it
  deletes to the end of the line there); Cmd+K still goes to "Find an item"

### Requirement: Views of the item list

The item list SHALL have a view picker: "All items", "My items" (with
sign-in on), "Changed this week", then the saved searches the person
starred and those shared with them, then "All saved searches…". The view
SHALL be in the address (`view`). The filters of the list SHALL narrow the
view. The code of the picker and of the views SHALL not be in the first
download.

#### Scenario: AC1 views change the address

- **WHEN** a person chooses "All items", then "Changed this week", then a
  saved search shared with everyone in the picker
- **THEN** the address has `view=all`, `view=changed`, then
  `view=saved:<code>`, and the list shows the items of each view
- **AND** words typed in "Name" narrow the view, and the view stays in the
  address

#### Scenario: AC2 old addresses still work

- **WHEN** a person opens an address with a key of the list, such as
  `?class=server` or `?q=postgresql&in=everywhere`
- **THEN** the list opens as before: no view is added, the picker says
  "All items", and "Search in" says "Everywhere"

### Requirement: A default view per profile

A bare address of the item list SHALL open the default view of the
person's profile, written into the address: "My items" for Editor,
"Changed this week" for Data care, "All items" for the others and with
sign-in off.

#### Scenario: AC3 each profile has its default view

- **WHEN** a product-owner opens the item list
- **THEN** the address is `?view=mine` and only the items where she or her
  teams are a contact show
- **AND** an importer gets `?view=changed`, and a risk-manager the bare
  address with "All items"

### Requirement: "More" on the item list

The item list SHALL show "New configuration item" as its primary action and
put "Import" and "Deleted items" in a menu "More", for the person who may
use them. "Import" SHALL open the first step of the import, which asks
what the file is. "Search in" SHALL be folded under "Search options", open
when "Everywhere" is chosen.

#### Scenario: AC4 More by keyboard

- **WHEN** a person puts the focus on "More" and presses Enter
- **THEN** the menu opens on "Import"; Down goes to the next action;
  Escape closes it and the focus goes back to "More"; Enter on an action
  opens its page
- **AND** a risk-manager gets no "More"

### Requirement: Bulk actions on the item list

The item list SHALL show a tick box on each row, and a bulk bar once a
row is ticked, to a person who may change or delete items, and to nobody
else. The bulk bar SHALL open the 3-step pages "Change items" and "Delete
items" with the ticked items, as the search page does, and "Export" SHALL
download the ticked items only, with the columns of the list. The code of
the bar SHALL not be in the first download.

#### Scenario: AC1 a writer changes two ticked items

- **WHEN** a person who may change items ticks two rows of the list and
  chooses "Change…" in the bulk bar
- **THEN** the page "Change items" opens and says "The 2 items you ticked"
- **AND** its preview holds these two items and no other

#### Scenario: AC2 a reader sees no tick box

- **WHEN** a person who may not change or delete items opens the list
- **THEN** no row has a tick box, and there is no bulk bar and no "New
  configuration item"

#### Scenario: AC2b a writer exports the ticked items

- **WHEN** a person who may change items ticks two rows of the list and
  chooses "Export" then "Download" in the bulk bar
- **THEN** the file holds these two items and no other

### Requirement: The tools of the search page on the item list

The item list SHALL offer, folded on its toolbar, "More filters" (the
condition builder of the search page), "Columns", "As of" and "Export",
with the same parts as the search page. Their choices SHALL be in the
address (`query`), and the filters and the view of the list SHALL still
narrow the list.

#### Scenario: AC3 columns change the table

- **WHEN** a person opens "Columns", removes "Class" and adds "Created"
- **THEN** the table has no "Class" column and has a "Created" column
- **AND** the address holds the columns, and the words of the list still
  narrow it

#### Scenario: AC4 more filters narrow the list

- **WHEN** a person opens "More filters", adds the condition "Name is
  e2e-ib-a2" and applies it
- **THEN** the list shows that item only, the button says "More filters
  (1)", and a sentence above the list reads the condition back
- **AND** "Remove these filters" gives the whole list back

### Requirement: Peek at an item from the list

Each row of the item list SHALL have a quiet "Peek" that opens the summary
of the item in a Drawer. Closing the Drawer SHALL give the list back as it
was. A click on the name SHALL still open the item.

#### Scenario: AC5 peek opens and closes and the list is kept

- **WHEN** a person chooses "Peek" on a row
- **THEN** a Drawer named after the item shows its key facts and "Open the
  item"
- **AND** Escape or "Close" takes the Drawer away; the address and the
  list are as before

### Requirement: The item page opens on a summary, with tabs

The item page SHALL have the tabs Overview, Relations, Security, Sources,
Activity and All sections, as links named "Views of this item". Each
section of the page SHALL be in one tab, and "All sections" SHALL hold
them all. The tab SHALL be in the address (`?tab=relations`), so a link, a
reload and the back and forward buttons open it. The page SHALL open on
the Overview, and on "All sections" when sign-in is off (open mode). A
link to a section of before (`#contacts`, `#history`, `?view=impact`)
SHALL open the tab that holds the section and bring the section into view,
once the sections above it have their data. A link to an item from a CVE
page SHALL open its Security tab, and from a sync run its Sources tab.
Security SHALL show when the class can hold software or the item has an
open exposure; Sources SHALL show always for a person who may change the
item, and for a reader when the item has identifiers. Relations and
Security SHALL show their count only when it is more than 0.

#### Scenario: AC1 each tab is an address

- **WHEN** a person signed in opens an item and clicks Relations, then
  Activity
- **THEN** the address has `tab=relations`, then `tab=activity`, and the
  tab shows only its sections
- **WHEN** the person presses the back button
- **THEN** the Relations tab shows again

#### Scenario: AC2 the Overview

- **WHEN** a person signed in opens an item
- **THEN** the Overview shows the key facts, the first attributes, the
  contacts, the first relationships and the last changes, with links to
  the tabs that have them all

#### Scenario: AC3 old section links

- **WHEN** a person signed in opens `/cis/<id>#history`
- **THEN** the tab Activity shows, with the history in view

#### Scenario: AC4 open mode

- **WHEN** sign-in is off and a person opens an item
- **THEN** the tab "All sections" shows, with every section and the section
  navigation, as before the tabs

#### Scenario: AC5 the tab fits where the person comes from

- **WHEN** a person opens an exposed item from the page of a CVE
- **THEN** the item opens on its Security tab
- **WHEN** a person opens an item from the page of a sync run
- **THEN** the item opens on its Sources tab

### Requirement: The item page has one primary action, a More menu and action pills

The header of the item page SHALL have "Edit" as its one primary action,
for a person who may change the item, and SHALL put the other actions in a
menu "More": Copy, Save as template, See at a date, Print, then Delete
after a line, each only for a person who may use it. Under the header,
pills SHALL show only what needs action, each a link to its place: the
open exposures to a known exploited vulnerability that no decision answers
yet ("1 exploited CVE"; a decision other than "Confirmed: affected", such as
risk accepted, answers it), and an item with no owner ("No owner").

#### Scenario: AC1 the More menu

- **WHEN** a person who may change and delete the item opens "More"
- **THEN** it lists Copy, Save as template, See at a date, Print and
  Delete, Delete last; each action works as before
- **WHEN** a reader opens the item
- **THEN** there is no Edit, and "More" has only See at a date and Print

#### Scenario: AC2 a pill opens its place

- **WHEN** an item has an open exposure to a CVE of the CISA list of known
  exploited vulnerabilities and a person clicks the pill "1 exploited CVE"
- **THEN** the Security tab shows, at the vulnerabilities of the item, once
  the sections above them have their data
- **WHEN** the person scrolls away and clicks the pill again
- **THEN** the vulnerabilities come into view again

### Requirement: Quick edit of owner, support team, criticality and lifecycle

The key facts of the item page SHALL show the owner and the support team.
For a person who may change the item, the owner, the support team, the
criticality and the lifecycle SHALL each have a button "Change the …" that
opens a side panel with that one field and the fields of the reason of the
full form. Criticality and lifecycle SHALL be saved as an update of the
item with the version read; the lifecycle SHALL offer only the states the
rules of the class allow. For a role, the person or team chosen SHALL take
the place of the ones who have it, with the same reason; Save SHALL stay off
until the panel has read who has the role. A contact removed meanwhile
counts as removed. When an old one cannot be removed, the panel SHALL say
who has the role now and who is left, show the holders again, and the page
SHALL show the change. When the item changed meanwhile (an older version),
the panel SHALL read it again, keep the choice and ask to save again. A
refusal of the server SHALL show its message in the panel, which stays open. After a save
the panel SHALL close, the page and its history SHALL show the change, and
the focus SHALL go back to the button. For a person who may change the
item, the pill "No owner" SHALL open the quick edit of the owner. A person
who may not change the item SHALL see no quick edit.

#### Scenario: AC1 the criticality with a reason

- **WHEN** a product owner changes the criticality of an application to
  High in the panel, with a reason
- **THEN** the panel closes, the key facts say High, the focus is on
  "Change the criticality", and the history has the change with the reason

#### Scenario: AC2 the owner from the pill

- **WHEN** a product owner clicks "No owner" and chooses a person
- **THEN** the person is the owner, the pill is gone, the focus is on
  "Change the owner", and the history says "Contact added" with the reason

#### Scenario: AC3 a refusal

- **WHEN** the server refuses the change (the right was taken away)
- **THEN** the panel says "The criticality could not be saved: your roles
  do not allow changing items of class Application"

#### Scenario: AC3b an old owner that cannot be removed

- **WHEN** Pat is chosen as the owner in the place of Marie, and the server
  refuses to remove Marie
- **THEN** the panel says "Pat Sample is now the owner, but Marie Laurent
  could not be removed: …" with the message of the server, it shows both
  owners, and a second Save removes Marie without adding Pat again

#### Scenario: AC3c the item changed meanwhile

- **WHEN** the criticality is saved with a version of the item that is no
  longer the latest
- **THEN** the panel says "The item changed meanwhile. It now shows the new
  version: check your choice and save again.", keeps the choice, and the
  next Save sends the new version

#### Scenario: AC4 a reader

- **WHEN** a person who only reads opens the item
- **THEN** the key facts show the owner, and there is no button "Change
  the …" and no button "Add a …"

### Requirement: The forms that add stay closed until asked

On the item page, the forms "Add a contact", "Add a relationship" and the
other forms that add a relationship SHALL be buttons with the words of
their title until a person clicks one. The form SHALL then open in place
with the focus on its first field. Save and Cancel SHALL close it and the
focus SHALL go back to the button.

#### Scenario: AC5 open, cancel and save

- **WHEN** a product owner clicks "Add a contact", then Cancel
- **THEN** the form is gone and the focus is on "Add a contact"
- **WHEN** they open it again and add a support team
- **THEN** the contact is listed, the form is gone and the focus is on
  "Add a contact"
- **WHEN** they click "Add a relationship" on the tab Relations
- **THEN** the focus is on the field Relationship, and Cancel gives it back
  to the button

### Requirement: The graph of the impact

The graph SHALL have one column per depth, drag to move, zoom, a click on
an item opens it, and "+" shows more around an item. Items of other
organizations SHALL be drawn without a name and SHALL not open. "Hide the
graph" SHALL hide it again.

#### Scenario: AC7b hide the graph

- **WHEN** a user presses "Show the graph" and then "Hide the graph"
- **THEN** the graph is gone and the list stays

### Requirement: The impact in one sentence on the Overview

The Overview of an item that is not deleted SHALL say its impact in one
sentence with the numbers of the impact list: "If this item stops: 2
business services, 5 items in all." with the hidden items of other
organizations counted, never named. The sentence SHALL link to the tab
Relations, part Impact.

#### Scenario: AC13a the sentence and its link

- **WHEN** a user opens the Overview of a database that business services
  need
- **THEN** the sentence gives the numbers of the API
- **AND** "See the impact" opens the tab Relations on "What breaks if this
  stops?"

### Requirement: Export the owners of the impacted items

The impact part SHALL have a button "Export the owners of the impacted
items" when the list is not empty. It SHALL download a CSV file with one
line for each owner of each listed item (owner, owner kind, item, class,
criticality, depth), by owner, and a line with an empty owner for an item
with no owner. As in the export of the item list, the file SHALL start
with a UTF-8 byte order mark, and a value a spreadsheet would run as a
formula SHALL get a leading `'` (a number such as `-1` stays as it is). An
item of another organization SHALL have no line.

#### Scenario: AC13b the owners file

- **WHEN** a user presses "Export the owners of the impacted items" on a
  database
- **THEN** a CSV file downloads with the owner of the application that
  needs it

#### Scenario: AC13c a masked item stays masked

- **WHEN** a person of one unit, with reading by organization checked,
  opens the impact of an item that items of another unit need
- **THEN** those items are counted as hidden, and neither their names nor
  their owners show on the page or in the file

### Requirement: The Vulnerabilities page is a triage list

The Vulnerabilities page SHALL show four quick filters as plain toggles,
"Known exploited", "Reaches a critical service", "No decision yet" and "New
this week", and the other filters behind "More filters", which SHALL be open
when it holds a choice. Every filter SHALL be in the address, so a shared
address opens the same list. A bare address SHALL open on "My items" for an
editor and on every item the person may read for Security.

#### Scenario: AC3 quick filters in the address

- **WHEN** a person ticks "Known exploited"
- **THEN** the address has `kev=yes` and only known exploited
  vulnerabilities are listed
- **AND** opening that address again shows the toggle ticked

#### Scenario: AC4 the default by profile

- **WHEN** an editor opens the Vulnerabilities page
- **THEN** the list is on their own items, and "Items" shows "My items"

### Requirement: The line of the feeds on the security pages

The Vulnerabilities page, the page of a CVE and the Patches page SHALL show
the date of the data of each feed that is on in their page header, and SHALL
turn it into a warning banner that names the feed when a feed is late or its
last import failed. The Feeds page SHALL stay out of the daily Security
navigation, in the group Sources, at the same address.

#### Scenario: AC5 a late feed

- **WHEN** the feed of the known exploited vulnerabilities is late
- **THEN** the Vulnerabilities page and the CVE page show a banner that names
  it, with a link to the Feeds page

### Requirement: The CVE page in the order of the question

The page of a CVE SHALL show, in this order: why it ranks and the business
services at risk, the exposed items with their owner and decision, the
decisions, "What to do" (the fixed versions, then the patches), then the
folded parts "What the feeds say" and "References". On paper the folded
parts SHALL be open.

#### Scenario: AC6 order, folds and print

- **WHEN** a person opens the page of a CVE and prints it
- **THEN** the parts come in the order of the question, the folded parts are
  closed on screen and open on paper

### Requirement: Exports and decisions on the CVE page

The header of the page of a CVE SHALL have "Print" and "More" with "Export
the exposed items" and "Export the owners", each a CSV file of every exposed
item the person may read. A writer SHALL tick several of their exposed items
and record one decision for all of them.

#### Scenario: AC7 exports

- **WHEN** a person chooses "More", then "Export the owners"
- **THEN** a CSV file with one line for each exposed item and its owner is
  saved

### Requirement: Software under Security for the Security profile

In the navigation of the Security profile, Software SHALL be in the group
Security, after Patches; the full navigation SHALL keep it under Inventory.
The field "Below version" SHALL have a worked example as its placeholder.

#### Scenario: AC8 Software in the Security group

- **WHEN** a person with the role rssi signs in
- **THEN** the group Security of the navigation has Vulnerabilities,
  Patches and Software

### Requirement: The page To do

The page `/todo` SHALL show one row per kind of work that waits (runs that
need the person, records to review, records to link, possible duplicates,
data quality errors) with its count from `GET /home/todo`, each a link to
the page of today that lists the same things, filtered when that page has
the filter. Nothing SHALL be decided on the page. "To do" SHALL be the first
link of the navigation of Data care and of an administrator, and the pages
it stands for SHALL keep their address.

#### Scenario: AC4 a row opens the page

- **WHEN** a person of Data care opens "To do" and follows "Records to link"
- **THEN** the page "Records to link" opens with as many records as the
  count of the row

### Requirement: Home of Data care and of an administrator

The Home of Data care SHALL start with the "To do" counts as a row of
number links, then "Runs that need you" and "Sources with no recent
successful run", each its own request with its own error. Each number link
SHALL be named by what it counts and its number ("Records to review 5"), not
by the number alone. A count of records above the bound of `GET /home/todo`
SHALL show as "1,000+", on Home and on To do. The Home of an administrator
SHALL show the same blocks, then "Platform" with the jobs that failed in the
last 24 hours and the feeds late or in error.

#### Scenario: AC5 the numbers of Home

- **WHEN** a person of Data care signs in
- **THEN** Home shows the counts first, and each number opens the page of
  today with the same number of rows

### Requirement: Sync runs opens on the runs that need action

The Sync runs page SHALL open on the filter "Needs action" for Data care and
an administrator, SHALL keep the filter in the address, and SHALL offer every
run in one click. A link that means every run (the runs of a source on its
page, the way back from the page of a run) SHALL name `state=all`. The page
of a run SHALL start with one sentence that says
its records, what its plan or its result does, and why it waits.

#### Scenario: AC6 all runs in one click

- **WHEN** a person of Data care opens Sync runs and follows "Show all runs"
- **THEN** the address has `state=all` and every run is listed

#### Scenario: AC10 the runs of a source are all its runs

- **WHEN** a person of Data care opens a source and follows "All runs of
  this source, with their records"
- **THEN** the address has `source=<code>&state=all` and every run of the
  source is listed, done ones too

#### Scenario: AC7 the sentence of a held run

- **WHEN** a run is held by the safety stop
- **THEN** its page starts with "1,204 records: 12 to create, 40 to change,
  3 missing. Held:" and the reason

### Requirement: The Sources list says when each source runs

The Sources list SHALL show for each source its name, kind, last run,
state and next run. The next run of a connector source SHALL come from
its schedule (its time, or that the schedule is off); for a push source
it SHALL say that its client sends, and for a file source that a person
imports a file.

#### Scenario: AC1 the next run of a connector

- **WHEN** a connector source has a schedule that is on
- **THEN** its row of the Sources list shows the next run of the schedule

### Requirement: The source form in groups

The source form SHALL show a basic part first (name, connector, owner
organization, and on the edit form of a connector source its schedule),
then the folded groups "Safety stop", "Missing records" and "Roles of its
runs". Each group SHALL show its defaults and one line of help while it is
folded, and SHALL be open when it holds a value that is not the default
or a field with an error.

#### Scenario: AC2 defaults folded, a value open

- **WHEN** an administrator opens the form of a new source
- **THEN** the three groups are folded and each says its defaults
- **AND** once a limit of the safety stop is changed and saved, the edit
  form opens with "Safety stop" open and says that it changed

### Requirement: Add a source through its steps

"Add a source" SHALL run through the Steps Source, Mapping, Test run and
Schedule, each page with the Steps line and a "Next" link to the step
after. The step Test run SHALL start the first run of a connector source
with the APIs of before (its schedule, turned off, run once), SHALL show
the plan of the latest run and let an administrator approve it, and SHALL
say who starts the run of a push or file source. The step Schedule SHALL
save the schedule of a connector source and turn it on.

#### Scenario: AC3 a connector source end to end

- **WHEN** an administrator adds a connector source, saves a mapping,
  starts the test run, approves it and saves a schedule
- **THEN** the run is done and its items exist, the schedule is on with
  the time given, and the Sources list shows the run and the next run

### Requirement: One entry Import

The navigation and "More" of the item list SHALL have one entry "Import"
whose first step asks what the file is: "A file with our column names"
SHALL open the import of `/import`, and "A file with other columns" SHALL
open the import with a column mapping of `/import/file`. The old
addresses SHALL keep working, with "Import" current in the navigation.

#### Scenario: AC4 both imports from the one entry

- **WHEN** a writer follows "Import" and chooses either kind of file
- **THEN** the matching import opens, and the old addresses open the same
  pages

### Requirement: A short text on the pages that teams rarely change

Identification rules and Which source wins SHALL start with a short text:
what the page decides, an example, and "Most teams never change this."

#### Scenario: AC5 the text on top

- **WHEN** a person opens Identification rules or Which source wins
- **THEN** the page starts with what it decides, an example and "Most
  teams never change this."

### Requirement: Access by organization opens on giving access

The page Access by organization SHALL open, for an administrator, on the
task "Give access" in three picks: who (a person, a team or a machine
client), the organization, and the level (read, write, overseer), each level
with one line on what it gives. The table of grants, the overseers and the
history SHALL follow. The two switches SHALL be in a part "Set-up", each
with its state.

#### Scenario: AC1 a grant in three picks

- **WHEN** an administrator picks a person, an organization and the level
  Read, gives a reason and presses "Give access"
- **THEN** the grant shows in the table with the level Read and in the
  history as "Given: Read", and it is stored

### Requirement: Rights by role folded to the top level

The matrix of Rights by role SHALL show the classes of the top level first;
a button SHALL open a class to show the classes under it, and "Open all
classes" SHALL show every class. A cell that keeps the right of the class
above SHALL be shown quietly. Saving SHALL save every right, also those of
folded classes.

#### Scenario: AC2 the matrix folds and still saves

- **WHEN** an administrator opens Host and sets the right of a role on Server
- **THEN** Server shows only once Host is open, and the save stores the
  right and adds it to the history

### Requirement: The data model in tabs

The data model page SHALL show its five parts as tabs with their own address
(`?tab=`): Classes, Attributes, Relationship types, Relationship rules and
Recent changes. Classes SHALL be the default, with the class tree left and
the chosen class right. Each "Add" button SHALL be in the tab it belongs to.
The old links SHALL keep working: `?class=` opens the class on Classes, and
an old fragment (`#rel-types`, `#changes`, `#attributes`, `#rules`) opens its
tab.

#### Scenario: AC3 tabs and old links

- **WHEN** an administrator opens `/data-model?class=server`, then the tab
  Attributes, then another class in the tree
- **THEN** the address holds the tab and the class, and the tab stays
- **AND** `/data-model#rel-types` opens Relationship types

### Requirement: Jobs open on failed or late

The Jobs page SHALL open on "Failed or late" for an administrator and Data
care, and on every job for the others; the filter SHALL be in the address
(`?state=attention`, `?state=all`), and "Show all jobs" SHALL be one click
away. A late job SHALL say "late".

#### Scenario: AC4 Jobs default and all

- **WHEN** an administrator opens Jobs
- **THEN** the failed and the late jobs show and the done jobs do not
- **AND** "Show all jobs" shows them all, with `state=all` in the address

### Requirement: API calls on an item

The Activity tab of an item page SHALL link to the API log of the item
("API calls on this item", `/api-log?ci=`) for those who may read the log,
and only for them. The API log SHALL then say that it shows the calls on one
item, with links back to the item and to the calls on every item.

#### Scenario: AC5 the API log of an item

- **WHEN** an administrator follows the link from the Activity tab
- **THEN** the API log shows the calls on that item only
- **AND** a product owner has no link

### Requirement: The switches of access on the Home of an administrator

The block "Platform" of the Home of an administrator SHALL name each switch
of access by organization that is off, with a link to the set-up.

#### Scenario: AC6 the switches that are off

- **WHEN** both switches are off
- **THEN** the Home of an administrator names both, and the link opens the
  part "Set-up" of Access by organization

### Requirement: The organization scope of the top bar

The top bar SHALL show the button "Organizations" only to a person who
reads more than one organization, shared ones not counted. Its panel SHALL
list these organizations as tick boxes with "All my organizations" first,
SHALL say "Shared IT is always shown" with the names of the shared
organizations, and SHALL change nothing until "Show …".

#### Scenario: AC5 the control for one organization or several

- **WHEN** a person of one unit signs in
- **THEN** the top bar has no button "Organizations"
- **AND** an overseer of two units sees it, with "All organizations"

#### Scenario: AC6 a scope narrows the lists and keeps the shared IT

- **WHEN** the overseer keeps only Demo Finance and follows "Show 1
  organization"
- **THEN** the item list shows the items of Demo Finance and of the shared
  infrastructure, and not those of Demo Commerce

### Requirement: The scope is kept in the address

The chosen scope SHALL be kept in the address as `?org=<id>,<id>`, and every
internal address without `org` SHALL carry it (the links of a page, page
changes), so the scope stays from page to page. The scope SHALL apply only
while the button "Organizations" is drawn, or while the organizations of the
person load: with sign-in off, for a person of one organization, or when
they cannot be read, an address with `org` SHALL narrow nothing, and the
address SHALL drop it.

#### Scenario: AC7 the scope stays across pages and in links

- **WHEN** the overseer with a scope follows "Vulnerabilities", then a CVE,
  then "Configuration items"
- **THEN** each address has the same `org`, each list follows it, and the
  links of the item list carry it

#### Scenario: A link with a scope for a person without the control

- **WHEN** a person of one unit, or anyone with sign-in off, opens an
  address with `?org=`
- **THEN** the lists are not narrowed and the address has no `org`

### Requirement: The filter of a page follows the scope

On a page that follows the scope (the item list, Vulnerabilities and the
page of a CVE, Patches and the page of an advisory, Data quality and the
page of a rule), the "Organization" filter SHALL offer only the
organizations of the scope, those under them and the shared ones, with "All
organizations shown" first, and a new scope SHALL clear it. The key
`organization` SHALL keep its meaning: one organization, exactly. A filter
of the address that these choices do not hold SHALL stay among them: its
name and "(outside the organizations shown)" for an active organization,
"Another organization (inactive or unknown)" otherwise.

#### Scenario: AC8 no two filters that contradict

- **WHEN** the scope is Demo Finance
- **THEN** the "Organization" filter of the item list does not offer Demo
  Commerce

### Requirement: The MultiSelect part

The MultiSelect part SHALL be a group of native tick boxes with its name as
a legend; with "All …", that box SHALL tick or clear every value, and SHALL
be half ticked when only some are chosen. It SHALL load on first use, with
the panel of the scope, outside the first download.

#### Scenario: AC9 "All" and the values

- **WHEN** one value of three is ticked
- **THEN** "All …" is half ticked, and ticking it ticks the three

### Requirement: An operator signs in as an Editor

A person with the role `operator` SHALL get the Editor profile: Home with the Editor blocks first and the links of
the Editor navigation. The item page SHALL offer "Edit" and "Delete" on an infrastructure item, and SHALL NOT offer
them on an application.

#### Scenario: AC1 an operator edits a server, not an application

- **WHEN** a person with only the role `operator` signs in, opens a server and an application
- **THEN** they land on Home with "Needs your action", the navigation is the one of a product owner, they rename
  the server, and the application has no "Edit" link and no "Delete"

### Requirement: Notes and links in the tab Activity

The item page SHALL show the sections "Notes" and "Files and links" in the
tab Activity and in "All sections", each loaded on first view, so the
first download SHALL NOT grow by more than 2 kB. "Add a note" SHALL show
only when the server says the person may add one; "Add a link", "Change"
and "Remove" of a link SHALL show only to who may change the item.

#### Scenario: AC7 a writer and a reader in the tab Activity

- **WHEN** a product owner opens the tab Activity of an item and adds a note
  and a link, then a risk manager opens it
- **THEN** both see the note and the link, the risk manager adds a note but
  sees no "Add a link", and the Overview shows neither section

### Requirement: Notes and links are drawn safely

A note SHALL be drawn as Markdown with no HTML, and a removed note SHALL
show "Note removed by X on date" without its text. Only http and https
addresses SHALL be drawn as links, and the form SHALL refuse another
address before it asks the server.

#### Scenario: AC8 a javascript address and a removed note

- **WHEN** a writer types the address `javascript:alert(1)`, and later
  removes a note
- **THEN** the form says the address must start with http:// or https://
  and adds nothing, and the removed note shows who removed it and when,
  without its text

### Requirement: Files in the tab Activity

"Files and links" SHALL list the files of the item with their name,
size, who added them, when, and "Not scanned" when no virus scan is set
up. Every reader SHALL be able to download a file, saved under its name.
"Add a file" (a drop zone with a file field) and "Remove" SHALL show only
to who may change the item. A file over the limit SHALL be refused before
it is sent. The section SHALL stay in its own chunk: the first download
SHALL NOT grow.

#### Scenario: AC8 a writer and a reader

- **WHEN** a product owner adds a file and downloads it, then a risk manager
  opens the tab Activity
- **THEN** both see the file and get the same bytes, and the risk manager sees
  no "Add a file" nor "Remove"

### Requirement: Tickets in the tab Activity

"Files and links" SHALL have a block "Tickets": each ticket link as a link
to its ticket (only an http or https address), with its label, who added
it and when. "Add a ticket link" (the tool, the default one first, the
reference and a label) and "Remove" SHALL show only to who may change the
item. The form SHALL check only plain rules (length, invisible
characters) and show the reason of the server when it refuses a
reference; the browser SHALL NOT run the pattern of the tool. In the
history of an item, the ticket of a change SHALL be a link when the server
gives its address (`GET /ticket-links`, one call for the distinct
references of the shown rows).

#### Scenario: AC7 a writer and a reader

- **WHEN** a product owner adds the ticket `OPS-12` to an item, then a risk
  manager opens the tab Activity
- **THEN** both see the link to `https://jira.example/browse/OPS-12`, and the
  risk manager sees no "Add a ticket link" nor "Remove"

### Requirement: The page Ticket tools

The page "Ticket tools" (`/ticket-tools`, Administration area, group
System) SHALL list the tools with their address, an example link, the form
of their references, the default one and whether each is on. Only an
administrator SHALL see "Add a ticket tool", "Change" and "Remove". The
page SHALL load on first use.

#### Scenario: AC8 an administrator adds Jira

- **WHEN** an administrator adds a tool with an address without `{ref}`,
  then with `https://jira.example/browse/{ref}`
- **THEN** the first is refused with the reason, and the second shows
  "OPS-12 gives `https://jira.example/browse/OPS-12`"

### Requirement: The page Events

The page "Events" (`/events`, Administration area, group System, and the
Administration group of the work navigation for an administrator) SHALL
list the events the person reads, newest first: the time, the type in
words, the item as a link (an item that moved out: its old name, no link),
a line of details, the organization, who and from where, and the change
set. It SHALL have a filter by type and the pages "Newer" and "Older" in
the address, and `?ci=` for the events of one item. The page SHALL load on
first use.

#### Scenario: AC6 an administrator reads and filters the events

- **WHEN** an item is added and gets a note, a pass of the collector runs,
  and an administrator opens "Events" and keeps the type "Note added"
- **THEN** the note comes first with its item as a link, and the filter
  shows only notes, with `?type=note.added` in the address

### Requirement: The CVE page of an unknown CVE says how fresh the data is

The page of a CVE no feed knows SHALL show, under "No feed Cairn reads knows
this vulnerability.", when each feed that is on last imported ("never
imported" when it did not), so a person can tell a new CVE from a wrong
number.

#### Scenario: AC4 an unknown CVE

- **WHEN** a person opens the page of an unknown CVE
- **THEN** a line "Vulnerability data: ..." names each feed with the time
  of its last import or "never imported"

### Requirement: The page Webhooks

The page "Webhooks" (`/webhooks`, Administration area, group System, and
the Administration group of the work navigation for an administrator) SHALL
list the webhooks with their host only (never the path of the address),
their events and organization, their state in words and their waiting and
failed deliveries. Its form "Add a webhook" SHALL also make the trigger
(event types and organization) and SHALL show the message of the server
when the address is refused. "Deliveries" SHALL show the last deliveries
with their state, attempts and last answer in words; "Send a test" SHALL
queue a test call; "Retry" SHALL queue a failed delivery again. The page
SHALL load on first use.

#### Scenario: AC5 an administrator adds and tests a webhook

- **WHEN** an administrator adds a webhook on an allowed host and sends a
  test, and the worker sends it
- **THEN** the list shows the host without the path, and the deliveries
  show the test as sent

### Requirement: The page Triggers

The page "Triggers" (`/triggers`, Administration area, group System, and
the Administration group of the work navigation for an administrator) SHALL
list the triggers with their events, origins, organization, class, whether
they have conditions, their webhook and their state in words ("Needs a fix"
with the reason). Its form "Add a trigger" (and "Change") SHALL choose the
event types, the origins, the organization, the class, the conditions with
the condition builder of the search screen, and the webhook, and SHALL put
the messages of the engine on the conditions. The page SHALL load on first
use. The page "Webhooks" SHALL link to it.

#### Scenario: AC5 an administrator adds a trigger with a condition

- **WHEN** an administrator adds a trigger for new applications of high
  criticality, and a high and a low application are added
- **THEN** only the high one is delivered, and a trigger that needs a fix
  says why

### Requirement: The bell and the page Notifications

The top bar SHALL show a bell with the count of unread notifications of
the person signed in, and nothing when there is no person of Cairn for the
sign-in or sign-in is off. It SHALL ask for the count every minute while
the tab is visible. Its panel SHALL show the latest lines, "Mark all as
read" and a link to the page "Notifications" (`/notifications`), which
lists the lines with "Only the unread ones". The bell SHALL load after the
first download, and its panel and page on first use. The form of a trigger
SHALL choose "Call a webhook" or "Notify people in Cairn", with contact
roles, people and teams.

#### Scenario: AC5 the owner reads a line

- **WHEN** the owner of a retired item signs in
- **THEN** the bell says 1 unread, the panel says the item is now retired,
  and "Mark all as read" makes it 0

#### Scenario: AC9 the sentence of a moved item

- **WHEN** a line says an item was moved (`ci.moved`, a line of the new
  organization)
- **THEN** it reads "was moved to" and the name of that organization
  ("was moved here" when the organization no longer exists); a line of the
  old organization (`ci.moved_out`) reads "was moved to another
  organization"

### Requirement: The page Notification settings

The page "Notification settings" (`/notification-settings`) SHALL let the
person signed in choose their emails and their language, and SHALL say
"Email is not set up" when the deployer set no mail server. For an
administrator it SHALL show the channels the deployer set up and offer a
test mail when email is set up. It SHALL be in the Administration area
and reached from the bell panel and the page "Notifications". It SHALL
load on first use.

#### Scenario: AC9 a reader saves her settings

- **WHEN** a reader opens the page from the bell, turns off the other
  notifications, chooses French and saves
- **THEN** the page says "Email is not set up" (no mail server), and her
  choice is kept after a reload

### Requirement: The person picker of the note editor

Typing `@` in the text of a new note SHALL suggest, under the field, the
people of the people search the caller may use who have a user name.
Down and Up SHALL move in the list while the focus stays in the field
(`aria-activedescendant`), Enter or Tab SHALL insert `@username`, and
Escape SHALL close the list only. A polite live region SHALL say how many
people were found. A mention the server resolved SHALL be a router link to
the person; any other `@name` SHALL stay text. The picker SHALL load with
the notes, not in the first download.

#### Scenario: AC7 the picker inserts a mention

- **WHEN** a reader types "@mn-j" in a note and presses Enter
- **THEN** the text holds "@mn-joe ", and once the note is added "@mn-joe"
  is a link to the page of Joe, while "@mn-ghost" is text

### Requirement: A mention in the bell and the page Notifications

A line of kind `mention` SHALL say "ana mentioned you in a note on
alpha-app", where the name of the item is a link to the note: the item
page, tab Activity, with the fragment `note-<id>`.

#### Scenario: AC8 the line opens the note

- **WHEN** the person mentioned opens the line from the panel of the bell
- **THEN** the item page opens on the tab Activity, reads older notes
  until the note is shown (at most 1,000 notes, else a short message), the
  note has the focus, and the line is read

### Requirement: The page Alerts before a date

The page "Alerts before a date" (`/date-alerts`) SHALL list the alerts with
their date, days, scope, who is told and state, and let an administrator
add, change, turn on or off, remove and count tonight's items of an alert.
It SHALL be in the Administration area and load on first use. A line of
an alert in the bell and the page "Notifications" SHALL say which date
comes and when, with the name of the alert as its source.

#### Scenario: AC5 an administrator turns an alert on

- **WHEN** an administrator opens the page, changes the seeded alert, turns
  it on and saves
- **THEN** the list says "On" after the save
