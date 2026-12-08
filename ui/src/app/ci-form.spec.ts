import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { ApiError } from './api.service';
import { CiForm } from './ci-form';
import { FakeApi, ci, providers, settled } from './testing';

async function open(api: FakeApi, url: string) {
  localStorage.clear();
  TestBed.configureTestingModule({ providers: providers(api) });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url, CiForm);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function type(el: HTMLElement, selector: string, value: string): void {
  const input = el.querySelector(selector) as HTMLInputElement | HTMLSelectElement;
  input.value = value;
  input.dispatchEvent(new Event(input instanceof HTMLSelectElement ? 'change' : 'input'));
}

async function submit(harness: RouterTestingHarness, el: HTMLElement): Promise<void> {
  el.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
  await settled(harness.fixture);
}

describe('CI form', () => {
  it('creates an item with the attributes of its class, then opens it', async () => {
    const api = new FakeApi();
    api.attrDefs = [
      { code: 'fqdn', label: 'FQDN', data_type: 'string', enum_values: null, ref_class: null, is_required: false },
      { code: 'cpu_count', label: 'CPU count', data_type: 'int', enum_values: null, ref_class: null, is_required: false },
    ];
    const { harness, el } = await open(api, '/cis/new?class=server');
    expect(el.querySelector('h1')?.textContent).toContain('New configuration item');
    const classes = Array.from(el.querySelectorAll('#f-class option')).map((o) => o.textContent?.trim());
    expect(classes).toContain('Server');
    expect(classes).not.toContain('Host'); // abstract
    type(el, '#f-name', 'web01');
    type(el, '#f-lifecycle', 'active');
    type(el, '#a-fqdn', 'web01.example');
    type(el, '#a-cpu_count', '4');
    type(el, '#f-author', 'ann');
    type(el, '#f-reason', 'new server');
    await submit(harness, el);
    expect(api.writes[0]).toEqual([
      'createCi',
      { class: 'server', name: 'web01', lifecycle: 'active', attrs: { fqdn: 'web01.example', cpu_count: 4 } },
      { actor: 'ann', reason: 'new server', ticket: '' },
    ]);
    expect(TestBed.inject(Router).url).toBe('/cis/new-id');
    expect(localStorage.getItem('cairn.author')).toBe('ann');
  });

  it('shows field errors and sends nothing while a field is wrong', async () => {
    const api = new FakeApi();
    api.attrDefs = [{ code: 'cpu_count', label: 'CPU count', data_type: 'int', enum_values: null, ref_class: null, is_required: false }];
    const { harness, el } = await open(api, '/cis/new?class=server');
    type(el, '#a-cpu_count', 'four');
    await submit(harness, el);
    expect(api.writes).toEqual([]);
    const text = el.textContent ?? '';
    expect(text).toContain('Name is required.');
    expect(text).toContain('CPU count must be a whole number.');
  });

  it('edits only what changed and sends the version it read', async () => {
    const api = new FakeApi();
    api.ci = ci('7', 'web01', 'server', { cpu_count: 4, fqdn: 'web01' });
    api.attrDefs = [
      { code: 'fqdn', label: 'FQDN', data_type: 'string', enum_values: null, ref_class: null, is_required: false },
      { code: 'cpu_count', label: 'CPU count', data_type: 'int', enum_values: null, ref_class: null, is_required: false },
    ];
    const { harness, el } = await open(api, '/cis/7/edit');
    expect((el.querySelector('#a-cpu_count') as HTMLInputElement).value).toBe('4');
    type(el, '#a-cpu_count', '8');
    type(el, '#a-fqdn', '');
    await submit(harness, el);
    expect(api.writes[0]).toEqual(['updateCi', '7', { attrs: { cpu_count: 8, fqdn: null }, row_version: 1 }, { actor: '', reason: '', ticket: '' }]);
  });

  it('says when someone else changed the item first', async () => {
    const api = new FakeApi();
    api.ci = ci('7', 'web01', 'server');
    const { harness, el } = await open(api, '/cis/7/edit');
    api.writeError = new ApiError(409, 'the CI was changed by someone else: read it again');
    type(el, '#f-name', 'web02');
    await submit(harness, el);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('changed by someone else');
  });

  it('says when there is nothing to save', async () => {
    const api = new FakeApi();
    api.ci = ci('7', 'web01', 'server');
    const { harness, el } = await open(api, '/cis/7/edit');
    await submit(harness, el);
    expect(api.writes).toEqual([]);
    expect(el.textContent).toContain('There are no changes to save.');
  });
});
