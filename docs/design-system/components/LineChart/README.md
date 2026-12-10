# Line chart over time

Shows how a count changes over weeks or months: exposed items, open CVEs, items past end of support.

**Drawing.** `polyline.c-chart__line` (2 px, `data-1`); a second series in `data-2` and dashed (`.c-chart__line--2`), so the two differ without colour. Name each line at its end (`.c-chart__label`) and in the legend (`.c-chart-legend`). One y axis from 0; x labels every second point, dates as MM-DD with the year in the subtitle; `.c-chart__dot` on the last value.

**Interaction.** One `.c-chart__hit` column per time point, focusable, tooltip with all series for that point. "Show as table" below.

**Don't.** Two y axes, more than 3 lines (use small multiples), smoothing that invents values.
