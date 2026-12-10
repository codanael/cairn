import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { ExposedItem, ExposedPage, ExposureReason, OrganizationNode, VulnerabilityPage as Page, VulnerabilityDetail } from './api';
import { reasonText } from './ci-vulnerabilities';
import { FakeApi, providers, settled } from './testing';
import { Vulnerabilities, exposedVersions, statementPackage, statementVersions } from './vulnerabilities';
import { OrganizationFilter, RankedQuery, VulnerabilitiesApi } from './vulnerabilities-api';

// Phase 5 step 6 (NVD): a match by CPE name is shown as less exact, and the list can leave such matches out.

function reason(extra: Partial<ExposureReason> = {}): ExposureReason {
  return {
    purl: 'pkg:cpe/apache/http_server',
    version: '2.4.49',
    result: 'affected',
    feed: 'nvd',
    fixed_version: '2.4.50',
    exact: false,
    list_id: null,
    source: 'identifier',
    source_label: 'CPE identifier of the item',
    ...extra,
  };
}

function exposed(reasons: ExposureReason[]): ExposedItem {
  return {
    id: 1,
    ci: { id: 'c-1', name: 'web-1', class_code: 'software', class_label: 'Software', organization_id: 'o-1', organization_name: 'Retail', criticality: null },
    contact: null,
    opened_at: '2026-12-10T08:00:00Z',
    to_check: false,
    exact: false,
    reasons,
    reach_criticality: null,
    service_criticality: null,
  };
}

describe('Matches by CPE name (NVD)', () => {
  it('say in words that a match by CPE name is less exact, and say nothing more for an exact one', () => {
    expect(reasonText(reason())).toBe('apache/http_server 2.4.49, fixed in 2.4.50 (less exact: matched by CPE name)');
    expect(reasonText(reason({ result: 'to_check', version: null, fixed_version: null }))).toBe(
      'apache/http_server no version given (to check: the version cannot be compared) (less exact: matched by CPE name)',
    );
    expect(reasonText(reason({ exact: true, purl: 'pkg:maven/org.apache.logging.log4j/log4j-core', version: '2.14.1', fixed_version: '2.15.0' }))).toBe(
      'org.apache.logging.log4j/log4j-core 2.14.1, fixed in 2.15.0',
    );
    expect(exposedVersions(exposed([reason(), reason({ exact: true, purl: 'pkg:maven/a/b', version: '1.0', fixed_version: null })]))).toEqual([
      'http_server 2.4.49, fixed in 2.4.50 (less exact: matched by CPE name)',
      'b 1.0, no fixed version known',
    ]);
  });

  it('name the CPE product of a statement of NVD and its versions', () => {
    const statement = {
      feed: 'nvd',
      feed_label: 'NVD (NIST)',
      data_date: '2026-12-10T06:00:00Z',
      doc_key: 'CVE-2021-41773',
      ecosystem: null,
      namespace: '',
      name: null,
      distro: '',
      cpe_vendor: 'apache',
      cpe_product: 'http_server',
      status: 'affected' as const,
      ranges: [{ introduced: '2.4.49', fixed: null, last_affected: '2.4.49' }],
    };
    expect(statementPackage(statement)).toBe('apache http_server');
    expect(statementVersions(statement)).toBe('from 2.4.49, up to 2.4.49');
  });
});

class FakeVulnerabilities {
  queries: RankedQuery[] = [];
  page: Page = { total: 0, items_exposed: 0, limit: 50, offset: 0, reach_computed_at: null, feeds: [], items: [] };

  ranked(query: RankedQuery): Promise<Page> {
    this.queries.push(query);
    return Promise.resolve(this.page);
  }
  detail(code: string, filter: OrganizationFilter): Promise<VulnerabilityDetail> {
    return Promise.reject(new Error(`not used: ${code} ${JSON.stringify(filter)}`));
  }
  exposed(code: string, filter: OrganizationFilter, limit: number, offset: number): Promise<ExposedPage> {
    return Promise.resolve({ code: `${code}${filter.organization ?? ''}`, total: 0, limit, offset, items: [] });
  }
}

class Api extends FakeApi {
  organizationTree(): Promise<OrganizationNode[]> {
    return Promise.resolve([{ id: 'o-1', name: 'Retail', parent_id: null, depth: 0, active: true } as OrganizationNode]);
  }
}

describe('Vulnerabilities page, without less exact matches', () => {
  it('offers the filter and reads it from the address', async () => {
    const fake = new FakeVulnerabilities();
    TestBed.configureTestingModule({ providers: [...providers(new Api()), { provide: VulnerabilitiesApi, useValue: fake }] });
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/vulnerabilities?status=exact', Vulnerabilities);
    await settled(harness.fixture);
    await settled(harness.fixture);
    const el = harness.routeNativeElement as HTMLElement;
    expect(fake.queries.at(-1)).toEqual(expect.objectContaining({ status: 'exact' }));
    const option = [...el.querySelectorAll<HTMLOptionElement>('select option')].find((o) => o.value === 'exact');
    expect(option?.textContent?.trim()).toBe('Without less exact matches (CPE)');
    expect(option?.selected).toBe(true);
  });
});
