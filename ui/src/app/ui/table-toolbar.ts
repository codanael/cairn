import { ChangeDetectionStrategy, Component, ViewEncapsulation, inject, input } from '@angular/core';
import { Density, Prefs } from './prefs';

let groups = 0;

/**
 * The line above a data table (docs/design-system/components/DataTable): the count of the list on the left, then
 * the page's own controls and the row height (Compact or Comfortable) on the right. The row height is a choice of
 * the person, kept by Prefs only when they change it. It is a pair of radio buttons: one choice of two.
 *
 * `<div appTableToolbar><p class="c-table-toolbar__count" aria-live="polite">…</p></div>`
 */
@Component({
  selector: 'div[appTableToolbar]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-table-toolbar' },
  template: `
    <ng-content />
    @if (density()) {
      <fieldset class="c-table-toolbar__end c-density">
        <legend class="u-sr-only">Row height</legend>
        @for (d of densities; track d.value) {
          <label class="c-density__choice">
            <input type="radio" [name]="name" [value]="d.value" [checked]="prefs.density() === d.value" (change)="prefs.setDensity(d.value)" />{{ d.label }}
          </label>
        }
      </fieldset>
    }
  `,
  styles: `
    .c-table-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2) var(--space-3); padding: var(--space-2) 0; }
    .c-table-toolbar__count { margin: 0; color: var(--text-muted); font-size: 13px; font-variant-numeric: tabular-nums; }
    .c-table-toolbar__end { display: flex; align-items: center; gap: var(--space-2); margin-left: auto; }
    .c-density { display: inline-flex; gap: 0; margin-left: auto; padding: 0; border: 0; min-width: 0; }
    .c-density__choice { position: relative; display: inline-flex; align-items: center; height: var(--control-sm); padding: 0 var(--space-2); border: var(--stroke-1) solid var(--border-control); background: var(--bg-surface); color: var(--text-strong); font-size: 13px; font-weight: 500; cursor: pointer; }
    .c-density__choice + .c-density__choice { margin-left: calc(-1 * var(--stroke-1)); }
    .c-density__choice:first-of-type { border-radius: var(--radius-md) 0 0 var(--radius-md); }
    .c-density__choice:last-of-type { border-radius: 0 var(--radius-md) var(--radius-md) 0; }
    .c-density__choice:hover { background: var(--bg-hover); }
    .c-density__choice input { position: absolute; inset: 0; width: 100%; height: 100%; min-width: 0; margin: 0; padding: 0; opacity: 0; cursor: pointer; }
    .c-density__choice:has(input:checked) { z-index: 1; background: var(--accent-soft); border-color: var(--accent); }
    .c-density__choice:has(input:focus-visible) { z-index: 2; outline: var(--stroke-2) solid var(--focus-ring); outline-offset: var(--focus-offset); }
    @media print { .c-table-toolbar .c-density { display: none; } }
  `,
})
export class TableToolbar {
  /** Show the choice of row height (there is a table under the toolbar). */
  readonly density = input(true);

  protected readonly prefs = inject(Prefs);
  protected readonly name = `c-density-${++groups}`;
  protected readonly densities: readonly { value: Density; label: string }[] = [
    { value: 'compact', label: 'Compact' },
    { value: 'comfortable', label: 'Comfortable' },
  ];
}
