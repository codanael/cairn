# Criticality

Business criticality of an item or service: Low, Medium, High, Critical.

**Markup.** `span.c-crit[data-level="1..4"]` > `span.c-crit__meter[aria-hidden]` with four `i` + `span.c-crit__label`. `data-level="0"` with `.c-crit--none` and "Not set" when unknown.

**Reading without colour.** The word is always shown; the meter adds the number of filled bars (1 to 4, rising heights). Colour: Low `crit-low` and Medium `crit-medium` are grey; High `crit-high` and Critical `crit-critical` carry colour; Critical's label is set in 600.

**Order.** Always Critical → Low in sorts, filters, legends and stacked charts.
