import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { AttentionItem, DashboardList, HomeAttention, HomeChange, HomeChanges, Me, SavedQueryList, SearchPage } from './api';
import { ApiError } from './api.service';
import { Auth, WRITER_ROLES } from './auth';
import { DashboardsApi } from './dashboards-api';
import { HomeApi } from './home-api';
import { EDITOR_BLOCKS, HOME_BLOCKS, MY_ITEMS_QUERY, PERSON_BLOCKS, homeBlocks } from './home-blocks';
import { ATTENTION_ROWS, CHANGE_ROWS, ENDED_QUERY, NO_PERSON_TEXT, byText, changeText, editorTiles, reasonText } from './home-editor';
import { SavedQueriesApi } from './saved-queries-api';
import { SearchApi } from './search-api';
import { fromAddress } from './search-query';
import { FakeApi, providers, settled } from './testing';

// UX plan step U7: the Editor blocks of Home. The tiles and "Needs your action" (`GET /home/attention`), "Recent
// changes to your items" (`GET /home/changes`), their empty states and their errors.

function fakeAuth(roles: string[]) {
  const user = signal<Me | null>({ auth_mode: 'oidc', subject: 's-1', preferred_username: 'pia', name: 'Pia Example', roles });
  return {
    mode: signal<'open' | 'oidc'>('oidc'),
    status: signal('ready'),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => roles.some((r) => WRITER_ROLES.includes(r))),
    displayName: computed(() => user()?.name ?? ''),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

function row(id: string, name: string, extra: Partial<AttentionItem> = {}): AttentionItem {
  return { id, name, class: 'application', class_label: 'Application', criticality: 'critical', since: '2026-12-09', reasons: [], ...extra };
}

function attention(extra: Partial<HomeAttention> = {}): HomeAttention {
  return {
    person: true,
    items: 24,
    vulnerable: 3,
    ended: 2,
    data_errors: 4,
    total: 2,
    limit: ATTENTION_ROWS,
    rows: [
      row('ci-1', 'pay-api', {
        reasons: [
          { kind: 'exploited_vulnerability', detail: 'CVE-2021-44228', count: 3, since: '2026-12-09' },
          { kind: 'no_support_team', detail: null, count: 1, since: '2026-01-01' },
        ],
      }),
      row('ci-2', 'srv-par-db-07', {
        class: 'server',
        class_label: 'Server',
        criticality: null,
        since: '2026-06-30',
        reasons: [{ kind: 'end_of_support', detail: 'Red Hat RHEL 7.9', count: 1, since: '2026-06-30' }],
      }),
    ],
    ...extra,
  };
}

function change(extra: Partial<HomeChange> = {}): HomeChange {
  return {
    ci_id: 'ci-2',
    name: 'srv-par-db-07',
    class_label: 'Server',
    version: 4,
    op: 'U',
    at: '2026-12-12T03:00:00Z',
    actor: 'vCenter Paris',
    origin: 'sync',
    reason: null,
    fields: [{ code: 'attrs.memory_gb', label: 'Memory (GB)' }],
    ...extra,
  };
}

class FakeHome implements Partial<HomeApi> {
  answer: HomeAttention | ApiError = attention();
  changed: HomeChanges | ApiError = { person: true, limit: CHANGE_ROWS, items: [change()] };
  asked: string[] = [];
  myPerson(): Promise<string | null> {
    this.asked.push('person');
    return Promise.resolve('p-1');
  }
  attention(limit: number): Promise<HomeAttention> {
    this.asked.push(`attention ${limit}`);
    return this.answer instanceof ApiError ? Promise.reject(this.answer) : Promise.resolve(this.answer);
  }
  changes(limit: number): Promise<HomeChanges> {
    this.asked.push(`changes ${limit}`);
    return this.changed instanceof ApiError ? Promise.reject(this.changed) : Promise.resolve(this.changed);
  }
}

const EMPTY = { total: 0, limit: 10, offset: 0, items: [] };

async function openHome(home = new FakeHome(), roles = ['product-owner']) {
  TestBed.configureTestingModule({
    providers: [
      ...providers(new FakeApi()),
      { provide: Auth, useValue: fakeAuth(roles) },
      { provide: HomeApi, useValue: home },
      { provide: DashboardsApi, useValue: { favourites: () => Promise.resolve(EMPTY as DashboardList), get: () => Promise.reject(new ApiError(404, 'x')) } },
      { provide: SavedQueriesApi, useValue: { list: () => Promise.resolve(EMPTY as SavedQueryList) } },
      { provide: SearchApi, useValue: { search: () => Promise.resolve({ columns: ['name'], items: [], limit: 10, offset: 0, total: 0 } as SearchPage) } },
    ],
  });
  const harness = await RouterTestingHarness.create('/home');
  for (let i = 0; i < 3; i++) {
    await settled(harness.fixture);
    await new Promise((done) => setTimeout(done));
  }
  await settled(harness.fixture);
  return harness.routeNativeElement as HTMLElement;
}

function text(el: Element | null): string {
  return (el?.textContent ?? '').replace(/\s+/g, ' ').trim();
}

function headings(el: HTMLElement): string[] {
  return Array.from(el.querySelectorAll('h2')).map((h) => text(h));
}

function cells(el: HTMLElement, table: string): string[][] {
  return Array.from(el.querySelectorAll(`#${table} tbody tr`)).map((r) => Array.from(r.children).map((c) => text(c)));
}

describe('the Editor blocks of Home: logic', () => {
  it('puts the Editor blocks first for an editor only, and only for a person who signed in', () => {
    expect(HOME_BLOCKS.editor.slice(0, 2)).toEqual([...EDITOR_BLOCKS]);
    for (const profile of ['security', 'reader', 'data-care', 'administrator', 'everything'] as const) {
      expect(HOME_BLOCKS[profile].some((b) => EDITOR_BLOCKS.includes(b)), profile).toBe(false);
    }
    expect(homeBlocks(['reader', 'editor']).slice(0, 4)).toEqual(['dashboards', 'mine', 'quality', 'searches']);
    expect(PERSON_BLOCKS).toEqual(['mine', ...EDITOR_BLOCKS]);
  });

  it('says why an item needs its owner, in words', () => {
    expect(reasonText({ kind: 'exploited_vulnerability', detail: 'CVE-2021-44228', count: 1, since: 'x' })).toBe('CVE-2021-44228, known exploited');
    expect(reasonText({ kind: 'critical_vulnerability', detail: 'CVE-2023-1', count: 3, since: 'x' })).toBe('CVE-2023-1, critical and 2 more');
    expect(reasonText({ kind: 'end_of_support', detail: 'Red Hat RHEL 7.9', count: 1, since: 'x' })).toBe('Support ended (Red Hat RHEL 7.9)');
    expect(reasonText({ kind: 'end_of_support', detail: null, count: 1, since: 'x' })).toBe('Support ended');
    expect(reasonText({ kind: 'no_owner', detail: null, count: 1, since: 'x' })).toBe('No owner');
    expect(reasonText({ kind: 'no_support_team', detail: null, count: 1, since: 'x' })).toBe('No support team');
    expect(reasonText({ kind: 'no_criticality', detail: null, count: 1, since: 'x' })).toBe('No criticality');
    expect(reasonText({ kind: 'data_error', detail: 'Server without rack', count: 2, since: 'x' })).toBe('Data error: Server without rack and 1 more');
  });

  it('gives the tiles in their order; the items and the ended support open the search with the same items', () => {
    const tiles = editorTiles({ items: 24, vulnerable: 3, ended: 2, data_errors: 4 });
    expect(tiles.map((t) => [t.label, t.value])).toEqual([
      ['Your items', 24],
      ['With an open vulnerability', 3],
      ['Past end of support', 2],
      ['With a data error', 4],
    ]);
    expect(tiles[0].query).toEqual(MY_ITEMS_QUERY);
    expect(tiles[2].query).toEqual(ENDED_QUERY);
    expect(ENDED_QUERY.where).toEqual({ and: [MY_ITEMS_QUERY.where, { field: 'eol_status', op: 'eq', value: 'ended' }] });
    expect(tiles[1].query).toBeNull();
    expect(tiles[3].query).toBeNull();
  });

  it('says what a change did and who made it', () => {
    expect(changeText(change())).toBe('Changed Memory (GB)');
    expect(changeText(change({ fields: [] }))).toBe('Changed');
    expect(changeText(change({ op: 'I', fields: [] }))).toBe('Created');
    expect(changeText(change({ op: 'D', fields: [] }))).toBe('Deleted');
    expect(byText(change())).toBe('vCenter Paris · sync');
    expect(byText(change({ actor: 'pia', origin: 'ui' }))).toBe('pia · web UI');
    expect(byText(change({ actor: 'old', origin: null }))).toBe('old');
  });
});

describe('the Editor blocks of Home', () => {
  it('gives an editor "Needs your action" and "Recent changes" first, each with its own request', async () => {
    const home = new FakeHome();
    const el = await openHome(home);
    expect(headings(el)).toEqual(['Needs your action', 'Recent changes to your items', 'My items', 'Starred searches', 'Starred dashboards']);
    expect(home.asked).toContain(`attention ${ATTENTION_ROWS}`);
    expect(home.asked).toContain(`changes ${CHANGE_ROWS}`);
  });

  it('shows the tiles, each search tile a link, and the items that need an action with why', async () => {
    const el = await openHome();
    const section = el.querySelector('#home-attention-section') as HTMLElement;
    const tiles = Array.from(section.querySelectorAll('.c-tile')).map((t) => [text(t.querySelector('.c-tile__label')), text(t.querySelector('.c-tile__value'))]);
    expect(tiles).toEqual([
      ['Your items', '24'],
      ['With an open vulnerability', '3'],
      ['Past end of support', '2'],
      ['With a data error', '4'],
    ]);
    const items = section.querySelector('[data-tile=items] a') as HTMLAnchorElement;
    expect(fromAddress(new URL(items.href, 'http://x').searchParams.get('query'))).toEqual(MY_ITEMS_QUERY);
    expect(items.getAttribute('aria-describedby')).toBe('home-editor-tile-items');
    const ended = section.querySelector('[data-tile=ended] a') as HTMLAnchorElement;
    expect(fromAddress(new URL(ended.href, 'http://x').searchParams.get('query'))).toEqual(ENDED_QUERY);
    expect(section.querySelector('[data-tile=vulnerable] a')).toBeNull();
    expect(text(section.querySelector('#home-attention-count'))).toBe('2 of your items need an action.');
    const table = section.querySelector('#home-attention-table') as HTMLTableElement;
    expect(text(table.querySelector('caption'))).toBe('Your items that need an action, the most critical first');
    expect(Array.from(table.querySelectorAll('thead th')).map((h) => [text(h), h.getAttribute('scope')])).toEqual([
      ['Item', 'col'],
      ['Class', 'col'],
      ['Why', 'col'],
      ['Criticality', 'col'],
      ['Since', 'col'],
    ]);
    expect(cells(el, 'home-attention-table')).toEqual([
      ['pay-api', 'Application', 'CVE-2021-44228, known exploited and 2 moreNo support team', 'Critical', '2026-12-09'],
      ['srv-par-db-07', 'Server', 'Support ended (Red Hat RHEL 7.9)', 'Not set', '2026-06-30'],
    ]);
    // Each reason is an item of a list.
    expect(Array.from(table.querySelectorAll('tbody tr:first-child li')).map((li) => text(li))).toEqual(['CVE-2021-44228, known exploited and 2 more', 'No support team']);
    expect(table.querySelector('tbody th[scope=row] a')?.getAttribute('href')).toBe('/cis/ci-1');
    expect(text(section.querySelector('.c-home-more a'))).toBe('See your 24 items');
  });

  it('says how many are shown when more items need an action than the rows', async () => {
    const home = new FakeHome();
    home.answer = attention({ total: 14 });
    const el = await openHome(home);
    expect(text(el.querySelector('#home-attention-count'))).toBe('14 of your items need an action. The 2 most critical are shown.');
  });

  it('says the next step when nothing needs an action, when the person has no item, and when no person', async () => {
    let home = new FakeHome();
    home.answer = attention({ total: 0, rows: [] });
    let el = await openHome(home);
    let section = el.querySelector('#home-attention-section') as HTMLElement;
    expect(text(section)).toContain('Nothing needs your action on your items');
    expect(section.querySelector('#home-editor-tiles')).not.toBeNull();
    expect(section.querySelector('.c-empty a')?.textContent).toBe('See your items');
    expect(section.querySelector('table')).toBeNull();
    TestBed.resetTestingModule();
    home = new FakeHome();
    home.answer = attention({ items: 0, vulnerable: 0, ended: 0, data_errors: 0, total: 0, rows: [] });
    el = await openHome(home);
    section = el.querySelector('#home-attention-section') as HTMLElement;
    expect(text(section)).toContain('No item has you or one of your teams as owner');
    expect(section.querySelector('#home-editor-tiles')).toBeNull();
    expect(section.querySelector('.c-empty a')?.getAttribute('href')).toBe('/');
    TestBed.resetTestingModule();
    home = new FakeHome();
    home.answer = attention({ person: false, items: 0, total: 0, rows: [] });
    home.changed = { person: false, limit: CHANGE_ROWS, items: [] };
    el = await openHome(home);
    expect(text(el.querySelector('#home-attention-no-person'))).toBe(NO_PERSON_TEXT);
    expect(text(el.querySelector('#home-changes-no-person'))).toBe('No change to show: your sign-in is not linked to a person in Cairn.');
    for (const empty of Array.from(el.querySelectorAll('#home-attention-section .c-empty, #home-changes-section .c-empty'))) {
      expect(empty.querySelectorAll('a, button').length).toBeLessThanOrEqual(1);
    }
  });

  it('shows the recent changes: what, who and from where, when, each item opening on its history', async () => {
    const home = new FakeHome();
    home.changed = {
      person: true,
      limit: CHANGE_ROWS,
      items: [change(), change({ ci_id: 'ci-1', name: 'pay-api', version: 1, op: 'I', fields: [], actor: 'pia', origin: 'ui', reason: 'new app', at: '2026-12-11T09:30:00Z' })],
    };
    const el = await openHome(home);
    const table = el.querySelector('#home-changes-table') as HTMLTableElement;
    expect(text(table.querySelector('caption'))).toBe('The newest changes to your items, newest first');
    expect(cells(el, 'home-changes-table')).toEqual([
      ['srv-par-db-07', 'Changed Memory (GB)', 'vCenter Paris · sync', '2026-12-12 03:00 UTC'],
      ['pay-api', 'Created · new app', 'pia · web UI', '2026-12-11 09:30 UTC'],
    ]);
    expect(table.querySelector('tbody th[scope=row] a')?.getAttribute('href')).toBe('/cis/ci-2#history');
  });

  it('says the next step when no change is there', async () => {
    const home = new FakeHome();
    home.changed = { person: true, limit: CHANGE_ROWS, items: [] };
    const el = await openHome(home);
    const section = el.querySelector('#home-changes-section') as HTMLElement;
    expect(text(section)).toContain('No change to your items yet.');
    expect(section.querySelector('.c-empty a')?.textContent).toBe('See your items');
  });

  it('shows the error of one block and still the other', async () => {
    const home = new FakeHome();
    home.answer = new ApiError(503, 'x');
    const el = await openHome(home);
    expect(text(el.querySelector('#home-attention-section [role=alert]'))).toBe('What needs your action could not be loaded: the server answered with an error (503).');
    expect(el.querySelector('#home-changes-table')).not.toBeNull();
    TestBed.resetTestingModule();
    const other = new FakeHome();
    other.changed = new ApiError(500, 'x');
    const again = await openHome(other);
    expect(text(again.querySelector('#home-changes-section [role=alert]'))).toBe(
      'The recent changes to your items could not be loaded: the server answered with an error (500).',
    );
    expect(again.querySelector('#home-attention-table')).not.toBeNull();
  });

  it('asks nothing of the Editor blocks for another profile', async () => {
    const home = new FakeHome();
    const el = await openHome(home, ['it-manager']);
    expect(headings(el)).not.toContain('Needs your action');
    expect(home.asked.filter((a) => a !== 'person')).toEqual([]);
  });
});
