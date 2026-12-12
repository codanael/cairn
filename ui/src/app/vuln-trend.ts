import { Component, computed, input } from '@angular/core';
import { TrendDay } from './api';

// The open exposures over time (ADR 0045): one line, drawn as plain SVG (no chart library, like the graph), with the
// numbers of every day in a table under it. The Vulnerabilities page loads this file on first use.

export const WIDTH = 640;
export const HEIGHT = 160;
const LEFT = 48;
const RIGHT = 8;
const TOP = 8;
const BOTTOM = 24;

/** One point of the line. */
export interface TrendPoint {
  x: number;
  y: number;
  day: string;
  open: number;
}

/** The drawing of the line: its path, its points, the top of the scale and the y of each grid line. */
export interface TrendGeometry {
  path: string;
  points: TrendPoint[];
  max: number;
  grid: { y: number; value: number }[];
}

/** A round top for the scale: 1, 2, 5, 10, 20, 50… at or above `n` (at least 1). */
export function niceMax(n: number): number {
  if (n <= 1) return 1;
  const base = 10 ** Math.floor(Math.log10(n));
  for (const step of [1, 2, 5, 10]) {
    if (step * base >= n) return step * base;
  }
  return 10 * base;
}

/** Places the days on the drawing: the first day on the left, the last on the right, 0 at the bottom. */
export function trendGeometry(days: Pick<TrendDay, 'day' | 'open'>[]): TrendGeometry {
  const max = niceMax(Math.max(0, ...days.map((d) => d.open)));
  const plotW = WIDTH - LEFT - RIGHT;
  const plotH = HEIGHT - TOP - BOTTOM;
  const step = days.length > 1 ? plotW / (days.length - 1) : 0;
  const points = days.map((d, i) => ({
    x: Math.round((LEFT + (days.length > 1 ? i * step : plotW / 2)) * 10) / 10,
    y: Math.round((TOP + plotH - (d.open / max) * plotH) * 10) / 10,
    day: d.day,
    open: d.open,
  }));
  const path = points.map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x},${p.y}`).join(' ');
  const grid = [0, max / 2, max].map((value) => ({ value, y: Math.round((TOP + plotH - (value / max) * plotH) * 10) / 10 }));
  return { path, points, max, grid };
}

/** "120 open exposures on 2026-12-09", the text a point gives on hover. */
export function pointText(p: Pick<TrendPoint, 'day' | 'open'>): string {
  return `${p.open} open exposure${p.open === 1 ? '' : 's'} on ${p.day}`;
}

/** "From 2026-09-11 to 2026-12-09: 120 open, 15 fewer than at the start." */
export function trendSummary(days: Pick<TrendDay, 'day' | 'open'>[]): string {
  if (days.length === 0) return '';
  const first = days[0];
  const last = days[days.length - 1];
  const diff = last.open - first.open;
  const change = diff === 0 ? 'as many as at the start' : `${Math.abs(diff)} ${diff > 0 ? 'more' : 'fewer'} than at the start`;
  return days.length === 1 ? `${last.day}: ${last.open} open.` : `From ${first.day} to ${last.day}: ${last.open} open, ${change}.`;
}

@Component({
  selector: 'app-vuln-trend',
  template: `
    @if (days().length === 0) {
      <p class="muted">No day counted yet. Cairn counts the open exposures every night.</p>
    } @else {
      <p id="trend-summary">{{ summary() }}</p>
      <svg
        class="trend"
        role="img"
        [attr.viewBox]="'0 0 ' + width + ' ' + height"
        [attr.width]="width"
        [attr.height]="height"
        aria-labelledby="trend-summary"
      >
        @for (g of geometry().grid; track g.value) {
          <line [attr.x1]="left" [attr.x2]="width - 8" [attr.y1]="g.y" [attr.y2]="g.y" stroke="var(--border)" stroke-width="1" />
          <text [attr.x]="left - 6" [attr.y]="g.y + 4" text-anchor="end" font-size="11" fill="var(--text-muted)">{{ g.value }}</text>
        }
        <path [attr.d]="geometry().path" fill="none" stroke="var(--text)" stroke-width="2" stroke-linejoin="round" />
        @for (p of geometry().points; track p.day) {
          <circle [attr.cx]="p.x" [attr.cy]="p.y" r="6" fill="transparent">
            <title>{{ point(p) }}</title>
          </circle>
        }
        <text [attr.x]="left" [attr.y]="height - 6" font-size="11" fill="var(--text-muted)">{{ days()[0].day }}</text>
        <text [attr.x]="width - 8" [attr.y]="height - 6" text-anchor="end" font-size="11" fill="var(--text-muted)">
          {{ days()[days().length - 1].day }}
        </text>
      </svg>
      <details>
        <summary>The numbers of each day</summary>
        <table id="trend-table">
          <caption class="visually-hidden">Open exposures per day, by severity</caption>
          <thead>
            <tr>
              <th scope="col">Day</th>
              <th scope="col">Open</th>
              <th scope="col">Known exploited</th>
              <th scope="col">Critical</th>
              <th scope="col">High</th>
              <th scope="col">Medium</th>
              <th scope="col">Low</th>
              <th scope="col">Other</th>
              <th scope="col">Not affected</th>
              <th scope="col">Opened</th>
              <th scope="col">Closed</th>
            </tr>
          </thead>
          <tbody>
            @for (d of newestFirst(); track d.day) {
              <tr>
                <th scope="row">{{ d.day }}</th>
                <td>{{ d.open }}</td>
                <td>{{ d.kev }}</td>
                <td>{{ d.severity.critical }}</td>
                <td>{{ d.severity.high }}</td>
                <td>{{ d.severity.medium }}</td>
                <td>{{ d.severity.low }}</td>
                <td>{{ d.severity.none + d.severity.unknown }}</td>
                <td>{{ d.dismissed }}</td>
                <td>{{ d.opened }}</td>
                <td>{{ d.closed }}</td>
              </tr>
            }
          </tbody>
        </table>
      </details>
    }
  `,
})
export class VulnTrend {
  readonly days = input.required<TrendDay[]>();

  protected readonly width = WIDTH;
  protected readonly height = HEIGHT;
  protected readonly left = LEFT;
  protected readonly geometry = computed(() => trendGeometry(this.days()));
  protected readonly summary = computed(() => trendSummary(this.days()));
  protected readonly newestFirst = computed(() => [...this.days()].reverse());
  protected readonly point = pointText;
}
