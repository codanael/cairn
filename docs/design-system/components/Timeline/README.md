# History (timeline)

Every change to an item, newest first: who, when (UTC), from where, and each value from old to new.

**Markup.** `ol.c-timeline` > per day `h3.c-timeline__day` (YYYY-MM-DD) and an `ol` of `li.c-timeline__entry` > `.c-timeline__line` (`.c-timeline__who`, what happened, `.c-timeline__meta` with `time` and origin) + `ul.c-timeline__changes` of `li.c-change` (`.c-change__field`, `.c-change__old` struck through, arrow with `aria-label="changed to"`, `.c-change__new` in 600; `.c-change__empty` for "empty").

**Origin** is plain text, not a pill: "in Cairn", "by sync" (source name as who), "from CSV import" (file link), "through the API" (token name as who).

**Long values** (descriptions) show "Show changes", which opens the Diff.

**Filtering.** A filter bar above: field, person, origin, date range. Load older entries with "Show older changes", not pagination.
