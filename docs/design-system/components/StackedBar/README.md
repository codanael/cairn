# Stacked bar

Shows parts of a whole across groups: exposed items by criticality per organization.

**Drawing.** Horizontal bars, segments always in criticality order (Critical, High, Medium, Low) with fills `crit-critical`, `crit-high`, `crit-medium`, `crit-low` (`.c-chart__seg--4…1`), 2 px of surface between segments, total at the bar end. The legend repeats the criticality meter so each key is readable without colour.

**Interaction.** Each segment is focusable with a tooltip ("Retail Banking, High: 14 items"). "Show as table" below with the same numbers and totals.

**Don't.** More than 5 segment kinds; segments in a different order per bar.
