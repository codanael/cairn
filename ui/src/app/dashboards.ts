import { Component, inject, input, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Title } from '@angular/platform-browser';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { DashboardData, DashboardSummary, SearchQuery, WidgetData, WidgetResult } from './api';
import { ApiError } from './api.service';
import { BarChart, ChartRow, LineChart } from './dashboard-charts';
import { DashboardsApi } from './dashboards-api';
import { Author } from './author';
import { errorText } from './format';
import { cellText, columnLabel } from './result-cells';
import { QUERY_PARAM, toAddress } from './search-query';
import { Chart } from './ui/chart';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Pill } from './ui/status';
import { Table, TableScroll } from './ui/table';
import { TableToolbar } from './ui/table-toolbar';

// The dashboards (roadmap 6.6, ADR 0059): the list, and one dashboard as a grid of two columns. Every number is
// computed when the page opens, among the items the user may read. The editor is a page of its own
// (dashboard-editor.ts), loaded on first use.

/** Who sees a dashboard, in words. */
export function sharedWith(d: Pick<DashboardSummary, 'visibility' | 'organization'>): string {
  if (d.visibility === 'everyone') {
    return 'Everyone';
  }
  if (d.visibility === 'organization') {
    return d.organization?.name ?? 'An organization';
  }
  return 'Only the owner';
}

/** A message for a failed load: the words of the server for a dashboard that is too slow, else the usual text. */
export function loadErrorText(e: unknown, what: string): string {
  if (e instanceof ApiError && e.status === 503 && e.message) {
    return `${e.message.charAt(0).toUpperCase()}${e.message.slice(1)}.`;
  }
  return errorText(e instanceof ApiError ? e.status : null, what);
}

/** The bars or points of a widget of groups: each group with its label ("Not set" for no value), then "Other". */
export function groupRows(d: WidgetData): ChartRow[] {
  const rows = (d.groups ?? []).map((g) => ({
    label: g.key === null ? 'Not set' : (g.label ?? g.key),
    count: g.count,
  }));
  if ((d.other ?? 0) > 0) {
    const n = d.other_groups ?? 0;
    rows.push({ label: `Other (${n} more ${n === 1 ? 'value' : 'values'})`, count: d.other ?? 0 });
  }
  return rows;
}

/** The points of a line of months, oldest first: only the months, never "Not set" or "Other", which are no month. */
export function monthRows(d: WidgetData): ChartRow[] {
  return (d.groups ?? []).filter((g) => g.key !== null).map((g) => ({ label: g.label ?? g.key ?? '', count: g.count }));
}

/** What a line of months leaves out (the earlier months past `top`, and the items with no date), in words; else null. */
export function offLineText(d: WidgetData): string | null {
  const other = d.other ?? 0;
  const unset = (d.groups ?? []).filter((g) => g.key === null).reduce((n, g) => n + g.count, 0);
  const left = other + unset;
  if (left === 0) {
    return null;
  }
  const what = other === 0 ? 'with no date' : unset === 0 ? 'of earlier months' : 'of earlier months or with no date';
  return `${itemsText(left)} ${what} ${left === 1 ? 'is' : 'are'} not on the line.`;
}

/** The errors per rule of a quality widget, as bars. */
export function qualityRows(d: WidgetData): ChartRow[] {
  return (d.rules ?? []).map((r) => ({ label: r.name, count: r.errors ?? 0 }));
}

/** A key of the stored definition of a widget, when it is there. */
function definitionKey(w: WidgetResult, key: string): unknown {
  const d = w.definition;
  return d !== null && typeof d === 'object' && !Array.isArray(d) ? (d as Record<string, unknown>)[key] : undefined;
}

/** Is the widget a line (counts per month drawn as a line)? */
export function isLine(w: WidgetResult): boolean {
  return definitionKey(w, 'chart') === 'line' && w.data?.by === 'month';
}

/** Where "See the items" goes: the search with the query of the widget, the saved search, or the data quality page. */
export function widgetLink(w: WidgetResult): { path: string; params: Record<string, string> } | null {
  if (w.kind === 'quality') {
    return { path: '/quality', params: {} };
  }
  const saved = definitionKey(w, 'saved_query');
  if (typeof saved === 'string') {
    return { path: `/saved-searches/${saved}`, params: {} };
  }
  const query = definitionKey(w, 'query');
  if (query !== null && typeof query === 'object' && !Array.isArray(query)) {
    return { path: '/search', params: { [QUERY_PARAM]: toAddress(query as SearchQuery) } };
  }
  return null;
}

/** "27 items", "1 item". */
export function itemsText(n: number | null | undefined): string {
  const count = n ?? 0;
  return `${count} ${count === 1 ? 'item' : 'items'}`;
}

/** The numbers of one widget: a number, bars or a line with their numbers, rows, or the errors per rule; or what needs
 * a fix. Under the title the page gives it. Also the preview of the editor. */
@Component({
  selector: 'app-widget-body',
  imports: [BarChart, Chart, LineChart, Message, RouterLink, Table, TableScroll],
  styles: `
    p.muted { margin: var(--space-1) 0 0; font-size: 13px; }
    .see { margin: var(--space-3) 0 0; }
  `,
  template: `
    @let w = widget();
    @if (w.needs_fix || !w.data) {
      <p appMessage kind="error">Needs a fix: {{ w.problem }}</p>
    } @else {
      @switch (w.kind) {
        @case ('count') {
          <div appChart>
            <p class="number c-tile__value">{{ w.data.total }}</p>
            <p class="c-tile__trend">{{ w.data.total === 1 ? 'item' : 'items' }}</p>
          </div>
        }
        @case ('groups') {
          @if (line(w)) {
            <app-line-chart [rows]="months(w.data)" [caption]="w.title + ', items per month'" />
            @if (offLine(w.data); as left) {
              <p class="muted">{{ left }}</p>
            }
          } @else {
            <app-bar-chart [rows]="groups(w.data)" [caption]="w.title + ', items per ' + (w.data.label ?? 'value').toLowerCase()" [keyHeader]="w.data.label ?? 'Value'" />
          }
          <p class="muted">{{ items(w.data.total) }} in all.</p>
        }
        @case ('list') {
          <div appTableScroll [label]="(w.title || 'Widget') + ', the first items'">
          <table appTable>
            <caption class="visually-hidden">{{ w.title }}</caption>
            <thead>
              <tr>
                @for (c of w.data.columns ?? []; track c) {
                  <th scope="col">{{ column(c) }}</th>
                }
              </tr>
            </thead>
            <tbody>
              @for (item of w.data.items ?? []; track item.id) {
                <tr>
                  @for (c of w.data.columns ?? []; track c; let first = $first) {
                    @if (first) {
                      <th scope="row"><a class="c-table__primary" [routerLink]="['/cis', item.id]">{{ cell(c, item.cells[c]) }}</a></th>
                    } @else {
                      <td>{{ cell(c, item.cells[c]) }}</td>
                    }
                  }
                </tr>
              }
            </tbody>
          </table>
          </div>
          <p class="muted">{{ (w.data.items ?? []).length }} of {{ items(w.data.total) }}.</p>
        }
        @case ('quality') {
          @if (!w.data.day) {
            <p class="muted">The data quality rules have not run yet.</p>
          } @else {
            <app-bar-chart [rows]="quality(w.data)" [caption]="w.title + ', errors per rule'" keyHeader="Rule" />
            <p class="muted">At the run of {{ w.data.day }}.</p>
          }
        }
      }
    }
    @if (link(w); as l) {
      <p class="see"><a [routerLink]="l.path" [queryParams]="l.params">{{ w.kind === 'quality' ? 'See data quality' : 'See the items' }}</a></p>
    }
  `,
})
export class WidgetBody {
  readonly widget = input.required<WidgetResult>();
  protected readonly groups = groupRows;
  protected readonly months = monthRows;
  protected readonly offLine = offLineText;
  protected readonly quality = qualityRows;
  protected readonly line = isLine;
  protected readonly link = widgetLink;
  protected readonly items = itemsText;
  protected readonly column = columnLabel;
  protected readonly cell = cellText;
}

/** The page "Dashboards": the user's dashboards and those shared with them, the starred ones first. */
@Component({
  selector: 'app-dashboards',
  imports: [Loading, Message, PageHeader, Pill, RouterLink, Table, TableScroll, TableToolbar],
  host: { class: 'c-page--list' },
  template: `
    <header appPageHeader heading="Dashboards">
      <ng-container ngProjectAs="[pageMeta]"><span>Your dashboards and the dashboards shared with you. A star puts a dashboard in "My dashboards" on the list of items.</span></ng-container>
      <ng-container ngProjectAs="[pageActions]"><a class="c-btn c-btn--primary" routerLink="/dashboards/new">New dashboard</a></ng-container>
    </header>
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (list(); as l) {
      @if (l.length === 0) {
        <p class="c-empty__text">No dashboards yet.</p>
      } @else {
        <div appTableToolbar>
          <p class="c-table-toolbar__count">{{ l.length === 1 ? '1 dashboard' : l.length + ' dashboards' }}</p>
        </div>
        <div appTableScroll label="Dashboards">
        <table appTable>
          <caption class="visually-hidden">
            Dashboards
          </caption>
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Owner</th>
              <th scope="col">Shared with</th>
              <th scope="col" class="is-num">Widgets</th>
              <th scope="col">Star</th>
            </tr>
          </thead>
          <tbody>
            @for (d of l; track d.code) {
              <tr>
                <th scope="row">
                  <a class="c-table__primary" [routerLink]="['/dashboards', d.code]">{{ d.name }}</a>
                  @if (d.needs_fix) {
                    {{ ' ' }}<span appPill>Needs a fix</span>
                  }
                </th>
                <td>{{ d.mine ? 'You' : d.owner_name }}</td>
                <td>{{ shared(d) }}</td>
                <td class="is-num">{{ d.widget_count }}</td>
                <td>
                  <button type="button" class="link" [attr.aria-pressed]="!!d.favourite" (click)="star(d)" [attr.aria-label]="(d.favourite ? 'Remove the star of ' : 'Star ') + d.name">
                    {{ d.favourite ? 'Starred' : 'Star' }}
                  </button>
                </td>
              </tr>
            }
          </tbody>
        </table>
        </div>
      }
      @if (starError(); as e) {
        <p appMessage kind="error" role="alert">{{ e }}</p>
      }
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class Dashboards {
  private readonly api = inject(DashboardsApi);
  private readonly author = inject(Author);
  protected readonly list = signal<DashboardSummary[] | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly starError = signal<string | null>(null);
  protected readonly shared = sharedWith;

  constructor() {
    this.api.list().then(
      (l) => this.list.set(l.items),
      (e) => this.error.set(loadErrorText(e, 'The dashboards')),
    );
  }

  protected async star(d: DashboardSummary): Promise<void> {
    this.starError.set(null);
    try {
      const on = await this.api.star(d.code, !d.favourite, { actor: this.author.name() });
      this.list.update((l) => l && l.map((x) => (x.code === d.code ? { ...x, favourite: on } : x)));
    } catch {
      this.starError.set('The star could not be changed.');
    }
  }
}

/** One dashboard: its widgets in a grid of two columns, each with its number, bars, line or rows. */
@Component({
  selector: 'app-dashboard',
  imports: [Loading, Message, PageHeader, RouterLink, WidgetBody],
  host: { class: 'c-page--list' },
  styles: `
    .grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-8) var(--space-10); margin-top: var(--space-6); }
    @media (max-width: 1100px) { .grid { grid-template-columns: minmax(0, 1fr); } }
    .grid > section { min-width: 0; }
    .grid > section > h2 { margin-top: 0; }
    @media print { .grid > section { break-inside: avoid; } }
  `,
  template: `
    @if (loadError(); as message) {
      <header appPageHeader heading="Dashboard"></header>
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (dashboard(); as d) {
      <p class="c-back"><a routerLink="/dashboards">← All dashboards</a></p>
      <header appPageHeader [heading]="d.name">
        <ng-container ngProjectAs="[pageMeta]">
          @if (d.description) {
            <span>{{ d.description }}</span>
          }
          <span class="about">Owner: {{ d.mine ? 'you' : d.owner_name }}. Shared with: {{ shared(d) }}. Counted now, among the items you may read.</span>
        </ng-container>
        <ng-container ngProjectAs="[pageActions]">
          <button type="button" class="link" [attr.aria-pressed]="!!d.favourite" (click)="star(d)">{{ d.favourite ? 'Remove the star' : 'Star' }}</button>
          <a routerLink="/dashboards/new" [queryParams]="{ from: d.code }">Save a copy</a>
          @if (d.may_change) {
            <a class="c-btn c-btn--primary" [routerLink]="['/dashboards', d.code, 'edit']">Edit</a>
          }
        </ng-container>
      </header>
      @if (starError(); as e) {
        <p appMessage kind="error" role="alert">{{ e }}</p>
      }
      @if (d.widgets.length === 0) {
        <p class="c-empty__text">This dashboard has no widgets.</p>
      }
      <div class="grid">
        @for (w of d.widgets; track w.position) {
          <section [attr.aria-labelledby]="'widget-' + w.position">
            <h2 [id]="'widget-' + w.position">{{ w.title || 'Widget ' + (w.position + 1) }}</h2>
            <app-widget-body [widget]="w" />
          </section>
        }
      </div>
    } @else {
      <header appPageHeader heading="Dashboard"></header>
      <p appLoading>Loading…</p>
    }
  `,
})
export class DashboardPage {
  private readonly api = inject(DashboardsApi);
  private readonly author = inject(Author);
  private readonly pageTitle = inject(Title);
  protected readonly dashboard = signal<DashboardData | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly starError = signal<string | null>(null);
  protected readonly code = signal('');
  protected readonly shared = sharedWith;

  constructor() {
    inject(ActivatedRoute)
      .paramMap.pipe(takeUntilDestroyed())
      .subscribe((params) => this.load(params.get('code') ?? ''));
  }

  private load(code: string): void {
    this.code.set(code);
    this.dashboard.set(null);
    this.loadError.set(null);
    this.starError.set(null);
    this.api.data(code).then(
      (d) => {
        if (this.code() === code) {
          this.dashboard.set(d);
          this.pageTitle.setTitle(`${d.name} · Dashboard · Cairn`);
        }
      },
      (e) => {
        if (this.code() === code) {
          this.loadError.set(loadErrorText(e, 'The dashboard'));
        }
      },
    );
  }

  protected async star(d: DashboardData): Promise<void> {
    this.starError.set(null);
    try {
      const on = await this.api.star(d.code, !d.favourite, { actor: this.author.name() });
      this.dashboard.update((x) => x && { ...x, favourite: on });
    } catch {
      this.starError.set('The star could not be changed.');
    }
  }
}
