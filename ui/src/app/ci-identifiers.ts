import { Component, input, model } from '@angular/core';
import { Identifier, IdentifierIn, IdentifierKind } from './api';

/** One identifier as the form edits it: its kind and its value as typed. */
export interface IdentifierRow {
  kind: string;
  value: string;
}

/** The rows of the form for the identifiers of an item. */
export function identifierRows(identifiers: readonly Identifier[]): IdentifierRow[] {
  return identifiers.map((i) => ({ kind: i.kind, value: i.value }));
}

/**
 * The identifiers to send, or why they cannot be sent. Empty rows are left out. For an edit (`original` given),
 * `identifiers` is null when nothing changed, so the item keeps them as they are; otherwise it is the full list.
 * The database normalizes the values and says which one is not valid.
 */
export function identifierChanges(
  rows: readonly IdentifierRow[],
  original: readonly Identifier[] | null,
): { identifiers: IdentifierIn[] | null; error: string | null } {
  const list: IdentifierIn[] = [];
  for (const row of rows) {
    const value = row.value.trim();
    if (!value && !row.kind) {
      continue;
    }
    if (!row.kind) {
      return { identifiers: null, error: 'Choose the kind of each identifier.' };
    }
    if (!value) {
      return { identifiers: null, error: 'Give a value to each identifier, or remove it.' };
    }
    list.push({ kind: row.kind, value });
  }
  if (original === null) {
    return { identifiers: list.length > 0 ? list : null, error: null };
  }
  const key = (i: { kind: string; value: string }) => `${i.kind}\u0000${i.value}`;
  const before = original.map(key).sort().join('\u0001');
  const after = list.map(key).sort().join('\u0001');
  return { identifiers: before === after ? null : list, error: null };
}

/** The identifiers of an item in the item form: a kind and a value per row (ADR 0024). */
@Component({
  selector: 'app-ci-identifiers',
  template: `
    <h2 id="identifiers-title">Identifiers</h2>
    <p class="muted" id="identifiers-hint">Serial numbers, host names, MAC addresses and other keys that tell this item apart. Values are compared without the spaces around them; serial numbers and host names also without case, MAC addresses without separators.</p>
    @if (error(); as e) {
      <p class="field-error" id="e-identifiers">{{ e }}</p>
    }
    @for (row of rows(); track $index; let i = $index) {
      <div class="field identifier-row" role="group" [attr.aria-label]="'Identifier ' + (i + 1)">
        <label [for]="'i-kind-' + i">Kind</label>
        <select [id]="'i-kind-' + i" #k (change)="set(i, { kind: k.value })">
          <option value="" [selected]="!row.kind">Choose a kind</option>
          @if (row.kind && !known(row.kind)) {
            <option [value]="row.kind" selected>{{ row.kind }}</option>
          }
          @for (kind of kinds(); track kind.code) {
            <option [value]="kind.code" [selected]="kind.code === row.kind">{{ kind.label }}</option>
          }
        </select>
        <label [for]="'i-value-' + i">Value</label>
        <input [id]="'i-value-' + i" #v [value]="row.value" (input)="set(i, { value: v.value })" [attr.aria-describedby]="error() ? 'e-identifiers' : null" />
        <button type="button" class="link" (click)="remove(i)" [attr.aria-label]="'Remove identifier ' + (i + 1)">Remove</button>
      </div>
    } @empty {
      <p class="muted">No identifiers.</p>
    }
    <div class="actions">
      <button type="button" id="add-identifier" (click)="add()">Add an identifier</button>
    </div>
  `,
})
export class CiIdentifiers {
  /** The kinds to choose from, in their order. */
  readonly kinds = input<IdentifierKind[]>([]);
  /** Why the identifiers cannot be saved, if so. */
  readonly error = input<string | null>(null);
  readonly rows = model<IdentifierRow[]>([]);

  /** True when the kind is among those offered (they may fail to load: the row keeps its kind then). */
  protected known(kind: string): boolean {
    return this.kinds().some((k) => k.code === kind);
  }

  protected set(index: number, change: Partial<IdentifierRow>): void {
    this.rows.update((rows) => rows.map((r, i) => (i === index ? { ...r, ...change } : r)));
  }

  protected add(): void {
    this.rows.update((rows) => [...rows, { kind: '', value: '' }]);
  }

  protected remove(index: number): void {
    this.rows.update((rows) => rows.filter((_, i) => i !== index));
  }
}
