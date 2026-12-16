import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { ApiError } from './api.service';
import { CiList } from './ci-list';
import { FakeApi, providers, settled } from './testing';

function item(id: string, name: string, cls: string) {
  return { id, name, class: cls, lifecycle: 'active', created_at: '2026-12-01T10:00:00Z', updated_at: '2026-12-02T11:30:00Z' };
}

async function open(api: FakeApi, url = '/') {
  TestBed.configureTestingModule({ providers: providers(api) });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url, CiList);
  await settled(harness.fixture);
  return harness;
}

describe('CI list', () => {
  it('AC4 shows a search box, a class filter, a table with name, class, lifecycle and last update', async () => {
    const api = new FakeApi();
    api.page = { items: [item('1', 'demo-esx-01', 'server')], total: 1, limit: 50, offset: 0 };
    const harness = await open(api);
    const el: HTMLElement = harness.routeNativeElement as HTMLElement;
    expect(el.querySelector('input[type=search]')).not.toBeNull();
    expect(el.querySelector('select')).not.toBeNull();
    expect(Array.from(el.querySelectorAll('th[scope=col]')).map((h) => h.textContent)).toEqual([
      'Name',
      'Class',
      'Lifecycle',
      'Last update',
    ]);
    const row = el.querySelector('tbody tr') as HTMLElement;
    expect(row.textContent).toContain('demo-esx-01');
    expect(row.textContent).toContain('Server');
    expect(row.textContent).toContain('Active');
    expect(row.textContent).toContain('2026-12-02');
    expect(row.querySelector('a')?.getAttribute('href')).toBe('/cis/1');
  });

  it('AC4 offers the classes of the metamodel in the filter', async () => {
    const harness = await open(new FakeApi());
    const labels = Array.from((harness.routeNativeElement as HTMLElement).querySelectorAll('option')).map((o) => o.textContent?.trim());
    expect(labels).toContain('Server');
    expect(labels).toContain('All classes');
  });

  it('AC4 passes the search, class and offset of the URL to the API, so a reload shows the same list', async () => {
    const api = new FakeApi();
    await open(api, '/?q=bill&class=server&offset=50');
    expect(api.lastQuery).toEqual({ q: 'bill', class: 'server', limit: 50, offset: 50 });
  });

  it('AC4 pages: Next is a link when more items exist, Previous is not', async () => {
    const api = new FakeApi();
    api.page = { items: [item('1', 'a', 'server')], total: 120, limit: 50, offset: 0 };
    const el = (await open(api)).routeNativeElement as HTMLElement;
    const paging = el.querySelector('nav.paging') as HTMLElement;
    expect(paging.querySelector('a[rel=next]')?.getAttribute('href')).toContain('offset=50');
    expect(paging.querySelector('a[rel=prev]')).toBeNull();
    expect(el.textContent).toContain('Showing 1–1 of 120');
  });

  it('AC9 says so when the API fails', async () => {
    const api = new FakeApi();
    api.page = new ApiError(503, 'database unavailable');
    const el = (await open(api)).routeNativeElement as HTMLElement;
    expect(el.querySelector('[role=alert]')?.textContent).toContain('could not be loaded');
  });

  it('AC9 says so when the server cannot be reached', async () => {
    const api = new FakeApi();
    api.page = new ApiError(null, '');
    const el = (await open(api)).routeNativeElement as HTMLElement;
    expect(el.querySelector('[role=alert]')?.textContent).toContain('cannot be reached');
  });

  it('AC10 has no form and no button', async () => {
    const api = new FakeApi();
    api.page = { items: [item('1', 'a', 'server')], total: 1, limit: 50, offset: 0 };
    const el = (await open(api)).routeNativeElement as HTMLElement;
    // Changed for UX plan step U9: the buttons of the menus "View" and "More" open a list of links; they send nothing.
    // Changed for UX plan step U10: "Peek" and the buttons that open "More filters", "Columns" and "Export" send nothing.
    expect(el.querySelectorAll('form, button:not(.c-menu__trigger, .c-peek, [aria-expanded]), input[type=submit]').length).toBe(0);
  });
});
