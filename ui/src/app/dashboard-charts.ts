import { Component, computed, input } from '@angular/core';

// The charts of the dashboards (ADR 0059), drawn as plain SVG with no chart library, like the vulnerability trend:
// horizontal bars in one colour with the number at the end of each bar, and a line for counts per month. Each chart
// has its numbers in a table too, for screen readers and for people who want the exact values: identity is never
// colour alone. No animation.

/** A round top for the scale: 1, 2, 5, 10, 20, 50… at or above `n` (at least 1). */
export function niceMax(n: number): number {
  if (n <= 1) return 1;
  const base = 10 ** Math.floor(Math.log10(n));
  for (const step of [1, 2, 5, 10]) {
    if (step * base >= n) return step * base;
  }
  return 10 * base;
}

/** One bar or one point: its label and its number. */
export interface ChartRow {
  label: string;
  count: number;
}

export const BAR_WIDTH = 640;
const LABEL_W = 220;
const NUMBER_W = 64;
const ROW_H = 24;
const BAR_H = 14;
const MAX_LABEL = 30;

/** One bar on the drawing. */
export interface Bar {
  label: string;
  short: string;
  count: number;
  y: number;
  width: number;
}

/** A label that fits the left column: cut with "…" past 30 characters (the full label is in its tooltip). */
export function shortLabel(label: string): string {
  return label.length > MAX_LABEL ? `${label.slice(0, MAX_LABEL - 1)}…` : label;
}

/** Places the bars: one row each, the longest bar for the largest number, a visible sliver for a number above 0. */
export function barGeometry(rows: ChartRow[]): { bars: Bar[]; height: number } {
  const max = Math.max(0, ...rows.map((r) => r.count));
  const plotW = BAR_WIDTH - LABEL_W - NUMBER_W;
  const bars = rows.map((r, i) => ({
    label: r.label,
    short: shortLabel(r.label),
    count: r.count,
    y: i * ROW_H,
    width: max === 0 || r.count === 0 ? 0 : Math.max(2, Math.round((r.count / max) * plotW * 10) / 10),
  }));
  return { bars, height: Math.max(ROW_H, rows.length * ROW_H) };
}

export const LINE_WIDTH = 640;
export const LINE_HEIGHT = 160;
const LEFT = 48;
const RIGHT = 12;
const TOP = 8;
const BOTTOM = 24;

/** One point of a line. */
export interface LinePoint {
  x: number;
  y: number;
  label: string;
  count: number;
}

/** Places the points of a line: the first on the left, the last on the right, 0 at the bottom. */
export function lineGeometry(rows: ChartRow[]): {
  path: string;
  points: LinePoint[];
  grid: { y: number; value: number }[];
} {
  const max = niceMax(Math.max(0, ...rows.map((r) => r.count)));
  const plotW = LINE_WIDTH - LEFT - RIGHT;
  const plotH = LINE_HEIGHT - TOP - BOTTOM;
  const step = rows.length > 1 ? plotW / (rows.length - 1) : 0;
  const yOf = (value: number) => Math.round((TOP + plotH - (value / max) * plotH) * 10) / 10;
  const points = rows.map((r, i) => ({
    x: Math.round((LEFT + (rows.length > 1 ? i * step : plotW / 2)) * 10) / 10,
    y: yOf(r.count),
    label: r.label,
    count: r.count,
  }));
  const path = points.map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x},${p.y}`).join(' ');
  const grid = [0, max / 2, max].map((value) => ({ value, y: yOf(value) }));
  return { path, points, grid };
}

/** "Linux: 12", the text of a bar or a point on hover. */
export function rowText(r: ChartRow): string {
  return `${r.label}: ${r.count}`;
}

/** Horizontal bars, one colour, the number at the end of each bar; the same numbers in a table for screen readers. */
@Component({
  selector: 'app-bar-chart',
  styles: `
    svg { max-width: 100%; height: auto; display: block; }
  `,
  template: `
    @if (rows().length === 0) {
      <p class="muted">No items.</p>
    } @else {
      <svg [attr.viewBox]="'0 0 ' + width + ' ' + geometry().height" [attr.width]="width" [attr.height]="geometry().height" aria-hidden="true">
        @for (b of geometry().bars; track $index) {
          <g>
            <title>{{ text(b) }}</title>
            <text [attr.x]="labelW - 8" [attr.y]="b.y + 16" text-anchor="end" font-size="12" fill="var(--ink)">{{ b.short }}</text>
            <rect [attr.x]="labelW" [attr.y]="b.y + 5" [attr.width]="b.width" [attr.height]="barH" fill="var(--link)" />
            <text [attr.x]="labelW + b.width + 6" [attr.y]="b.y + 16" font-size="12" fill="var(--ink)">{{ b.count }}</text>
          </g>
        }
      </svg>
      <table class="visually-hidden">
        <caption>{{ caption() }}</caption>
        <thead>
          <tr>
            <th scope="col">{{ keyHeader() }}</th>
            <th scope="col">Items</th>
          </tr>
        </thead>
        <tbody>
          @for (r of rows(); track $index) {
            <tr>
              <th scope="row">{{ r.label }}</th>
              <td>{{ r.count }}</td>
            </tr>
          }
        </tbody>
      </table>
    }
  `,
})
export class BarChart {
  readonly rows = input.required<ChartRow[]>();
  readonly caption = input.required<string>();
  readonly keyHeader = input('Value');

  protected readonly width = BAR_WIDTH;
  protected readonly labelW = LABEL_W;
  protected readonly barH = BAR_H;
  protected readonly geometry = computed(() => barGeometry(this.rows()));
  protected readonly text = rowText;
}

/** A line of counts per month, oldest first, with the numbers of each month in a table under it. */
@Component({
  selector: 'app-line-chart',
  styles: `
    svg { max-width: 100%; height: auto; display: block; }
  `,
  template: `
    @if (rows().length === 0) {
      <p class="muted">No items.</p>
    } @else {
      <svg [attr.viewBox]="'0 0 ' + width + ' ' + height" [attr.width]="width" [attr.height]="height" aria-hidden="true">
        @for (g of geometry().grid; track $index) {
          <line [attr.x1]="left" [attr.x2]="width - 12" [attr.y1]="g.y" [attr.y2]="g.y" stroke="var(--line)" stroke-width="1" />
          <text [attr.x]="left - 6" [attr.y]="g.y + 4" text-anchor="end" font-size="11" fill="var(--muted)">{{ g.value }}</text>
        }
        <path [attr.d]="geometry().path" fill="none" stroke="var(--link)" stroke-width="2" stroke-linejoin="round" />
        @for (p of geometry().points; track $index) {
          <circle [attr.cx]="p.x" [attr.cy]="p.y" r="3" fill="var(--link)" />
          <circle [attr.cx]="p.x" [attr.cy]="p.y" r="8" fill="transparent">
            <title>{{ text(p) }}</title>
          </circle>
        }
        <text [attr.x]="left" [attr.y]="height - 6" font-size="11" fill="var(--muted)">{{ rows()[0].label }}</text>
        <text [attr.x]="width - 12" [attr.y]="height - 6" text-anchor="end" font-size="11" fill="var(--muted)">
          {{ rows()[rows().length - 1].label }}
        </text>
      </svg>
      <details>
        <summary>The numbers of each month</summary>
        <table>
          <caption class="visually-hidden">{{ caption() }}</caption>
          <thead>
            <tr>
              <th scope="col">{{ keyHeader() }}</th>
              <th scope="col">Items</th>
            </tr>
          </thead>
          <tbody>
            @for (r of rows(); track $index) {
              <tr>
                <th scope="row">{{ r.label }}</th>
                <td>{{ r.count }}</td>
              </tr>
            }
          </tbody>
        </table>
      </details>
    }
  `,
})
export class LineChart {
  readonly rows = input.required<ChartRow[]>();
  readonly caption = input.required<string>();
  readonly keyHeader = input('Month');

  protected readonly width = LINE_WIDTH;
  protected readonly height = LINE_HEIGHT;
  protected readonly left = LEFT;
  protected readonly geometry = computed(() => lineGeometry(this.rows()));
  protected readonly text = rowText;
}
