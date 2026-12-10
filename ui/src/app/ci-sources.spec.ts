import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { CiSources, Claim, FieldSources, IdentifierKind, SourceRecordRef } from './api';
import { ApiError } from './api.service';
import { routes } from './app.routes';
import { CiDetail } from './ci-detail';
import { CiForm } from './ci-form';
import { handMarkText, marked, matchedText, nextWinner, unknownIds, unlockEffect, valueText, winnerText } from './ci-sources';
import { ReconApi } from './recon-api';
import { FakeApi, ci, providers, settled } from './testing';

function claim(source: string, label: string, kind: Claim['kind'], value: unknown, extra: Partial<Claim> = {}): Claim {
  return {
    source,
    source_label: label,
    kind,
    value: value as Claim['value'],
    observed_at: '2026-12-01T09:00:00Z',
    actor: kind === 'manual' ? 'olga' : null,
    run_id: kind === 'manual' ? null : 7,
    hidden: false,
    priority: kind === 'manual' ? 0 : 100,
    rule: null,
    wins: false,
    why: null,
    ...extra,
  };
}

/** CPU count set by hand to 8 by olga; vCenter DC1 says 16 and lost. */
function cpuByHand(): FieldSources {
  const manual = claim('manual', 'Edits by hand', 'manual', 8, { wins: true });
  return {
    field: 'attr:cpu_count',
    label: 'CPU count',
    value: 8,
    claimed: true,
    winner: manual,
    differs: false,
    set_by_hand: { actor: 'olga', at: '2026-12-01T09:00:00Z', wins: true },
    claims: [manual, claim('vc', 'vCenter DC1', 'push', 16, { why: 'priority 100 against 0' })],
  };
}

/** The name, given by vCenter DC1. */
function nameFromSource(): FieldSources {
  const vc = claim('vc', 'vCenter DC1', 'push', 'srv-a', { wins: true });
  return { field: 'name', label: 'Name', value: 'srv-a', claimed: true, winner: vc, differs: false, set_by_hand: null, claims: [vc] };
}

function record(payload: SourceRecordRef['payload']): SourceRecordRef {
  return {
    id: 3,
    source: 'vc',
    source_label: 'vCenter DC1',
    record_type: 'host',
    key: 'vm-42',
    status: 'matched',
    matched_by: 'serial_number',
    first_seen_run: 5,
    last_seen_run: 7,
    last_seen_at: '2026-12-02T08:00:00Z',
    payload,
  };
}

function panel(mayUnlock: boolean, payload: SourceRecordRef['payload'] = { serial: 'SN-1' }): CiSources {
  const lifecycle: FieldSources = {
    field: 'lifecycle',
    label: 'Lifecycle',
    value: 'active',
    claimed: false,
    winner: null,
    differs: false,
    set_by_hand: null,
    claims: [],
  };
  return { ci_id: '1', name: 'srv-a', may_unlock: mayUnlock, fields: [nameFromSource(), lifecycle, cpuByHand()], records: [record(payload)] };
}

class FakeRecon {
  sources: CiSources | ApiError = panel(true);
  unlocks: [string, string, unknown][] = [];
  unlockError: ApiError | null = null;

  ciSources(): Promise<CiSources> {
    return this.sources instanceof ApiError ? Promise.reject(this.sources) : Promise.resolve(this.sources);
  }
  unlock(ciId: string, attr: string, change: unknown): Promise<CiSources> {
    this.unlocks.push([ciId, attr, change]);
    if (this.unlockError) return Promise.reject(this.unlockError);
    const before = this.sources as CiSources;
    const vc = claim('vc', 'vCenter DC1', 'push', 16, { wins: true });
    const cpu: FieldSources = { ...cpuByHand(), value: 16, winner: vc, set_by_hand: null, claims: [vc] };
    this.sources = { ...before, fields: before.fields.map((f) => (f.field === attr ? cpu : f)) };
    return Promise.resolve(this.sources);
  }
}

class Api extends FakeApi {
  identifierKinds(): Promise<IdentifierKind[]> {
    return Promise.resolve([{ code: 'serial_number', label: 'Serial number' } as IdentifierKind]);
  }
  organizationTree(): Promise<never[]> {
    return Promise.resolve([]);
  }
  classLifecycleTransitions(): Promise<{ defined_on: null; transitions: never[] }> {
    return Promise.resolve({ defined_on: null, transitions: [] });
  }
}

async function open(url: string, recon: FakeRecon, api = new Api()) {
  localStorage.clear();
  TestBed.configureTestingModule({ providers: [...providers(api), { provide: ReconApi, useValue: recon }] });
  const harness = await RouterTestingHarness.create();
  if (url.endsWith('/edit')) {
    await harness.navigateByUrl(url, CiForm);
  } else {
    await harness.navigateByUrl(url, CiDetail);
  }
  await settled(harness.fixture);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement, api };
}

function button(el: HTMLElement, label: string): HTMLButtonElement | undefined {
  return [...el.querySelectorAll('button')].find((b) => (b.textContent ?? '').replace(/\s+/g, ' ').trim().startsWith(label));
}

function rows(el: HTMLElement, selector: string): string[][] {
  return [...el.querySelectorAll(selector)].map((r) => [...r.querySelectorAll('th, td')].map((c) => c.textContent?.replace(/\s+/g, ' ').trim() ?? ''));
}

describe('ci-sources helpers', () => {
  it('say values in words', () => {
    const names = new Map([['org-1', 'Alpha Retail']]);
    expect(valueText('lifecycle', 'in_service', names)).toBe('In service');
    expect(valueText('organization', 'org-1', names)).toBe('Alpha Retail');
    expect(valueText('organization', 'org-2', names)).toBe('An organization you cannot see');
    expect(valueText('attr:cpu_count', 16, names)).toBe('16');
    expect(valueText('attr:note', null, names)).toBe('Empty');
  });

  it('say who gives a value and what an unlock does', () => {
    expect(winnerText(nameFromSource())).toBe('vCenter DC1 · run 7');
    expect(winnerText(cpuByHand())).toBe('Set by hand by olga');
    expect(winnerText({ ...cpuByHand(), winner: null })).toBe('No source claims this value');
    expect(nextWinner(cpuByHand())?.source).toBe('vc');
    expect(unlockEffect(cpuByHand(), new Map())).toBe('The value of vCenter DC1 replaces it: 16.');
    expect(unlockEffect({ ...cpuByHand(), claims: [cpuByHand().claims[0]] }, new Map())).toContain('No source claims this field');
    const hidden = cpuByHand();
    hidden.claims[1] = { ...hidden.claims[1], hidden: true, value: null };
    expect(unlockEffect(hidden, new Map())).toContain('an organization you cannot see');
    expect(handMarkText(cpuByHand(), new Map())).toBe('Set by hand by olga on 2026-12-01. vCenter DC1 gives 16.');
    // The form marks a field set by hand only when a source claims it too.
    expect(marked(cpuByHand())).toBe(true);
    expect(marked({ ...cpuByHand(), claims: [cpuByHand().claims[0]] })).toBe(false);
    expect(marked(nameFromSource())).toBe(false);
  });

  it('say how a record found its item, and which names are missing', () => {
    const kinds = new Map([['serial_number', 'Serial number']]);
    expect(matchedText('serial_number', kinds)).toBe('Serial number');
    expect(matchedText('hostname+name', kinds)).toBe('hostname and Class and name');
    expect(matchedText('created', kinds)).toBe('Created by the source');
    expect(matchedText(null, kinds)).toBe('—');
    const org: FieldSources = { ...nameFromSource(), field: 'organization', value: 'org-1', claims: [] };
    expect(unknownIds({ ...panel(true), fields: [org] }, new Map())).toEqual({ organizations: true, models: false });
    expect(unknownIds({ ...panel(true), fields: [org] }, new Map([['org-1', 'A']]))).toEqual({ organizations: false, models: false });
  });
});

describe('Sources section of the item page', () => {
  it('stays out of the first download', () => {
    expect(routes.find((r) => r.path === 'cis/:id/edit')?.loadComponent).toBeDefined();
  });

  it('shows the winner of each field first, and the claims that lost on demand', async () => {
    const { harness, el } = await open('/cis/1', new FakeRecon());
    expect(el.textContent).toContain('Sources');
    expect(rows(el, '#field-sources > tbody > tr')).toEqual([
      ['Name', 'srv-a', 'vCenter DC1 · run 7', '2026-12-01 09:00', ''],
      ['Lifecycle', 'Active', 'No source claims this value', '—', ''],
      ['CPU count', '8', 'Set by hand by olga', '2026-12-01 09:00', 'Other claims of CPU count (1) Unlock CPU count'],
    ]);
    expect(el.querySelector('#lost-attr-cpu_count')).toBeNull();
    const other = button(el, 'Other claims of CPU count');
    expect(other?.getAttribute('aria-expanded')).toBe('false');
    other?.click();
    await settled(harness.fixture);
    expect(other?.getAttribute('aria-expanded')).toBe('true');
    expect(rows(el, '#lost-attr-cpu_count tbody tr')).toEqual([['vCenter DC1', '16', '2026-12-01 09:00 · run 7', 'priority 100 against 0']]);
  });

  it('lists the records of the sources and shows a raw record on demand', async () => {
    const { harness, el } = await open('/cis/1', new FakeRecon());
    expect(rows(el, '#source-records tbody tr')[0].slice(0, 4)).toEqual(['vCenter DC1', 'vm-42 · Host', 'Matched', 'Serial number']);
    expect(el.querySelector('pre')).toBeNull();
    button(el, 'Raw record vm-42')?.click();
    await settled(harness.fixture);
    expect(el.querySelector('pre')?.textContent).toContain('"serial": "SN-1"');
  });

  it('unlocks a field after a confirmation, and shows the new value', async () => {
    const recon = new FakeRecon();
    const api = new Api();
    api.ci = ci('1', 'srv-a', 'server', { cpu_count: 8 });
    const { harness, el } = await open('/cis/1', recon, api);
    button(el, 'Unlock CPU count')?.click();
    await settled(harness.fixture);
    api.ci = ci('1', 'srv-a', 'server', { cpu_count: 16 });
    const form = el.querySelector('form[aria-labelledby="unlock-attr-cpu_count"]') as HTMLFormElement;
    expect(form.textContent).toContain('Set by hand by olga on 2026-12-01. The value of vCenter DC1 replaces it: 16.');
    (form.querySelector('#ul-reason') as HTMLInputElement).value = 'vCenter is right';
    form.querySelector('#ul-reason')?.dispatchEvent(new Event('input'));
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(recon.unlocks).toEqual([['1', 'attr:cpu_count', { actor: '', reason: 'vCenter is right', ticket: '' }]]);
    expect(el.querySelector('#field-sources [role=status], [role=status]')?.textContent).toContain('CPU count is unlocked. Its value: 16.');
    expect(rows(el, '#src-attr-cpu_count')[0]).toEqual(['CPU count', '16', 'vCenter DC1 · run 7', '2026-12-01 09:00', '']);
    // The page reads the item again: the attributes show the new value.
    expect([...el.querySelectorAll('dd')].map((d) => d.textContent?.trim())).toContain('16');
  });

  it('says why an unlock is refused', async () => {
    const recon = new FakeRecon();
    recon.unlockError = new ApiError(403, 'you have no write access to the organization of this item');
    const { harness, el } = await open('/cis/1', recon);
    button(el, 'Unlock CPU count')?.click();
    await settled(harness.fixture);
    el.querySelector('form[aria-labelledby="unlock-attr-cpu_count"]')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('The unlock could not be saved: you have no write access');
  });

  it('shows no Unlock and no raw record to a user who may not see them', async () => {
    const recon = new FakeRecon();
    recon.sources = panel(false, null);
    const { el } = await open('/cis/1', recon);
    expect(button(el, 'Unlock CPU count')).toBeUndefined();
    expect(button(el, 'Raw record vm-42')).toBeUndefined();
    expect(rows(el, '#source-records tbody tr')[0][1]).toBe('vm-42 · Host');
  });

  it('says when the sources cannot be read, and the rest of the page stays', async () => {
    const recon = new FakeRecon();
    recon.sources = new ApiError(500, 'boom');
    const { el } = await open('/cis/1', recon);
    expect(el.textContent).toContain('The sources of this item could not be loaded');
    expect(el.textContent).toContain('History');
  });
});

describe('Set by hand marks of the edit form', () => {
  function serverApi(): Api {
    const api = new Api();
    api.ci = { ...ci('1', 'srv-a', 'server', { cpu_count: 8 }), organization_id: 'org-1', organization_name: 'IT' };
    api.attrDefs = [{ code: 'cpu_count', label: 'CPU count', data_type: 'int', enum_values: null, ref_class: null, is_required: false }];
    return api;
  }

  it('marks a field set by hand and unlocks it in place', async () => {
    const recon = new FakeRecon();
    const api = serverApi();
    const { harness, el } = await open('/cis/1/edit', recon, api);
    const mark = el.querySelector('#m-attr-cpu_count');
    expect(mark?.textContent).toContain('Set by hand by olga on 2026-12-01. vCenter DC1 gives 16.');
    expect(el.querySelector('#a-cpu_count')?.getAttribute('aria-describedby')).toContain('m-attr-cpu_count');
    expect(el.querySelector('#m-name')).toBeNull();
    (el.querySelector('#f-name') as HTMLInputElement).value = 'srv-b';
    el.querySelector('#f-name')?.dispatchEvent(new Event('input'));
    api.ci = { ...(api.ci as ReturnType<typeof ci>), attrs: { cpu_count: 16 }, row_version: 2 };
    button(el, 'Unlock CPU count')?.click();
    await settled(harness.fixture);
    await settled(harness.fixture);
    expect(recon.unlocks.map((u) => u[1])).toEqual(['attr:cpu_count']);
    expect((el.querySelector('#a-cpu_count') as HTMLInputElement).value).toBe('16');
    expect((el.querySelector('#f-name') as HTMLInputElement).value).toBe('srv-b'); // the other change stays
    expect(el.querySelector('[role=status]')?.textContent).toContain('CPU count is unlocked. Its value: 16.');
    expect(el.querySelector('#m-attr-cpu_count')).toBeNull();
  });

  it('shows the mark without Unlock to a user who may not change the item', async () => {
    const recon = new FakeRecon();
    recon.sources = panel(false);
    const { el } = await open('/cis/1/edit', recon, serverApi());
    expect(el.querySelector('#m-attr-cpu_count')?.textContent).toContain('Set by hand by olga');
    expect(button(el, 'Unlock CPU count')).toBeUndefined();
  });
});
