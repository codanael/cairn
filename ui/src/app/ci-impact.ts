import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ApiError, ApiService } from './api.service';
import { CiGraph, GraphDirection } from './ci-graph';
import { errorText, words } from './format';

/** One row of the list: an impacted item, or an item this one depends on. */
export interface WalkRow {
  id: string;
  name: string;
  class: string;
  depth: number;
  path: (string | null)[];
  severity?: 'down' | 'degraded';
}

export type SortKey = 'depth' | 'name';

/** Sort the rows by depth (then name) or by name (then depth); `descending` turns the order round. */
export function sortRows(rows: WalkRow[], key: SortKey, descending: boolean): WalkRow[] {
  const byName = (a: WalkRow, b: WalkRow) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id);
  const compare = key === 'depth' ? (a: WalkRow, b: WalkRow) => a.depth - b.depth || byName(a, b) : (a: WalkRow, b: WalkRow) => byName(a, b) || a.depth - b.depth;
  const sorted = [...rows].sort(compare);
  return descending ? sorted.reverse() : sorted;
}

/** The items between the item asked about and a row's item, by name; an item of another organization is not named. */
export function throughText(row: WalkRow, names: Map<string, string>): string {
  const between = row.path.slice(1, -1);
  if (between.length === 0) {
    return '—';
  }
  return between.map((id) => (id === null ? 'item of another organization' : (names.get(id) ?? 'item of another organization'))).join(' → ');
}

/** "1 hidden item of another organization", "3 hidden items of other organizations". */
export function hiddenText(count: number): string {
  return count === 1 ? '1 hidden item of another organization' : `${count} hidden items of other organizations`;
}

type Loaded = { state: 'loading' } | { state: 'error'; message: string } | { state: 'ready'; rows: WalkRow[]; hidden: number };

/**
 * The impact of an item (what fails or is degraded if it fails) and what it depends on, as a list and as a graph. The
 * view is in the address (`?view=impact` or `?view=dependencies`), so it survives a reload and is what gets printed;
 * without it, nothing is loaded: the walk can be large.
 */
@Component({
  selector: 'app-ci-impact',
  imports: [RouterLink, CiGraph],
  template: `
    <h2>Impact and dependencies</h2>
    <nav class="views" aria-label="Impact and dependencies">
      <a [routerLink]="[]" [queryParams]="{ view: 'impact' }" queryParamsHandling="merge" [attr.aria-current]="view() === 'impact' ? 'true' : null">Impact</a>
      <a [routerLink]="[]" [queryParams]="{ view: 'dependencies' }" queryParamsHandling="merge" [attr.aria-current]="view() === 'dependencies' ? 'true' : null">Depends on</a>
      @if (view()) {
        <a [routerLink]="[]" [queryParams]="{ view: null }" queryParamsHandling="merge">Hide</a>
      }
    </nav>
    @if (view(); as v) {
      <p class="muted">
        {{ v === 'impact' ? 'The items that stop or are degraded if this item fails.' : 'The items this item needs to work: if one of them fails, this item is impacted.' }}
      </p>
      @switch (loaded().state) {
        @case ('loading') {
          <p class="message" role="status">Loading…</p>
        }
        @case ('error') {
          <p class="message error" role="alert">{{ errorMessage() }}</p>
        }
        @default {
          @if (hidden() > 0) {
            <p class="hidden-count">{{ hiddenText(hidden()) }}</p>
          }
          <app-ci-graph [ciId]="ciId()" [rootName]="ciName()" [direction]="v" />
          @if (rows().length === 0) {
            <p class="muted">{{ v === 'impact' ? 'No item you may see is impacted.' : 'No item you may see is needed by this item.' }}</p>
          } @else {
            <table class="walk">
              <caption class="visually-hidden">
                {{ v === 'impact' ? 'Items impacted if this item fails' : 'Items this item depends on' }}
              </caption>
              <thead>
                <tr>
                  <th scope="col" [attr.aria-sort]="ariaSort('name')">
                    <button type="button" class="link sort" (click)="sortBy('name')">Name</button>
                  </th>
                  <th scope="col">Class</th>
                  <th scope="col" [attr.aria-sort]="ariaSort('depth')">
                    <button type="button" class="link sort" (click)="sortBy('depth')">Depth</button>
                  </th>
                  @if (v === 'impact') {
                    <th scope="col">Effect</th>
                  }
                  <th scope="col">Through</th>
                </tr>
              </thead>
              <tbody>
                @for (r of rows(); track r.id) {
                  <tr>
                    <th scope="row"><a [routerLink]="['/cis', r.id]">{{ r.name }}</a></th>
                    <td>{{ words(r.class) }}</td>
                    <td>{{ r.depth }}</td>
                    @if (v === 'impact') {
                      <td>{{ r.severity === 'down' ? 'Down' : 'Degraded' }}</td>
                    }
                    <td>{{ through(r) }}</td>
                  </tr>
                }
              </tbody>
            </table>
          }
        }
      }
    }
  `,
})
export class CiImpact {
  readonly ciId = input.required<string>();
  readonly ciName = input('');
  /** The view from the address; anything else than the two views shows none. */
  readonly view = input<GraphDirection | null, string | null | undefined>(null, {
    transform: (v) => (v === 'impact' || v === 'dependencies' ? v : null),
  });

  private readonly api = inject(ApiService);
  protected readonly words = words;
  protected readonly hiddenText = hiddenText;
  protected readonly loaded = signal<Loaded>({ state: 'loading' });
  protected readonly sortKey = signal<SortKey>('depth');
  protected readonly descending = signal(false);
  private latest = 0;

  protected readonly hidden = computed(() => {
    const l = this.loaded();
    return l.state === 'ready' ? l.hidden : 0;
  });

  protected readonly rows = computed(() => {
    const l = this.loaded();
    return l.state === 'ready' ? sortRows(l.rows, this.sortKey(), this.descending()) : [];
  });

  private readonly names = computed(() => {
    const l = this.loaded();
    const map = new Map<string, string>([[this.ciId(), this.ciName()]]);
    if (l.state === 'ready') {
      l.rows.forEach((r) => map.set(r.id, r.name));
    }
    return map;
  });

  constructor() {
    effect(() => {
      const id = this.ciId();
      const view = this.view();
      untracked(() => void this.load(id, view));
    });
  }

  protected errorMessage(): string {
    const l = this.loaded();
    return l.state === 'error' ? l.message : '';
  }

  protected through(row: WalkRow): string {
    return throughText(row, this.names());
  }

  protected sortBy(key: SortKey): void {
    if (this.sortKey() === key) {
      this.descending.update((d) => !d);
    } else {
      this.sortKey.set(key);
      this.descending.set(false);
    }
  }

  protected ariaSort(key: SortKey): 'ascending' | 'descending' | null {
    return this.sortKey() === key ? (this.descending() ? 'descending' : 'ascending') : null;
  }

  private async load(id: string, view: GraphDirection | null): Promise<void> {
    const ticket = ++this.latest;
    if (!view) {
      return;
    }
    this.loaded.set({ state: 'loading' });
    try {
      const answer =
        view === 'impact'
          ? await this.api.impact(id).then((a) => ({ rows: a.impacted as WalkRow[], hidden: a.hidden ?? 0 }))
          : await this.api.dependencies(id).then((a) => ({ rows: a.dependencies as WalkRow[], hidden: a.hidden ?? 0 }));
      if (ticket === this.latest) {
        this.loaded.set({ state: 'ready', ...answer });
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.loaded.set({
          state: 'error',
          message: errorText(e instanceof ApiError ? e.status : null, view === 'impact' ? 'The impact' : 'The dependencies'),
        });
      }
    }
  }
}
