import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { CiState, Version } from './api';
import { ApiError } from './api.service';
import { CiAtDate, atOfInput, localInput, stateErrorText } from './ci-at-date';
import { CiDetail } from './ci-detail';
import { CiStateApi } from './ci-state-api';
import { FakeApi, providers, settled } from './testing';

class FakeStates implements Partial<CiStateApi> {
  calls: [string, string | null][] = [];
  answer: CiState | ApiError = state();

  state(id: string, at: string | null): Promise<CiState> {
    this.calls.push([id, at]);
    return this.answer instanceof ApiError ? Promise.reject(this.answer) : Promise.resolve(this.answer);
  }
}

function state(over: Partial<CiState['ci']> = {}): CiState {
  return {
    at: '2026-06-01T08:00:00.123456Z',
    version: 3,
    valid_from: '2026-05-30T10:00:00Z',
    valid_to: '2026-06-02T09:00:00Z',
    change_set: { id: 7, actor: 'ann', reason: 'new name', ticket_ref: null, request_id: null },
    ci: {
      id: '1',
      class: 'server',
      name: 'web-old',
      lifecycle: 'active',
      attrs: { cpu_count: 4, retired_attr: 'x' },
      row_version: 3,
      created_at: '2026-05-01T10:00:00Z',
      updated_at: '2026-05-30T10:00:00Z',
      deleted_at: null,
      organization_id: 'o1',
      organization_name: 'Retail',
      criticality: 'high',
      product_model: null,
      os_model: null,
      ...over,
    },
    relationships: [{ id: 'r1', rel_type: 'runs_on', direction: 'incoming', label: 'hosts', ci: { id: '2', name: 'app-then', class: 'application_instance' }, attrs: {}, row_version: 1 }],
    identifiers: [
      { id: 'i1', kind: 'serial_number', kind_label: 'Serial number', value: 'SN-1', normalized: 'SN-1', source: null, row_version: 1, created_at: '2026-05-01T10:00:00Z', updated_at: '2026-05-01T10:00:00Z' },
    ],
  };
}

async function open(states: FakeStates, url: string, api = new FakeApi()) {
  TestBed.configureTestingModule({ providers: [...providers(api), { provide: CiStateApi, useValue: states }] });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url);
  await settled(harness.fixture);
  return { el: harness.routeNativeElement as HTMLElement, harness };
}

describe('Item at a date', () => {
  it('shows the item as it was: fields, attributes, identifiers and relationships, with the date', async () => {
    const states = new FakeStates();
    const api = new FakeApi();
    api.attrDefs = [{ code: 'cpu_count', label: 'CPUs', data_type: 'int' } as FakeApi['attrDefs'][number]];
    const { el } = await open(states, '/cis/1/at?at=2026-06-01T08:00:00.123456Z', api);
    // The time goes to the API as the address gives it (to the microsecond).
    expect(states.calls).toEqual([['1', '2026-06-01T08:00:00.123456Z']]);
    expect(el.querySelector('h1')?.textContent).toBe('web-old');
    expect(el.querySelector('#state-at')?.textContent).toContain('The item as it was on 1 June 2026');
    const text = el.textContent ?? '';
    expect(text).toContain('Retail');
    expect(text).toContain('High');
    expect(text).toContain('by ann');
    expect(text).toContain('replaced on 2026-06-02');
    const terms = Array.from(el.querySelectorAll('#state-attributes dt')).map((t) => t.textContent);
    expect(terms).toEqual(expect.arrayContaining(['CPUs', 'retired_attr']));
    expect(el.querySelector('#state-identifiers')?.textContent).toContain('SN-1');
    const group = el.querySelector('section.group');
    expect(group?.querySelector('h3')?.textContent).toBe('hosts');
    // The related item opens at the same date.
    expect(group?.querySelector('a')?.getAttribute('href')).toBe('/cis/2/at?at=2026-06-01T08:00:00.123456Z');
    expect(el.querySelector('#see-today')?.getAttribute('href')).toBe('/cis/1');
    expect(el.querySelector('#state-limits')?.textContent).toContain('Contacts, software, vulnerabilities');
    expect(el.querySelector('#state-deleted')).toBeNull();
  });

  it('says when the item was deleted at that date, and that it had no relationships', async () => {
    const states = new FakeStates();
    states.answer = { ...state({ deleted_at: '2026-05-31T10:00:00Z' }), relationships: [], valid_to: null };
    const { el } = await open(states, '/cis/1/at?at=2026-06-01');
    expect(el.querySelector('#state-deleted')?.textContent).toContain('This item was deleted at that date');
    expect(el.textContent).toContain('This item had no relationships at that date.');
    expect(el.textContent).toContain('still the current version');
  });

  it('says so when the item did not exist then, or could not be seen', async () => {
    const states = new FakeStates();
    states.answer = new ApiError(404, 'no');
    const { el } = await open(states, '/cis/1/at?at=2000-01-01');
    expect(el.querySelector('[role=alert]')?.textContent).toContain('did not exist at that date');
    expect(el.querySelector('#see-today')?.getAttribute('href')).toBe('/cis/1');
    expect(stateErrorText(422)).toContain('cannot be read');
    expect(stateErrorText(null)).toContain('cannot be reached');
  });

  it('opens another date from the field, in UTC; an empty field is now', async () => {
    const states = new FakeStates();
    const { el, harness } = await open(states, '/cis/1/at');
    expect(states.calls).toEqual([['1', null]]);
    const input = el.querySelector('#state-when') as HTMLInputElement;
    expect(new Date(input.value).getTime()).toBe(new Date(localInput('2026-06-01T08:00:00.123456Z')).getTime());
    input.value = '2026-06-01T10:00:00';
    el.querySelector('form')?.dispatchEvent(new Event('submit'));
    await settled(harness.fixture);
    expect(states.calls.at(-1)).toEqual(['1', new Date('2026-06-01T10:00:00').toISOString()]);
  });

  it('turns times into the field and back', () => {
    const local = localInput('2026-06-01T08:00:00.123456Z');
    expect(local).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/);
    expect(atOfInput(local)).toBe('2026-06-01T08:00:00.000Z');
    expect(localInput('not a date')).toBe('');
    expect(atOfInput('')).toBeNull();
  });

  it('is loaded on first use, and the history of the item page links each line to the item at its date', async () => {
    const api = new FakeApi();
    const version: Version = {
      kind: 'ci',
      entity_id: '1',
      version: 2,
      op: 'U',
      at: '2026-12-01T10:00:00.654321Z',
      rel_type: null,
      diff: { name: ['a', 'b'] },
      change_set: { id: 1, actor: 'ann', reason: null, ticket_ref: null, request_id: null },
    };
    api.versions = [version];
    TestBed.configureTestingModule({ providers: providers(api) });
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/cis/1', CiDetail);
    await settled(harness.fixture);
    const link = Array.from((harness.routeNativeElement as HTMLElement).querySelectorAll('table a')).find(
      (a) => a.textContent?.trim() === 'See the item at this date',
    );
    expect(link?.getAttribute('href')).toBe('/cis/1/at?at=2026-12-01T10:00:00.654321Z');
    // The name a screen reader gives holds the words on the screen (WCAG 2.5.3), then the date.
    expect(link?.getAttribute('aria-label')).toMatch(/^See the item at this date: \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/);
    const route = TestBed.inject(Router).config.find((r) => r.path === 'cis/:id/at');
    expect(route?.loadComponent).toBeDefined();
    expect(route?.component).toBeUndefined();
    expect(await (route?.loadComponent as () => Promise<unknown>)()).toBe(CiAtDate);
  });
});
