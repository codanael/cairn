import { TestBed } from '@angular/core/testing';
import { ApiLink, ApiLinks, RelationshipRule } from './api';
import { ApisApi, CiApisPanel } from './ci-apis';
import { FakeApi, openForms, providers, settled } from './testing';

// An application as a fallback provider, and "Add a provider" on an API (migration 0072, ADR 0065).

function link(extra: Partial<ApiLink> = {}): ApiLink {
  return {
    relationship_id: 'r1',
    id: 'a2',
    name: 'card-gateway v1',
    class: 'api',
    lifecycle: 'active',
    organization_id: 'o1',
    organization_name: 'Payments',
    version_major: 1,
    criticality: null,
    criticality_label: null,
    protocol: null,
    auth: null,
    since_version: null,
    notes: null,
    ...extra,
  };
}

function links(extra: Partial<ApiLinks> = {}): ApiLinks {
  return { ci_id: 'c1', provides: [], consumes: [], providers: [], consumers: [], versions: [], runs_at: [], ...extra };
}

async function render(answer: ApiLinks, inputs: { isApi?: boolean; isApplication?: boolean }, fake = new FakeApi()): Promise<HTMLElement> {
  const stub = { links: () => Promise.resolve(answer), map: () => Promise.reject(new Error('no map')), unlink: () => Promise.resolve() };
  TestBed.configureTestingModule({ providers: [...providers(fake), { provide: ApisApi, useValue: stub }] });
  const fixture = TestBed.createComponent(CiApisPanel);
  fixture.componentRef.setInput('ciId', 'c1');
  fixture.componentRef.setInput('classCode', inputs.isApi ? 'api' : 'application');
  fixture.componentRef.setInput('isApi', inputs.isApi ?? false);
  fixture.componentRef.setInput('isApplication', inputs.isApplication ?? false);
  fixture.componentRef.setInput('organizationId', 'o1');
  fixture.componentRef.setInput('labels', new Map([['application', 'Application']]));
  fixture.componentRef.setInput('mayLink', true);
  await settled(fixture);
  await new Promise((resolve) => setTimeout(resolve));
  await settled(fixture);
  // Changed for UX plan U12: the forms stay closed until their button is clicked.
  await openForms(fixture.nativeElement as HTMLElement, fixture);
  return fixture.nativeElement as HTMLElement;
}

describe('providers of an API', () => {
  it('says when an API has no provider, and offers to add one with "provides" only', async () => {
    const fake = new FakeApi();
    const rules: RelationshipRule[] = [
      { rel_type: 'provides', label: 'is provided by', direction: 'incoming', other_class: 'component', other_class_label: 'Component', max_targets: null },
      { rel_type: 'provides', label: 'is provided by', direction: 'incoming', other_class: 'application', other_class_label: 'Application', max_targets: null },
      { rel_type: 'consumes', label: 'is consumed by', direction: 'incoming', other_class: 'component', other_class_label: 'Component', max_targets: null },
    ];
    fake.rules = rules;
    const el = await render(links(), { isApi: true }, fake);
    expect(el.querySelector('#apis-providers-none')?.textContent).toContain('Add the one that exposes it');
    expect(el.querySelector('#apip-add-title')?.textContent).toContain('Add a provider');
    const options = Array.from(el.querySelectorAll('#apip-type option')).map((o) => o.textContent?.trim() ?? '');
    expect(options.filter((o) => o.includes('consumed'))).toEqual([]);
    expect(options.some((o) => o.includes('Application'))).toBe(true);
  });

  it('names the class of a provider that is not a component', async () => {
    const answer = links({ providers: [link({ id: 'p1', name: 'card-gateway', class: 'application', version_major: null })] });
    const el = await render(answer, { isApi: true });
    expect(el.querySelector('#apis-providers li')?.textContent).toContain('card-gateway · Application');
  });
});

describe('APIs of the application itself', () => {
  it('offers to remove only the links of the application, not those of its components', async () => {
    const answer = links({
      provides: [link(), link({ relationship_id: 'r2', id: 'a3', name: 'orders-api v2', via_id: 'c9', via_name: 'orders-backend' })],
    });
    const el = await render(answer, { isApplication: true });
    const rows = Array.from(el.querySelectorAll('#apis-app-provides tbody tr'));
    expect(rows[0].textContent).toContain('This application');
    expect(rows[0].querySelector('button')?.getAttribute('aria-label')).toBe('Remove: provides card-gateway v1');
    expect(rows[1].querySelector('button')).toBeNull();
  });
});
