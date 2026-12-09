import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { SubnetAddresses } from './api';
import { ApiError } from './api.service';
import { classUnder } from './ci-detail';
import { SubnetAddressList, usageText } from './subnet-addresses';
import { FakeApi, ci, providers, settled } from './testing';

const ADDRESSES: SubnetAddresses = {
  ci_id: 'n-1',
  network: '10.1.2.0/28',
  size: 16,
  used: 2,
  addresses: [
    { id: 'ip-1', name: '10.1.2.1', lifecycle: 'active', address: '10.1.2.1', dns_name: null, allocation: 'Static', assigned_to: null },
    {
      id: 'ip-2',
      name: 'web01-ip',
      lifecycle: 'planned',
      address: '10.1.2.9',
      dns_name: 'web01.example.local',
      allocation: null,
      assigned_to: { id: 's-1', name: 'web01', class: 'server' },
    },
  ],
};

/** FakeApi with the addresses of a subnet; counts the reads. */
class SubnetApi extends FakeApi {
  found: SubnetAddresses | ApiError = ADDRESSES;
  reads = 0;
  subnetAddresses(): Promise<SubnetAddresses> {
    this.reads++;
    return this.found instanceof ApiError ? Promise.reject(this.found) : Promise.resolve(this.found);
  }
}

async function open(api: FakeApi, url: string) {
  TestBed.configureTestingModule({ providers: providers(api) });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url);
  await settled(harness.fixture);
  return harness.routeNativeElement as HTMLElement;
}

describe('usage of a subnet', () => {
  it('says how many addresses are recorded, out of the size when it is known', () => {
    expect(usageText(ADDRESSES)).toBe('2 of 16 addresses recorded');
    expect(usageText({ ...ADDRESSES, size: null, used: 1 })).toBe('1 address recorded');
    expect(usageText({ ...ADDRESSES, size: null, used: 0 })).toBe('0 addresses recorded');
  });
});

describe('Addresses on the page of a subnet', () => {
  it('lists the addresses by address with the item each one is assigned to', async () => {
    const api = new SubnetApi();
    api.ci = ci('n-1', 'lan', 'subnet', { network: '10.1.2.0/28' });
    const el = await open(api, '/cis/n-1');
    expect(el.querySelector('#subnet-usage')?.textContent).toBe('2 of 16 addresses recorded');
    const rows = Array.from(el.querySelectorAll('#subnet-addresses tbody tr'));
    expect(rows.map((r) => r.querySelector('th')?.textContent?.trim())).toEqual(['10.1.2.1', '10.1.2.9']);
    expect(rows[1].querySelector('th a')?.getAttribute('href')).toBe('/cis/ip-2');
    const cells = Array.from(rows[1].querySelectorAll('td')).map((td) => td.textContent?.trim());
    expect(cells).toEqual(['web01-ip', 'web01.example.local', 'web01', '—', 'Planned']);
    expect(rows[1].querySelector('td a')?.getAttribute('href')).toBe('/cis/s-1');
    expect(Array.from(rows[0].querySelectorAll('td')).map((td) => td.textContent?.trim())[3]).toBe('Static');
  });

  it('is not shown on other items', async () => {
    const api = new SubnetApi();
    const el = await open(api, '/cis/1');
    expect(el.querySelector('#subnet-usage')).toBeNull();
    expect(api.reads).toBe(0);
  });

  it('says when the addresses cannot be read', async () => {
    const api = new SubnetApi();
    api.ci = ci('n-1', 'lan', 'subnet', { network: '10.1.2.0/28' });
    api.found = new ApiError(500, 'boom', null);
    const el = await open(api, '/cis/n-1');
    expect(el.querySelector('[role=alert]')?.textContent).toContain('The addresses');
    expect(el.textContent).not.toContain('boom');
  });
});

describe('classUnder', () => {
  const parents = new Map<string, string | null>([
    ['ci', null],
    ['subnet', 'ci'],
    ['dmz_subnet', 'subnet'],
    ['server', 'ci'],
  ]);

  it('follows the parents of the class tree', () => {
    expect(classUnder(parents, 'subnet', 'subnet')).toBe(true);
    expect(classUnder(parents, 'dmz_subnet', 'subnet')).toBe(true);
    expect(classUnder(parents, 'server', 'subnet')).toBe(false);
    expect(classUnder(parents, 'unknown', 'subnet')).toBe(false);
    expect(classUnder(new Map(), 'subnet', 'subnet')).toBe(true);
  });

  it('stops on a loop', () => {
    const loop = new Map<string, string | null>([
      ['a', 'b'],
      ['b', 'a'],
    ]);
    expect(classUnder(loop, 'a', 'c')).toBe(false);
  });
});

describe('Addresses of a subclass of subnet', () => {
  it('are shown on its page too', async () => {
    const api = new SubnetApi();
    api.classList = [...api.classList, { code: 'subnet', label: 'Subnet', parent: 'ci', is_abstract: false }, { code: 'dmz_subnet', label: 'DMZ subnet', parent: 'subnet', is_abstract: false }];
    api.ci = ci('n-1', 'dmz', 'dmz_subnet', { network: '10.1.2.0/28' });
    const el = await open(api, '/cis/n-1');
    expect(el.querySelector('#subnet-usage')?.textContent).toBe('2 of 16 addresses recorded');
  });
});

describe('Addresses when the subnet changes', () => {
  it('clears the table of the old subnet while the new one loads', async () => {
    let release: (a: SubnetAddresses) => void = () => undefined;
    class SlowApi extends SubnetApi {
      slow = false;
      override subnetAddresses(): Promise<SubnetAddresses> {
        return this.slow ? new Promise((resolve) => (release = resolve)) : super.subnetAddresses();
      }
    }
    const api = new SlowApi();
    TestBed.configureTestingModule({ providers: providers(api) });
    const fixture = TestBed.createComponent(SubnetAddressList);
    fixture.componentRef.setInput('ciId', 'n-1');
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelectorAll('#subnet-addresses tbody tr').length).toBe(2);

    api.slow = true;
    fixture.componentRef.setInput('ciId', 'n-2');
    fixture.detectChanges();
    await fixture.whenStable().catch(() => undefined);
    fixture.detectChanges();
    expect(el.querySelector('#subnet-addresses')).toBeNull();
    expect(el.querySelector('[role=status]')?.textContent).toContain('Loading');

    release({ ...ADDRESSES, ci_id: 'n-2', network: '10.9.0.0/28', used: 0, addresses: [] });
    await settled(fixture);
    expect(el.querySelector('#subnet-usage')?.textContent).toBe('0 of 16 addresses recorded');
  });

  it('keeps the table while the same subnet is read again', async () => {
    const api = new SubnetApi();
    TestBed.configureTestingModule({ providers: providers(api) });
    const fixture = TestBed.createComponent(SubnetAddressList);
    fixture.componentRef.setInput('ciId', 'n-1');
    await settled(fixture);
    fixture.componentRef.setInput('rels', []);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelectorAll('#subnet-addresses tbody tr').length).toBe(2);
    await settled(fixture);
    expect(api.reads).toBe(2);
  });
});
