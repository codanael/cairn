# Fact list

Label and value pairs: the facts and attributes of an item, grouped under small headings.

**Markup.** `dl.c-facts` > `dt` / `dd` pairs; set `--facts-label` (default 36%, at least 96 px) to align several lists on a page. `.c-facts--stack` puts labels above values for the side column. Groups: `section.c-facts-group` with `h3.t-subsection-title`.

**Values.** Links for items, people and teams; `u-mono` for identifiers; `c-crit`, `c-eos`, `c-org` for their facts. Missing values read "Not set" (`.c-facts__empty`), never a dash. Several values sit in one `dd`, wrapped.

**Where a value comes from.** `button.c-facts__origin` with the `info` icon and `aria-label="Where does Operating system come from?"` opens the Drawer listing each source, its value, time (UTC) and priority. The same small button with `copy` copies an identifier and announces "Copied" through a live region.
