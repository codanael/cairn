# Delta for web-ui

## ADDED Requirements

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
