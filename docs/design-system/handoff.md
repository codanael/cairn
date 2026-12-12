# Hand-off

Everything a developer needs to rebuild Cairn's UI in Angular 22 standalone components with plain CSS: no UI library, no Tailwind, no icon font, no web font, nothing loaded from the network.

## Files

| File | What it is | Where it goes |
| --- | --- | --- |
| `project/handoff/tokens.css` | Every token as a CSS custom property, light on `:root` and `[data-theme="light"]`, dark on `[data-theme="dark"]` only; reduced-motion overrides; the `t-*` type classes | Cairn: `ui/src/tokens.css` (same output), imported first by `ui/src/styles.css` |
| `project/tokens.json` | The single source of the tokens | Edit here, then run `build-tokens-css.py` |
| `project/handoff/build-tokens-css.py` | Rebuilds `tokens.css` from `tokens.json` (Python 3, no packages) | Run after any token change, for both outputs: `python3 docs/design-system/handoff/build-tokens-css.py` and `… ui/src/tokens.css` |
| `project/components/bundle.css` | The component CSS, one section per component, marked `/* ===== Name ===== */` | Split by section (below) |
| `project/components/<Name>/preview.html` | Plain HTML example of each component with its class names, states and keyboard script | Copy the markup into the component template |
| `project/components/<Name>/README.md` | When to use it, markup, states, keyboard, copy | Read before building |
| Icons and Logos asset groups | The 31 Lucide SVGs and the Cairn mark | Inline in an icon component |

## Loading

- `styles.css` = `tokens.css` + the **Base**, **Shell**, **Page header**, **Detail layout**, **Button**, **Loading** and **Print** sections of `bundle.css`: about 22 kB in all, about 5 kB gzipped.
- Each other section goes into its standalone component's `styles` (each section is under 4 kB; the largest are Combobox 3.2 kB, Checkbox and radio 3.2 kB, Data table 3.1 kB, Charts 3.1 kB).
- Use `ViewEncapsulation.None` for these components, or keep the `c-` class names global: the CSS relies on descendant selectors and ARIA attributes, not on Angular's attribute scoping.
- Whole set: `tokens.css` 8.7 kB (2.1 kB gzipped) and `bundle.css` 58 kB (10 kB gzipped). Lazy routes load only their components' CSS.

## Theme

Set `data-theme="light"` or `data-theme="dark"` on `<html>` from the Display menu of the top bar (Light, Dark, System). For System, the app sets the attribute itself from `matchMedia('(prefers-color-scheme: dark)')`: `tokens.css` has no copy of the dark tokens under `prefers-color-scheme` (ADR 0061). Print always uses light colours: Cairn sets `data-theme="light"` while the page prints (`matchMedia('print')` and `beforeprint`). In Cairn, `ui/src/app/app.ts` does this, and `index.html` has no `data-theme` (light is the default of `:root`).

## Class names

- Blocks `c-<name>` (`c-btn`, `c-table`, `c-facts`), parts `c-<name>__<part>`, variants `c-<name>--<variant>`.
- States are native attributes or ARIA, not classes: `disabled`, `aria-disabled`, `aria-invalid`, `aria-busy`, `aria-expanded`, `aria-selected`, `aria-current`, `aria-pressed`, `aria-sort`, `aria-checked`. Bind them in Angular (`[attr.aria-invalid]="ctrl.invalid && ctrl.touched"`) and the style follows.
- A few states that have no ARIA equivalent use `is-*`: `is-selected` (table row), `is-active` (combobox option under the keyboard), `is-dragover`, `is-outside` (calendar), `is-winner` (value source), `is-num`, `is-select`, `is-actions`, `is-wrap` (table cells).
- Utilities: `u-sr-only`, `u-mono`, `u-num`, `u-muted`, `u-print-only`. Type classes from `tokens.css`: `t-page-title`, `t-section-title`, `t-body`, `t-mono`…
- Preview-only helpers start with `p-` and are not part of the system.

## Icons

Cairn has one file per icon, `ui/src/app/ui/icons/<name>.ts`, holding the inner elements of its SVG, and one standalone component, `ui/src/app/ui/icon.ts` (`<app-icon [icon]="search" />`), that draws the icon it is given. Never one map of all icons: every icon would then be in the first download. The component renders:

```html
<svg class="c-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
     stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">…</svg>
```

Sizes with `c-icon--sm` (14 px) and `c-icon--lg` (20 px). Keep the ISC notice of Lucide in the third-party licences file (`ui/public/third-party-licences.txt`).

## Behaviour to rebuild

The preview scripts show the expected keyboard behaviour; rebuild it with Angular CDK-free code or the CDK `a11y` package if it fits the budget:

- Roving tab index: Tabs, Tree, Menu, Date picker grid.
- `aria-activedescendant`: Combobox and Multi select.
- Native `<dialog>` with `showModal()`: Dialog and Drawer (focus trap, Escape and `::backdrop` come free); return focus to the opener on `close`.
- One toast region in the app root; one banner slot under the top bar.
- Delay loading states with the `.c-delayed` class, or start a 300 ms timer before showing them.

## Charts and graph

Draw them as SVG in Angular templates: compute coordinates in the component, bind `d`, `x`, `y`, `width`. Use the `c-chart__*` and `c-graph__*` classes so colours come from tokens and switch with the theme. Every chart gets a "Show as table" `details` with the same data; the impact graph sits above the impact list.
