import { Type } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { AttributeDefinition, Template, TemplateIn, TemplateList, TemplatePatch } from './api';
import { ApiError, Change } from './api.service';
import { CiForm } from './ci-form';
import { TemplatesApi, setValues, templateFor } from './templates-api';
import { TemplateForm, Templates } from './templates';
import { FakeApi, ci, providers, settled } from './testing';

function template(code: string, name: string, more: Partial<Template> = {}): Template {
  return {
    code,
    name,
    description: null,
    class: 'server',
    class_label: 'Server',
    organization: null,
    values: { lifecycle: 'active', criticality: 'high', product_model_id: null, os_model_id: null, attrs: { cpu_count: 8 } },
    product_model: null,
    os_model: null,
    may_change: true,
    needs_fix: false,
    problem: null,
    row_version: 1,
    created_at: '2026-12-01T10:00:00Z',
    updated_at: '2026-12-01T10:00:00Z',
    updated_by: 'ann',
    ...more,
  };
}

class FakeTemplates implements Partial<TemplatesApi> {
  items: Template[] = [];
  asked: (string | undefined)[] = [];
  writes: unknown[][] = [];
  error: ApiError | null = null;

  list(cls?: string): Promise<TemplateList> {
    this.asked.push(cls);
    const items = this.items.filter((t) => !cls || t.class === cls);
    return Promise.resolve({ items, total: items.length, limit: 500, offset: 0 });
  }
  get(code: string): Promise<Template> {
    const t = this.items.find((x) => x.code === code);
    return t ? Promise.resolve(t) : Promise.reject(new ApiError(404, 'template not found'));
  }
  create(body: TemplateIn, change: Change): Promise<Template> {
    this.writes.push(['create', body, change]);
    return this.error ? Promise.reject(this.error) : Promise.resolve(template('new', body.name));
  }
  update(code: string, body: TemplatePatch, change: Change): Promise<Template> {
    this.writes.push(['update', code, body, change]);
    return Promise.resolve(template(code, body.name ?? code));
  }
  remove(code: string, change: Change): Promise<void> {
    this.writes.push(['remove', code, change]);
    return Promise.resolve();
  }
}

const DEFS: AttributeDefinition[] = [
  { code: 'fqdn', label: 'FQDN', data_type: 'string', enum_values: null, ref_class: null, is_required: true },
  { code: 'cpu_count', label: 'CPU count', data_type: 'int', enum_values: null, ref_class: null, is_required: false },
];

async function open<T>(api: FakeApi, fake: FakeTemplates, url: string, page: Type<T>) {
  localStorage.clear();
  TestBed.configureTestingModule({ providers: [...providers(api), { provide: TemplatesApi, useValue: fake }] });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url, page);
  // The page loads in several awaited steps (the fakes are plain promises): wait until it no longer says "Loading…".
  const el = harness.routeNativeElement as HTMLElement;
  for (let i = 0; i < 20; i++) {
    await settled(harness.fixture);
    if (!el.textContent?.includes('Loading…')) {
      break;
    }
  }
  return { harness, el };
}

function type(el: HTMLElement, selector: string, value: string): void {
  const input = el.querySelector(selector) as HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;
  input.value = value;
  input.dispatchEvent(new Event(input instanceof HTMLSelectElement ? 'change' : 'input'));
}

async function submit(harness: RouterTestingHarness, el: HTMLElement): Promise<void> {
  el.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
  await settled(harness.fixture);
}

describe('Templates', () => {
  it('lists the templates with their class, who they are for, and what needs a fix', async () => {
    const fake = new FakeTemplates();
    fake.items = [
      template('linux-server', 'Linux server'),
      template('old', 'Old one', { may_change: false, needs_fix: true, problem: 'unknown product model', organization: { id: 'o1', name: 'Alpha Retail' } }),
    ];
    const { el } = await open(new FakeApi(), fake, '/templates', Templates);
    const rows = Array.from(el.querySelectorAll('tbody tr'));
    expect(rows.length).toBe(2);
    expect(rows[0].textContent).toContain('Every organization');
    expect(rows[0].querySelector('a[href="/cis/new?template=linux-server"]')).not.toBeNull();
    expect(rows[0].querySelector('a[href="/templates/linux-server/edit"]')).not.toBeNull();
    expect(rows[1].textContent).toContain('Alpha Retail');
    expect(rows[1].textContent).toContain('Needs a fix: unknown product model');
    expect(rows[1].querySelector('a[href="/templates/old/edit"]')).toBeNull();
  });

  it('says when there are none', async () => {
    const { el } = await open(new FakeApi(), new FakeTemplates(), '/templates', Templates);
    expect(el.textContent).toContain('No templates yet.');
  });

  it('keeps only the values that are set, in words for whom', () => {
    expect(setValues({ lifecycle: null, criticality: 'low', product_model_id: null, attrs: { a: 1, b: null } })).toEqual({ criticality: 'low', attrs: { a: 1 } });
    expect(setValues({ attrs: {} })).toEqual({});
    expect(templateFor({ organization: null })).toBe('Every organization');
    expect(templateFor({ organization: { id: 'x', name: null } })).toBe('An organization');
  });
});

describe('Template form', () => {
  it('saves a new template with the values set; a required attribute may stay empty', async () => {
    const api = new FakeApi();
    api.attrDefs = DEFS;
    const fake = new FakeTemplates();
    const { harness, el } = await open(api, fake, '/templates/new', TemplateForm);
    expect(el.querySelector('h1')?.textContent).toContain('New template');
    type(el, '#t-name', ' Big server ');
    type(el, '#t-class', 'server');
    await settled(harness.fixture);
    type(el, '#t-criticality', 'high');
    type(el, '#a-cpu_count', '16');
    type(el, '#t-author', 'ann');
    await submit(harness, el);
    expect(fake.writes[0]).toEqual([
      'create',
      { name: 'Big server', description: null, organization_id: null, values: { criticality: 'high', attrs: { cpu_count: 16 } }, class: 'server' },
      { actor: 'ann', reason: '', ticket: '' },
    ]);
    expect(TestBed.inject(Router).url).toBe('/templates');
  });

  it('starts from the values of an item ("Save as template")', async () => {
    const api = new FakeApi();
    api.attrDefs = DEFS;
    api.ci = { ...ci('7', 'web01', 'server', { cpu_count: 4, fqdn: 'web01.example' }), lifecycle: 'active', criticality: 'medium' };
    const fake = new FakeTemplates();
    const { harness, el } = await open(api, fake, '/templates/new?from=7', TemplateForm);
    expect(el.textContent).toContain('The values come from web01.');
    // The host name names one item: it is not copied; the CPU count describes a kind of item: it is.
    expect((el.querySelector('#a-fqdn') as HTMLInputElement).value).toBe('');
    expect((el.querySelector('#a-cpu_count') as HTMLInputElement).value).toBe('4');
    type(el, '#t-name', 'Like web01');
    await submit(harness, el);
    const body = fake.writes[0][1] as TemplateIn;
    expect(body.class).toBe('server');
    expect(body.values).toEqual({ lifecycle: 'active', criticality: 'medium', attrs: { cpu_count: 4 } });
  });

  it('changes a template with the version it read, and shows a refusal', async () => {
    const api = new FakeApi();
    api.attrDefs = DEFS;
    const fake = new FakeTemplates();
    fake.items = [template('big', 'Big', { row_version: 3 })];
    const { harness, el } = await open(api, fake, '/templates/big/edit', TemplateForm);
    expect((el.querySelector('#a-cpu_count') as HTMLInputElement).value).toBe('8');
    type(el, '#t-description', 'For the shop');
    await submit(harness, el);
    expect(fake.writes[0]).toEqual([
      'update',
      'big',
      { name: 'Big', description: 'For the shop', organization_id: null, values: { lifecycle: 'active', criticality: 'high', attrs: { cpu_count: 8 } }, row_version: 3 },
      { actor: '', reason: '', ticket: '' },
    ]);
  });

  it('deletes after a confirmation', async () => {
    const fake = new FakeTemplates();
    fake.items = [template('big', 'Big')];
    const { harness, el } = await open(new FakeApi(), fake, '/templates/big/edit', TemplateForm);
    const button = Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.trim() === 'Delete') as HTMLButtonElement;
    button.click();
    await settled(harness.fixture);
    expect(fake.writes).toEqual([]);
    (Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.trim() === 'Delete the template') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(fake.writes[0][0]).toBe('remove');
  });

  it('shows the message of a refused save', async () => {
    const fake = new FakeTemplates();
    fake.error = new ApiError(403, 'only an administrator manages the templates for every organization');
    const { harness, el } = await open(new FakeApi(), fake, '/templates/new', TemplateForm);
    type(el, '#t-name', 'x');
    type(el, '#t-class', 'server');
    await settled(harness.fixture);
    await submit(harness, el);
    expect(el.querySelector('[role=alert]')?.textContent).toBeTruthy();
  });
});

describe('New item from a template', () => {
  it('offers the templates of the chosen class and fills the form', async () => {
    const api = new FakeApi();
    api.attrDefs = DEFS;
    const fake = new FakeTemplates();
    fake.items = [template('big', 'Big server'), template('app', 'App', { class: 'application' })];
    const { harness, el } = await open(api, fake, '/cis/new?class=server', CiForm);
    const options = Array.from(el.querySelectorAll('#f-template option')).map((o) => o.textContent?.trim());
    expect(options).toEqual(['No template', 'Big server']);
    type(el, '#f-template', 'big');
    await settled(harness.fixture);
    expect((el.querySelector('#a-cpu_count') as HTMLInputElement).value).toBe('8');
    expect((el.querySelector('#f-lifecycle') as HTMLSelectElement).value).toBe('active');
    expect((el.querySelector('#f-criticality') as HTMLSelectElement).value).toBe('high');
    type(el, '#f-name', 'web09');
    type(el, '#a-fqdn', 'web09.example');
    await submit(harness, el);
    expect(api.writes[0]).toEqual([
      'createCi',
      { class: 'server', name: 'web09', lifecycle: 'active', attrs: { fqdn: 'web09.example', cpu_count: 8 }, criticality: 'high' },
      { actor: '', reason: '', ticket: '' },
    ]);
  });

  it('opens with a template given in the address, its class chosen', async () => {
    const api = new FakeApi();
    api.attrDefs = DEFS;
    const fake = new FakeTemplates();
    fake.items = [template('big', 'Big server')];
    const { el } = await open(api, fake, '/cis/new?template=big', CiForm);
    expect((el.querySelector('#f-class') as HTMLSelectElement).value).toBe('server');
    expect((el.querySelector('#f-template') as HTMLSelectElement).value).toBe('big');
    expect((el.querySelector('#a-cpu_count') as HTMLInputElement).value).toBe('8');
  });

  it('opens the form without a template that is gone since the link was made', async () => {
    const api = new FakeApi();
    api.attrDefs = DEFS;
    const { el } = await open(api, new FakeTemplates(), '/cis/new?template=gone&class=server', CiForm);
    expect(el.querySelector('[role="alert"]')).toBeNull();
    expect((el.querySelector('#f-class') as HTMLSelectElement).value).toBe('server');
    expect(el.querySelector('#f-template')).toBeNull();
  });

  it('shows no choice when the class has no template', async () => {
    const { el } = await open(new FakeApi(), new FakeTemplates(), '/cis/new?class=server', CiForm);
    expect(el.querySelector('#f-template')).toBeNull();
  });
});
