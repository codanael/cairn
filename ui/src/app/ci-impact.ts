import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ApiError, ApiService } from './api.service';
import { CiGraph, GraphDirection } from './ci-graph';
import { errorText, criticalityText, words } from './format';
import { SERVICE_CLASS, WalkRow, countsText, groupRows, ownersCsv, ownersFileName, ownersText } from './impact-groups';
import { saveFile } from './search-api';

export { hiddenText } from './impact-groups';
export type { WalkRow } from './impact-groups';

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

/** The question of each view, in the words of the person (UX plan section 5.4). */
export const QUESTIONS: Readonly<Record<GraphDirection, string>> = {
  impact: 'What breaks if this stops?',
  dependencies: 'What does this need?',
};

type Loaded = { state: 'loading' } | { state: 'error'; message: string } | { state: 'ready'; rows: WalkRow[]; hidden: number };

/**
 * The impact of an item (what fails or is degraded if it fails) and what it depends on (UX plan step U13). Two
 * questions as a switch; the answer is a list by class, the business services first, with criticality and owners; the
 * graph only when the person asks for it ("Show the graph"); the owners of the list as a CSV file. The question is in
 * the address (`?view=impact` or `?view=dependencies`, the impact without it), so it survives a reload and old links
 * keep working.
 */
@Component({
  selector: 'app-ci-impact',
  imports: [RouterLink, CiGraph],
  template: `
    <h2>Impact and dependencies</h2>
    <nav class="views" aria-label="Impact and dependencies">
      @for (q of questions; track q.key) {
        <a [routerLink]="[]" [queryParams]="{ view: q.key }" queryParamsHandling="merge" [attr.aria-current]="view() === q.key ? 'true' : null">{{ q.text }}</a>
      }
    </nav>
    <p class="muted">
      {{ view() === 'impact' ? 'The items that stop or are degraded if this item fails.' : 'The items this item needs to work: if one of them fails, this item is impacted.' }}
    </p>
    @switch (loaded().state) {
      @case ('loading') {
        <p class="message" role="status">Loading…</p>
      }
      @case ('error') {
        <p class="message error" role="alert">{{ errorMessage() }}</p>
      }
      @default {
        @if (counts(); as text) {
          <p id="impact-counts">{{ view() === 'impact' ? 'If this item stops: ' : 'This item needs: ' }}{{ text }}.</p>
        } @else {
          <p class="muted" id="impact-counts">{{ view() === 'impact' ? 'No item you may see is impacted.' : 'No item you may see is needed by this item.' }}</p>
        }
        <p class="actions">
          @if (graph()) {
            <button type="button" id="impact-graph" (click)="graph.set(false)">Hide the graph</button>
          } @else {
            <button type="button" id="impact-graph" (click)="graph.set(true)">Show the graph</button>
          }
          @if (rows().length > 0) {
            <button type="button" id="impact-owners" (click)="exportOwners()">
              {{ view() === 'impact' ? 'Export the owners of the impacted items' : 'Export the owners of the needed items' }}
            </button>
          }
        </p>
        @if (graph()) {
          <app-ci-graph [ciId]="ciId()" [rootName]="ciName()" [direction]="view()" />
        }
        @for (g of groups(); track g.code) {
          <section class="impact-group" [attr.aria-labelledby]="'impact-group-' + g.code">
            <h3 [id]="'impact-group-' + g.code">{{ g.label }} ({{ g.rows.length }})</h3>
            <table class="walk">
              <caption class="visually-hidden">
                {{ g.label }}: {{ view() === 'impact' ? 'impacted if this item fails' : 'needed by this item' }}
              </caption>
              <thead>
                <tr>
                  <th scope="col" [attr.aria-sort]="ariaSort('name')">
                    <button type="button" class="link sort" (click)="sortBy('name')">Name</button>
                  </th>
                  <th scope="col">Criticality</th>
                  <th scope="col">Owner</th>
                  <th scope="col" [attr.aria-sort]="ariaSort('depth')">
                    <button type="button" class="link sort" (click)="sortBy('depth')">Depth</button>
                  </th>
                  @if (view() === 'impact') {
                    <th scope="col">Effect</th>
                  }
                  <th scope="col">Through</th>
                </tr>
              </thead>
              <tbody>
                @for (r of g.rows; track r.id) {
                  <tr>
                    <th scope="row"><a [routerLink]="['/cis', r.id]">{{ r.name }}</a></th>
                    <td>{{ criticalityText(r.criticality) }}</td>
                    <td>{{ ownersText(r) }}</td>
                    <td>{{ r.depth }}</td>
                    @if (view() === 'impact') {
                      <td>{{ r.severity === 'down' ? 'Down' : 'Degraded' }}</td>
                    }
                    <td>{{ through(r) }}</td>
                  </tr>
                }
              </tbody>
            </table>
          </section>
        }
      }
    }
  `,
})
export class CiImpact {
  readonly ciId = input.required<string>();
  readonly ciName = input('');
  /** The question from the address: `dependencies`, else the impact (also for an old link without a view). */
  readonly view = input<GraphDirection, string | null | undefined>('impact', {
    transform: (v) => (v === 'dependencies' ? 'dependencies' : 'impact'),
  });
  /** The words of each class, by code. */
  readonly labels = input(new Map<string, string>());
  /** Is a class the business service or under it (the class tree of the metamodel)? */
  readonly isService = input<(code: string) => boolean>((code) => code === SERVICE_CLASS);

  private readonly api = inject(ApiService);
  protected readonly questions = (['impact', 'dependencies'] as const).map((key) => ({ key, text: QUESTIONS[key] }));
  protected readonly criticalityText = criticalityText;
  protected readonly ownersText = ownersText;
  protected readonly loaded = signal<Loaded>({ state: 'loading' });
  protected readonly sortKey = signal<SortKey>('depth');
  protected readonly descending = signal(false);
  /** The graph is drawn only on demand: it is good for 20 items and poor for 200; the list always works. */
  protected readonly graph = signal(false);
  private latest = 0;
  /** The item shown: another item starts without the graph. */
  private shownId = '';

  protected readonly hidden = computed(() => {
    const l = this.loaded();
    return l.state === 'ready' ? l.hidden : 0;
  });

  protected readonly rows = computed(() => {
    const l = this.loaded();
    return l.state === 'ready' ? sortRows(l.rows, this.sortKey(), this.descending()) : [];
  });

  protected readonly groups = computed(() => groupRows(this.rows(), (c) => this.classLabel(c), this.isService()));

  protected readonly counts = computed(() => countsText(this.rows(), this.hidden(), this.isService()));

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
      untracked(() => {
        if (id !== this.shownId) {
          this.shownId = id;
          this.graph.set(false);
        }
        void this.load(id, view);
      });
    });
  }

  protected classLabel(code: string): string {
    return this.labels().get(code) ?? words(code);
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

  /** The owners of the items of the list as a CSV file, for the mail before a maintenance. */
  protected exportOwners(): void {
    const csv = ownersCsv(this.rows(), (c) => this.classLabel(c));
    saveFile(new Blob([csv], { type: 'text/csv;charset=utf-8' }), ownersFileName(this.ciName(), this.view()));
  }

  private async load(id: string, view: GraphDirection): Promise<void> {
    const ticket = ++this.latest;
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
