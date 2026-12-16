import { DatePipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, ParamMap, Router, RouterLink } from '@angular/router';
import { ApiCall } from './api';
import { ApiCallQuery, ApiError, ApiService } from './api.service';
import { errorText } from './format';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Table, TableScroll } from './ui/table';
import { TableToolbar } from './ui/table-toolbar';

// Kept here too for the older imports (tests).
export { API_LOG_ROLES, apiLogReaders, mayReadApiLog } from './api-log-access';
const LIMIT = 50;

/** The choices of the result filter, and the statuses each one asks for. */
export const RESULTS: { value: string; label: string; statuses: number[] }[] = [
  { value: 'refused', label: 'Refused (401 or 403)', statuses: [401, 403] },
  ...[200, 201, 204, 400, 404, 409, 422, 500, 503].map((code) => ({ value: String(code), label: String(code), statuses: [code] })),
];

export interface ApiLogFilters {
  actor: string;
  /** `?ci=`: only the calls on this item (the link "API calls on this item" of the item page). */
  ci?: string;
  route: string;
  result: string;
  /** Days, `yyyy-mm-dd`, UTC, both included. */
  from: string;
  to: string;
  offset: number;
}

const DAY = /^\d{4}-\d{2}-\d{2}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function filtersOf(params: ParamMap): ApiLogFilters {
  const day = (name: string) => {
    const value = params.get(name) ?? '';
    return DAY.test(value) ? value : '';
  };
  const result = params.get('result') ?? '';
  const offset = Number(params.get('offset') ?? '0');
  return {
    actor: params.get('actor') ?? '',
    ...(UUID.test(params.get('ci') ?? '') ? { ci: params.get('ci') ?? '' } : {}),
    route: params.get('route') ?? '',
    result: RESULTS.some((r) => r.value === result) ? result : '',
    from: day('from'),
    to: day('to'),
    offset: Number.isInteger(offset) && offset > 0 ? offset : 0,
  };
}

/** The API query of the filters. Days are UTC; the `to` day is included, so the query ends the next midnight. */
export function queryOf(f: ApiLogFilters): ApiCallQuery {
  const query: ApiCallQuery = { limit: LIMIT, offset: f.offset };
  if (f.actor.trim()) {
    query.actor = f.actor.trim();
  }
  if (f.ci) {
    query.ci_id = f.ci;
  }
  if (f.route.trim()) {
    query.route = f.route.trim();
  }
  const result = RESULTS.find((r) => r.value === f.result);
  if (result) {
    query.status = result.statuses;
  }
  if (f.from) {
    query.from = `${f.from}T00:00:00Z`;
  }
  if (f.to) {
    const next = new Date(`${f.to}T00:00:00Z`);
    next.setUTCDate(next.getUTCDate() + 1);
    query.to = next.toISOString();
  }
  return query;
}

/** `ci_id: 0193…` for each parameter of the route. */
export function paramsText(call: Pick<ApiCall, 'path_params'>): string {
  return Object.entries(call.path_params)
    .map(([name, value]) => `${name}: ${value}`)
    .join(', ');
}

/** The log of changes made through the API and of refused calls (`/api-log`), for administrators and the RSSI. */
@Component({
  selector: 'app-api-log',
  imports: [DatePipe, RouterLink, Loading, Message, PageHeader, Table, TableScroll, TableToolbar],
  host: { class: 'c-page--list' },
  styles: `
    .c-api-log__filters { align-items: flex-end; }
    .c-api-log__filters .actions { margin: 0; }
    .c-api-log__item { margin: 0 0 var(--space-3); }
    .c-api-log__pages { display: flex; gap: var(--space-4); padding: var(--space-3) 0; }
  `,
  template: `
    <header appPageHeader heading="API log">
      <ng-container ngProjectAs="[pageMeta]">
        <span>Every change made through the API, and every refused call, newest first. Times are in UTC.</span>
      </ng-container>
    </header>

    <form class="filters c-api-log__filters" (submit)="apply($event, actor.value, route.value, result.value, from.value, to.value)">
      <label>
        Who
        <input #actor name="actor" type="text" [value]="filters().actor" />
      </label>
      <label>
        Route
        <input #route name="route" type="text" [value]="filters().route" />
      </label>
      <label>
        Result
        <select #result name="result">
          <option value="" [selected]="!filters().result">All results</option>
          @for (r of results; track r.value) {
            <option [value]="r.value" [selected]="r.value === filters().result">{{ r.label }}</option>
          }
        </select>
      </label>
      <label>
        From (UTC)
        <input #from name="from" type="date" [value]="filters().from" />
      </label>
      <label>
        To (UTC)
        <input #to name="to" type="date" [value]="filters().to" />
      </label>
      <div class="actions"><button type="submit" class="primary">Show</button></div>
    </form>

    @if (filters().ci; as ci) {
      <p class="c-api-log__item" id="api-log-item">
        Only the calls on one item. <a [routerLink]="['/cis', ci]">Back to the item</a> ·
        <a routerLink="/api-log" [queryParams]="{ ci: null, offset: null }" queryParamsHandling="merge">Calls on every item</a>
      </p>
    }
    @if (failure(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (calls(); as list) {
      <div appTableToolbar [density]="list.length > 0">
        <p class="c-table-toolbar__count" aria-live="polite">
          @if (list.length === 0) {
            No calls match.
          } @else {
            Calls {{ filters().offset + 1 }}–{{ filters().offset + list.length }}
          }
        </p>
      </div>
      @if (list.length > 0) {
        <div appTableScroll label="Calls" [top]="filters().offset">
          <table appTable>
            <caption class="visually-hidden">
              Calls, newest first
            </caption>
            <thead>
              <tr>
                <th scope="col">Time (UTC)</th>
                <th scope="col">Who</th>
                <th scope="col">Call</th>
                <th scope="col" class="is-num">Result</th>
                <th scope="col">Source</th>
                <th scope="col" class="is-num">Change set</th>
                <th scope="col" class="is-num">Duration</th>
              </tr>
            </thead>
            <tbody>
              @for (c of list; track c.id) {
                <tr>
                  <td>{{ c.at | date: 'yyyy-MM-dd HH:mm:ss' : 'UTC' }}</td>
                  <td>
                    {{ c.actor ?? '—' }}
                    @if (c.roles.length > 0) {
                      <div class="muted">{{ c.roles.join(', ') }}</div>
                    }
                  </td>
                  <td class="is-wrap">
                    {{ c.method }} {{ c.route }}
                    @if (params(c); as text) {
                      <div class="muted">{{ text }}</div>
                    }
                  </td>
                  <td class="is-num" [class.field-error]="c.status === 401 || c.status === 403">{{ c.status }}</td>
                  <td>{{ c.origin === 'ui' ? 'Web UI' : 'API' }}</td>
                  <td class="is-num">{{ c.change_set_id ?? '—' }}</td>
                  <td class="is-num">{{ c.duration_ms }} ms</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      }
      @if (filters().offset > 0 || more()) {
        <nav class="c-api-log__pages" aria-label="Pages">
          <button type="button" [disabled]="filters().offset === 0" (click)="page(-1)">Newer</button>
          <button type="button" [disabled]="!more()" (click)="page(1)">Older</button>
        </nav>
      }
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class ApiLog {
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  protected readonly results = RESULTS;
  protected readonly filters = signal<ApiLogFilters>({ actor: '', route: '', result: '', from: '', to: '', offset: 0 });
  protected readonly calls = signal<ApiCall[] | null>(null);
  protected readonly more = signal(false);
  protected readonly failure = signal<string | null>(null);
  protected readonly params = paramsText;
  private latest = 0;

  constructor() {
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      this.filters.set(filtersOf(params));
      void this.load();
    });
  }

  protected apply(event: Event, actor: string, route: string, result: string, from: string, to: string): void {
    event.preventDefault();
    const params = { actor: actor.trim() || null, route: route.trim() || null, result: result || null, from: from || null, to: to || null, offset: null };
    void this.router.navigate([], { relativeTo: this.route, queryParams: params, queryParamsHandling: 'merge' });
  }

  protected page(step: number): void {
    const offset = Math.max(0, this.filters().offset + step * LIMIT);
    void this.router.navigate([], { relativeTo: this.route, queryParams: { offset: offset || null }, queryParamsHandling: 'merge' });
  }

  private async load(): Promise<void> {
    const ticket = ++this.latest;
    try {
      const page = await this.api.apiCalls(queryOf(this.filters()));
      if (ticket === this.latest) {
        this.calls.set(page.items);
        this.more.set(page.more);
        this.failure.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.calls.set(null);
        this.failure.set(errorText(e instanceof ApiError ? e.status : null, 'The API log'));
      }
    }
  }
}
