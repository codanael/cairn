import { TestBed } from '@angular/core/testing';
import { AppComponent, AppComponents, ComponentInstance } from './api';
import { ApiError } from './api.service';
import { AppComponentsPanel, ComponentsApi, componentFacts, instanceDetail, keyText } from './app-components';
import { FakeApi, providers, settled } from './testing';

// The "Components" section of the page of an application (roadmap 8.1, ADR 0049).

function instance(extra: Partial<ComponentInstance> = {}): ComponentInstance {
  return { id: 'i1', name: 'pay-prod', class: 'application_instance', lifecycle: 'active', environment: 'production', ...extra };
}

function comp(extra: Partial<AppComponent> = {}): AppComponent {
  return {
    id: 'c1',
    name: 'payments-api',
    class: 'component',
    lifecycle: 'active',
    organization_id: 'o1',
    organization_name: 'Payments',
    kind: 'Back end',
    language: 'Java',
    build_tool: 'Maven',
    repository_path: null,
    identifiers: [{ kind: 'git_url', kind_label: 'Git URL', value: 'https://git.example/pay/api.git' }],
    instances: [instance()],
    ...extra,
  };
}

function found(extra: Partial<AppComponents> = {}): AppComponents {
  return { ci_id: 'a1', components: [comp()], other_instances: [], ...extra };
}

describe('texts of the components', () => {
  it('joins the kind, language and build tool that are recorded', () => {
    expect(componentFacts(comp())).toBe('Back end · Java · Maven');
    expect(componentFacts(comp({ language: null, build_tool: null }))).toBe('Back end');
    expect(componentFacts(comp({ kind: null, language: null, build_tool: null }))).toBeNull();
  });

  it('names a key with its kind', () => {
    expect(keyText({ kind: 'sonar_project_key', kind_label: 'Sonar project key', value: 'PAY_API' })).toBe('Sonar project key: PAY_API');
  });

  it('says where an instance runs, and its lifecycle only when it is not active', () => {
    const label = (code: string) => (code === 'openshift_workload' ? 'OpenShift workload' : code);
    expect(instanceDetail(instance(), label)).toBe(' · production');
    expect(instanceDetail(instance({ environment: null, class: 'openshift_workload' }), label)).toBe(' · OpenShift workload');
    expect(instanceDetail(instance({ lifecycle: 'retired' }), label)).toBe(' · production (retired)');
  });
});

describe('Components section', () => {
  async function render(answer: AppComponents | ApiError, org = 'o1'): Promise<HTMLElement> {
    const read = () => (answer instanceof ApiError ? Promise.reject(answer) : Promise.resolve(answer));
    TestBed.configureTestingModule({
      providers: [...providers(new FakeApi()), { provide: ComponentsApi, useValue: { components: read } }],
    });
    const fixture = TestBed.createComponent(AppComponentsPanel);
    fixture.componentRef.setInput('ciId', 'a1');
    fixture.componentRef.setInput('organizationId', org);
    await settled(fixture);
    await new Promise((resolve) => setTimeout(resolve));
    await settled(fixture);
    return fixture.nativeElement as HTMLElement;
  }

  it('lists each component with its facts, keys and instances, linked to their pages', async () => {
    const el = await render(found());
    const row = el.querySelector('#components tbody tr') as HTMLElement;
    expect(row.querySelector('th a')?.getAttribute('href')).toBe('/cis/c1');
    expect(row.textContent).toContain('Back end · Java · Maven');
    expect(row.textContent).toContain('Git URL: https://git.example/pay/api.git');
    const inst = Array.from(row.querySelectorAll('td a'));
    expect(inst.map((a) => [a.textContent, a.getAttribute('href')])).toEqual([['pay-prod', '/cis/i1']]);
    expect(row.textContent).toContain('pay-prod · production');
    expect(row.textContent).not.toContain('Payments'); // the organization of the application is not repeated
    expect(el.querySelector('#components-other')).toBeNull();
  });

  it('names the organization of a component built by another one, and says when no instance is recorded', async () => {
    const el = await render(found({ components: [comp({ organization_id: 'it', organization_name: 'IT Shared', instances: [] })] }));
    const row = el.querySelector('#components tbody tr')?.textContent ?? '';
    expect(row).toContain('IT Shared');
    expect(row).toContain('No instance is recorded.');
  });

  it('lists the instances that are linked to no component', async () => {
    const el = await render(found({ other_instances: [instance({ id: 'i9', name: 'pay-test', environment: 'test' })] }));
    expect(el.querySelector('#components-other')?.textContent).toContain('not linked to one of its components');
    const link = el.querySelector('#components-other + ul a');
    expect([link?.textContent, link?.getAttribute('href')]).toEqual(['pay-test', '/cis/i9']);
  });

  it('says plainly when the application has no component, and offers to make one', async () => {
    const el = await render(found({ components: [] }));
    expect(el.querySelector('#components-none')?.textContent).toContain('No components are recorded.');
    expect(el.querySelector('#components')).toBeNull();
    const make = Array.from(el.querySelectorAll('a')).find((a) => a.textContent?.trim() === 'New component');
    expect(make?.getAttribute('href')).toBe('/cis/new?class=component');
  });

  it('says so when the components cannot be read', async () => {
    const el = await render(new ApiError(503, ''));
    expect(el.querySelector('[role=alert]')?.textContent).toContain('components of this application');
  });
});
