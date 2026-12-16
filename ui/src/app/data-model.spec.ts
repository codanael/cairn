import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { AttributeDefinition, AttributeIn, ClassIn, ClassRights, Me, MetaAttribute, MetaClass, MetaRelRule, Metamodel, MetamodelChange } from './api';
import { ApiError, Change } from './api.service';
import { Auth, WRITER_ROLES } from './auth';
import { ancestors, describeMetaChange, inheritedAttributes, rulesOf } from './data-model-logic';
import { attributeChanges, controlFor, inputTypeFor, isDuration, isEmail, isPhone, isWebAddress, parseField } from './edit';
import { attributeRows } from './format';
import { FakeApi, ci, providers, settled } from './testing';

function fakeAuth(roles: string[] | null) {
  const user = signal<Me | null>(roles === null ? null : { auth_mode: 'oidc', subject: 's-1', preferred_username: 'ana', name: 'Ana', roles });
  return {
    mode: signal(roles === null ? 'open' : 'oidc'),
    status: signal('ready'),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => roles === null || roles.some((r) => WRITER_ROLES.includes(r))),
    displayName: computed(() => user()?.name ?? ''),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

function attr(code: string, data_type: MetaAttribute['data_type'], extra: Partial<MetaAttribute> = {}): MetaAttribute {
  return { code, label: code.toUpperCase(), data_type, enum_values: null, ref_class: null, is_required: false, help_text: null, ...extra };
}

function cls(code: string, parent: string | null, depth: number, extra: Partial<MetaClass> = {}): MetaClass {
  const label = code.charAt(0).toUpperCase() + code.slice(1);
  return { code, label, parent, description: null, is_abstract: false, deprecated: false, depth, items: 0, attributes: [], ...extra };
}

function model(): Metamodel {
  return {
    version: 4,
    classes: [
      cls('ci', null, 0, { is_abstract: true }),
      cls('host', 'ci', 1, { is_abstract: true, attributes: [attr('fqdn', 'string', { help_text: 'Full name' })] }),
      cls('server', 'host', 2, { items: 3, attributes: [attr('runbook', 'url')] }),
      cls('kiosk', 'ci', 1, { deprecated: true }),
    ],
    rel_types: [
      { code: 'runs_on', forward_label: 'runs on', reverse_label: 'hosts', impact_flows: 'to_source', provider_mode: 'any_of', is_symmetric: false, is_containment: false, relationships: 5 },
    ],
    rel_rules: [
      { rel_type: 'runs_on', source_class: 'server', target_class: 'host', max_targets: 1, impact_flows: null },
      { rel_type: 'runs_on', source_class: 'kiosk', target_class: 'kiosk', max_targets: null, impact_flows: null },
    ],
  };
}

const CHANGE: MetamodelChange = {
  id: 9,
  at: '2026-12-09T10:00:00Z',
  kind: 'attribute',
  item: 'server.runbook',
  op: 'U',
  diff: { data_type: ['string', 'url'] },
  change_set: { id: 3, actor: 'ada', actor_subject: null, origin: 'ui', reason: 'links', ticket_ref: null, request_id: null },
};

class MetaApi extends FakeApi {
  data = model();
  changes: MetamodelChange[] = [CHANGE];
  calls: unknown[][] = [];
  error: ApiError | null = null;
  mine: ClassRights[] = [];

  metamodel(): Promise<Metamodel> {
    return Promise.resolve(this.data);
  }
  metamodelHistory(): Promise<MetamodelChange[]> {
    return Promise.resolve(this.changes);
  }
  myRights(): Promise<ClassRights[]> {
    return Promise.resolve(this.mine);
  }
  myOrganizations() {
    return Promise.resolve({ checked: false, all: true, default_organization_id: null, organizations: [] });
  }
  createClass(body: ClassIn, change: Change): Promise<MetaClass> {
    return this.answer(['createClass', body, change], cls(body.code, body.parent, 1));
  }
  createAttribute(classCode: string, body: AttributeIn, change: Change): Promise<MetaAttribute> {
    return this.answer(['createAttribute', classCode, body, change], attr(body.code, body.data_type));
  }
  updateRelRule(rule: MetaRelRule, body: unknown, change: Change): Promise<MetaRelRule> {
    return this.answer(['updateRelRule', rule, body, change], rule);
  }
  private answer<T>(call: unknown[], value: T): Promise<T> {
    this.calls.push(call);
    const error = this.error;
    this.error = null;
    return error ? Promise.reject(error) : Promise.resolve(value);
  }
}

async function open(url: string, roles: string[] | null, api = new MetaApi()) {
  TestBed.configureTestingModule({ providers: [...providers(api), { provide: Auth, useValue: fakeAuth(roles) }] });
  const harness = await RouterTestingHarness.create(url);
  await settled(harness.fixture);
  await settled(harness.fixture);
  return { api, harness, page: harness.routeNativeElement as HTMLElement };
}

function text(el: Element | null): string {
  return (el?.textContent ?? '').replace(/\s+/g, ' ');
}

function button(el: Element, name: string): HTMLButtonElement | undefined {
  return Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.trim() === name);
}

function type(el: HTMLElement, selector: string, value: string): void {
  const input = el.querySelector(selector) as HTMLInputElement | HTMLTextAreaElement;
  input.value = value;
  input.dispatchEvent(new Event('input'));
}

describe('data model logic', () => {
  it('finds the classes above, the inherited attributes and the rules of a class', () => {
    const m = model();
    expect(ancestors(m, 'server').map((c) => c.code)).toEqual(['ci', 'host']);
    expect(inheritedAttributes(m, 'server').map((i) => [i.attribute.code, i.from.code])).toEqual([['fqdn', 'host']]);
    expect(rulesOf(m, 'server').map((r) => r.source_class)).toEqual(['server']);
    expect(rulesOf(m, 'host').length).toBe(1); // server runs on host: the target is host
  });

  it('describes a change in words', () => {
    expect(describeMetaChange(CHANGE)).toEqual(['Attribute changed: server.runbook', 'data type: string → url']);
  });
});

describe('typed attributes in forms', () => {
  const def = (data_type: AttributeDefinition['data_type']): AttributeDefinition => ({ code: 'x', label: 'X', data_type, enum_values: null, ref_class: null, is_required: false });

  it('checks web addresses, emails, phones and durations as the database does', () => {
    expect(isWebAddress('https://wiki.example.org/a')).toBe(true);
    for (const bad of ['javascript:alert(1)', 'ftp://x.example', 'https://', 'https://a b.example', 'https://user@evil.example']) {
      expect(isWebAddress(bad)).toBe(false);
    }
    expect(isEmail('ops@example.org')).toBe(true);
    expect(isEmail('ops@')).toBe(false);
    expect(isPhone('+33 1 23 45 67 89')).toBe(true);
    expect(isPhone('0123456789')).toBe(false);
    expect(isPhone('+1234567890123456')).toBe(false);
    expect(isDuration('PT4H')).toBe(true);
    expect(isDuration('P1Y2M3DT4H5M6S')).toBe(true);
    for (const bad of ['P', 'PT', 'P1DT', '4h', 'PT1D']) {
      expect(isDuration(bad)).toBe(false);
    }
  });

  it('gives a message for a wrong value and keeps Markdown as typed', () => {
    expect(parseField(def('url'), 'javascript:alert(1)')).toEqual({ ok: false, error: 'X must be a web address that starts with http:// or https://.' });
    expect(parseField(def('phone'), ' +33 1 23 45 67 89 ')).toEqual({ ok: true, value: '+33 1 23 45 67 89' });
    expect(parseField(def('markdown'), '  # Title\n')).toEqual({ ok: true, value: '  # Title\n' });
    expect(controlFor(def('markdown'))).toBe('textarea');
    expect(inputTypeFor(def('url'))).toBe('url');
    expect(inputTypeFor(def('phone'))).toBe('tel');
    const { errors } = attributeChanges([def('email'), { ...def('duration'), code: 'y', label: 'Y' }], { x: 'nope', y: 'later' });
    expect(Object.keys(errors)).toEqual(['x', 'y']);
  });

  it('shows web and email addresses as links and Markdown as Markdown on the item page', () => {
    const rows = attributeRows(
      { site: 'https://a.example', mail: 'ops@example.org', notes: '**x**', bad: 'javascript:alert(1)' },
      [attr('site', 'url'), attr('mail', 'email'), attr('notes', 'markdown'), attr('bad', 'url')],
    );
    const by = new Map(rows.map((r) => [r.key, r]));
    expect(by.get('site')).toMatchObject({ kind: 'link', href: 'https://a.example', label: 'SITE' });
    expect(by.get('mail')).toMatchObject({ kind: 'link', href: 'mailto:ops@example.org' });
    expect(by.get('notes')?.kind).toBe('markdown');
    expect(by.get('bad')).toMatchObject({ kind: 'text', href: null });
  });

  it('renders a Markdown attribute without its HTML on the item page', async () => {
    const api = new MetaApi();
    api.ci = ci('1', 'srv-1', 'server', { notes: '<img src=x onerror=alert(1)> **bold**', runbook: 'https://wiki.example.org/srv-1' });
    api.attrDefs = [attr('notes', 'markdown', { label: 'Notes' }), attr('runbook', 'url', { label: 'Runbook' })];
    const { page } = await open('/cis/1', null, api);
    expect(page.querySelector('.markdown strong')?.textContent).toBe('bold');
    expect(page.querySelector('.markdown img')).toBeNull();
    expect(text(page.querySelector('.markdown'))).toContain('<img src=x onerror=alert(1)>');
    const link = Array.from(page.querySelectorAll('dl.facts a')).find((a) => a.textContent === 'https://wiki.example.org/srv-1');
    expect(link?.getAttribute('href')).toBe('https://wiki.example.org/srv-1');
    expect(text(page)).toContain('Runbook');
  });

  it('shows the help text of an attribute under its field', async () => {
    const api = new MetaApi();
    api.attrDefs = [{ code: 'runbook', label: 'Runbook', data_type: 'url', enum_values: null, ref_class: null, is_required: false, help_text: 'The page of the team wiki' }];
    const { page } = await open('/cis/new?class=server', null, api);
    const input = page.querySelector('#a-runbook') as HTMLInputElement;
    expect(input.getAttribute('type')).toBe('url');
    expect(input.getAttribute('aria-describedby')).toBe('h-runbook');
    expect(page.querySelector('#h-runbook')?.textContent).toContain('The page of the team wiki');
  });

  it('does not offer a deprecated class for a new item', async () => {
    const api = new MetaApi();
    api.classList = [...api.classList, { code: 'kiosk', label: 'Kiosk', parent: 'ci', is_abstract: false, deprecated: true }];
    const { page } = await open('/cis/new', null, api);
    const options = Array.from(page.querySelectorAll('#f-class option')).map((o) => o.textContent?.trim());
    expect(options).toContain('Server');
    expect(options).not.toContain('Kiosk');
  });
});

describe('data model page', () => {
  it('shows the class tree, a class with its own and inherited attributes, and its rules', async () => {
    const { page, harness } = await open('/data-model?class=server', ['rssi']);
    expect(page.querySelector('h1')?.textContent).toBe('Data model');
    const tree = page.querySelector('nav[aria-label="Classes"]') as HTMLElement;
    expect(Array.from(tree.querySelectorAll('a')).map((a) => a.textContent?.trim())).toEqual(['Ci', 'Host', 'Server', 'Kiosk']);
    expect(tree.querySelector('a[aria-current="page"]')?.textContent).toBe('Server');
    expect(text(tree)).toContain('Kiosk (deprecated)');
    expect(page.querySelector('#class-title')?.textContent).toBe('Server');
    // The parts are tabs (UX plan step U17): the attributes, the rules and the changes each have their own.
    await harness.navigateByUrl('/data-model?class=server&tab=attributes');
    await settled(harness.fixture);
    let tables = Array.from(page.querySelectorAll('table'));
    const own = tables.find((t) => text(t.querySelector('caption')).includes('Attributes of Server'));
    expect(text(own ?? null)).toContain('Web address');
    const inherited = tables.find((t) => text(t.querySelector('caption')).includes('from the classes above'));
    expect(text(inherited ?? null)).toContain('FQDN');
    expect(text(inherited ?? null)).toContain('Host');
    await harness.navigateByUrl('/data-model?class=server&tab=rules');
    await settled(harness.fixture);
    tables = Array.from(page.querySelectorAll('table'));
    const rules = tables.find((t) => text(t.querySelector('caption')).includes('Relationships allowed for Server'));
    const cells = Array.from(rules?.querySelectorAll('tbody tr:first-child td') ?? []).map((c) => c.textContent?.trim());
    expect(cells.slice(0, 5)).toEqual(['Server', 'runs on', 'Host', '1', 'As the relationship type']);
    await harness.navigateByUrl('/data-model?tab=changes');
    await settled(harness.fixture);
    expect(text(page)).toContain('Attribute changed: server.runbook');
    expect(text(page)).toContain('data type: string → url');
  });

  it('is read-only for a role that is not administrator', async () => {
    const { page } = await open('/data-model?class=server', ['product-owner']);
    expect(text(page)).toContain('Only an administrator can change the data model.');
    expect(page.querySelectorAll('button').length).toBe(0);
    expect(page.querySelector('form')).toBeNull();
  });

  it('lets an administrator add an attribute with a value for the items that have none', async () => {
    const { api, harness, page } = await open('/data-model?class=server&tab=attributes', ['admin']);
    button(page, 'Add an attribute')?.click();
    await settled(harness.fixture);
    const form = page.querySelector('form[aria-label="Add an attribute"]') as HTMLFormElement;
    button(form, 'Add the attribute')?.click();
    await settled(harness.fixture);
    expect(text(form)).toContain('The code must start with a lower-case letter');
    expect(api.calls).toEqual([]);

    type(form, '#af-code', 'owner_email');
    type(form, '#af-label', 'Owner email');
    const select = form.querySelector('#af-type') as HTMLSelectElement;
    select.value = 'email';
    select.dispatchEvent(new Event('change'));
    const required = form.querySelector('#af-required') as HTMLInputElement;
    required.checked = true;
    required.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    type(form, '#af-fill', 'not-an-email');
    button(form, 'Add the attribute')?.click();
    await settled(harness.fixture);
    expect(text(form)).toContain('must be an email address');
    type(form, '#af-fill', 'ops@example.org');
    type(form, '#af-reason', 'contacts');
    button(form, 'Add the attribute')?.click();
    await settled(harness.fixture);
    expect(api.calls.length).toBe(1);
    const [op, classCode, body, change] = api.calls[0] as [string, string, AttributeIn, Change];
    expect(op).toBe('createAttribute');
    expect(classCode).toBe('server');
    expect(body).toMatchObject({ code: 'owner_email', label: 'Owner email', data_type: 'email', is_required: true, fill_value: 'ops@example.org' });
    expect(change.reason).toBe('contacts');
    expect(text(page)).toContain('The attribute is saved.');
  });

  it('shows the reason when the server refuses a change', async () => {
    const api = new MetaApi();
    api.error = new ApiError(422, 'class appliance has 2 live item(s): it cannot become abstract');
    const { harness, page } = await open('/data-model?class=server', ['admin'], api);
    button(page, 'Add a class under it')?.click();
    await settled(harness.fixture);
    const form = page.querySelector('form[aria-label="Add a class"]') as HTMLFormElement;
    type(form, '#cf-code', 'appliance');
    type(form, '#cf-label', 'Appliance');
    button(form, 'Add the class')?.click();
    await settled(harness.fixture);
    expect(text(form.querySelector('[role="alert"]'))).toContain('it cannot become abstract');
    expect(api.calls[0]).toEqual(['createClass', expect.objectContaining({ code: 'appliance', parent: 'server' }), expect.anything()]);
  });
});
