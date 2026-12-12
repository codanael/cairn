import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { CiState } from './api';
import { CiDetail } from './ci-detail';
import { CiStateApi } from './ci-state-api';
import { FakeApi, ci, providers, settled } from './testing';

async function open(api: FakeApi) {
  TestBed.configureTestingModule({ providers: providers(api) });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl('/cis/1', CiDetail);
  await settled(harness.fixture);
  await settled(harness.fixture);
  return harness.routeNativeElement as HTMLElement;
}

describe('Item page layout', () => {
  it('has a page header: the name alone in the h1, then class, organization and criticality, and the actions', async () => {
    const api = new FakeApi();
    api.ci = { ...ci('1', 'srv-01', 'server'), organization_id: 'r', organization_name: 'Retail', criticality: 'high' };
    const el = await open(api);
    const header = el.querySelector('header.c-page-header') as HTMLElement;
    expect(header.querySelector('h1')?.textContent?.trim()).toBe('srv-01');
    const meta = header.querySelector('.c-page-header__meta') as HTMLElement;
    expect(meta.textContent).toContain('Server');
    expect(meta.querySelector('.c-org')?.textContent).toContain('Retail');
    expect(meta.querySelector('.c-crit')?.textContent).toContain('High');
    const actions = header.querySelector('.c-page-header__actions') as HTMLElement;
    const words = Array.from(actions.querySelectorAll('a, button')).map((a) => a.textContent?.trim());
    expect(words).toEqual(expect.arrayContaining(['Print', 'Delete', 'Edit']));
    // One primary action, the last one; Delete is never primary.
    expect(actions.querySelectorAll('.c-btn--primary').length).toBe(1);
    expect(words.at(-1)).toBe('Edit');
    expect(actions.querySelector('#delete-ci')?.classList).not.toContain('c-btn--primary');
  });

  it('marks an ended support in the header, a state someone must act on', async () => {
    const api = new FakeApi();
    api.ci = { ...ci('1', 'srv-01', 'server'), eol_status: 'ended', end_of_support: '2025-01-31' };
    const el = await open(api);
    expect(el.querySelector('.c-page-header__meta .c-pill')?.textContent).toContain('Support ended');
  });

  it('puts the key facts in the side column and every section in the main column, history last', async () => {
    const api = new FakeApi();
    api.ci = { ...ci('1', 'srv-01', 'server'), organization_id: 'r', organization_name: 'Retail' };
    const el = await open(api);
    const side = el.querySelector('aside.c-detail__side') as HTMLElement;
    const terms = Array.from(side.querySelectorAll('dt')).map((t) => t.textContent?.trim());
    expect(terms).toEqual(expect.arrayContaining(['Organization', 'Criticality', 'Lifecycle', 'Created', 'Last update']));
    expect(el.querySelector('dl.facts')?.closest('aside')).toBe(side); // the first fact list is the side one
    const sections = Array.from(el.querySelectorAll('.c-detail__main > section.c-section')).map((s) => s.id);
    expect(sections.slice(0, 3)).toEqual(['attributes', 'ci-identifiers', 'relationships']);
    expect(sections).toContain('contacts');
    expect(sections.at(-1)).toBe('history');
    expect(el.querySelector('#history h2')?.textContent).toBe('History');
  });

  it('has a section navigation with a link to each section that shows', async () => {
    const el = await open(new FakeApi());
    await new Promise((resolve) => setTimeout(resolve));
    const nav = el.querySelector('nav[aria-label="Sections"]') as HTMLElement;
    const links = Array.from(nav.querySelectorAll('a')).map((a) => a.getAttribute('href')?.replace(/^.*#/, '#'));
    expect(links).toEqual(expect.arrayContaining(['#attributes', '#relationships', '#history']));
  });

  it('has the print line, shown only on paper', async () => {
    const el = await open(new FakeApi());
    expect(el.querySelector('p.c-print-line')?.getAttribute('data-line')).toMatch(/^Printed from Cairn on /);
  });
});

describe('Item at a date layout', () => {
  it('has the same page header and columns, and a banner that says the date', async () => {
    const at = '2026-06-01T08:00:00Z';
    const state = {
      at,
      version: 1,
      valid_from: at,
      valid_to: null,
      change_set: { id: 1, actor: 'ann', reason: null, ticket_ref: null, request_id: null },
      ci: { ...ci('1', 'web-old', 'server'), organization_name: 'Retail', organization_id: 'o1', criticality: 'low' },
      relationships: [],
      identifiers: [],
    } as unknown as CiState;
    TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: CiStateApi, useValue: { state: () => Promise.resolve(state) } }] });
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl(`/cis/1/at?at=${at}`);
    await settled(harness.fixture);
    const el = harness.routeNativeElement as HTMLElement;
    expect(el.querySelector('header.c-page-header h1')?.textContent?.trim()).toBe('web-old');
    expect(el.querySelector('.c-page-header__meta .c-org')?.textContent).toContain('Retail');
    const banner = el.querySelector('#state-at') as HTMLElement;
    expect(banner.classList).toContain('c-message');
    expect(banner.textContent).toContain('The item as it was on 1 June 2026');
    expect(el.querySelector('aside.c-detail__side #state-version')).not.toBeNull();
    expect(Array.from(el.querySelectorAll('.c-detail__main > section.c-section')).map((s) => s.id)).toEqual(['attributes', 'ci-identifiers', 'relationships', 'not-shown']);
    expect(el.querySelector('nav[aria-label="Sections"]')).not.toBeNull();
  });
});
