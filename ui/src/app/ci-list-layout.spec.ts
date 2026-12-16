import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { CiList } from './ci-list';
import { FakeApi, providers, settled } from './testing';

/** The item list in the design system (UI overhaul step 3): page header, table, pages, messages. */

function item(id: string, name: string, extra: Record<string, unknown> = {}) {
  return { id, name, class: 'server', lifecycle: 'active', created_at: '2026-12-01T10:00:00Z', updated_at: '2026-12-02T11:30:00Z', ...extra };
}

async function open(api: FakeApi, url = '/') {
  localStorage.clear();
  TestBed.configureTestingModule({ providers: providers(api) });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url, CiList);
  await settled(harness.fixture);
  return harness.routeNativeElement as HTMLElement;
}

const text = (el: Element | null | undefined) => (el?.textContent ?? '').replace(/\s+/g, ' ').trim();

describe('CI list layout', () => {
  it('has a page header with the h1 and the actions, "New configuration item" first', async () => {
    const api = new FakeApi();
    api.page = { items: [item('1', 'web01')], total: 1, limit: 50, offset: 0 };
    const el = await open(api);
    const header = el.querySelector('header.c-page-header') as HTMLElement;
    expect(text(header.querySelector('h1'))).toBe('Configuration items');
    expect(el.querySelectorAll('h1').length).toBe(1);
    // Changed for UX plan step U9: the other actions moved into "More" (idea 5), so only "New configuration item" is a
    // link of the actions row; the three others are menu items with the same names.
    const links = Array.from(header.querySelectorAll('.c-page-header__actions a:not([role=menuitem])')).map((a) => text(a));
    expect(links).toEqual(['New configuration item']);
    const more = Array.from(header.querySelectorAll('.c-page-header__actions [role=menuitem]')).map((a) => text(a));
    // UX plan step U16: one entry "Import", whose first step asks what the file is.
    expect(more).toEqual(['Import', 'Deleted items']);
    expect(header.querySelector('.c-page-header__actions a')?.classList).toContain('c-btn--primary');
  });

  it('shows the count above the table, the table in its scroll region, and the pages under it', async () => {
    const api = new FakeApi();
    api.page = { items: [item('1', 'web01'), item('2', 'web02')], total: 120, limit: 50, offset: 0 };
    const el = await open(api);
    const count = el.querySelector('.c-table-toolbar .c-table-toolbar__count') as HTMLElement;
    expect(text(count)).toBe('Showing 1–2 of 120');
    expect(count.getAttribute('aria-live')).toBe('polite');
    const region = el.querySelector('.c-table-scroll[role=region]') as HTMLElement;
    expect(region.getAttribute('aria-label')).toBe('Configuration items');
    const table = region.querySelector('table.c-table') as HTMLElement;
    expect(table.getAttribute('data-density')).toBe('compact');
    expect(el.querySelectorAll('table').length).toBe(1);
    expect(table.querySelectorAll('tr').length).toBe(3);
    const pages = el.querySelector('nav.c-pagination') as HTMLElement;
    expect(pages.getAttribute('aria-label')).toBe('Pages');
    expect(pages.classList).toContain('paging');
    expect(text(pages)).toContain('Page 1 of 3');
    expect(region.compareDocumentPosition(pages) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('shows criticality, organization and end of support with the marks of the design system', async () => {
    const api = new FakeApi();
    api.page = {
      items: [item('1', 'web01', { criticality: 'high', organization_name: 'Retail', eol_status: 'ending_soon', end_of_support: '2027-03-31' })],
      total: 1,
      limit: 50,
      offset: 0,
    };
    const el = await open(api);
    const row = el.querySelector('tbody tr') as HTMLElement;
    expect(row.querySelector('.c-crit')?.getAttribute('data-level')).toBe('3');
    expect(text(row.querySelector('.c-crit'))).toBe('High');
    expect(text(row.querySelector('.c-eos'))).toBe('Ends soon (2027-03-31)');
    expect(row.querySelector('td.eol-ended')).toBeNull();
  });

  it('says why nothing shows and offers to clear the search and the filters', async () => {
    const api = new FakeApi();
    api.page = { items: [], total: 0, limit: 50, offset: 0 };
    const el = await open(api, '/?q=nothing&class=server');
    expect(text(el.querySelector('.c-table-toolbar__count'))).toBe('No configuration items match.');
    expect(el.querySelector('table')).toBeNull();
    expect(el.querySelector('.c-density')).toBeNull();
    const clear = Array.from(el.querySelectorAll('.c-empty a')).find((a) => text(a) === 'Clear the search and the filters');
    expect(clear?.getAttribute('href')).toBe('/');
  });

  it('shows an error as an inline message with role alert', async () => {
    const api = new FakeApi();
    api.page = { items: [], total: 0, limit: 50, offset: 0 };
    const el = await open(api, '/?q=a%20b%20c%20d%20e%20f&in=everywhere');
    const alert = el.querySelector('[role=alert]') as HTMLElement;
    expect(alert.classList).toContain('c-message--error');
    expect(text(alert)).toBe('Search with 5 words at most.');
  });
});
