import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { CiVulnerabilities, Exposure } from './api';
import { Auth } from './auth';
import { exploitedText } from './ci-pills';
import { itemTabs, tabHolds, tabToShow } from './ci-tabs';
import { FakeApi, ci, providers, settled } from './testing';
import { VulnerabilitiesApi } from './vulnerabilities-api';

const facts = { relations: 0, exposures: 0, holdsSoftware: true, writer: true, hasSources: false };

describe('tabs of the item page', () => {
  it('opens the tab of the address, else the tab of an old section link, else Overview (All sections in open mode)', () => {
    expect(tabToShow({ tab: 'security' }, false)).toBe('security');
    expect(tabToShow({ tab: 'security' }, true)).toBe('security');
    expect(tabToShow({ tab: 'nope' }, false)).toBe('overview');
    expect(tabToShow({ fragment: 'contacts' }, false)).toBe('overview');
    expect(tabToShow({ fragment: 'ci-vulnerabilities' }, false)).toBe('security');
    expect(tabToShow({ fragment: 'history' }, false)).toBe('activity');
    expect(tabToShow({ fragment: 'impact' }, false)).toBe('relations');
    expect(tabToShow({ fragment: 'sources' }, false)).toBe('sources');
    expect(tabToShow({ view: 'impact' }, false)).toBe('relations');
    expect(tabToShow({}, false)).toBe('overview');
    expect(tabToShow({}, true)).toBe('all');
    expect(tabToShow({ fragment: 'history' }, true)).toBe('all');
  });

  it('draws a section in its tab and in All sections only', () => {
    expect(tabHolds('relations', 'impact')).toBe(true);
    expect(tabHolds('overview', 'impact')).toBe(false);
    expect(tabHolds('all', 'impact')).toBe(true);
    expect(tabHolds('overview', 'contacts')).toBe(true);
  });

  it('shows Security when the class holds software or the item has an exposure, and counts only above 0', () => {
    const keys = (f: typeof facts) => itemTabs(f, 'overview').map((t) => t.key);
    expect(keys(facts)).toEqual(['overview', 'relations', 'security', 'sources', 'activity', 'all']);
    expect(keys({ ...facts, holdsSoftware: false })).not.toContain('security');
    expect(keys({ ...facts, holdsSoftware: false, exposures: 2 })).toContain('security');
    expect(itemTabs({ ...facts, relations: 0 }, 'overview').find((t) => t.key === 'relations')?.count).toBeNull();
    expect(itemTabs({ ...facts, relations: 14, exposures: 3 }, 'overview').map((t) => t.count)).toEqual([null, 14, 3, null, null, null]);
  });

  it('shows Sources to a writer always, to a reader only when it has something', () => {
    const keys = (f: typeof facts) => itemTabs(f, 'overview').map((t) => t.key);
    expect(keys({ ...facts, writer: false })).not.toContain('sources');
    expect(keys({ ...facts, writer: false, hasSources: true })).toContain('sources');
    // The tab of the address is always there.
    expect(itemTabs({ ...facts, writer: false }, 'sources').map((t) => t.key)).toContain('sources');
  });

  it('says how many exploited CVEs', () => {
    expect(exploitedText(1)).toBe('1 exploited CVE');
    expect(exploitedText(3)).toBe('3 exploited CVEs');
  });
});

function exposure(id: number, kev: string | null): Exposure {
  const vulnerability = { code: `CVE-2026-000${id}`, summary: 'A flaw', severity: 'high', cvss_score: 8, cvss_vector: null, published: null, withdrawn: false, kev_added: kev, kev_due: null, kev_ransomware: false, epss_score: null, epss_percentile: null };
  const item = { id: '1', name: 'srv-01', class_code: 'server', class_label: 'Server', organization_id: 'r', organization_name: 'Retail', criticality: null };
  return { id, ci: item, depth: 0, vulnerability, opened_at: '2026-12-01T09:00:00Z', closed_at: null, close_reason: null, to_check: false, exact: true, reasons: [] } as unknown as Exposure;
}

class FakeVulns {
  ciVulnerabilities(): Promise<CiVulnerabilities> {
    return Promise.resolve({
      ci_id: '1',
      dependencies: false,
      state: 'open',
      hidden_dependencies: 0,
      open: 2,
      to_check: 0,
      total: 2,
      limit: 100,
      offset: 0,
      feeds: [],
      items: [exposure(1, '2021-12-10'), exposure(2, null)],
    } as unknown as CiVulnerabilities);
  }
}

async function open(url: string, mode: 'open' | 'oidc' = 'open') {
  const api = new FakeApi();
  api.ci = { ...ci('1', 'srv-01', 'server', { a: 1, b: 2, c: 3, d: 4, e: 5, f: 6, g: 7, h: 8 }), organization_id: 'r', organization_name: 'Retail' };
  TestBed.configureTestingModule({ providers: [...providers(api), { provide: VulnerabilitiesApi, useValue: new FakeVulns() }] });
  if (mode === 'oidc') {
    const auth = TestBed.inject(Auth);
    auth.mode.set('oidc');
    auth.user.set({ auth_mode: 'oidc', subject: 's', preferred_username: 'eda', name: 'Eda', roles: ['product-owner'] });
  }
  const harness = await RouterTestingHarness.create(url);
  await settled(harness.fixture);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

const sectionIds = (el: HTMLElement) => Array.from(el.querySelectorAll('.c-detail__main section.c-section[id]')).map((s) => s.id);
const tabWords = (el: HTMLElement) => Array.from(el.querySelectorAll('nav[aria-label="Views of this item"] a')).map((a) => a.textContent?.replace(/\s+/g, ' ').trim());

describe('item page with tabs', () => {
  it('opens on All sections with sign-in off: every section and the section navigation', async () => {
    const { el } = await open('/cis/1');
    expect(el.querySelector('nav[aria-label="Views of this item"] [aria-current="page"]')?.textContent?.trim()).toBe('All sections');
    expect(sectionIds(el)).toEqual(expect.arrayContaining(['attributes', 'ci-identifiers', 'relationships', 'contacts', 'history']));
    expect(el.querySelector('nav[aria-label="Sections"]')).not.toBeNull();
    expect(el.querySelector('aside.c-detail__side')).not.toBeNull();
  });

  it('opens on the Overview with sign-in on: key facts, the first attributes, contacts and short lists', async () => {
    const { harness, el } = await open('/cis/1', 'oidc');
    expect(el.querySelector('[aria-current="page"].c-tab')?.textContent?.trim()).toBe('Overview');
    expect(el.querySelector('aside.c-detail__side')).not.toBeNull();
    expect(el.querySelector('nav[aria-label="Sections"]')).toBeNull();
    const ids = sectionIds(el);
    expect(ids).toEqual(expect.arrayContaining(['attributes', 'contacts', 'overview-relationships', 'overview-history']));
    expect(ids).not.toContain('history');
    expect(ids).not.toContain('ci-identifiers');
    expect(el.querySelectorAll('#attributes dt').length).toBe(6);
    (el.querySelector('#more-attributes') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(el.querySelectorAll('#attributes dt').length).toBe(8);
  });

  it('shows the sections of one tab only, and the counts that call for action', async () => {
    const { el } = await open('/cis/1?tab=security');
    const ids = sectionIds(el);
    expect(ids).toEqual(expect.arrayContaining(['software', 'ci-vulnerabilities', 'ci-fixes']));
    expect(ids).not.toContain('attributes');
    expect(ids).not.toContain('history');
    expect(el.querySelector('aside.c-detail__side')).toBeNull();
    expect(tabWords(el)).toContain('Security (2)');
    expect(tabWords(el)).toContain('Relations'); // no relationship: no count
    expect(el.querySelector('#pill-exploited')?.textContent).toContain('1 exploited CVE');
  });

  it('puts each tab in the address, and keeps the other keys', async () => {
    const { el } = await open('/cis/1?tab=relations&view=impact');
    const hrefs = Array.from(el.querySelectorAll('nav[aria-label="Views of this item"] a')).map((a) => a.getAttribute('href'));
    expect(hrefs).toContain('/cis/1?tab=activity&view=impact');
    expect(hrefs).toContain('/cis/1?tab=all&view=impact');
  });

  it('opens the tab of an old section link with sign-in on', async () => {
    const { el } = await open('/cis/1#history', 'oidc');
    expect(el.querySelector('[aria-current="page"].c-tab')?.textContent?.trim()).toBe('Activity');
    expect(sectionIds(el)).toContain('history');
  });

  it('has Edit as the one primary action and the others in More, Delete last after a line', async () => {
    const { el } = await open('/cis/1?tab=overview');
    const actions = el.querySelector('.c-page-header__actions') as HTMLElement;
    expect(actions.querySelector('.c-menu__trigger')?.textContent?.trim()).toBe('More');
    const items = Array.from(actions.querySelectorAll('[role="menuitem"]')).map((a) => a.textContent?.trim());
    expect(items).toEqual(['Copy', 'Save as template', 'See at a date', 'Print', 'Delete']);
    expect(actions.querySelector('.c-menu hr + #delete-ci')).not.toBeNull();
    expect(actions.querySelector('.c-btn--primary')?.textContent?.trim()).toBe('Edit');
  });

  it('says on paper, on a tab other than All sections, that More > Print prints the whole item', async () => {
    const { el } = await open('/cis/1?tab=security');
    expect(el.querySelector('#print-tab-note.c-print-only')?.textContent).toBe('This is the tab Security. To print the whole item, use More > Print.');
  });

  it('has no such line on All sections', async () => {
    const { el } = await open('/cis/1?tab=all');
    expect(el.querySelector('#print-tab-note')).toBeNull();
  });

  it('scrolls to the place of a pill when clicked again, with the same address', async () => {
    const { harness, el } = await open('/cis/1?tab=security#ci-vulnerabilities');
    const scroll = vi.fn();
    const section = el.querySelector('#ci-vulnerabilities') as HTMLElement;
    section.scrollIntoView = scroll;
    // The address asks for the section: the page scrolls there once complete.
    await vi.waitFor(() => expect(scroll).toHaveBeenCalled());
    await new Promise((resolve) => setTimeout(resolve, 20));
    scroll.mockClear();
    (el.querySelector('#pill-exploited') as HTMLAnchorElement).click();
    await settled(harness.fixture);
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(TestBed.inject(Router).url).toBe('/cis/1?tab=security#ci-vulnerabilities');
    expect(scroll).toHaveBeenCalled();
  });

  it('prints All sections: from another tab it goes there first', async () => {
    const { harness, el } = await open('/cis/1?tab=overview');
    const print = vi.spyOn(window, 'print').mockImplementation(() => undefined);
    (el.querySelector('#print-ci') as HTMLButtonElement).click();
    await settled(harness.fixture);
    await new Promise((resolve) => setTimeout(resolve));
    expect(TestBed.inject(Router).url).toBe('/cis/1?tab=all');
    expect(print).toHaveBeenCalledOnce();
    print.mockRestore();
  });
});
