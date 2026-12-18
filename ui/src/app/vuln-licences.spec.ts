import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { CiSoftware, InstallPage, LicencePage, PackagePage, PackageVersions } from './api';
import { client } from './api/client.gen';
import { CiDetail } from './ci-detail';
import { anyLicence, licencesText } from './licences';
import { Software } from './software';
import { PackageQuery, SoftwareApi } from './software-api';
import { FakeApi, providers, settled } from './testing';

// Licences of SBOM components (step 10, ADR 0048): on the components of an item, on the packages of the Software page,
// and the filter by licence.

const LOG4J = {
  purl: 'pkg:maven/org.apache.logging.log4j/log4j-core',
  ecosystem: 'maven',
  namespace: 'org.apache.logging.log4j',
  name: 'log4j-core',
  distro: '',
  scheme: 'maven',
} as const;

class FakeSoftware {
  queries: PackageQuery[] = [];
  licenceCalls = 0;
  ciSoftware(): Promise<CiSoftware> {
    return Promise.resolve({
      ci_id: '1',
      lists: [
        {
          id: 4,
          kind: 'sbom',
          source: 'sbom-upload',
          source_label: 'SBOM upload',
          subject_name: 'shop',
          subject_version: '1.0',
          subject_hash_kind: null,
          subject_hash: null,
          format: 'CycloneDX',
          spec_version: '1.6',
          item_count: 2,
          identified_count: 2,
          unidentified_count: 0,
          external_count: 0,
          run_id: 9,
          serial: null,
          subject_ci_id: '1',
          received_at: '2026-12-01T09:00:00Z',
          received_by: 'olga',
        },
      ],
      items: [
        { list_id: 4, identified: true, purl: LOG4J.purl, name: 'log4j-core', version: '2.14.1', direct: true, licences: ['Apache-2.0'] },
        { list_id: 4, identified: true, purl: 'pkg:npm/plain', name: 'plain', version: '1.0.0', direct: null, licences: null },
      ],
      total: 2,
      limit: 100,
      offset: 0,
    } as unknown as CiSoftware);
  }
  packages(query: PackageQuery): Promise<PackagePage> {
    this.queries.push(query);
    return Promise.resolve({
      items: [
        { ...LOG4J, versions: 2, items: 3, licences: ['Apache-2.0'] },
        { ...LOG4J, purl: 'pkg:npm/nested', ecosystem: 'npm', versions: 1, items: 1, licences: ['MIT OR Apache-2.0'] },
      ],
      total: 2,
      limit: 50,
      offset: 0,
    } as PackagePage);
  }
  licences(): Promise<LicencePage> {
    this.licenceCalls++;
    return Promise.resolve({ total: 2, items: [{ licence: 'Apache-2.0', packages: 2, items: 3 }, { licence: 'MIT', packages: 1, items: 1 }] });
  }
  versions(): Promise<PackageVersions> {
    return Promise.resolve({
      package: LOG4J,
      items: 3,
      no_version_items: 0,
      licences: ['Apache-2.0', 'Apache-1.1'],
      versions: [
        { version: '2.14.1', items: 2, to_check: false, licences: ['Apache-2.0'] },
        { version: '2.17.1', items: 1, to_check: false, licences: [] },
      ],
    } as PackageVersions);
  }
  installs(): Promise<InstallPage> {
    return Promise.resolve({ package: LOG4J, version: null, below: null, items: [], total: 0, limit: 50, offset: 0 } as InstallPage);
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
  for (let i = 0; i < 3; i++) {
    await new Promise((resolve) => setTimeout(resolve));
    await settled(harness.fixture);
  }
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function rows(el: HTMLElement, selector: string): string[][] {
  return [...el.querySelectorAll(selector)].map((r) => [...r.querySelectorAll('th, td')].map((c) => c.textContent?.replace(/\s+/g, ' ').trim() ?? ''));
}

describe('licence helpers', () => {
  it('write the licences in words and say when a table has any', () => {
    expect(licencesText(['Apache-2.0', 'MIT'])).toBe('Apache-2.0, MIT');
    expect(licencesText([])).toBe('');
    expect(licencesText(null)).toBe('');
    expect(anyLicence([{ licences: null }, { licences: [] }])).toBe(false);
    expect(anyLicence([{ licences: null }, { licences: ['MIT'] }])).toBe(true);
  });
});

describe('SoftwareApi licences', () => {
  beforeEach(() => client.setConfig({ baseUrl: 'http://cairn.test' }));
  afterEach(() => {
    client.setConfig({ baseUrl: '' });
    vi.restoreAllMocks();
  });

  it('asks for the licences and filters the packages by one', async () => {
    const reply = () => Promise.resolve(new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } }));
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(reply);
    const api = new SoftwareApi();
    await api.licences();
    await api.packages({ licence: 'MIT', limit: 50, offset: 0 });
    const urls = fetch.mock.calls.map((c) => decodeURIComponent((c[0] as Request).url));
    expect(urls).toEqual(['http://cairn.test/software/licences', 'http://cairn.test/software?licence=MIT&limit=50&offset=0']);
  });
});

describe('licences on the pages', () => {
  it('shows the licences of the components of an item', async () => {
    const { el } = await open('/cis/1', new FakeSoftware());
    expect(rows(el, '#software-items tbody tr')).toEqual([
      ['pkg:maven/org.apache.logging.log4j/log4j-core', '2.14.1', 'Yes', 'Apache-2.0'],
      ['pkg:npm/plain', '1.0.0', '', ''],
    ]);
    expect(rows(el, '#software-items thead tr')[0]).toContain('Licences');
  });

  it('shows the licences of the packages and filters by licence, with the known licences offered', async () => {
    const software = new FakeSoftware();
    const { el } = await open('/software?licence=MIT', software);
    expect(software.queries[0]).toMatchObject({ licence: 'MIT', offset: 0 });
    expect(rows(el, '#packages tbody tr')).toEqual([
      ['pkg:maven/org.apache.logging.log4j/log4j-core', 'maven', '2', '3', 'Apache-2.0'],
      ['pkg:npm/nested', 'npm', '1', '1', 'MIT OR Apache-2.0'],
    ]);
    expect(el.querySelector<HTMLInputElement>('#sw-licence')?.value).toBe('MIT');
    expect(el.querySelector('#licence-filter')?.textContent).toContain('name the licence MIT');
    expect([...el.querySelectorAll('#sw-licences option')].map((o) => o.getAttribute('value'))).toEqual(['Apache-2.0', 'MIT']);
    expect(software.licenceCalls).toBe(1);
  });

  it('shows the licences of a package and of each version', async () => {
    const { el } = await open('/software?purl=pkg:maven/org.apache.logging.log4j/log4j-core', new FakeSoftware());
    expect(el.querySelector('#package-licences')?.textContent).toContain('Licences, as the SBOMs say: Apache-2.0, Apache-1.1.');
    expect(rows(el, '#versions tbody tr')).toEqual([
      ['2.14.1', '2', 'Apache-2.0'],
      ['2.17.1', '1', ''],
    ]);
  });
});
