import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { DashboardData, DashboardList, DashboardSummary, WidgetResult } from './api';
import { ApiError } from './api.service';
import { barGeometry, lineGeometry, shortLabel } from './dashboard-charts';
import { groupRows, isLine, monthRows, offLineText, sharedWith, widgetLink } from './dashboards';
import { DashboardsApi } from './dashboards-api';
import { FakeApi, providers, settled } from './testing';

function summary(code: string, more: Partial<DashboardSummary> = {}): DashboardSummary {
  return {
    code,
    name: code.replaceAll('-', ' '),
    description: null,
    owner_name: 'Cairn',
    mine: false,
    may_change: false,
    visibility: 'everyone',
    organization: null,
    widget_count: 2,
    needs_fix: false,
    row_version: 1,
    created_at: '2026-12-11T10:00:00Z',
    updated_at: '2026-12-11T10:00:00Z',
    updated_by: 'migration 0066',
    ...more,
  };
}

function widget(position: number, kind: string, definition: Record<string, unknown>, more: Partial<WidgetResult> = {}): WidgetResult {
  return { position, title: `W${position}`, kind, definition: { kind, ...definition }, needs_fix: false, problem: null, data: null, ...more };
}

const ORG_GROUPS: WidgetResult = widget(
  1,
  'groups',
  { query: { v: 1 }, group_by: 'organization' },
  {
    title: 'Items by organization',
    data: {
      field: 'organization',
      label: 'Organization',
      by: 'value',
      top: 2,
      total: 12,
      other: 2,
      other_groups: 1,
      groups: [
        { key: 'o-retail', label: 'Retail', count: 7 },
        { key: null, label: null, count: 3 },
      ],
    },
  },
);

const MONTHS: WidgetResult = widget(
  2,
  'groups',
  { query: { v: 1 }, group_by: 'created_at', chart: 'line' },
  {
    title: 'Added per month',
    data: {
      field: 'created_at',
      label: 'Created',
      by: 'month',
      top: 12,
      total: 9,
      other: 0,
      other_groups: 0,
      groups: [
        { key: '2026-10', label: '2026-10', count: 2 },
        { key: '2026-11', label: '2026-11', count: 3 },
        { key: '2026-12', label: '2026-12', count: 4 },
      ],
    },
  },
);

function overview(): DashboardData {
  return {
    ...summary('overview', { name: 'Overview', description: 'What you may read.' }),
    widgets: [
      widget(0, 'count', { query: { v: 1, class: 'server' } }, { title: 'Servers', data: { total: 27 } }),
      ORG_GROUPS,
      MONTHS,
      widget(
        3,
        'list',
        { saved_query: 'linux' },
        {
          title: 'First servers',
          data: { total: 5, columns: ['name', 'organization'], items: [{ id: 'c-1', cells: { name: 'srv-01', organization: { id: 'o', name: 'Retail' } } }] },
        },
      ),
      widget(4, 'groups', { query: { v: 1 }, group_by: 'attr:gone' }, { title: 'Broken', needs_fix: true, problem: 'group_by: there is no attribute gone' }),
      widget(5, 'quality', {}, { title: 'Quality', data: { day: '2026-12-10', rules: [{ code: 'r', name: 'Server with no location', category: 'location', state: 'ok', checked: 6, errors: 2 }] } }),
    ],
  };
}

class FakeDashboards implements Partial<DashboardsApi> {
  items: DashboardSummary[] = [];
  answer: DashboardData | ApiError = overview();
  calls: string[] = [];
  list(): Promise<DashboardList> {
    return Promise.resolve({ total: this.items.length, limit: 200, offset: 0, items: this.items });
  }
  data(code: string): Promise<DashboardData> {
    this.calls.push(code);
    return this.answer instanceof ApiError ? Promise.reject(this.answer) : Promise.resolve(this.answer);
  }
}

async function open(url: string, fake: FakeDashboards) {
  TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: DashboardsApi, useValue: fake }] });
  const harness = await RouterTestingHarness.create(url);
  await settled(harness.fixture);
  return harness.routeNativeElement as HTMLElement;
}

function section(el: HTMLElement, title: string): HTMLElement {
  const found = [...el.querySelectorAll('section')].find((s) => s.querySelector('h2')?.textContent?.trim() === title);
  if (!found) {
    throw new Error(`no widget ${title}`);
  }
  return found as HTMLElement;
}

describe('dashboards', () => {
  it('lists the dashboards with their owner, sharing, widgets and the ones that need a fix', async () => {
    const fake = new FakeDashboards();
    fake.items = [
      summary('overview', { name: 'Overview', widget_count: 8 }),
      summary('mine', { name: 'Mine', mine: true, visibility: 'private', needs_fix: true }),
      summary('retail', { name: 'Retail', visibility: 'organization', organization: { id: 'o', name: 'Alpha Retail' }, owner_name: 'alma' }),
    ];
    const el = await open('/dashboards', fake);
    const rows = [...el.querySelectorAll('tbody tr')].map((r) => r.textContent?.replace(/\s+/g, ' ').trim());
    expect(rows[0]).toContain('Overview');
    expect(rows[0]).toContain('Everyone');
    expect(rows[0]).toContain('8');
    expect(rows[1]).toContain('You');
    expect(rows[1]).toContain('Only the owner');
    expect(rows[1]).toContain('Needs a fix');
    expect(rows[2]).toContain('Alpha Retail');
    expect(el.querySelector('a[href="/dashboards/overview"]')).not.toBeNull();
  });

  it('shows each widget: a number, bars with their numbers and a table, a line, rows, quality, and a widget to fix', async () => {
    const fake = new FakeDashboards();
    const el = await open('/dashboards/overview', fake);
    expect(fake.calls).toEqual(['overview']);
    expect(el.querySelector('h1')?.textContent).toBe('Overview');
    expect(el.textContent).toContain('Counted now, among the items you may read.');
    expect(section(el, 'Servers').querySelector('.number')?.textContent).toBe('27');
    const link = section(el, 'Servers').querySelector('a') as HTMLAnchorElement;
    expect(link.textContent).toBe('See the items');
    expect(decodeURIComponent(link.href)).toContain('/search?query={"v":1,"class":"server"}');

    // Bars: the number at the end of each bar, "Not set" and "Other"; the same numbers in a table, not colour alone.
    const orgs = section(el, 'Items by organization');
    const texts = [...orgs.querySelectorAll('svg text')].map((t) => t.textContent?.trim());
    expect(texts).toEqual(['Retail', '7', 'Not set', '3', 'Other (1 more value)', '2']);
    expect(orgs.querySelector('svg')?.getAttribute('aria-hidden')).toBe('true');
    const table = [...orgs.querySelectorAll('table tbody tr')].map((r) => [...r.children].map((c) => c.textContent?.trim()).join(' '));
    expect(table).toEqual(['Retail 7', 'Not set 3', 'Other (1 more value) 2']);
    expect(orgs.querySelector('table caption')?.textContent).toContain('Items by organization, items per organization');
    expect(orgs.textContent).toContain('12 items in all.');

    // A line for the months, oldest first, with a table of each month.
    const months = section(el, 'Added per month');
    expect(months.querySelector('path')?.getAttribute('d')).toMatch(/^M48,\d+(\.\d)? L/);
    expect(months.querySelector('summary')?.textContent).toBe('The numbers of each month');
    expect([...months.querySelectorAll('tbody th')].map((t) => t.textContent)).toEqual(['2026-10', '2026-11', '2026-12']);

    const list = section(el, 'First servers');
    expect(list.querySelector('tbody th a')?.getAttribute('href')).toBe('/cis/c-1');
    expect(list.querySelector('tbody')?.textContent).toContain('Retail');
    expect(list.textContent).toContain('1 of 5 items.');
    expect((list.querySelector('p a') as HTMLAnchorElement).getAttribute('href')).toBe('/saved-searches/linux');

    expect(section(el, 'Broken').textContent).toContain('Needs a fix: group_by: there is no attribute gone');
    expect(section(el, 'Quality').querySelector('svg text')?.textContent).toBe('Server with no location');
    expect(section(el, 'Quality').textContent).toContain('At the run of 2026-12-10.');
  });

  it('says why a dashboard does not open', async () => {
    const fake = new FakeDashboards();
    fake.answer = new ApiError(404, 'dashboard not found');
    expect((await open('/dashboards/nope', fake)).textContent).toContain('The dashboard was not found.');
    TestBed.resetTestingModule();
    const slow = new FakeDashboards();
    slow.answer = new ApiError(503, 'this dashboard takes too long; ask its owner to narrow the queries of its widgets');
    expect((await open('/dashboards/slow', slow)).textContent).toContain('This dashboard takes too long');
  });

  it('draws bars and lines from the numbers, and links each widget to its items', () => {
    const { bars, height } = barGeometry([
      { label: 'a', count: 10 },
      { label: 'b', count: 5 },
      { label: 'c', count: 0 },
    ]);
    expect(bars.map((b) => b.width)).toEqual([356, 178, 0]);
    expect(height).toBe(72);
    expect(shortLabel('x'.repeat(40))).toHaveLength(30);
    const line = lineGeometry([
      { label: '2026-11', count: 0 },
      { label: '2026-12', count: 4 },
    ]);
    expect(line.path).toBe('M48,136 L628,33.6');
    expect(line.grid.map((g) => g.value)).toEqual([0, 2.5, 5]);
    expect(groupRows(ORG_GROUPS.data!).map((r) => r.label)).toEqual(['Retail', 'Not set', 'Other (1 more value)']);
    expect(isLine(MONTHS)).toBe(true);
    expect(isLine(ORG_GROUPS)).toBe(false);
    expect(widgetLink(widget(0, 'quality', {}))).toEqual({ path: '/quality', params: {} });
    expect(widgetLink(widget(0, 'count', { query: 'not an object' }))).toBeNull();
    expect(sharedWith({ visibility: 'organization', organization: null })).toBe('An organization');
  });

  it('draws only months on a line: the items of earlier months and with no date are said, not drawn', () => {
    const months = {
      by: 'month' as const,
      total: 10,
      other: 3,
      other_groups: 2,
      groups: [
        { key: '2026-11', label: '2026-11', count: 4 },
        { key: '2026-12', label: '2026-12', count: 2 },
        { key: null, label: null, count: 1 },
      ],
    };
    const dated = months.groups.slice(0, 2);
    expect(monthRows(months).map((r) => r.label)).toEqual(['2026-11', '2026-12']);
    expect(offLineText(months)).toBe('4 items of earlier months or with no date are not on the line.');
    expect(offLineText({ ...months, other: 0 })).toBe('1 item with no date is not on the line.');
    expect(offLineText({ ...months, groups: dated })).toBe('3 items of earlier months are not on the line.');
    expect(offLineText({ ...months, other: 0, groups: dated })).toBeNull();
  });
});
