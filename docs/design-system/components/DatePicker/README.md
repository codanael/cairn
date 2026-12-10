# Date picker

A date typed as YYYY-MM-DD or picked in a calendar. Dates in Cairn are UTC.

**Why not the browser date field.** It shows the date in the browser's locale (05/01/2026 or 01/05/2026), which breaks the YYYY-MM-DD rule used in every table and history.

**Markup.** `span.c-datefield` > `input.c-input[inputmode="numeric"][placeholder="YYYY-MM-DD"]` + `button.c-btn--icon` (`calendar`, `aria-haspopup="dialog"`, `aria-expanded`) + `div.c-calendar[role="dialog"]` with `.c-calendar__head` (previous and next month, month name in a live region), `table[role="grid"]` of `button.c-calendar__day` (`aria-selected`, `aria-current="date"` for today, `.is-outside` for days of other months, `disabled` for out-of-range days) and `.c-calendar__foot` (Today, "UTC").

**Ranges.** `.c-date-range` with From and To fields; the error goes under both.

**Keyboard.** In the grid: arrows move by day and week, Page Up and Page Down by month, Enter picks and closes, Escape closes and returns focus to the button. Weeks start on Monday.

**Errors.** "Use the format YYYY-MM-DD, for example 2027-01-15." / "Pick a To date after 2026-05-01."
