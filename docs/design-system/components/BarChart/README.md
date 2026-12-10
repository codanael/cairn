# Bar chart

Compares a count across categories, such as open CVE matches per business service.

**Drawing.** Hand-made SVG in `figure.c-chart` with `figcaption` (`.c-chart__title`, `.c-chart__sub` with scope and time UTC). Horizontal bars when category names are long (most of Cairn), vertical for time buckets. One series in `data-1`; bars 20 px thick, 12 px apart, 2 px rounded at the value end; value at the bar end in `.c-chart__label`; gridlines `data-grid`; scale from 0.

**Interaction.** A transparent `.c-chart__hit` band per bar, focusable, with `data-tip`; `.c-chart__tip` shows on hover and focus. "Show as table" (`details.c-chart-table`) holds the same numbers.

**Don't.** Pie or donut charts, 3D, more than 12 bars (show the top 10 + "Other"), colours per bar.
