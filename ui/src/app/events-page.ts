import { DatePipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, ParamMap, Router, RouterLink } from '@angular/router';
import { NotifyEvent } from './api';
import { ApiError } from './api.service';
import { errorText } from './format';
import { EventQuery, NotifyApi } from './notify-api';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Table, TableScroll } from './ui/table';
import { TableToolbar } from './ui/table-toolbar';

const LIMIT = 50;

export type EventType = NotifyEvent['type'];

/** The types of events, in the words of the page, in the order of the filter. */
export const EVENT_TYPES: { value: EventType; label: string }[] = [
  { value: 'ci.created', label: 'Item created' },
  { value: 'ci.updated', label: 'Item changed' },
  { value: 'ci.lifecycle_changed', label: 'Lifecycle changed' },
  { value: 'ci.moved', label: 'Item moved in' },
  { value: 'ci.moved_out', label: 'Item moved out' },
  { value: 'ci.deleted', label: 'Item deleted' },
  { value: 'ci.restored', label: 'Item restored' },
  { value: 'rel.created', label: 'Relationship added' },
  { value: 'rel.deleted', label: 'Relationship removed' },
  { value: 'note.added', label: 'Note added' },
  { value: 'attachment.added', label: 'File added' },
  { value: 'link.added', label: 'Web link added' },
  { value: 'ticket.linked', label: 'Ticket linked' },
  { value: 'date.approaching', label: 'Date approaching' },
];

const ORIGINS: Record<string, string> = { ui: 'Web UI', api: 'API', csv: 'CSV import', sync: 'Sync', job: 'Job' };

export interface EventFilters {
  type: EventType | '';
  /** `?ci=`: only the events of this item. */
  ci?: string;
  offset: number;
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function filtersOf(params: ParamMap): EventFilters {
  const type = params.get('type') ?? '';
  const offset = Number(params.get('offset') ?? '0');
  const ci = params.get('ci') ?? '';
  return {
    type: EVENT_TYPES.find((t) => t.value === type)?.value ?? '',
    ...(UUID.test(ci) ? { ci } : {}),
    offset: Number.isInteger(offset) && offset > 0 ? offset : 0,
  };
}

/** The API query of the filters. */
export function queryOf(f: EventFilters): EventQuery {
  const query: EventQuery = { limit: LIMIT, offset: f.offset };
  if (f.type) {
    query.type = [f.type];
  }
  if (f.ci) {
    query.ci_id = f.ci;
  }
  return query;
}

export function typeLabel(type: string): string {
  return EVENT_TYPES.find((t) => t.value === type)?.label ?? type;
}

export function originLabel(origin: string | null): string {
  return origin ? (ORIGINS[origin] ?? origin) : '—';
}

/** One line on what changed, from the fields of the event; empty when the type says it all. */
export function detailOf(e: Pick<NotifyEvent, 'type' | 'changed' | 'data'>): string {
  const text = (key: string) => {
    const value = e.data[key];
    return typeof value === 'string' ? value : '';
  };
  switch (e.type) {
    case 'ci.updated':
      return e.changed.map((code) => code.replace(/^attrs\./, '')).join(', ');
    case 'ci.lifecycle_changed':
      return `From ${text('from') || 'none'} to ${text('to') || 'none'}`;
    case 'rel.created':
    case 'rel.deleted':
      return e.data['other_organization'] === true ? `${text('rel_type')}, with an item of another organization` : text('rel_type');
    case 'ticket.linked':
      return `${text('system')} ${text('ref')}`.trim();
    default:
      return '';
  }
}

/** The events (`/events`, roadmap 7.2, ADR 0070): what happened to the items, newest first, as webhooks will see it. */
@Component({
  selector: 'app-events-page',
  imports: [DatePipe, RouterLink, Loading, Message, PageHeader, Table, TableScroll, TableToolbar],
  host: { class: 'c-page--list' },
  styles: `
    .c-events__filters { align-items: flex-end; }
    .c-events__filters .actions { margin: 0; }
    .c-events__item { margin: 0 0 var(--space-3); }
    .c-events__pages { display: flex; gap: var(--space-4); padding: var(--space-3) 0; }
  `,
  template: `
    <header appPageHeader heading="Events">
      <ng-container ngProjectAs="[pageMeta]">
        <span>What happened to the items you may read, newest first. Changes show here within about a minute. Times are in UTC.</span>
      </ng-container>
    </header>

    <form class="filters c-events__filters" (submit)="apply($event, type.value)">
      <label>
        Type
        <select #type name="type">
          <option value="" [selected]="!filters().type">All types</option>
          @for (t of types; track t.value) {
            <option [value]="t.value" [selected]="t.value === filters().type">{{ t.label }}</option>
          }
        </select>
      </label>
      <div class="actions"><button type="submit" class="primary">Show</button></div>
    </form>

    @if (filters().ci; as ci) {
      <p class="c-events__item" id="events-item">
        Only the events of one item. <a [routerLink]="['/cis', ci]">Back to the item</a> ·
        <a routerLink="/events" [queryParams]="{ ci: null, offset: null }" queryParamsHandling="merge">Events of every item</a>
      </p>
    }
    @if (failure(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (events(); as list) {
      <div appTableToolbar [density]="list.length > 0">
        <p class="c-table-toolbar__count" aria-live="polite">
          @if (list.length === 0) {
            No events match.
          } @else {
            Events {{ filters().offset + 1 }}–{{ filters().offset + list.length }}
          }
        </p>
      </div>
      @if (list.length > 0) {
        <div appTableScroll label="Events" [top]="filters().offset">
          <table appTable>
            <caption class="visually-hidden">
              Events, newest first
            </caption>
            <thead>
              <tr>
                <th scope="col">Time (UTC)</th>
                <th scope="col">Event</th>
                <th scope="col">Item</th>
                <th scope="col">Details</th>
                <th scope="col">Organization</th>
                <th scope="col">Who</th>
                <th scope="col">From</th>
                <th scope="col" class="is-num">Change set</th>
              </tr>
            </thead>
            <tbody>
              @for (e of list; track e.id) {
                <tr>
                  <td>{{ e.at | date: 'yyyy-MM-dd HH:mm:ss' : 'UTC' }}</td>
                  <td>{{ label(e.type) }}</td>
                  <td class="is-wrap">
                    @if (e.item; as item) {
                      @if (e.type === 'ci.moved_out') {
                        {{ item.name ?? '—' }}
                      } @else {
                        <a [routerLink]="['/cis', item.id]">{{ item.name ?? item.id }}</a>
                      }
                    } @else {
                      —
                    }
                  </td>
                  <td class="is-wrap">{{ detail(e) }}</td>
                  <td>{{ e.organization.name ?? '—' }}</td>
                  <td>{{ e.actor }}</td>
                  <td>{{ origin(e.origin) }}</td>
                  <td class="is-num">{{ e.change_set_id ?? '—' }}</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      }
      @if (filters().offset > 0 || more()) {
        <nav class="c-events__pages" aria-label="Pages">
          <button type="button" [disabled]="filters().offset === 0" (click)="page(-1)">Newer</button>
          <button type="button" [disabled]="!more()" (click)="page(1)">Older</button>
        </nav>
      }
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class EventsPage {
  private readonly api = inject(NotifyApi);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  protected readonly types = EVENT_TYPES;
  protected readonly filters = signal<EventFilters>({ type: '', offset: 0 });
  protected readonly events = signal<NotifyEvent[] | null>(null);
  protected readonly more = signal(false);
  protected readonly failure = signal<string | null>(null);
  protected readonly label = typeLabel;
  protected readonly origin = originLabel;
  protected readonly detail = detailOf;
  private latest = 0;

  constructor() {
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      this.filters.set(filtersOf(params));
      void this.load();
    });
  }

  protected apply(event: Event, type: string): void {
    event.preventDefault();
    void this.router.navigate([], { relativeTo: this.route, queryParams: { type: type || null, offset: null }, queryParamsHandling: 'merge' });
  }

  protected page(step: number): void {
    const offset = Math.max(0, this.filters().offset + step * LIMIT);
    void this.router.navigate([], { relativeTo: this.route, queryParams: { offset: offset || null }, queryParamsHandling: 'merge' });
  }

  private async load(): Promise<void> {
    const ticket = ++this.latest;
    try {
      const page = await this.api.events(queryOf(this.filters()));
      if (ticket === this.latest) {
        this.events.set(page.items);
        this.more.set(page.more);
        this.failure.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.events.set(null);
        this.failure.set(errorText(e instanceof ApiError ? e.status : null, 'The events'));
      }
    }
  }
}
