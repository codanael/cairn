# Page header

The top of every page: breadcrumb, title, the item's key facts, page actions, and the in-page views (tabs) when the page has several.

**Markup.** `header.c-page-header` > `nav.c-breadcrumb` + `.c-page-header__row` (`.c-page-header__title` with `h1.t-page-title` and `.c-page-header__meta`; `.c-page-header__actions`) + optional `.c-tabs`. Without tabs add `.c-page-header--no-tabs`. Add `.c-page-header--sticky` on long detail pages so actions stay in reach.

**Actions.** Order from left to right: secondary buttons, the "More actions" menu (`ellipsis`), then the one primary button last. At most two secondary buttons outside the menu. Destructive actions live in the menu, never as a primary.

**Meta line.** Class, organization tag, criticality, and pills for states that need action. No "Active" or "Synced".

**Long text.** Titles wrap (`overflow-wrap: anywhere`) rather than truncate: a hostname is the identity of the page. Actions wrap below the title when space runs out (French labels are 30% longer).

**Print.** The header prints without actions and tabs; every tab panel prints after it.
