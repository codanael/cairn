import { Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { CiRef, CiRelationship } from './api';

/** One unit of a rack, from the top. `span` is set on the top unit of an item: the number of units it takes. */
export interface RackRow {
  unit: number;
  item: CiRef | null;
  span: number;
}

/** What a rack holds: its units from the top, the items with no position, and the number of units taken. */
export interface RackView {
  rows: RackRow[];
  unplaced: CiRef[];
  used: number;
}

function units(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= 1 ? value : null;
}

/**
 * The units of a rack of `height` units (ADR 0025), from the items located in it: `position_u` is the lowest unit an
 * item takes, `height_units` the number of units (1 when not given). The database keeps them inside the rack and free.
 */
export function rackView(height: number, rels: CiRelationship[]): RackView {
  const inside = rels.filter((r) => r.rel_type === 'located_in' && r.direction === 'incoming');
  const byUnit = new Map<number, { item: CiRef; top: number }>();
  const unplaced: CiRef[] = [];
  for (const r of inside) {
    const pos = units(r.attrs?.['position_u']);
    if (pos === null) {
      unplaced.push(r.ci);
      continue;
    }
    const top = pos + (units(r.attrs?.['height_units']) ?? 1) - 1;
    for (let u = pos; u <= Math.min(top, height); u++) {
      byUnit.set(u, { item: r.ci, top: Math.min(top, height) });
    }
  }
  const rows: RackRow[] = [];
  for (let u = height; u >= 1; u--) {
    const taken = byUnit.get(u);
    rows.push({ unit: u, item: taken?.item ?? null, span: taken && taken.top === u ? u - firstUnit(byUnit, u) + 1 : 0 });
  }
  return { rows, unplaced, used: byUnit.size };
}

/** The lowest unit of the item that takes unit `u`. */
function firstUnit(byUnit: Map<number, { item: CiRef }>, u: number): number {
  const id = byUnit.get(u)?.item.id;
  let low = u;
  while (low > 1 && byUnit.get(low - 1)?.item.id === id) {
    low--;
  }
  return low;
}

/** The units of a rack, from the top, each with the item that takes it; shown on the page of a rack. */
@Component({
  selector: 'app-rack-units',
  imports: [RouterLink],
  template: `
    <h2>Units</h2>
    @if (height(); as h) {
      @let v = view();
      <p id="rack-usage">{{ v.used }} of {{ h }} units taken</p>
      <table id="rack-units" class="rack">
        <caption class="visually-hidden">Units of {{ name() }}, from the top</caption>
        <thead>
          <tr>
            <th scope="col">Unit</th>
            <th scope="col">Item</th>
          </tr>
        </thead>
        <tbody>
          @for (row of v.rows; track row.unit) {
            <tr>
              <th scope="row">{{ row.unit }}</th>
              @if (!row.item) {
                <td class="muted">—</td>
              } @else if (row.span > 0) {
                <td [attr.rowspan]="row.span">
                  <a [routerLink]="['/cis', row.item.id]">{{ row.item.name }}</a>
                </td>
              }
            </tr>
          }
        </tbody>
      </table>
      @if (v.unplaced.length > 0) {
        <p id="rack-unplaced">
          Also in this rack, with no position:
          @for (i of v.unplaced; track i.id) {
            <a [routerLink]="['/cis', i.id]">{{ i.name }}</a>{{ $last ? '' : ', ' }}
          }
        </p>
      }
    } @else {
      <p class="muted">The height of the rack is not recorded.</p>
    }
  `,
})
export class RackUnits {
  readonly name = input('');
  readonly height = input<number | null>(null);
  readonly rels = input<CiRelationship[]>([]);

  protected readonly view = computed(() => rackView(this.height() ?? 0, this.rels()));
}
