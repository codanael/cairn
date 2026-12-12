import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { AttributeDefinition, CiCopy as CiCopyResult, CiCopyIn, CiRelationship, ClassRights, Contact, Me, UniquenessRule } from './api';
import { ApiError, Change } from './api.service';
import { Auth, WRITER_ROLES } from './auth';
import { relationshipChoices, uniqueRequired } from './ci-copy';
import { CiCopyApi } from './ci-copy-api';
import { CiDetail } from './ci-detail';
import { IdentifierApi } from './identifier-api';
import { FakeApi, ci, providers, settled } from './testing';

/** A signed-in user with the roles given (the rights come from `myRights` of the API). */
function signedIn(roles: string[]) {
  const user = signal<Me | null>({ auth_mode: 'oidc', subject: 's-1', preferred_username: 'ana', name: 'Ana', roles });
  return {
    mode: signal('oidc'),
    status: signal('ready'),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => roles.some((r) => WRITER_ROLES.includes(r))),
    displayName: computed(() => user()?.name ?? ''),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

/** A user who may create and link servers, but not change them. */
class CreatorApi extends FakeApi {
  myRights(): Promise<ClassRights[]> {
    return Promise.resolve([{ class: 'server', actions: ['create', 'link'] }]);
  }
}

function rule(cls: string, attribute: string): UniquenessRule {
  return { id: 1, class: cls, class_label: cls, attribute, field_label: attribute, scope: 'global' } as UniquenessRule;
}

function def(code: string, required: boolean): AttributeDefinition {
  return { code, label: code.toUpperCase(), data_type: 'string', enum_values: null, is_required: required, ref_class: null };
}

class FakeCopies implements Partial<CiCopyApi> {
  calls: [string, CiCopyIn, Change][] = [];
  answer: CiCopyResult | ApiError = {
    id: 'copy-1', name: 'web01 (copy)', organization_id: 'o1', relationships: 1, contacts: 1, left_out_attributes: [],
  };

  copy(id: string, body: CiCopyIn, change: Change): Promise<CiCopyResult> {
    this.calls.push([id, body, change]);
    return this.answer instanceof ApiError ? Promise.reject(this.answer) : Promise.resolve(this.answer);
  }

  symmetricTypes(): Promise<Set<string>> {
    return Promise.resolve(new Set(['connected_to']));
  }
}

function rel(id: string, type: string, direction: CiRelationship['direction'], label: string, other: string): CiRelationship {
  return { id, rel_type: type, direction, label, ci: { id: other, name: other, class: 'server' }, attrs: {}, row_version: 1 };
}

const RELS = [
  rel('r1', 'located_in', 'outgoing', 'is located in', 'dc-1'),
  rel('r2', 'runs_on', 'incoming', 'hosts', 'vm-1'),
  rel('r3', 'connected_to', 'incoming', 'is connected to', 'srv-peer'),
  rel('r4', 'connected_to', 'outgoing', 'is connected to', 'srv-other'),
];

function contact(id: string): Contact {
  return {
    id, ci_id: '1', role: 'owner', role_label: 'Owner', party: { id: 'p-' + id, kind: 'person', name: 'Ada', active: true },
    row_version: 1, created_at: '2026-12-01T10:00:00Z', updated_at: '2026-12-01T10:00:00Z',
  } as Contact;
}

async function open(api: FakeApi, copies: FakeCopies, url = '/cis/1/copy', rules: UniquenessRule[] = [], roles?: string[]) {
  localStorage.clear();
  TestBed.configureTestingModule({
    providers: [
      ...providers(api),
      { provide: CiCopyApi, useValue: copies },
      { provide: IdentifierApi, useValue: { uniquenessRules: () => Promise.resolve(rules) } },
      ...(roles ? [{ provide: Auth, useValue: signedIn(roles) }] : []),
    ],
  });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

async function submit(harness: RouterTestingHarness, el: HTMLElement): Promise<void> {
  el.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
  await settled(harness.fixture);
}

function check(el: HTMLElement, selector: string): void {
  const box = el.querySelector(selector) as HTMLInputElement;
  box.checked = true;
  box.dispatchEvent(new Event('change'));
}

describe('Copy an item', () => {
  it('offers the relationships the item is the source of, and the symmetric ones', () => {
    const choices = relationshipChoices(RELS, new Set(['connected_to']));
    expect(choices).toEqual([
      { type: 'connected_to', label: 'is connected to', count: 2 },
      { type: 'located_in', label: 'is located in', count: 1 },
    ]);
    expect(relationshipChoices(RELS, new Set()).map((c) => c.type)).toEqual(['connected_to', 'located_in']);
    expect(relationshipChoices([RELS[2]], new Set()).length).toBe(0);
  });

  it('copies with the chosen links and contacts, then opens the edit form of the copy', async () => {
    const api = new FakeApi();
    api.ci = { ...ci('1', 'web01', 'server'), organization_id: 'o1' };
    api.rels = RELS;
    api.ciContacts = [contact('k1')];
    const copies = new FakeCopies();
    const { harness, el } = await open(api, copies);
    expect(el.querySelector('h1')?.textContent).toBe('Copy web01');
    expect(el.querySelector('#copy-rule')?.textContent).toContain('Identifiers');
    expect((el.querySelector('#copy-name') as HTMLInputElement).value).toBe('web01 (copy)');
    const also = el.querySelector('#copy-also')?.textContent ?? '';
    expect(also).toContain('The contacts (1)');
    expect(also).toContain('"is located in" (1)');
    expect(also).not.toContain('hosts');
    expect((el.querySelector('#copy-contacts') as HTMLInputElement).checked).toBe(false);
    check(el, '#copy-contacts');
    check(el, '#copy-rel-located_in');
    await submit(harness, el);
    expect(copies.calls.length).toBe(1);
    const [id, body, change] = copies.calls[0];
    expect(id).toBe('1');
    expect(body).toEqual({ name: 'web01 (copy)', contacts: true, relationship_types: ['located_in'] });
    expect(change.reason).toBe('Copy of web01');
    expect(TestBed.inject(Router).url).toBe('/cis/copy-1/edit');
  });

  it('needs a name, and shows a refusal of the server', async () => {
    const api = new FakeApi();
    api.ci = ci('1', 'web01', 'server');
    const copies = new FakeCopies();
    const { harness, el } = await open(api, copies);
    expect(el.querySelector('#copy-also')).toBeNull();
    const name = el.querySelector('#copy-name') as HTMLInputElement;
    name.value = '  ';
    name.dispatchEvent(new Event('input'));
    await submit(harness, el);
    expect(copies.calls.length).toBe(0);
    expect(el.querySelector('#e-copy-name')?.textContent).toContain('Name is required.');
    name.value = 'web02';
    name.dispatchEvent(new Event('input'));
    copies.answer = new ApiError(403, 'your roles do not allow you to create items of class server');
    await submit(harness, el);
    expect(copies.calls[0][1]).toEqual({ name: 'web02', contacts: false, relationship_types: [] });
    expect(el.querySelector('[role=alert]')?.textContent).toContain('The copy could not be saved: your roles do not allow');
    expect(TestBed.inject(Router).url).toBe('/cis/1/copy');
  });

  it('does not copy a deleted item, and the item page links to the copy form', async () => {
    const api = new FakeApi();
    api.ci = { ...ci('1', 'web01', 'server'), deleted_at: '2026-12-03T10:00:00Z' };
    const { el } = await open(api, new FakeCopies());
    expect(el.querySelector('[role=alert]')?.textContent).toContain('Restore it before you copy it');
    expect(el.querySelector('form')).toBeNull();

    TestBed.resetTestingModule();
    const live = new FakeApi();
    live.ci = ci('1', 'web01', 'server');
    TestBed.configureTestingModule({ providers: [...providers(live), { provide: CiCopyApi, useValue: new FakeCopies() }] });
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/cis/1', CiDetail);
    await settled(harness.fixture);
    const page = harness.routeNativeElement as HTMLElement;
    expect(page.querySelector('#copy-ci')?.getAttribute('href')).toBe('/cis/1/copy');
  });

  it('asks for a new value of each required attribute that must be unique', async () => {
    const api = new FakeApi();
    api.ci = { ...ci('1', 'web01', 'server', { fqdn: 'web01.example', cpu: '4', tag: 'T-1' }), organization_id: 'o1' };
    api.attrDefs = [def('fqdn', true), def('cpu', true), def('tag', false)];
    expect(uniqueRequired(api.ci, api.attrDefs, [rule('host', 'fqdn'), rule('server', 'tag'), rule('application', 'cpu')], api.classList))
      .toEqual([def('fqdn', true)]);
    const copies = new FakeCopies();
    const { harness, el } = await open(api, copies, '/cis/1/copy', [rule('host', 'fqdn'), rule('server', 'tag')]);
    const field = el.querySelector('#copy-attr-fqdn') as HTMLInputElement;
    expect(field.value).toBe('');
    expect(el.querySelector('#copy-attr-tag')).toBeNull();
    await submit(harness, el);
    expect(copies.calls.length).toBe(0);
    expect(el.querySelector('#e-copy-attr-fqdn')?.textContent).toContain('FQDN is required.');
    field.value = 'web02.example';
    field.dispatchEvent(new Event('input'));
    await submit(harness, el);
    expect(copies.calls[0][1]).toEqual({
      name: 'web01 (copy)', contacts: false, relationship_types: [], attrs: { fqdn: 'web02.example' },
    });
  });

  it('offers the contacts only to who may change the copy, and opens its page when they may not edit it', async () => {
    const api = new CreatorApi();
    api.ci = { ...ci('1', 'web01', 'server'), organization_id: 'o1' };
    api.ciContacts = [contact('k1')];
    const copies = new FakeCopies();
    const { harness, el } = await open(api, copies, '/cis/1/copy', [], ['product-owner']);
    expect(el.querySelector('h1')?.textContent).toBe('Copy web01');
    expect(el.querySelector('#copy-contacts')).toBeNull();
    await submit(harness, el);
    expect(copies.calls[0][1].contacts).toBe(false);
    expect(TestBed.inject(Router).url).toBe('/cis/copy-1');
  });
});
