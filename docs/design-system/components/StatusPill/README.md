# Status pill

Marks a state that needs someone to act: a CVE match, a failed sync, a job in error, an item without owner.

**Markup.** `span.c-pill` (error, default) / `.c-pill--warning` / `.c-pill--info` > icon (`circle-alert`, `triangle-alert`, `info`) + 1 to 4 words. Use `a.c-pill` when it leads to the details.

**Rules.** Never for normal states: no "Active", "Synced", "OK", "Supported", "Production". If nothing needs action, show nothing. One pill per state; the word carries the meaning, the colour only repeats it.
