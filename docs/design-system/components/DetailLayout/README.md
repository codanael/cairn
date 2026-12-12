# Detail layout

Two columns for an item page: the main column for content people read and edit, a side column (`side-column`, 320 px) for the facts people look for first.

**Markup.** `.c-detail` > `aside.c-detail__side` (a stacked `c-facts`) + `div.c-detail__main` (`.c-section`s). The side column is first in the page, so screen readers, narrow screens and paper get the key facts first; on a wide screen it is drawn on the right. Wrap the page in `.c-page.c-page--detail` (max `content-detail`, 1440 px).

**What goes where.** Side: owner, team, organization, business criticality, location, last change. Main: description, attributes, relationships, software, contacts, impact, history, all visible at once with a section navigation (no tabs).

**Sections.** `.c-section` with `.c-section__head` (`h2.t-section-title`, optional count in `.c-section__count`, one small action on the right). Sections are separated by space (`space-8`), not by boxes: no cards inside the page.

**Narrow.** Below 1024 px the side column moves above the main column and loses its left rule.

**Print.** Prints as one column, side facts first.
