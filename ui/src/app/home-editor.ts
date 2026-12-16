import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { AttentionReason, HomeAttention, HomeChange, HomeChanges, SearchQuery } from './api';
import { ApiError } from './api.service';
import { errorText } from './format';
import { HomeApi } from './home-api';
import { MY_ITEMS_QUERY } from './home-blocks';
import { utcText } from './home-security';
import { countText } from './quality-rule';
import { QUERY_PARAM, toAddress } from './search-query';
import { Chart } from './ui/chart';
import { Empty } from './ui/empty';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { Crit } from './ui/status';
import { Table, TableScroll } from './ui/table';

// The Editor blocks of Home (UX plan step U7, section 5.1): the tiles and "Needs your action" (`GET /home/attention`),
// and "Recent changes to your items" (`GET /home/changes`). The items of the person are those of "My items": their
// person or one of their teams is the owner, the business owner, the technical owner or the support team. Each block
// is one request; a block that fails shows its own error.

function failure(e: unknown, what: string): string {
  return errorText(e instanceof ApiError ? e.status : null, what);
}

const MORE_STYLE = `.c-home-more { margin: var(--space-3) 0 0; }`;

/** The rows of "Needs your action", and the changes of "Recent changes to your items". */
export const ATTENTION_ROWS = 10;
export const CHANGE_ROWS = 10;

/** The words when the sign-in is no person of Cairn: nothing is theirs, and who can fix it. */
export const NO_PERSON_TEXT =
  'Your sign-in is not linked to a person in Cairn, so no item is yours yet. Ask a Cairn administrator to add your sign-in to your person.';

/** The search of "My items" with one more condition (the tile "Past end of support"). */
export function mineWith(condition: SearchQuery['where']): SearchQuery {
  return { ...MY_ITEMS_QUERY, where: { and: [MY_ITEMS_QUERY.where, condition] } as SearchQuery['where'] };
}

/** The items of "My items" whose support has ended: the same items as the count `ended`. */
export const ENDED_QUERY = mineWith({ field: 'eol_status', op: 'eq', value: 'ended' });

function more(n: number): string {
  return n > 1 ? ` and ${n - 1} more` : '';
}

/** Why an item needs its owner, in words: "CVE-2021-44228, known exploited and 2 more", "No support team". */
export function reasonText(r: AttentionReason): string {
  switch (r.kind) {
    case 'exploited_vulnerability':
      return `${r.detail ?? 'A vulnerability'}, known exploited${more(r.count)}`;
    case 'critical_vulnerability':
      return `${r.detail ?? 'A vulnerability'}, critical${more(r.count)}`;
    case 'end_of_support':
      return r.detail ? `Support ended (${r.detail})` : 'Support ended';
    case 'no_owner':
      return 'No owner';
    case 'no_support_team':
      return 'No support team';
    case 'no_criticality':
      return 'No criticality';
    case 'data_error':
      return `Data error: ${r.detail ?? 'a rule'}${more(r.count)}`;
  }
}

/** A tile of "Needs your action": its label, its number and, when a page gives the same number, the search. */
export interface EditorTile {
  id: string;
  label: string;
  value: number;
  query: SearchQuery | null;
}

/** The tiles, in their order. "Your items" and "Past end of support" open the search with the same items. */
export function editorTiles(a: Pick<HomeAttention, 'items' | 'vulnerable' | 'ended' | 'data_errors'>): EditorTile[] {
  return [
    { id: 'items', label: 'Your items', value: a.items, query: MY_ITEMS_QUERY },
    { id: 'vulnerable', label: 'With an open vulnerability', value: a.vulnerable, query: null },
    { id: 'ended', label: 'Past end of support', value: a.ended, query: ENDED_QUERY },
    { id: 'errors', label: 'With a data error', value: a.data_errors, query: null },
  ];
}

/**
 * The tiles of the person's items and "Needs your action": the items that need them, the most critical first, with
 * why (an exploited or critical CVE with no decision, an ended support, no owner, no support team, no criticality, a
 * data error) and since when. The empty states say the next step.
 */
@Component({
  selector: 'app-home-attention',
  imports: [RouterLink, Chart, Crit, Empty, Loading, Message, Table, TableScroll],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: `
    ${MORE_STYLE}
    .c-home-why { margin: 0; padding: 0; list-style: none; }
    .c-home-attention-tiles { margin: 0 0 var(--space-4); }
  `,
  template: `
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (data(); as a) {
      @if (!a.person) {
        <div appEmpty>
          <p class="c-empty__text" id="home-attention-no-person">{{ noPerson }}</p>
        </div>
      } @else if (a.items === 0) {
        <div appEmpty>
          <p class="c-empty__text">No item has you or one of your teams as owner, business owner, technical owner or support team, so nothing needs you here. Add yourself as a contact on the page of your items.</p>
          <a routerLink="/">Open the configuration items</a>
        </div>
      } @else {
        <div appChart class="c-home-attention-tiles">
          <div class="c-tiles" id="home-editor-tiles">
            @for (t of tiles(); track t.id) {
              <div class="c-tile" [attr.data-tile]="t.id">
                <p class="c-tile__label" [id]="'home-editor-tile-' + t.id">{{ t.label }}</p>
                <p class="number c-tile__value">
                  @if (t.query) {
                    <a routerLink="/search" [queryParams]="address(t.query)" [attr.aria-describedby]="'home-editor-tile-' + t.id">{{ count(t.value) }}</a>
                  } @else {
                    {{ count(t.value) }}
                  }
                </p>
              </div>
            }
          </div>
        </div>
        @if (a.total === 0) {
          <div appEmpty>
            <p class="c-empty__text">Nothing needs your action on your items: each has an owner and a support team, no exploited or critical vulnerability is open, no support has ended and no data error was found.</p>
            <a routerLink="/search" [queryParams]="address(mine)">See your items</a>
          </div>
        } @else {
          <p id="home-attention-count">{{ summary() }}</p>
          <div appTableScroll label="Needs your action">
            <table appTable id="home-attention-table">
              <caption class="visually-hidden">Your items that need an action, the most critical first</caption>
              <thead>
                <tr>
                  <th scope="col">Item</th>
                  <th scope="col">Class</th>
                  <th scope="col">Why</th>
                  <th scope="col">Criticality</th>
                  <th scope="col">Since</th>
                </tr>
              </thead>
              <tbody>
                @for (r of a.rows; track r.id) {
                  <tr>
                    <th scope="row"><a [routerLink]="['/cis', r.id]">{{ r.name }}</a></th>
                    <td>{{ r.class_label }}</td>
                    <td>
                      <ul class="c-home-why">
                        @for (why of r.reasons; track why.kind) {
                          <li>{{ reason(why) }}</li>
                        }
                      </ul>
                    </td>
                    <td><span [appCrit]="r.criticality"></span></td>
                    <td><time [attr.datetime]="r.since">{{ r.since }}</time></td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
          <p class="c-home-more"><a routerLink="/search" [queryParams]="address(mine)">{{ seeAll() }}</a></p>
        }
      }
    } @else {
      <p appLoading>Loading what needs your action…</p>
    }
  `,
})
export class HomeAttentionBlock {
  private readonly home = inject(HomeApi);
  protected readonly data = signal<HomeAttention | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly tiles = computed(() => {
    const a = this.data();
    return a ? editorTiles(a) : [];
  });
  protected readonly summary = computed(() => {
    const a = this.data();
    if (!a) return '';
    const head = a.total === 1 ? '1 of your items needs an action.' : `${countText(a.total)} of your items need an action.`;
    return a.total > a.rows.length ? `${head} The ${a.rows.length} most critical are shown.` : head;
  });
  protected readonly seeAll = computed(() => {
    const n = this.data()?.items ?? 0;
    return n === 1 ? 'See your item' : `See your ${countText(n)} items`;
  });
  protected readonly noPerson = NO_PERSON_TEXT;
  protected readonly mine = MY_ITEMS_QUERY;
  protected readonly count = countText;
  protected readonly reason = reasonText;

  constructor() {
    this.home.attention(ATTENTION_ROWS).then(
      (a) => this.data.set(a),
      (e: unknown) => this.error.set(failure(e, 'What needs your action')),
    );
  }

  protected address(query: SearchQuery): Record<string, string> {
    return { [QUERY_PARAM]: toAddress(query) };
  }
}

const ORIGIN_WORDS: Readonly<Record<string, string>> = { ui: 'web UI', api: 'API', csv: 'CSV import', sync: 'sync', job: 'job' };

/** What a version did, in words: "Created", "Deleted", "Changed Criticality, Memory (GB)". */
export function changeText(c: Pick<HomeChange, 'op' | 'fields'>): string {
  if (c.op === 'I') return 'Created';
  if (c.op === 'D') return 'Deleted';
  return c.fields.length > 0 ? `Changed ${c.fields.map((f) => f.label).join(', ')}` : 'Changed';
}

/** Who made it and from where: "alma · web UI"; "vCenter Paris · sync". */
export function byText(c: Pick<HomeChange, 'actor' | 'origin'>): string {
  return c.origin ? `${c.actor} · ${ORIGIN_WORDS[c.origin] ?? c.origin}` : c.actor;
}

/**
 * "Recent changes to your items": the newest versions of the person's items, who made them, from where, why, and the
 * fields they changed. Each row links to the history of the item, which has the values.
 */
@Component({
  selector: 'app-home-changes',
  imports: [RouterLink, Empty, Loading, Message, Table, TableScroll],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: MORE_STYLE,
  template: `
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (data(); as d) {
      @if (!d.person) {
        <div appEmpty>
          <p class="c-empty__text" id="home-changes-no-person">No change to show: your sign-in is not linked to a person in Cairn.</p>
        </div>
      } @else if (d.items.length === 0) {
        <div appEmpty>
          <p class="c-empty__text">No change to your items yet. The changes made by people and by the sources show here.</p>
          <a routerLink="/search" [queryParams]="address">See your items</a>
        </div>
      } @else {
        <div appTableScroll label="Recent changes to your items">
          <table appTable id="home-changes-table">
            <caption class="visually-hidden">The newest changes to your items, newest first</caption>
            <thead>
              <tr>
                <th scope="col">Item</th>
                <th scope="col">Change</th>
                <th scope="col">By</th>
                <th scope="col">When</th>
              </tr>
            </thead>
            <tbody>
              @for (c of d.items; track c.ci_id + '-' + c.version) {
                <tr>
                  <th scope="row"><a [routerLink]="['/cis', c.ci_id]" fragment="history">{{ c.name }}</a></th>
                  <td>
                    {{ change(c) }}
                    @if (c.reason) {
                      <span class="muted"> · {{ c.reason }}</span>
                    }
                  </td>
                  <td>{{ by(c) }}</td>
                  <td><time [attr.datetime]="c.at">{{ when(c.at) }}</time></td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        <p class="muted c-home-more">The history of an item, on its page, has the old and new values.</p>
      }
    } @else {
      <p appLoading>Loading the recent changes…</p>
    }
  `,
})
export class HomeChangesBlock {
  private readonly home = inject(HomeApi);
  protected readonly data = signal<HomeChanges | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly address = { [QUERY_PARAM]: toAddress(MY_ITEMS_QUERY) };
  protected readonly change = changeText;
  protected readonly by = byText;
  protected readonly when = utcText;

  constructor() {
    this.home.changes(CHANGE_ROWS).then(
      (d) => this.data.set(d),
      (e: unknown) => this.error.set(failure(e, 'The recent changes to your items')),
    );
  }
}
