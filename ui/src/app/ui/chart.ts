import { ChangeDetectionStrategy, Component, ViewEncapsulation } from '@angular/core';

/**
 * The frame of a chart (docs/design-system/components/BarChart, LineChart, NumberTile): the page draws its own SVG
 * inside and gives its parts these classes. Colours come from the data tokens: `c-chart__bar` and `c-chart__line` in
 * `--data-1` (a second series in `--data-2`, dashed), `c-chart__grid` in `--data-grid`, `c-chart__label` and
 * `c-chart__tick` for the words and numbers, `c-chart__dot` on a point, `c-chart__hit` for the transparent area
 * that holds a tooltip. The numbers are in a table too (`details.c-chart-table`, or a hidden table): a chart is
 * never the only way to read them. A big number is `p.number.c-tile__value`; a strip of them is `div.c-tiles`.
 *
 * `<div appChart><svg aria-hidden="true">…<rect class="c-chart__bar" …/>…</svg><details class="c-chart-table">…</details></div>`
 */
@Component({
  selector: 'div[appChart]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-chart' },
  template: '<ng-content />',
  styles: `
    .c-chart { display: grid; gap: var(--space-2); min-width: 0; }
    .c-chart > svg { display: block; max-width: 100%; height: auto; overflow: visible; font-family: var(--font-sans); }
    .c-chart__grid { stroke: var(--data-grid); stroke-width: 1; }
    .c-chart__axis { stroke: var(--border); stroke-width: 1; }
    .c-chart__tick { fill: var(--text-muted); font-size: 11px; font-variant-numeric: tabular-nums; }
    .c-chart__label { fill: var(--text); font-size: 12px; font-variant-numeric: tabular-nums; }
    .c-chart__bar { fill: var(--data-1); }
    .c-chart__bar--2 { fill: var(--data-2); }
    .c-chart__line { fill: none; stroke: var(--data-1); stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; }
    .c-chart__line--2 { stroke: var(--data-2); stroke-dasharray: 4 3; }
    .c-chart__dot { fill: var(--bg-surface); stroke: var(--data-1); stroke-width: 2; }
    .c-chart__hit { fill: transparent; }
    .c-chart-table summary { width: max-content; font-size: 13px; color: var(--text-link); cursor: pointer; }
    .c-chart-table[open] summary { margin-bottom: var(--space-2); }
    .c-tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); border-top: var(--stroke-1) solid var(--border); border-bottom: var(--stroke-1) solid var(--border); }
    .c-tile { display: grid; gap: var(--space-1); align-content: start; padding: var(--space-4) var(--space-5) var(--space-4) 0; }
    .c-tile + .c-tile { padding-left: var(--space-5); border-left: var(--stroke-1) solid var(--border); }
    .c-tile__label { margin: 0; color: var(--text-muted); font-size: 13px; }
    .c-tile__value { margin: 0; font-size: 28px; line-height: 36px; font-weight: 600; letter-spacing: -0.01em; color: var(--text-strong); font-variant-numeric: tabular-nums; }
    .c-tile__trend { margin: 0; font-size: 13px; color: var(--text-muted); }
    @media print {
      .c-chart > svg { break-inside: avoid; }
      .c-chart-table { display: none; }
    }
  `,
})
export class Chart {}
