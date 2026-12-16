import { TestBed } from '@angular/core/testing';
import { ApiLink, ApiLinks, ApiMap, RelationshipRule } from './api';
import { ApiError } from './api.service';
import { ApisApi, CiApisPanel, apiName, criticalityText, mapAsGraph } from './ci-apis';
import { apiEdgeText, mergeGraph } from './ci-graph';
import { FakeApi, openForms, providers, settled } from './testing';

// The "APIs" section of the item page and the API map (roadmap 8.10, ADR 0051).

function link(extra: Partial<ApiLink> = {}): ApiLink {
  return {
    relationship_id: 'r1',
    id: 'a2',
    name: 'payments-api v2',
    class: 'api',
    lifecycle: 'active',
    organization_id: 'o1',
    organization_name: 'Payments',
    version_major: 2,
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

const MAP: ApiMap = {
  ci_id: 'a2',
  max_depth: 4,
  max_nodes: 150,
  total: 2,
  truncated: false,
  nodes: [
    { id: 'a2', name: 'payments-api v2', class: 'api', layer: 0, depth: 0 },
    { id: 'c1', name: 'payments-backend', class: 'component', layer: -1, depth: 1 },
    { id: 'c2', name: 'checkout-ui', class: 'component', layer: 1, depth: 1 },
  ],
  edges: [
    { from: 'c1', to: 'a2', rel_type: 'provides' },
    { from: 'a2', to: 'c2', rel_type: 'consumes', attrs: { criticality: 'optional' } },
  ],
};

describe('texts of the APIs', () => {
  it('names an API with its major version and its lifecycle when it is not active', () => {
    expect(apiName(link())).toBe('payments-api v2 · version 2');
    expect(apiName(link({ version_major: null, lifecycle: 'maintenance' }))).toBe('payments-api v2 (maintenance)');
  });

  it('says a consumer with no criticality is blocking', () => {
    expect(criticalityText(link())).toBe('Blocking (not set)');
    expect(criticalityText(link({ criticality: 'optional', criticality_label: 'Optional' }))).toBe('Optional');
  });

  it('says what each edge of the map means', () => {
    const names = new Map([
      ['c1', 'payments-backend'],
      ['a2', 'payments-api v2'],
      ['c2', 'checkout-ui'],
    ]);
    const name = (key: string) => names.get(key) ?? '';
    expect(apiEdgeText({ from: 'c1', to: 'a2', rel_type: 'provides' }, name)).toBe('payments-backend provides payments-api v2');
    expect(apiEdgeText({ from: 'a2', to: 'c2', rel_type: 'consumes' }, name)).toBe('checkout-ui consumes payments-api v2');
  });

  it('draws the map with providers left of the API and consumers right of it', () => {
    const drawn = mergeGraph(new Map(), [], mapAsGraph(MAP), 'impact', null);
    expect([...drawn.nodes.values()].map((n) => [n.name, n.layer])).toEqual([
      ['payments-api v2', 0],
      ['payments-backend', -1],
      ['checkout-ui', 1],
    ]);
    expect(drawn.edges.map((e) => e.rel_type)).toEqual(['provides', 'consumes']);
    expect(drawn.edges[1].attrs).toEqual({ criticality: 'optional' });
  });
});

describe('APIs section', () => {
  async function render(
    answer: ApiLinks | ApiError,
    inputs: { isComponent?: boolean; isApi?: boolean; mayLink?: boolean } = {},
    fake = new FakeApi(),
    calls: unknown[][] = [],
  ): Promise<HTMLElement> {
    const read = () => (answer instanceof ApiError ? Promise.reject(answer) : Promise.resolve(answer));
    const stub = {
      links: read,
      map: (...args: unknown[]) => {
        calls.push(['map', ...args]);
        return Promise.resolve(MAP);
      },
      unlink: (...args: unknown[]) => {
        calls.push(['unlink', ...args]);
        return Promise.resolve();
      },
    };
    TestBed.configureTestingModule({ providers: [...providers(fake), { provide: ApisApi, useValue: stub }] });
    const fixture = TestBed.createComponent(CiApisPanel);
    fixture.componentRef.setInput('ciId', 'c1');
    fixture.componentRef.setInput('ciName', 'payments-backend');
    fixture.componentRef.setInput('classCode', inputs.isApi ? 'api' : 'component');
    fixture.componentRef.setInput('isComponent', inputs.isComponent ?? false);
    fixture.componentRef.setInput('isApi', inputs.isApi ?? false);
    fixture.componentRef.setInput('organizationId', 'o1');
    fixture.componentRef.setInput('mayLink', inputs.mayLink ?? false);
    await settled(fixture);
    await new Promise((resolve) => setTimeout(resolve));
    await settled(fixture);
    // Changed for UX plan U12: the forms stay closed until their button is clicked.
    await openForms(fixture.nativeElement as HTMLElement, fixture);
    return fixture.nativeElement as HTMLElement;
  }

  it('lists what a component provides and consumes, with the attributes of each consumer', async () => {
    const consumed = link({
      relationship_id: 'r2',
      id: 'a9',
      name: 'orders-api v1',
      version_major: 1,
      criticality: 'degraded',
      criticality_label: 'Degraded',
      protocol: 'HTTPS',
      auth: 'Mutual TLS',
      since_version: '3.1',
      notes: 'checkout step',
    });
    const el = await render(links({ provides: [link()], consumes: [consumed] }), { isComponent: true });
    const provided = el.querySelector('#apis-provides tbody tr th a');
    expect([provided?.textContent, provided?.getAttribute('href')]).toEqual(['payments-api v2 · version 2', '/cis/a2']);
    const row = el.querySelector('#apis-consumes tbody tr')?.textContent ?? '';
    for (const text of ['orders-api v1 · version 1', 'Degraded', 'HTTPS', 'Mutual TLS', '3.1', 'checkout step']) {
      expect(row).toContain(text);
    }
    expect(el.querySelector('#apis-providers')).toBeNull();
    // Without the right to link: no form, no remove.
    expect(el.querySelector('#api-add-title')).toBeNull();
    expect(el.textContent).not.toContain('Remove');
  });

  it('says plainly when a component provides and consumes nothing', async () => {
    const el = await render(links(), { isComponent: true });
    expect(el.querySelector('#apis-provides-none')?.textContent).toContain('provides no API');
    expect(el.querySelector('#apis-consumes-none')?.textContent).toContain('consumes no API');
  });

  it('offers to add only provides and consumes, and removes a link after a confirmation', async () => {
    const fake = new FakeApi();
    const rules: RelationshipRule[] = [
      { rel_type: 'provides', label: 'provides', direction: 'outgoing', other_class: 'api', other_class_label: 'API', max_targets: null },
      { rel_type: 'consumes', label: 'consumes', direction: 'outgoing', other_class: 'api', other_class_label: 'API', max_targets: null },
      { rel_type: 'depends_on', label: 'depends on', direction: 'outgoing', other_class: 'component', other_class_label: 'Component', max_targets: null },
    ];
    fake.rules = rules;
    const calls: unknown[][] = [];
    const el = await render(links({ provides: [link()] }), { isComponent: true, mayLink: true }, fake, calls);
    expect(el.querySelector('#api-add-title')?.textContent).toContain('Add an API it provides or consumes');
    const options = Array.from(el.querySelectorAll('#api-type option')).map((o) => o.textContent?.trim());
    expect(options).toEqual(['Choose a relationship', 'provides · API', 'consumes · API']);
    // The form of the item page keeps its own ids.
    expect(el.querySelector('#r-type')).toBeNull();

    const remove = Array.from(el.querySelectorAll('#apis-provides button')).find((b) => b.textContent?.trim() === 'Remove') as HTMLButtonElement;
    expect(remove.getAttribute('aria-label')).toBe('Remove: provides payments-api v2');
    remove.click();
    await new Promise((resolve) => setTimeout(resolve));
    const form = el.querySelector('#apis-provides form') as HTMLFormElement;
    expect(form.textContent).toContain('Remove "provides payments-api v2"?');
    form.dispatchEvent(new Event('submit'));
    await new Promise((resolve) => setTimeout(resolve));
    expect(calls.map((c) => c.slice(0, 2))).toEqual([['unlink', 'r1']]);
  });

  it('lists the providers, consumers and other versions of an API', async () => {
    const consumer = link({
      relationship_id: 'r5',
      id: 'c5',
      name: 'checkout-ui',
      class: 'component',
      version_major: null,
      organization_id: 'o9',
      organization_name: 'Retail',
      criticality: 'optional',
      criticality_label: 'Optional',
    });
    const answer = links({
      providers: [link({ id: 'c1', name: 'payments-backend', class: 'component', version_major: null })],
      consumers: [consumer],
      versions: [{ id: 'a1', name: 'payments-api v1', lifecycle: 'maintenance', version_major: 1 }],
    });
    const el = await render(answer, { isApi: true });
    expect(el.querySelector('#apis-providers a')?.textContent).toBe('payments-backend');
    const row = el.querySelector('#apis-consumers tbody tr')?.textContent ?? '';
    expect(row).toContain('checkout-ui');
    expect(row).toContain('Retail');
    expect(row).toContain('Optional');
    expect(el.querySelector('#apis-versions a')?.textContent).toBe('payments-api v1 · version 1 (maintenance)');
    expect(el.querySelector('#apis-provides')).toBeNull();
  });

  it('draws the API map on demand, and only shows the map on an application', async () => {
    const calls: unknown[][] = [];
    const el = await render(links(), {}, new FakeApi(), calls);
    expect(el.querySelector('#apis-provides-none')).toBeNull();
    expect(el.querySelector('#apis-providers-none')).toBeNull();
    expect(calls).toEqual([]);
    (el.querySelector('#api-map-show') as HTMLButtonElement).click();
    await new Promise((resolve) => setTimeout(resolve));
    await new Promise((resolve) => setTimeout(resolve));
    expect(calls[0]).toEqual(['map', 'c1', 3, 150]);
    expect(el.querySelector('svg')?.getAttribute('aria-label')).toBe('API map of payments-backend, as a graph');
  });

  it('says so when the APIs cannot be read', async () => {
    const el = await render(new ApiError(503, ''), { isComponent: true });
    expect(el.querySelector('[role=alert]')?.textContent).toContain('APIs of this item');
  });
});
