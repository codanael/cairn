# App shell

The frame of every Cairn page: side navigation in groups on the left, a top bar with global search, organization scope and user menu, and the page in `.c-main`.

**Markup.** `.c-shell` > `nav.c-sidenav` (`.c-sidenav__brand`, `.c-sidenav__body` with `.c-nav__group`s, optional `.c-sidenav__foot`) + `header.c-topbar` (`.c-topbar__search`, `.c-topbar__end`) + `main.c-main#main`. Put `a.c-skip-link` first in `<body>`.

**Navigation.** Groups for 30+ pages: Overview and Search (no heading), Risk, Inventory, People, Data sources, Administration. Each group heading is a `button.c-nav__group-toggle` with `aria-expanded`; Cairn remembers which groups a person closed. The current page link has `aria-current="page"` (tinted `accent-soft` and set in 600, so it is not shown by colour alone). Counts in `.c-nav__count` are plain text; only an action-needed count (failed jobs) uses a `c-pill`.

**Top bar.** Global search is a combobox (`/` focuses it). The organization scope opens a multi select with "All my organizations"; the button shows the chosen names, shortened to "3 organizations" when they do not fit. Shared IT infrastructure is always included, read only. The user menu holds profile, theme (Light, Dark, System), language and sign out.

**Widths.** Navigation `sidenav-width` (248 px). `panel-left` hides it (`data-nav="hidden"` on `.c-shell`); there is no icon rail. Below 1024 px the navigation is an overlay opened by `menu` (`data-nav="open"`), closed by Escape or a click outside.

**Keyboard.** Tab order: skip link, navigation, top bar, page. `/` focuses search. Group toggles open and close with Enter or Space.

**Print.** Navigation and top bar are not printed.
