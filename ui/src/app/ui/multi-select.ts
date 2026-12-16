import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, input, model } from '@angular/core';

/** A value of a multi select and its words. */
export interface MultiOption {
  value: string;
  label: string;
}

let next = 0;

/**
 * Multi select (docs/design-system/components/MultiSelect): pick several values. This is the form of the design
 * board of the organization scope (`docs/design-screens/Topbar-menus.dc.html`): a group of tick boxes in a
 * `fieldset` with its `legend`, and, with `allLabel`, a first box "All …" that ticks or clears every value. That box
 * is ticked when every value is, and half ticked (`indeterminate`, read as "mixed") when only some are. Native tick
 * boxes: Tab moves between them, Space ticks, each reads its name and its state (WCAG 4.1.2). The form with chips in
 * a Combobox (the README of the part) is not built yet: no screen needs it.
 *
 * `<app-multi-select label="Organizations shown" [options]="options" [(value)]="chosen" allLabel="All my organizations" />`
 */
@Component({
  selector: 'app-multi-select',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  template: `
    <fieldset class="c-multi">
      <legend class="c-multi__legend">{{ label() }}</legend>
      @if (allLabel()) {
        <div class="c-multi__all">
          <label class="c-multi__option">
            <input type="checkbox" [checked]="all()" [indeterminate]="some()" [attr.aria-controls]="listId" [attr.aria-describedby]="allHint() ? hintId : null" (change)="setAll($any($event.target).checked)" />
            <span>{{ allLabel() }}</span>
          </label>
          @if (allHint()) {
            <p class="c-multi__hint" [id]="hintId">{{ allHint() }}</p>
          }
        </div>
      }
      <div class="c-multi__list" [id]="listId">
        @for (o of options(); track o.value) {
          <label class="c-multi__option">
            <input type="checkbox" [value]="o.value" [checked]="chosen().has(o.value)" (change)="toggle(o.value, $any($event.target).checked)" />
            <span>{{ o.label }}</span>
          </label>
        }
      </div>
    </fieldset>
  `,
  styles: `
    .c-multi { display: grid; gap: var(--space-2); min-width: 0; margin: 0; padding: 0; border: 0; }
    .c-multi__legend { padding: 0; margin-bottom: var(--space-2); font-weight: 600; font-size: 13px; color: var(--text-muted); }
    .c-multi__list { display: grid; gap: var(--space-2); max-height: 280px; overflow-y: auto; }
    .c-multi__option { display: grid; grid-template-columns: 16px minmax(0, 1fr); gap: 2px var(--space-2); align-items: start; font-weight: 400; font-size: 14px; color: var(--text); cursor: pointer; }
    .c-multi__option > input { min-width: 0; width: 16px; height: 16px; margin: 2px 0 0; padding: 0; }
    .c-multi__hint { margin: 2px 0 0 calc(16px + var(--space-2)); font-size: 12px; line-height: 16px; color: var(--text-muted); }
    .c-multi__all { padding-bottom: var(--space-2); border-bottom: var(--stroke-1) solid var(--border); }
  `,
})
export class MultiSelect {
  /** The name of the group (its `legend`). */
  readonly label = input.required<string>();
  readonly options = input.required<readonly MultiOption[]>();
  /** The chosen values, in the order of the options. */
  readonly value = model<readonly string[]>([]);
  /** The words of the first box that ticks or clears every value; none without it. */
  readonly allLabel = input('');
  /** A line under that box. */
  readonly allHint = input('');

  protected readonly listId = `c-multi-${++next}`;
  protected readonly hintId = `${this.listId}-hint`;
  protected readonly chosen = computed(() => new Set(this.value()));
  protected readonly all = computed(() => this.options().length > 0 && this.options().every((o) => this.chosen().has(o.value)));
  protected readonly some = computed(() => !this.all() && this.options().some((o) => this.chosen().has(o.value)));

  protected toggle(value: string, on: boolean): void {
    const chosen = new Set(this.value());
    if (on) {
      chosen.add(value);
    } else {
      chosen.delete(value);
    }
    this.value.set(this.options().filter((o) => chosen.has(o.value)).map((o) => o.value));
  }

  protected setAll(on: boolean): void {
    this.value.set(on ? this.options().map((o) => o.value) : []);
  }
}
