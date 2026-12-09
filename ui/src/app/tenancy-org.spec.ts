import { Type } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { OrganizationNode, Version } from './api';
import { CiDetail } from './ci-detail';
import { CiForm } from './ci-form';
import { CiList } from './ci-list';
import { describeChange } from './format';
import { describePartyChange, organizationChoices } from './party';
import { FakeApi, ci, providers, settled } from './testing';

/** Every CI belongs to one organization (ADR 0017): the owner on the list, the form and the detail page. */

function node(id: string, name: string, parent: string | null, depth: number, active = true): OrganizationNode {
  return { id, name, parent_id: parent, depth, active, children: 0, teams: 0, people: 0 };
}

class OrgApi extends FakeApi {
  tree: OrganizationNode[] = [node('g', 'Group', null, 0), node('it', 'IT', 'g', 1), node('r', 'Retail', 'g', 1)];
  organizationTree(): Promise<OrganizationNode[]> {
    return Promise.resolve(this.tree);
  }
}

async function open<T>(api: FakeApi, url: string, component: Type<T>) {
  localStorage.clear();
  TestBed.configureTestingModule({ providers: providers(api) });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url, component);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function owned(id: string, name: string, org: string, orgName: string) {
  return {
    id,
    name,
    class: 'server',
    lifecycle: 'active',
    created_at: '2026-12-01T10:00:00Z',
    updated_at: '2026-12-02T11:30:00Z',
    organization_id: org,
    organization_name: orgName,
  };
}

function change(el: HTMLElement, selector: string, value: string): void {
  const input = el.querySelector(selector) as HTMLInputElement | HTMLSelectElement;
  input.value = value;
  input.dispatchEvent(new Event(input instanceof HTMLSelectElement ? 'change' : 'input'));
}

describe('Owner organization of a CI', () => {
  it('lists only active organizations, and nothing when they cannot be read', async () => {
    const api = new OrgApi();
    api.tree = [...api.tree, node('old', 'Old unit', 'g', 1, false)];
    expect((await organizationChoices(api)).map((c) => c.id)).toEqual(['g', 'it', 'r']);
    expect(await organizationChoices({ organizationTree: () => Promise.reject(new Error('down')) })).toEqual([]);
  });

  it('the list shows an Organization column and filters by organization, with its sub-organizations by default', async () => {
    const api = new OrgApi();
    api.page = { items: [owned('1', 'web01', 'r', 'Retail')], total: 1, limit: 50, offset: 0 };
    const { harness, el } = await open(api, '/', CiList);
    const headers = Array.from(el.querySelectorAll('th[scope=col]')).map((h) => h.textContent?.trim());
    expect(headers).toContain('Organization');
    expect(el.querySelector('tbody tr')?.textContent).toContain('Retail');
    const select = Array.from(el.querySelectorAll('select')).find((s) => s.textContent?.includes('All organizations'));
    expect(select).toBeDefined();

    await TestBed.inject(Router).navigateByUrl('/?organization=g');
    await settled(harness.fixture);
    expect(api.lastQuery).toEqual(expect.objectContaining({ organization: 'g', include_sub_organizations: true }));
    const box = el.querySelector('input[type=checkbox]') as HTMLInputElement;
    expect(box.checked).toBe(true);
    expect(box.parentElement?.textContent).toContain('Include sub-organizations');

    box.checked = false;
    box.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    expect(TestBed.inject(Router).url).toContain('sub=no');
    expect(api.lastQuery).toEqual(expect.objectContaining({ organization: 'g', include_sub_organizations: false }));
  });

  it('the list hides the organization filter and column when there is only one organization', async () => {
    const api = new OrgApi();
    api.tree = [node('it', 'IT department', null, 0)];
    api.page = { items: [owned('1', 'web01', 'it', 'IT department')], total: 1, limit: 50, offset: 0 };
    const { el } = await open(api, '/', CiList);
    expect(Array.from(el.querySelectorAll('th[scope=col]')).map((h) => h.textContent?.trim())).not.toContain('Organization');
    expect(el.textContent).not.toContain('All organizations');
  });

  it('the list shows the organization filter set in the URL, even with one organization', async () => {
    const api = new OrgApi();
    api.tree = [node('it', 'IT department', null, 0)];
    const { el } = await open(api, '/?organization=it', CiList);
    expect(api.lastQuery).toEqual(expect.objectContaining({ organization: 'it' }));
    const select = Array.from(el.querySelectorAll('select')).find((s) => s.textContent?.includes('All organizations'));
    expect(select).toBeDefined();
    expect((select as HTMLSelectElement).value).toBe('it');
    expect(el.querySelector('input[type=checkbox]')).not.toBeNull();
  });

  it('the list shows a filter on an organization that is not in the list (inactive or unknown)', async () => {
    const api = new OrgApi();
    const { harness, el } = await open(api, '/?organization=old', CiList);
    const select = Array.from(el.querySelectorAll('select')).find((s) => s.textContent?.includes('All organizations'));
    expect((select as HTMLSelectElement).value).toBe('old');
    expect(select?.textContent).toContain('Another organization (inactive or unknown)');
    (select as HTMLSelectElement).value = '';
    select?.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    expect(TestBed.inject(Router).url).not.toContain('organization=');
  });

  it('the form creates an item in the chosen organization, or leaves the default to the API', async () => {
    const api = new OrgApi();
    const { harness, el } = await open(api, '/cis/new?class=server', CiForm);
    const options = Array.from(el.querySelectorAll('#f-organization option')).map((o) => o.textContent?.trim());
    expect(options).toEqual(['The default organization', 'Group', 'IT', 'Retail']);
    change(el, '#f-name', 'web01');
    change(el, '#f-organization', 'r');
    el.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.writes[0][1]).toEqual(expect.objectContaining({ name: 'web01', organization_id: 'r' }));
  });

  it('the form preselects the owner when editing and does not send it when it did not change', async () => {
    const api = new OrgApi();
    api.ci = { ...ci('7', 'web01', 'server'), organization_id: 'it', organization_name: 'IT' };
    const { harness, el } = await open(api, '/cis/7/edit', CiForm);
    expect((el.querySelector('#f-organization') as HTMLSelectElement).value).toBe('it');
    expect(el.textContent).not.toContain('The default organization');
    change(el, '#f-name', 'web02');
    el.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.writes[0][2]).toEqual({ name: 'web02', row_version: 1 });
  });

  it('the form sends the new owner when the item moves', async () => {
    const api = new OrgApi();
    api.ci = { ...ci('7', 'web01', 'server'), organization_id: 'it', organization_name: 'IT' };
    const { harness, el } = await open(api, '/cis/7/edit', CiForm);
    change(el, '#f-organization', 'r');
    el.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.writes[0][2]).toEqual({ organization_id: 'r', row_version: 1 });
  });

  it('the detail page names the organization and links to it', async () => {
    const api = new OrgApi();
    api.ci = { ...ci('1', 'web01', 'server'), organization_id: 'r', organization_name: 'Retail' };
    const { el } = await open(api, '/cis/1', CiDetail);
    const terms = Array.from(el.querySelectorAll('dt')).map((t) => t.textContent);
    expect(terms).toContain('Organization');
    const link = Array.from(el.querySelectorAll('dd a')).find((a) => a.textContent?.trim() === 'Retail');
    expect(link?.getAttribute('href')).toBe('/organizations/r');
  });

  it('the history names the organizations of a move', () => {
    const v: Version = {
      kind: 'ci',
      entity_id: '1',
      version: 2,
      op: 'U',
      at: '2026-12-02T10:00:00Z',
      rel_type: null,
      diff: { org_id: ['it', 'r'] },
      refs: { it: 'IT', r: 'Retail' },
      change_set: { id: 1, actor: 'ann', reason: null, ticket_ref: null, request_id: null },
    };
    expect(describeChange(v)).toEqual(['Changed: CI', 'organization: IT → Retail']);
  });

  it('the history of a new organization does not list the shared flag while it is off', () => {
    const created = {
      entity: 'party' as const,
      entity_id: 'o',
      version: 1,
      op: 'I' as const,
      at: '2026-12-02T10:00:00Z',
      diff: { name: [null, 'Retail'], shared_read: [null, false] },
      refs: {},
      change_set: { id: 1, actor: 'ann', reason: null, ticket_ref: null, request_id: null },
    };
    expect(describePartyChange(created)).toEqual(['Created', 'Name: Retail']);
    const shared = { ...created, op: 'U' as const, diff: { shared_read: [false, true] } };
    expect(describePartyChange(shared)).toEqual(['Changed', 'Shared with every organization: no → yes']);
  });
});
