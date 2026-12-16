import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Version } from './api';
import { ApiError } from './api.service';
import { CiDetail } from './ci-detail';
import { FakeApi, ci, openForms, providers, settled } from './testing';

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
});

describe('CI detail changes', () => {
  it('links to the edit page', async () => {
    const el = await open(new FakeApi());
    const edit = Array.from(el.querySelectorAll('a')).find((a) => a.textContent?.trim() === 'Edit');
    expect(edit?.getAttribute('href')).toBe('/cis/1/edit');
  });

  it('deletes the item after a confirmation, with the reason', async () => {
    const api = new FakeApi();
    TestBed.configureTestingModule({ providers: providers(api) });
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/cis/1', CiDetail);
    await settled(harness.fixture);
    const el = harness.routeNativeElement as HTMLElement;
    const button = (label: string) => Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.trim() === label);
    button('Delete')?.click();
    await settled(harness.fixture);
    expect(api.writes).toEqual([]);
    const reason = el.querySelector('#d-reason') as HTMLInputElement;
    reason.value = 'retired';
    reason.dispatchEvent(new Event('input'));
    el.querySelector('form.confirm')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.writes[0]).toEqual(['deleteCi', '1', expect.objectContaining({ reason: 'retired' })]);
    expect(TestBed.inject(Router).url).toBe('/');
  });

  it('removes a relationship after a confirmation, with the reason typed', async () => {
    const api = new FakeApi();
    api.rels = [{ id: 'r1', rel_type: 'runs_on', direction: 'outgoing', label: 'runs on', ci: { id: '2', name: 'vm-01', class: 'server' } }];
    TestBed.configureTestingModule({ providers: providers(api) });
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/cis/1', CiDetail);
    await settled(harness.fixture);
    const el = harness.routeNativeElement as HTMLElement;
    (el.querySelector('#remove-r1') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(api.writes).toEqual([]);
    expect(el.textContent).toContain('Remove "runs on vm-01"?');
    const reason = el.querySelector('#u-reason') as HTMLInputElement;
    reason.value = 'moved';
    reason.dispatchEvent(new Event('input'));
    const ticket = el.querySelector('#u-ticket') as HTMLInputElement;
    ticket.value = 'CHG-7';
    ticket.dispatchEvent(new Event('input'));
    api.rels = [];
    el.querySelector('section.group form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.writes[0]).toEqual(['deleteRelationship', 'r1', expect.objectContaining({ reason: 'moved', ticket: 'CHG-7' })]);
    expect(el.textContent).toContain('This item has no relationships.');
  });

  it('links in the right direction for an incoming rule, and hides items already linked', async () => {
    const api = new FakeApi();
    api.ci = ci('1', 'srv-01', 'server');
    api.rels = [{ id: 'r1', rel_type: 'runs_on', direction: 'incoming', label: 'hosts', ci: { id: '8', name: 'inst-a', class: 'application_instance' } }];
    api.rules = [
      { rel_type: 'runs_on', direction: 'incoming', label: 'hosts', other_class: 'application_instance', other_class_label: 'Application instance', max_targets: null },
    ];
    const item = (id: string, name: string) => ({ id, class: 'application_instance', name, lifecycle: 'active', created_at: '', updated_at: '' });
    api.page = { items: [item('8', 'inst-a'), item('9', 'inst-b')], total: 2, limit: 50, offset: 0 };
    TestBed.configureTestingModule({ providers: providers(api) });
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/cis/1', CiDetail);
    await settled(harness.fixture);
    const el = harness.routeNativeElement as HTMLElement;
    // Changed for UX plan U12: the form stays closed until its button is clicked.
    await openForms(el, harness.fixture);
    const type = el.querySelector('#r-type') as HTMLSelectElement;
    type.value = '0';
    type.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    const offered = Array.from(el.querySelectorAll('input[name=r-other]')).map((r) => (r as HTMLInputElement).value);
    expect(offered).toEqual(['9']);
    const radio = el.querySelector('input[name=r-other]') as HTMLInputElement;
    radio.checked = true;
    radio.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    el.querySelector('app-rel-add form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.writes[0]).toEqual(['createRelationship', { rel_type: 'runs_on', source_id: '9', target_id: '1' }, expect.anything()]);
  });

  it('adds a relationship of a type the class allows', async () => {
    const api = new FakeApi();
    api.ci = ci('1', 'app-01', 'application');
    api.rules = [
      { rel_type: 'depends_on', direction: 'outgoing', label: 'depends on', other_class: 'database_instance', other_class_label: 'Database instance', max_targets: null },
    ];
    api.page = { items: [{ id: '9', class: 'database_instance', name: 'db-01', lifecycle: 'active', created_at: '', updated_at: '' }], total: 1, limit: 21, offset: 0 };
    TestBed.configureTestingModule({ providers: providers(api) });
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/cis/1', CiDetail);
    await settled(harness.fixture);
    const el = harness.routeNativeElement as HTMLElement;
    // Changed for UX plan U12: the form stays closed until its button is clicked.
    await openForms(el, harness.fixture);
    const type = el.querySelector('#r-type') as HTMLSelectElement;
    expect(Array.from(type.options).map((o) => o.textContent?.trim())).toContain('depends on · Database instance');
    type.value = '0';
    type.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    expect(api.lastQuery).toEqual(expect.objectContaining({ class: 'database_instance' }));
    const radio = el.querySelector('input[name=r-other]') as HTMLInputElement;
    radio.checked = true;
    radio.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    el.querySelector('app-rel-add form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.writes[0]).toEqual(['createRelationship', { rel_type: 'depends_on', source_id: '1', target_id: '9' }, expect.anything()]);
  });
});
