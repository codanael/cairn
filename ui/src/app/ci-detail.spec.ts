import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { Version } from './api';
import { ApiError } from './api.service';
import { CiDetail } from './ci-detail';
import { FakeApi, ci, providers, settled } from './testing';

async function open(api: FakeApi, id = '1') {
  TestBed.configureTestingModule({ providers: providers(api) });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(`/cis/${id}`, CiDetail);
  await settled(harness.fixture);
  return harness.routeNativeElement as HTMLElement;
}

const version = (op: string, diff: Record<string, unknown>, reason: string | null): Version => ({
  kind: 'ci',
  entity_id: '1',
  version: 1,
  op,
  at: '2026-12-01T10:00:00Z',
  rel_type: null,
  diff: diff as Version['diff'],
  change_set: { id: 1, actor: 'ann', reason, ticket_ref: null, request_id: null },
});

describe('CI detail', () => {
  it('AC5 shows name, class, lifecycle, dates and attributes as key/value pairs', async () => {
    const api = new FakeApi();
    api.ci = ci('1', 'demo-db-billing', 'application', { engine: 'PostgreSQL', port: 5432 });
    const el = await open(api);
    expect(el.querySelector('h1')?.textContent).toBe('demo-db-billing');
    const text = el.textContent ?? '';
    expect(text).toContain('Application');
    expect(text).toContain('Active');
    expect(text).toContain('2026-12-01');
    const terms = Array.from(el.querySelectorAll('dt')).map((t) => t.textContent);
    expect(terms).toEqual(expect.arrayContaining(['engine', 'port']));
    expect(text).toContain('PostgreSQL');
    expect(text).toContain('5432');
  });

  it('AC6 groups relationships by label and links each related CI to its detail page', async () => {
    const api = new FakeApi();
    api.rels = [
      { id: 'r1', rel_type: 'runs_on', direction: 'outgoing', label: 'runs on', ci: { id: '2', name: 'demo-vm-01', class: 'server' } },
      { id: 'r2', rel_type: 'depends_on', direction: 'incoming', label: 'is used by', ci: { id: '3', name: 'demo-svc', class: 'application' } },
    ];
    const el = await open(api);
    const groups = Array.from(el.querySelectorAll('section.group'));
    expect(groups.map((g) => g.querySelector('h3')?.textContent)).toEqual(['runs on', 'is used by']);
    expect(groups[0].querySelector('a')?.getAttribute('href')).toBe('/cis/2');
    expect(groups[1].querySelector('a')?.textContent).toBe('demo-svc');
    expect(groups[1].querySelector('a')?.getAttribute('href')).toBe('/cis/3');
  });

  it('AC7 shows the history with when, what changed, by whom and why', async () => {
    const api = new FakeApi();
    api.versions = [version('I', { name: [null, 'x'] }, 'first load'), version('U', { lifecycle: ['planned', 'active'] }, 'go live')];
    const el = await open(api);
    const rows = Array.from(el.querySelectorAll('table tbody tr'));
    expect(rows.length).toBe(2);
    expect(rows[0].textContent).toContain('lifecycle: planned → active'); // newest first
    expect(rows[0].textContent).toContain('ann');
    expect(rows[0].textContent).toContain('go live');
    expect(rows[0].textContent).toContain('2026-12-01');
  });

  it('AC9 says the CI does not exist when the API answers 404', async () => {
    const api = new FakeApi();
    api.ci = new ApiError(404, 'CI not found');
    const el = await open(api, 'nope');
    expect(el.querySelector('[role=alert]')?.textContent).toContain('was not found');
  });

  it('AC9 says so when the API fails', async () => {
    const api = new FakeApi();
    api.ci = new ApiError(500, '');
    const el = await open(api);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('could not be loaded');
  });

  it('AC9 keeps the page when only the relationships fail', async () => {
    const api = new FakeApi();
    api.rels = new ApiError(503, '');
    const el = await open(api);
    expect(el.querySelector('h1')?.textContent).toBe('demo-app-billing');
    expect(el.querySelector('[role=alert]')?.textContent).toContain('relationships');
  });

  it('AC10 has no form and no button', async () => {
    const el = await open(new FakeApi());
    expect(el.querySelectorAll('form, button, input[type=submit]').length).toBe(0);
  });
});
