# Cairn design system

Cairn is an on-premises CMDB: tables, facts, links. People use it for hours a day to answer one question fast: when a CVE is published, which business services are at risk, and who owns them? This system keeps that work calm, dense and legible, on plain HTML and CSS, with no UI library, no web font and no network at run time.

## Principles

1. **Plain is the goal.** Tables, facts and links do the work. Nothing is there to decorate.
2. **Every colour has a job.** Grey for structure, one teal accent for "act here" and "you are here", state colours only for states. No colour carries meaning alone.
3. **Mark only what needs action.** A failed sync, a CVE match, a job in error get a pill. Normal states get plain text or nothing.
4. **Dense, never cramped.** 14 px text, 32 px rows by default, a 4 px grid, and a comfortable density one click away.
5. **The keyboard is a first-class input.** Every control is reachable, every focus is seen, every overlay gives focus back.
6. **Name the task and the data.** Short, literal labels in sentence case. Never our stack, our API or how data is stored.
7. **Motion and borders explain.** Movement shows a change of state, a border shows a boundary or a level. Nothing glows, floats or fades for effect.

## Content

**Voice.** Plain, short, literal. Write for an operations engineer reading fast in their second language: one idea per sentence, no idioms, no marketing words (elevate, seamless, unleash, supercharge, powerful).

**Casing.** Sentence case everywhere: titles, buttons, menu items, column headers ("End of support", not "End Of Support"). Product and organization names keep their own casing ("PostgreSQL", "Retail Banking").

**Buttons and menu items** start with a verb and name the object when the page has more than one: "Save", "Add relationship", "Delete item", "Export", "Clear filters". Never "Submit", "OK", "Yes", "Click here".

**Labels** name the data: "Owner", "IP addresses", "Business criticality". No colons in labels. Hints say what the label cannot (a format, a consequence) and never repeat a button.

**Errors** say what happened, then what to do:

- "Choose an owner. Every critical item needs one person who answers for it."
- "The import stopped at row 214. Row 214 has no value in the Name column. Add a name or delete the row, then import the file again."
- "servers.xlsx is not a CSV file. Save it as CSV (comma separated) and drop it again."
Never a bare code, never "Something went wrong", never blame ("You entered an invalid…").

**Empty states** say what is missing and offer one action: "No relationships yet. Add what this database depends on and what uses it…" + "Add relationship".

**Numbers and dates.** Thousands separators (4,812), tabular figures in tables. Dates `YYYY-MM-DD`, times `HH:MM` 24-hour, always UTC: "(UTC)" in column headers, "UTC" after a lone time. Counts agree with their noun: "1 item", "2 items".

**End of support** is plain text with the date: "Supported 2028-11-09", "Ends soon 2027-01-12", "Ended 2026-11-12", "Not known". Only "Ended" uses `error-text`.

**Our stack stays out of copy.** Say "Set by the vCenter sync", not "Populated from the sync connector table". Say "through the API" only in history, where people need the origin.

**French (roadmap 7.5).** Every label, button and column must survive 30% more text: no fixed-width buttons, tabs scroll sideways, navigation is 248 px wide, form labels sit above fields. Keep strings whole (no sentences built from pieces) so they can be translated.

## Colour

Use the semantic tokens in product code; the `gray-*` and `teal-*` primitives exist only to build them. Every token has a light and a dark value; the dark theme is chosen, not inverted.

| Job | Tokens |
| --- | --- |
| Surfaces | `bg-surface` content, `bg-app` side navigation, `bg-sunken` read-only values and wells, `bg-raised` overlays (with a shadow), `bg-hover` and `bg-hover-subtle` hover, `bg-inverse` toasts and tooltips, `bg-backdrop` behind dialogs |
| Text | `text-strong` titles and headings, `text` body and values, `text-muted` labels, hints, headers, `text-disabled` disabled controls only, `text-inverse` on `bg-inverse`, `text-link` links |
| Accent (teal) | `accent` primary button, checked controls, current tab, `accent-hover`, `accent-soft` selected rows and current nav item, `text-on-accent` on an accent fill |
| Focus | `focus-ring`: 2 px solid ring, 2 px gap, on every surface |
| Borders | `border-subtle` row dividers, `border` section and panel edges, `border-control` input and checkbox edges (3:1), `border-control-hover` |
| States | `error-*`, `warning-*`, `success-*`, `info-*`, each with `-text`, `-bg` (soft background), `-border` and `-fill` (icons, strong marks) |
| Criticality | `crit-low`, `crit-medium` (grey), `crit-high`, `crit-critical`, `crit-track` (empty bars) |
| Data | `data-1` main series, `data-2` comparison (dashed), `data-grid` gridlines, `graph-edge`, `graph-node`, `graph-root` |

Rules:

- Set body text in `text` on `bg-surface`; labels and secondary lines in `text-muted`. Never lighter text for content people must read.
- Use `accent` for at most one primary button per view. Never use `accent` for text: links are `text-link`.
- State colours only appear with an icon and a word. `success-*` is for toasts and messages, never for "OK" pills.
- No colour per organization, per class or per person.
- Text on a filled colour uses its `text-on-*` token, never a literal white.

**Contrast (WCAG 2.2 AA).** Every text token holds 4.5:1 on the surfaces its note names, in both themes; borders of controls, the focus ring and chart marks hold 3:1.

| Foreground | Background | Light | Dark | Needs |
| --- | --- | --- | --- | --- |
| `text-strong` | `bg-surface` | 18.5 | 15.5 | 4.5 |
| `text` | `bg-surface` | 13.4 | 13.3 | 4.5 |
| `text` | `accent-soft` | 12.0 | 12.9 | 4.5 |
| `text-muted` | `bg-surface` | 6.9 | 8.8 | 4.5 |
| `text-muted` | `bg-raised` | 6.9 | 7.8 | 4.5 |
| `text-muted` | `bg-hover` | 5.8 | 6.9 | 4.5 |
| `text-link` | `bg-surface` | 8.3 | 7.3 | 4.5 |
| `text-link` | `accent-soft` | 7.5 | 7.1 | 4.5 |
| `text-on-accent` | `accent` | 6.4 | 5.6 | 4.5 |
| `text-on-error` | `error-fill` | 5.5 | 6.2 | 4.5 |
| `text-inverse` | `bg-inverse` | 17.2 | 15.4 | 4.5 |
| `error-text` | `error-bg` | 5.7 | 7.9 | 4.5 |
| `warning-text` | `warning-bg` | 6.2 | 8.3 | 4.5 |
| `success-text` | `success-bg` | 5.8 | 8.9 | 4.5 |
| `info-text` | `info-bg` | 6.4 | 8.1 | 4.5 |
| `focus-ring` | `bg-surface` | 8.3 | 7.3 | 3 |
| `focus-ring` | `accent-soft` | 7.5 | 7.1 | 3 |
| `border-control` | `bg-surface` | 4.8 | 5.6 | 3 |
| `accent` | `bg-surface` | 6.4 | 5.2 | 3 |
| `crit-low` | `bg-surface` | 4.8 | 3.2 | 3 |
| `crit-medium` | `bg-surface` | 9.9 | 7.4 | 3 |
| `crit-high` | `bg-surface` | 3.7 | 10.0 | 3 |
| `crit-critical` | `bg-surface` | 7.5 | 5.1 | 3 |
| `data-1` | `bg-surface` | 6.4 | 7.3 | 3 |

## Business criticality

Four levels, always in this order: Critical, High, Medium, Low (plus "Not set"). Show the word and a meter of four rising bars with 1 to 4 filled (`c-crit`). Low and Medium are grey; High (`crit-high`) and Critical (`crit-critical`) carry colour, and Critical's word is set in 600. High and Critical differ in lightness as well as hue, so stacked charts stay readable with colour-blindness. In charts and legends, the meter is the key.

## Status marks

- **Pill** (`c-pill`): only for a state that needs action: "CVE match", "Sync failed", "Job error", "No owner". Never "Active", "Synced", "OK".
- **End of support** (`c-eos`): plain text with the date, only "Ended" in `error-text`.
- **Organization tag** (`c-org`): neutral, name only; the `lock` icon marks shared IT infrastructure (read only).
- **Hidden item** (`c-hidden-item`): dashed, `eye-off`, "Hidden item": an item of another organization. Never its name.

## Type

System fonts only: `--font-sans` (system-ui, Segoe UI, Roboto, Noto Sans, Liberation Sans…) and `--font-mono` (ui-monospace, Cascadia Mono, SF Mono, Menlo, Consolas, Liberation Mono…). No custom font file: nothing to download, nothing to host, native rendering on every workstation.

| Style | Size / line | Weight | Use |
| --- | --- | --- | --- |
| `t-display` | 28 / 36 | 600 | Number tiles, printed report title |
| `t-page-title` | 20 / 28 | 600 | The page h1 |
| `t-section-title` | 16 / 24 | 600 | h2: sections, dialog and drawer titles |
| `t-subsection-title` | 14 / 20 | 600 | h3: groups inside a section |
| `t-body` | 14 / 20 | 400 | Everything else: text, cells, controls |
| `t-body-strong` | 14 / 20 | 600 | Item names in rows, emphasis |
| `t-small` | 13 / 18 | 400 | Column headers, breadcrumbs, meta lines |
| `t-caption` | 12 / 16 | 400 | Hints, axis labels, pills. Never smaller |
| `t-mono` | 13 / 20 | 400 | CVE ids, versions, IP addresses, hostnames, serials only |

Weights: 400 and 600 (500 for buttons, labels and tabs). Monospace never sets labels or headings, and never sits above a heading as an eyebrow. Numbers in tables use tabular figures (`u-num`, `.is-num`).

## Space, shape, depth

- **Spacing** on a 4 px grid: `space-1` 4 · `space-2` 8 · `space-3` 12 · `space-4` 16 · `space-5` 20 · `space-6` 24 · `space-8` 32 · `space-10` 40 · `space-12` 48 · `space-16` 64. Page sides `space-6`; between sections `space-8`; between fields `space-4`.
- **Radius** stays small: `radius-sm` 2 px (checkboxes, bars), `radius-md` 4 px (controls, pills), `radius-lg` 6 px (overlays). `radius-full` only for switches and spinners.
- **Borders**: `stroke-1` (1 px) for every rule and edge; `stroke-2` (2 px) for focus, the current tab and invalid fields. A border shows a boundary or a level, never decoration.
- **Elevation**: nothing in the page casts a shadow. `shadow-1` for menus, lists, popovers, toasts; `shadow-2` for dialogs and drawers. No cards inside cards, no grids of identical rounded cards: sections are separated by space and hairlines.
- **Layers** (`z-*`): sticky 10, shell 20, dropdown 30, drawer 40, dialog 50, toast 60, skip link 70.
- **Motion** shows a state change only: `duration-fast` 100 ms (hover, ticks), `duration-base` 160 ms (expand, menus, switch), `duration-slow` 220 ms (drawer, toast), easing `ease-standard`. With `prefers-reduced-motion: reduce` the durations drop to 0 and skeletons stop pulsing.
- **Loading** shows only after `delay-loading` (300 ms): wrap skeletons and spinners in `.c-delayed`.
- **Density**: tables are compact by default (`row-compact` 32 px) with a switch to comfortable (`row-comfortable` 40 px), remembered per person. Controls are `control-md` 32 px, `control-sm` 28 px in toolbars.

## Iconography

Lucide icons (lucide-static 0.460.0, ISC license), copied as inline SVG, single 2 px stroke on a 24 grid, drawn in `currentColor`; 16 px by default, 14 px in small controls, 20 px in messages and the top bar. Only where an icon makes a control clearer; never on navigation items, headings or column headers. No icon font, no emoji.

| Icon | Job |
| --- | --- |
| `search` | Global search, table and list search |
| `chevron-down` | Select, combobox, menu button; open nav group |
| `chevron-right` | Closed tree node and nav group |
| `chevron-left` | Previous page, previous month |
| `x` | Close dialog, drawer, toast; remove a chip or value |
| `plus` | Add filter, add relationship, add item (with the word) |
| `check` | Checkbox tick, selected option |
| `minus` | Indeterminate checkbox |
| `ellipsis` | More actions |
| `arrow-up`, `arrow-down`, `arrow-up-down` | Sort direction; trend in number tiles |
| `columns-3` | Column chooser |
| `triangle-alert` | Warning message, banner, pill |
| `circle-alert` | Error message, field error, error pill |
| `info` | Info message, banner, "where does this value come from" |
| `circle-check` | Success toast and message |
| `calendar` | Date field |
| `upload` | File drop zone |
| `eye-off` | Hidden item |
| `lock` | Shared (read-only) infrastructure, value set by a source |
| `printer` | Print |
| `download` | Export |
| `pencil` | Edit |
| `trash-2` | Delete in menus and the delete dialog |
| `copy` | Copy an identifier |
| `external-link` | Link to another site |
| `panel-left` | Hide or show navigation |
| `building-2` | Organization scope |
| `bell` | Notifications in the top bar (with the count) |
| `log-out` | "Sign out" in the top bar of a very narrow window |
| `circle-user` | User menu |
| `menu` | Open navigation below 1024 px |

**The mark.** Four stacked stones, single ink: `accent` in the app (`cairn-mark.svg`), `teal-300` on dark grounds (`cairn-mark-on-dark.svg`), near-black for print (`cairn-mark-black.svg`). Set "Cairn" next to it in `--font-sans` 600. The mark is never animated, outlined, or put in a coloured tile.

## Accessibility

WCAG 2.2 AA. Keep the skip link, focus outlines, ARIA trees and live regions Cairn already has.

- Focus: `:focus-visible` draws a 2 px `focus-ring` with a 2 px gap on every control; never remove it without a replacement.
- Keyboard: each component's guideline lists its keys. Overlays trap focus and return it to the opener; Escape closes them.
- No meaning from colour alone: criticality has a word and bar count, states have an icon and a word, chart series differ by dash and labels, selected rows have a checked box.
- Live regions: result counts, the pagination range, toasts (`role="status"`), errors that appear (`role="alert"`).
- Targets: 28 px minimum for pointer targets in dense toolbars, 32 px elsewhere.
- Charts and the impact graph have a table with the same data.

## Print

A CI page prints its header, side facts, every tab panel (relationships, impact list and graph, history) with their titles, without navigation, buttons, filters or pagination, in light colours whatever the theme. Table headers repeat on each page; truncated values print in full. Add a `.u-print-only` line at the top: "Printed from Cairn on 2026-12-09 15:42 UTC by Marie Laurent".
