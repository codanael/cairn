# Breadcrumb

Shows where the page sits and lets people go up one level; above the page title.

**Markup.** `nav.c-breadcrumb[aria-label="Breadcrumb"]` > `ol` > `li`s. The last item is a `span[aria-current="page"]`, not a link. Separators are drawn by CSS (`/`, hidden from screen readers).

**Content.** List page, then parent item(s), then the current page. Two to four crumbs. The current crumb truncates at 32 characters; the full name is the page title below it.
