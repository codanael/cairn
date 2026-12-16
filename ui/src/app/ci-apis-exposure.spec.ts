import { TestBed } from '@angular/core/testing';
import { ApiLink, ApiLinks, ApiRunsAt } from './api';
import { ApisApi, CiApisPanel } from './ci-apis';
import { FakeApi, providers, settled } from './testing';

// Where an API runs, and the APIs of an application (design note "APIs and the CIs that expose them", step 1).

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

function instance(extra: Partial<ApiRunsAt> = {}): ApiRunsAt {
  return {
    id: 'i1',
    name: 'payments-backend prod',
    class: 'application_instance',
    lifecycle: 'active',
    environment: 'prod',
    provider_id: 'c1',
    provider_name: 'payments-backend',
    runs_on: [{ id: 'h1', name: 'srv-pay-01', class: 'server' }],
    ...extra,
  };
}

async function render(answer: ApiLinks, inputs: { isApi?: boolean; isApplication?: boolean }): Promise<HTMLElement> {
  const stub = { links: () => Promise.resolve(answer), map: () => Promise.reject(new Error('no map')), unlink: () => Promise.resolve() };
  TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: ApisApi, useValue: stub }] });
  const fixture = TestBed.createComponent(CiApisPanel);
  fixture.componentRef.setInput('ciId', 'c1');
  fixture.componentRef.setInput('classCode', inputs.isApi ? 'api' : 'application');
  fixture.componentRef.setInput('isApi', inputs.isApi ?? false);
  fixture.componentRef.setInput('isApplication', inputs.isApplication ?? false);
  fixture.componentRef.setInput('organizationId', 'o1');
  await settled(fixture);
  await new Promise((resolve) => setTimeout(resolve));
  await settled(fixture);
  return fixture.nativeElement as HTMLElement;
}

describe('where an API runs', () => {
  it('lists the instances of its providers, with their environment and what they run on', async () => {
    const answer = links({
      providers: [link({ id: 'c1', name: 'payments-backend', class: 'component', version_major: null })],
      runs_at: [instance(), instance({ id: 'i2', name: 'payments-backend test', environment: null, lifecycle: 'planned', runs_on: [] })],
    });
    const el = await render(answer, { isApi: true });
    const rows = Array.from(el.querySelectorAll('#apis-runs tbody tr')).map((r) => r.textContent ?? '');
    expect(rows[0]).toContain('payments-backend prod');
    expect(rows[0]).toContain('prod');
    expect(rows[0]).toContain('srv-pay-01');
    expect(rows[0]).toContain('payments-backend');
    expect(rows[1]).toContain('(planned)');
    expect(rows[1]).toContain('—');
    expect(el.querySelector('#apis-runs a[href="/cis/h1"]')).not.toBeNull();
  });

  it('says how to fill it when no instance is recorded', async () => {
    const el = await render(links(), { isApi: true });
    expect(el.querySelector('#apis-runs-none')?.textContent).toContain('is an');
  });
});

describe('APIs of an application', () => {
  it('lists the APIs its components provide and consume, with the component', async () => {
    const answer = links({
      provides: [link({ via_id: 'c1', via_name: 'payments-backend' })],
      consumes: [link({ relationship_id: 'r2', id: 'a9', name: 'orders-api v1', version_major: 1, via_id: 'c2', via_name: 'checkout-ui', criticality_label: 'Degraded' })],
    });
    const el = await render(answer, { isApplication: true });
    const provided = el.querySelector('#apis-app-provides tbody tr')?.textContent ?? '';
    expect(provided).toContain('payments-api v2 · version 2');
    expect(provided).toContain('payments-backend');
    const consumed = el.querySelector('#apis-app-consumes tbody tr')?.textContent ?? '';
    expect(consumed).toContain('checkout-ui');
    expect(consumed).toContain('Degraded');
    expect(el.querySelector('#apis-app-provides a[href="/cis/c1"]')).not.toBeNull();
    expect(el.querySelector('#apis-provides')).toBeNull();
    expect(el.textContent).not.toContain('Remove');
  });

  it('says plainly when its components provide and consume nothing', async () => {
    const el = await render(links(), { isApplication: true });
    expect(el.querySelector('#apis-app-provides-none')?.textContent).toContain('provides an API');
    expect(el.querySelector('#apis-app-consumes-none')?.textContent).toContain('consumes an API');
  });
});
