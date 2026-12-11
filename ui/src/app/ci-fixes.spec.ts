import { TestBed } from '@angular/core/testing';
import { CiFixes, PackageFix } from './api';
import { CiFixesPanel, noPackageText, unlistedText, upgradeText } from './ci-fixes';
import { PatchesApi } from './patches-api';
import { FakeApi, providers, settled } from './testing';

// The texts of the "Fixes" section that the review of step 9 asked to make clear: no upgrade recommended although
// fixed versions are known, and open vulnerabilities that come only from packages listed without a version.

const LOG4J = 'pkg:maven/org.apache.logging.log4j/log4j-core';

function vuln(code: string, fixed: string | null) {
  return { code, severity: 'high' as const, cvss_score: 7.5, kev_added: null, to_check: false, fixed_version: fixed, fixed_by_upgrade: false };
}

function pkg(extra: Partial<PackageFix> = {}): PackageFix {
  return {
    purl: LOG4J,
    ecosystem: 'maven',
    namespace: 'org.apache.logging.log4j',
    name: 'log4j-core',
    distro: '',
    version: '2.14.1',
    upgrade_to: null,
    fixes: 0,
    no_fix: 0,
    to_check: 0,
    vulnerabilities: [vuln('CVE-1', '2.15.0'), vuln('CVE-2', '2.16.0')],
    ...extra,
  };
}

function fixes(extra: Partial<CiFixes> = {}): CiFixes {
  return { ci_id: '1', open: 0, packages_total: 0, packages: [], patches: [], feeds: [], ...extra };
}

describe('upgrade text when no upgrade is recommended', () => {
  it('says that fixed versions are known but each brings another vulnerability or is still affected', () => {
    const text = upgradeText(pkg());
    expect(text).toContain('No upgrade is recommended.');
    expect(text).toContain('A fixed version is known for all 2 vulnerabilities');
    expect(text).toContain('each fixed version brings another known vulnerability, or a feed still says that version is affected');
    expect(text).not.toContain('no single version');
    expect(text).not.toContain('No fixed version is known');
  });

  it('counts the vulnerabilities that have a fixed version when some have none', () => {
    const text = upgradeText(pkg({ no_fix: 1, vulnerabilities: [vuln('CVE-1', '2.15.0'), vuln('CVE-2', null)] }));
    expect(text).toContain('A fixed version is known for 1 of 2 vulnerabilities');
  });

  it('speaks of one vulnerability without "all"', () => {
    const text = upgradeText(pkg({ vulnerabilities: [vuln('CVE-1', '2.15.0')] }));
    expect(text).toContain('A fixed version is known for its vulnerability, but each fixed version brings');
    expect(text).not.toContain('all 1');
  });

  it('still says when no fixed version is known at all, and the recommended upgrade when there is one', () => {
    expect(upgradeText(pkg({ no_fix: 2 }))).toBe('No fixed version is known for its 2 vulnerabilities.');
    expect(upgradeText(pkg({ upgrade_to: '2.17.1', fixes: 2 }))).toBe('Upgrade to 2.17.1 fixes 2 vulnerabilities.');
  });
});

describe('text when no package version of the item has an open vulnerability', () => {
  it('says there is nothing only when nothing is open', () => {
    expect(noPackageText(fixes())).toBe('No package of this item has an open vulnerability.');
  });

  it('says the open vulnerabilities come from packages listed without a version', () => {
    const text = noPackageText(fixes({ open: 2 }));
    expect(text).not.toContain('No package of this item has an open vulnerability');
    expect(text).toContain('This item has 2 vulnerabilities open');
    expect(text).toContain('packages listed without a version');
    expect(text).toContain('no upgrade can be computed');
  });

  it('is null when the table has rows', () => {
    expect(noPackageText(fixes({ open: 2, packages_total: 1, packages: [pkg()] }))).toBeNull();
  });

  it('notes the open vulnerabilities that the table does not show, only when the table is whole', () => {
    expect(unlistedText(fixes({ open: 3, packages_total: 1, packages: [pkg()] }))).toBe(
      '1 other open vulnerability comes from packages listed without a version: no upgrade can be computed for them. See the Vulnerabilities section.',
    );
    expect(unlistedText(fixes({ open: 4, packages_total: 1, packages: [pkg()] }))).toContain('2 other open vulnerabilities come');
    expect(unlistedText(fixes({ open: 2, packages_total: 1, packages: [pkg()] }))).toBeNull();
    expect(unlistedText(fixes({ open: 9, packages_total: 2, packages: [pkg()] }))).toBeNull();
  });
});

describe('Fixes section', () => {
  async function render(data: CiFixes): Promise<HTMLElement> {
    TestBed.configureTestingModule({
      providers: [...providers(new FakeApi()), { provide: PatchesApi, useValue: { ciFixes: () => Promise.resolve(data) } }],
    });
    const fixture = TestBed.createComponent(CiFixesPanel);
    fixture.componentRef.setInput('ciId', '1');
    await settled(fixture);
    await new Promise((resolve) => setTimeout(resolve));
    await settled(fixture);
    return fixture.nativeElement as HTMLElement;
  }

  it('does not say "nothing open" when the only open vulnerabilities come from packages without a version', async () => {
    const el = await render(fixes({ open: 1 }));
    const none = el.querySelector('#fixes-none')?.textContent ?? '';
    expect(none).toContain('This item has 1 vulnerability open');
    expect(none).not.toContain('No package of this item has an open vulnerability');
  });

  it('shows why no upgrade is recommended, and the vulnerabilities the table leaves out', async () => {
    const el = await render(fixes({ open: 3, packages_total: 1, packages: [pkg()] }));
    expect(el.querySelector('#fixes tbody tr')?.textContent).toContain('each fixed version brings another known vulnerability');
    expect(el.querySelector('#fixes-unlisted')?.textContent).toContain('1 other open vulnerability comes from packages listed without a version');
  });
});
