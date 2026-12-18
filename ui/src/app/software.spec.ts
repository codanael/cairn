import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { CiSoftware, InstallPage, PackagePage, PackageVersions, SoftwareList, UploadedList } from './api';
import { client } from './api/client.gen';
import { ApiError } from './api.service';
import { routes } from './app.routes';
import { CiDetail } from './ci-detail';
import { SBOM_MAX_BYTES, componentsText, parseSbom, subjectText, uploadText } from './ci-software';
import { Software, criticalityText, installVersionText, installsErrorText } from './software';
import { PackageQuery, SoftwareApi } from './software-api';
import { FakeApi, providers, settled } from './testing';

function list(extra: Partial<SoftwareList> = {}): SoftwareList {
  return {
    id: 4,
    kind: 'sbom',
    source: 'sbom-upload',
    source_label: 'SBOM upload',
    subject_name: 'shop',
    subject_version: '1.0',
    subject_hash_kind: null,
    subject_hash: null,
    format: 'CycloneDX',
    spec_version: '1.5',
    item_count: 3,
    identified_count: 2,
    unidentified_count: 1,
    external_count: 0,
    run_id: 9,
    serial: null,
    subject_ci_id: '1',
    received_at: '2026-12-01T09:00:00Z',
    received_by: 'olga',
    ...extra,
  } as SoftwareList;
}

const LOG4J = {
  purl: 'pkg:maven/org.apache.logging.log4j/log4j-core',
  ecosystem: 'maven',
  namespace: 'org.apache.logging.log4j',
  name: 'log4j-core',
  distro: '',
  scheme: 'maven',
} as const;

class FakeSoftware {
  software: CiSoftware | ApiError = {
    ci_id: '1',
    lists: [list()],
    items: [
      { purl: 'pkg:maven/org.apache.logging.log4j/log4j-core', name: 'log4j-core', version: '2.14.1', direct: true },
      { purl: null, name: 'vendored-lib', version: '0.1', direct: null },
    ],
    total: 2,
    limit: 100,
    offset: 0,
  } as unknown as CiSoftware;
  uploads: [string, Record<string, unknown>, unknown][] = [];
  uploadError: ApiError | null = null;
  packageQueries: PackageQuery[] = [];
  installCalls: [string, string][] = [];
  installsError: ApiError | null = null;

  ciSoftware(): Promise<CiSoftware> {
    return this.software instanceof ApiError ? Promise.reject(this.software) : Promise.resolve(this.software);
  }
  uploadSbom(ciId: string, doc: Record<string, unknown>, change: unknown): Promise<UploadedList> {
    this.uploads.push([ciId, doc, change]);
    if (this.uploadError) return Promise.reject(this.uploadError);
    return Promise.resolve({ ...list({ item_count: 6, unidentified_count: 0 }), changed: true } as UploadedList);
  }
  packages(query: PackageQuery): Promise<PackagePage> {
    this.packageQueries.push(query);
    return Promise.resolve({ items: [{ ...LOG4J, versions: 2, items: 3 }], total: 1, limit: 50, offset: 0 } as PackagePage);
  }
  versions(): Promise<PackageVersions> {
    return Promise.resolve({
      package: LOG4J,
      items: 3,
      no_version_items: 0,
      versions: [
        { version: '2.14.1', items: 2, to_check: false },
        { version: '2.17.1', items: 1, to_check: false },
      ],
    } as PackageVersions);
  }
  installs(purl: string, below = ''): Promise<InstallPage> {
    this.installCalls.push([purl, below]);
    if (this.installsError) return Promise.reject(this.installsError);
    const ci = (id: string, name: string) => ({
      id,
      name,
      class_code: 'application',
      class_label: 'Application',
      organization_id: 'o1',
      organization_name: 'Retail',
      criticality: 'high' as const,
    });
    return Promise.resolve({
      package: LOG4J,
      version: null,
      below: below || null,
      items: [
        { ci: ci('1', 'shop'), version: '2.14.1', to_check: false, direct: true, list_id: 4, source: 'sbom-upload', source_label: 'SBOM upload' },
        { ci: ci('2', 'legacy'), version: null, to_check: true, direct: null, list_id: 5, source: 'sbom-upload', source_label: 'SBOM upload' },
      ],
      total: 2,
      limit: 50,
      offset: 0,
    } as InstallPage);
  }
}

class Api extends FakeApi {
  organizationTree(): Promise<never[]> {
    return Promise.resolve([]);
  }
  classLifecycleTransitions(): Promise<{ defined_on: null; transitions: never[] }> {
    return Promise.resolve({ defined_on: null, transitions: [] });
  }
}

async function open(url: string, software: FakeSoftware) {
  localStorage.clear();
  TestBed.configureTestingModule({ providers: [...providers(new Api()), { provide: SoftwareApi, useValue: software }] });
  const harness = await RouterTestingHarness.create();
  if (url.startsWith('/cis/')) {
    await harness.navigateByUrl(url, CiDetail);
  } else {
    await harness.navigateByUrl(url, Software);
  }
  await settled(harness.fixture);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function rows(el: HTMLElement, selector: string): string[][] {
  return [...el.querySelectorAll(selector)].map((r) => [...r.querySelectorAll('th, td')].map((c) => c.textContent?.replace(/\s+/g, ' ').trim() ?? ''));
}

function choose(el: HTMLElement, text: string): void {
  const input = el.querySelector<HTMLInputElement>('#sw-file');
  const file = new File([text], 'bom.json', { type: 'application/json' });
  Object.defineProperty(input, 'files', { value: { item: () => file, length: 1, 0: file }, configurable: true });
  input?.dispatchEvent(new Event('change'));
}

async function wait(harness: RouterTestingHarness): Promise<void> {
  for (let i = 0; i < 3; i++) {
    await new Promise((resolve) => setTimeout(resolve));
    await settled(harness.fixture);
  }
}

describe('software helpers', () => {
  it('read only CycloneDX JSON, and say what is wrong otherwise', () => {
    expect(parseSbom('{"bomFormat": "CycloneDX", "specVersion": "1.6"}')).toEqual({ doc: { bomFormat: 'CycloneDX', specVersion: '1.6' } });
    expect(parseSbom('not json')).toEqual({ problem: 'The file is not JSON. Choose a CycloneDX SBOM in JSON.' });
    expect(parseSbom('{"spdxVersion": "SPDX-2.3"}')).toEqual({ problem: 'The file is not a CycloneDX SBOM in JSON.' });
    expect(parseSbom('[]')).toEqual({ problem: 'The file is not a CycloneDX SBOM in JSON.' });
    expect(SBOM_MAX_BYTES).toBe(10 * 1024 * 1024);
  });

  it('say what a list describes and how many components it has', () => {
    expect(subjectText(list())).toBe('shop 1.0');
    expect(subjectText(list({ subject_name: null, subject_hash_kind: 'image_digest', subject_hash: 'sha256:ab' }))).toBe('Image sha256:ab');
    expect(subjectText(list({ subject_name: null, kind: 'packages' }))).toBe('Installed packages');
    expect(componentsText(list())).toBe('3 components, 1 not identified');
    expect(componentsText(list({ item_count: 1, unidentified_count: 0 }))).toBe('1 component');
    const words = ', 3 more are external: not part of this software, so not checked';
    expect(componentsText(list({ external_count: 3 }))).toBe(`3 components, 1 not identified${words}`);
    expect(componentsText(list({ external_count: 1 }))).toContain(', 1 more is external: ');
    expect(uploadText({ ...list({ external_count: 3 }), changed: true } as UploadedList)).toBe(`The SBOM was loaded: 3 components, 1 not identified${words}.`);
    expect(uploadText({ ...list(), changed: false } as UploadedList)).toBe('This item already has this SBOM: nothing changed.');
    expect(uploadText({ ...list(), changed: true } as UploadedList)).toBe('The SBOM was loaded: 3 components, 1 not identified.');
  });

  it('say versions to check and errors in words', () => {
    expect(criticalityText('high')).toBe('High');
    expect(criticalityText(null)).toBe('');
    expect(installVersionText({ version: null, to_check: true } as never)).toBe('No version given (to check)');
    expect(installVersionText({ version: '2.14.1', to_check: false } as never)).toBe('2.14.1');
    expect(installsErrorText(422, 'one')).toContain('"one" cannot be read as a version');
    expect(installsErrorText(404, '')).toBe('No item you may read has this package.');
  });
});

describe('SoftwareApi', () => {
  beforeEach(() => client.setConfig({ baseUrl: 'http://cairn.test' }));
  afterEach(() => {
    client.setConfig({ baseUrl: '' });
    vi.restoreAllMocks();
  });

  function reply(body: unknown): Response {
    return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }

  it('sends the SBOM as JSON with the change headers', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValue(reply({ ...list(), changed: true }));
    await new SoftwareApi().uploadSbom('c-1', { bomFormat: 'CycloneDX' }, { actor: 'ada', reason: 'release 3' });
    const request = fetch.mock.calls[0][0] as Request;
    expect(request.method).toBe('POST');
    expect(request.url).toBe('http://cairn.test/cis/c-1/sbom');
    expect(request.headers.get('X-Actor')).toBe('ada');
    expect(await request.json()).toEqual({ bomFormat: 'CycloneDX' });
  });

  it('sends the queries of the reads', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(() => Promise.resolve(reply({})));
    const api = new SoftwareApi();
    await api.ciSoftware('c-1', ' log4j ', 100, 0);
    await api.installs('pkg:maven/g/a', '2.15.0', 50, 50);
    await api.versions('pkg:maven/g/a');
    await api.packages({ q: 'log', limit: 50, offset: 0 });
    const urls = fetch.mock.calls.map((c) => decodeURIComponent((c[0] as Request).url));
    expect(urls).toEqual([
      'http://cairn.test/cis/c-1/software?limit=100&offset=0&q=log4j',
      'http://cairn.test/software/installs?purl=pkg:maven/g/a&limit=50&offset=50&below=2.15.0',
      'http://cairn.test/software/versions?purl=pkg:maven/g/a',
      'http://cairn.test/software?q=log&limit=50&offset=0',
    ]);
  });
});

describe('Software section of the item page', () => {
  it('lists the software lists and their components', async () => {
    const { el } = await open('/cis/1', new FakeSoftware());
    expect(el.textContent).toContain('Software');
    expect(rows(el, '#software-lists tbody tr')).toEqual([['SBOM upload', 'shop 1.0', '3 components, 1 not identified', '2026-12-01 09:00 by olga']]);
    expect(rows(el, '#software-items tbody tr')).toEqual([
      ['pkg:maven/org.apache.logging.log4j/log4j-core', '2.14.1', 'Yes'],
      ['vendored-lib (not identified)', '0.1', ''],
    ]);
    expect(el.querySelector('#software-items a')?.getAttribute('href')).toContain('/software?purl=');
  });

  it('uploads an SBOM and says what it loaded', async () => {
    const software = new FakeSoftware();
    const { harness, el } = await open('/cis/1', software);
    choose(el, '{"bomFormat": "CycloneDX", "specVersion": "1.5", "components": []}');
    el.querySelector<HTMLFormElement>('form[aria-label="Upload an SBOM"]')?.dispatchEvent(new Event('submit'));
    await wait(harness);
    expect(software.uploads[0][0]).toBe('1');
    expect(software.uploads[0][1]).toEqual({ bomFormat: 'CycloneDX', specVersion: '1.5', components: [] });
    expect(el.textContent).toContain('The SBOM was loaded: 6 components.');
  });

  it('refuses a file that is not CycloneDX before sending it, and says why the server refused one', async () => {
    const software = new FakeSoftware();
    const { harness, el } = await open('/cis/1', software);
    choose(el, '{"spdxVersion": "SPDX-2.3"}');
    el.querySelector<HTMLFormElement>('form[aria-label="Upload an SBOM"]')?.dispatchEvent(new Event('submit'));
    await wait(harness);
    expect(software.uploads).toEqual([]);
    expect(el.querySelector('form[aria-label="Upload an SBOM"] [role="alert"]')?.textContent).toContain('The file is not a CycloneDX SBOM in JSON.');

    software.uploadError = new ApiError(422, 'the SBOM is CycloneDX 1.2: Cairn reads the versions 1.4, 1.5, 1.6 and 1.7');
    choose(el, '{"bomFormat": "CycloneDX", "specVersion": "1.2"}');
    el.querySelector<HTMLFormElement>('form[aria-label="Upload an SBOM"]')?.dispatchEvent(new Event('submit'));
    await wait(harness);
    expect(el.querySelector('form[aria-label="Upload an SBOM"] [role="alert"]')?.textContent).toContain('Cairn reads the versions 1.4, 1.5, 1.6 and 1.7');
  });

  it('says when the software cannot be read, and the rest of the page stays', async () => {
    const software = new FakeSoftware();
    software.software = new ApiError(500, 'boom');
    const { el } = await open('/cis/1', software);
    expect(el.textContent).toContain('The software of this item could not be loaded');
    expect(el.textContent).toContain('History');
  });
});

describe('Software page', () => {
  it('is loaded on first use', () => {
    expect(routes.find((r) => r.path === 'software')?.loadComponent).toBeDefined();
  });

  it('lists the packages with their counts', async () => {
    const software = new FakeSoftware();
    const { el } = await open('/software?q=log4j', software);
    expect(el.querySelector('h1')?.textContent).toBe('Software');
    expect(software.packageQueries[0]).toMatchObject({ q: 'log4j', offset: 0 });
    expect(rows(el, '#packages tbody tr')).toEqual([['pkg:maven/org.apache.logging.log4j/log4j-core', 'maven', '2', '3']]);
  });

  it('shows the versions of a package and the items below a version, with the versions to check', async () => {
    const software = new FakeSoftware();
    const { el } = await open('/software?purl=pkg:maven/org.apache.logging.log4j/log4j-core&below=2.15.0', software);
    expect(software.installCalls).toEqual([['pkg:maven/org.apache.logging.log4j/log4j-core', '2.15.0']]);
    expect(rows(el, '#versions tbody tr')).toEqual([
      ['2.14.1', '2'],
      ['2.17.1', '1'],
    ]);
    expect(rows(el, '#installs tbody tr')).toEqual([
      ['shop', 'Application', 'Retail', 'High', '2.14.1', 'SBOM upload'],
      ['legacy', 'Application', 'Retail', 'High', 'No version given (to check)', 'SBOM upload'],
    ]);
    expect(el.textContent).toContain('it is never counted as safe');
    expect(el.querySelector<HTMLInputElement>('#sw-below')?.value).toBe('2.15.0');
  });

  it('says when a version cannot be read', async () => {
    const software = new FakeSoftware();
    software.installsError = new ApiError(422, 'the version "one" cannot be read as a maven version');
    const { el } = await open('/software?purl=pkg:maven/org.apache.logging.log4j/log4j-core&below=one', software);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('"one" cannot be read as a version of this package');
  });
});
