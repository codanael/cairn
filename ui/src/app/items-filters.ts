import { Component, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { Condition } from './api';
import { ConditionBuilder } from './condition-builder';
import { FilterData } from './filter-data';
import { SearchApi, refusal } from './search-api';
import { Places, SearchState, conditionWords, fromQuery, missing, placeErrors, toQuery } from './search-query';
import { Message } from './ui/message';
import { focusWhenDrawn } from './ui/later';

/**
 * "More filters" of the item list (UX plan section 5.2, step U10): the condition builder of the search page, in
 * place. The conditions are checked by the engine before they apply; the parent puts them in the address. Above the
 * list, a sentence reads the conditions back while they are set. The item list loads it when "More filters" opens,
 * or when the address holds conditions.
 */
@Component({
  selector: 'app-items-filters',
  imports: [ConditionBuilder, Message],
  providers: [FilterData],
  styles: `
    .sentence { margin: var(--space-2) 0; padding: var(--space-2) var(--space-3); border-left: var(--stroke-2) solid var(--border-control); background: var(--bg-sunken); }
    form { margin: var(--space-2) 0 var(--space-3); padding: var(--space-3) var(--space-4); border: var(--stroke-1) solid var(--border); border-radius: var(--radius-md); }
  `,
  template: `
    @if (readBack(); as text) {
      <p class="sentence" id="l-sentence" aria-live="polite">More filters: {{ text }}.</p>
    }
    @if (open()) {
      <form id="l-filters" aria-label="More filters" (submit)="$event.preventDefault(); apply()">
        <app-condition-builder prefix="l" [root]="state().root" [cls]="cls()" [version]="rev()" [errors]="nodeErrors()" (changed)="changed()" (removed)="dropError($event)" />
        @if (formError(); as e) {
          <p appMessage kind="error" role="alert">{{ e }}</p>
        }
        <p class="actions">
          <button type="submit" class="primary">Apply the filters</button>
          @if (where()) {
            <button type="button" (click)="applied.emit(null)">Remove these filters</button>
          }
        </p>
      </form>
    }
  `,
})
export class ItemsFilters {
  /** The conditions of the address, or null. */
  readonly where = input<Condition | null>(null);
  /** The class chosen in the list ('' for every class): the fields of the conditions. */
  readonly cls = input('');
  /** The builder is shown. */
  readonly open = input(false);
  /** New conditions to apply, checked by the engine; null for none. */
  readonly applied = output<Condition | null>();

  private readonly data = inject(FilterData);
  private readonly api = inject(SearchApi);
  /** The form, built again from the address; changed in place by the builder, and `rev` tells it. */
  protected readonly state = signal<SearchState>(fromQuery({ v: 1 }));
  protected readonly rev = signal(0);
  protected readonly nodeErrors = signal<Map<number, string>>(new Map());
  protected readonly formError = signal<string | null>(null);
  private submitted = 0;
  /** The conditions of the address as text: the same conditions in a new address keep the form as it is. */
  private readonly whereText = computed(() => JSON.stringify(this.where() ?? null));

  /** The conditions of the address in words, or ''. */
  protected readonly readBack = computed(() => {
    this.rev();
    const where = this.where();
    if (!where) {
      return '';
    }
    const root = fromQuery({ v: 1, where }).root;
    return conditionWords(root, this.data.names(root, this.data.contexts(root, this.cls())));
  });

  constructor() {
    // A new address: the form starts again from its conditions. Only these two inputs start it again.
    effect(() => {
      const where = JSON.parse(this.whereText()) as Condition | null;
      const state = fromQuery({ v: 1, class: this.cls() || null, where });
      untracked(() => {
        this.state.set(state);
        this.nodeErrors.set(new Map());
        this.formError.set(null);
        this.data.loadFieldsOf(state.root, state.cls);
        this.data.loadParties(state.root);
        this.changed();
      });
    });
  }

  protected changed(): void {
    this.rev.update((n) => n + 1);
  }

  protected dropError(key: number): void {
    this.nodeErrors.update((all) => {
      const next = new Map(all);
      next.delete(key);
      return next;
    });
  }

  /** Check the conditions with the engine; apply them when they can run. */
  protected async apply(): Promise<void> {
    const ticket = ++this.submitted;
    const state = this.state();
    this.formError.set(null);
    const gaps = missing(state);
    this.nodeErrors.set(gaps);
    if (gaps.size > 0) {
      this.formError.set('Some conditions are not complete. See the messages under them.');
      focusWhenDrawn(`l-${gaps.keys().next().value}-first`);
      return;
    }
    const places: Places = new Map();
    const query = toQuery(state, places);
    try {
      const check = await this.api.check(query);
      if (ticket !== this.submitted) {
        return;
      }
      if (!check.valid) {
        const placed = placeErrors(check.errors, places, state.root);
        this.nodeErrors.set(placed.nodes);
        this.formError.set(placed.form ?? Object.values(placed.top)[0] ?? 'These filters cannot run. See the messages under the conditions.');
        const first = placed.nodes.keys().next().value;
        if (first !== undefined) {
          focusWhenDrawn(`l-${first}-first`);
        }
        return;
      }
    } catch (e) {
      if (ticket === this.submitted) {
        this.formError.set(refusal(e, 'The filters could not be checked'));
      }
      return;
    }
    this.applied.emit(query.where ?? null);
  }
}
