import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { DashboardData, DashboardList, DashboardSummary } from './api';
import { DashboardsApi } from './dashboards-api';
import { MyDashboards } from './my-dashboards';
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
    favourite: false,
    widget_count: 2,
    needs_fix: false,
    row_version: 1,
    created_at: '2026-12-11T10:00:00Z',
    updated_at: '2026-12-11T10:00:00Z',
    updated_by: 'migration 0066',
    ...more,
  };
}

class FakeDashboards implements Partial<DashboardsApi> {
  items: DashboardSummary[] = [];
  stars: [string, boolean][] = [];
  answer: DashboardData = { ...summary('overview', { name: 'Overview' }), widgets: [] };
  list(): Promise<DashboardList> {
    return Promise.resolve({ total: this.items.length, limit: 200, offset: 0, items: this.items });
  }
  favourites(limit = 10): Promise<DashboardList> {
    const starred = this.items.filter((d) => d.favourite);
    return Promise.resolve({ total: starred.length, limit, offset: 0, items: starred.slice(0, limit) });
  }
  data(): Promise<DashboardData> {
    return Promise.resolve(this.answer);
  }
  star(code: string, on: boolean): Promise<boolean> {
    this.stars.push([code, on]);
    return Promise.resolve(on);
  }
}

async function open(url: string, fake: FakeDashboards) {
  TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: DashboardsApi, useValue: fake }] });
  const harness = await RouterTestingHarness.create(url);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

describe('stars on dashboards', () => {
  it('stars a dashboard from the list, and links to a new one', async () => {
    const fake = new FakeDashboards();
    fake.items = [summary('overview', { name: 'Overview', favourite: true }), summary('mine', { name: 'Mine', mine: true })];
    const { el, harness } = await open('/dashboards', fake);
    expect(el.querySelector('a[href="/dashboards/new"]')?.textContent).toBe('New dashboard');
    const buttons = [...el.querySelectorAll('tbody button')] as HTMLButtonElement[];
    expect(buttons.map((b) => [b.textContent?.trim(), b.getAttribute('aria-pressed'), b.getAttribute('aria-label')])).toEqual([
      ['Starred', 'true', 'Remove the star of Overview'],
      ['Star', 'false', 'Star Mine'],
    ]);
    buttons[1].click();
    await settled(harness.fixture);
    expect(fake.stars).toEqual([['mine', true]]);
    expect(buttons[1].textContent?.trim()).toBe('Starred');
  });

  it('offers Edit only to who may change it, a copy to everyone, and a star', async () => {
    const fake = new FakeDashboards();
    const { el, harness } = await open('/dashboards/overview', fake);
    expect(el.querySelector('a[href="/dashboards/overview/edit"]')).toBeNull();
    expect(el.querySelector('a[href="/dashboards/new?from=overview"]')?.textContent).toBe('Save a copy');
    const star = [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Star') as HTMLButtonElement;
    star.click();
    await settled(harness.fixture);
    expect(fake.stars).toEqual([['overview', true]]);
    expect(star.textContent?.trim()).toBe('Remove the star');
    TestBed.resetTestingModule();
    const mine = new FakeDashboards();
    mine.answer = { ...mine.answer, may_change: true };
    expect((await open('/dashboards/overview', mine)).el.querySelector('a[href="/dashboards/overview/edit"]')?.textContent).toBe('Edit');
  });

  it('lists the starred dashboards under the search box of the item list, and nothing without a star', async () => {
    const fake = new FakeDashboards();
    fake.items = [summary('overview', { name: 'Overview', favourite: true }), summary('mine', { name: 'Mine' })];
    TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: DashboardsApi, useValue: fake }] });
    const fixture = TestBed.createComponent(MyDashboards);
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('h2')?.textContent).toBe('My dashboards');
    expect([...el.querySelectorAll('a')].map((a) => [a.textContent, a.getAttribute('href')])).toEqual([['Overview', '/dashboards/overview']]);
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: DashboardsApi, useValue: new FakeDashboards() }] });
    const empty = TestBed.createComponent(MyDashboards);
    await settled(empty);
    expect((empty.nativeElement as HTMLElement).textContent?.trim()).toBe('');
  });
});
