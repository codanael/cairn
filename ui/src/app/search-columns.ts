import { Component, input, output, signal } from '@angular/core';
import { FilterField } from './api';
import { columnLabel } from './search-cells';
import { FieldError } from './ui/field';

/**
 * "Choose columns" of a result of the filter engine (ADR 0052): a button that opens a panel to move, remove and add
 * the columns. The search page and the item list (UX plan step U10) use it. The panel goes across the line of tools
 * it is in (`flex: 1 0 100%`, after the other tools). The parent owns the columns: `changed` gives the new list.
 *
 * `<app-search-columns prefix="s" [columns]="shown" [fields]="fields" (changed)="setColumns($event)" />`
 */
@Component({
  selector: 'app-search-columns',
  imports: [FieldError],
  host: { class: 'columns' },
  styles: `
    :host { display: contents; }
    .panel, :host > .field-error { flex: 1 0 100%; order: 1; min-width: 0; }
    .panel { box-sizing: border-box; margin: 0; padding: var(--space-3) var(--space-4); border: var(--stroke-1) solid var(--border); border-radius: var(--radius-md); }
    ol { margin: var(--space-1) 0 var(--space-2); padding-left: var(--space-6); }
    li { display: flex; gap: var(--space-2); align-items: center; margin: var(--space-1) 0; }
    .line { display: flex; flex-wrap: wrap; gap: var(--space-3); align-items: flex-end; }
    .field { display: flex; flex-direction: column; gap: var(--space-1); }
    .field label { font-weight: 600; font-size: 13px; color: var(--text-muted); }
    select { min-width: 10rem; }
  `,
  template: `
    <button type="button" (click)="toggle()" [attr.aria-expanded]="open()" [attr.aria-controls]="prefix() + '-columns'">{{ label() }}</button>
    @if (open()) {
      <div class="panel" [id]="prefix() + '-columns'">
        <ol aria-label="Columns">
          @for (c of columns(); track c; let i = $index, last = $last) {
            <li>
              <span>{{ name(c) }}</span>
              <button type="button" class="link" [disabled]="i === 0" (click)="move(i, -1)" [attr.aria-label]="'Move ' + name(c) + ' up'">Move up</button>
              <button type="button" class="link" [disabled]="last" (click)="move(i, 1)" [attr.aria-label]="'Move ' + name(c) + ' down'">Move down</button>
              <button type="button" class="link" [disabled]="columns().length === 1" (click)="remove(i)" [attr.aria-label]="'Remove the column ' + name(c)">Remove</button>
            </li>
          }
        </ol>
        <div class="line">
          <div class="field">
            <label [for]="prefix() + '-add-column'">Add a column</label>
            <select [id]="prefix() + '-add-column'" #more>
              @for (x of choices(); track x.field) {
                <option [value]="x.field">{{ x.label }}</option>
              }
            </select>
          </div>
          <button type="button" (click)="add(more.value)">Add</button>
        </div>
      </div>
    }
    @if (error(); as e) {
      <p appFieldError>{{ e }}</p>
    }
  `,
})
export class SearchColumns {
  /** The start of the ids of the panel: `<prefix>-columns`, `<prefix>-add-column`. */
  readonly prefix = input.required<string>();
  /** The words of the button. */
  readonly label = input('Choose columns');
  /** The columns shown, in their order. */
  readonly columns = input.required<readonly string[]>();
  /** The fields of the class of the result: the labels, and the columns that can be added. */
  readonly fields = input.required<readonly FilterField[]>();
  /** The fields that can be added; by default every field not shown yet. */
  readonly addable = input<readonly FilterField[] | null>(null);
  /** A message of the engine on the columns or the sort. */
  readonly error = input<string | null>(null);
  /** The new list of columns. */
  readonly changed = output<string[]>();
  /** The panel was opened: the parent may read the fields now. */
  readonly opened = output();

  protected readonly open = signal(false);

  protected toggle(): void {
    this.open.update((v) => !v);
    if (this.open()) {
      this.opened.emit();
    }
  }

  protected name(code: string): string {
    return columnLabel(code, this.fields());
  }

  protected choices(): readonly FilterField[] {
    const shown = new Set(this.columns());
    return this.addable() ?? this.fields().filter((f) => !shown.has(f.field));
  }

  protected move(i: number, by: number): void {
    const list = [...this.columns()];
    const [c] = list.splice(i, 1);
    list.splice(i + by, 0, c);
    this.changed.emit(list);
  }

  protected remove(i: number): void {
    const list = [...this.columns()];
    list.splice(i, 1);
    this.changed.emit(list);
  }

  protected add(code: string): void {
    if (code) {
      this.changed.emit([...this.columns(), code]);
    }
  }
}
