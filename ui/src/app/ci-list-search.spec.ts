import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { CiList } from './ci-list';
import { FakeApi, providers, settled } from './testing';

async function open(api: FakeApi, url = '/') {
  TestBed.configureTestingModule({ providers: providers(api) });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url, CiList);
  await settled(harness.fixture);
  return harness;
}

function choice(el: HTMLElement): HTMLSelectElement {
  return el.querySelector('#ci-list-in') as HTMLSelectElement;
}

describe('CI list: search in the name or everywhere', () => {
  it('searches the name by default, as before', async () => {
    const api = new FakeApi();
    const el = (await open(api, '/?q=bill')).routeNativeElement as HTMLElement;
    expect(choice(el).value).toBe('name');
    expect(el.querySelector('label[for=ci-list-in]')?.textContent?.trim()).toBe('Search in');
    expect(api.lastQuery).toEqual({ q: 'bill', limit: 50, offset: 0 });
    expect((api.lastQuery as Record<string, unknown>)['everywhere']).toBeUndefined();
  });

  it('with "Everywhere", asks the API to find the words in the attributes and the identifiers too', async () => {
    const api = new FakeApi();
    const el = (await open(api, '/?q=bill%2010.1.&in=everywhere')).routeNativeElement as HTMLElement;
    expect(choice(el).value).toBe('everywhere');
    expect(api.lastQuery).toEqual({ q: 'bill 10.1.', everywhere: true, limit: 50, offset: 0 });
    const input = el.querySelector('input[type=search]') as HTMLInputElement;
    expect(input.closest('label')?.textContent).toContain('Name, attributes or identifiers');
    expect(input.placeholder).toContain('serial number');
  });

  it('keeps the choice in the address and goes back to the first page when it changes', async () => {
    const api = new FakeApi();
    const harness = await open(api, '/?q=sn-0001&offset=50');
    const select = choice(harness.routeNativeElement as HTMLElement);
    select.value = 'everywhere';
    select.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    expect(api.lastQuery).toEqual({ q: 'sn-0001', everywhere: true, limit: 50, offset: 0 });
    select.value = 'name';
    select.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    expect(api.lastQuery).toEqual({ q: 'sn-0001', limit: 50, offset: 0 });
  });

  it('says so, without asking the API, when a search everywhere has more than 5 words', async () => {
    const api = new FakeApi();
    const el = (await open(api, '/?q=a%20b%20c%20d%20e%20f&in=everywhere')).routeNativeElement as HTMLElement;
    expect(api.lastQuery).toBeUndefined();
    expect(el.querySelector('[role=alert]')?.textContent).toContain('5 words at most');
  });

  it('without words, "Everywhere" changes nothing', async () => {
    const api = new FakeApi();
    await open(api, '/?in=everywhere');
    expect(api.lastQuery).toEqual({ limit: 50, offset: 0 });
  });
});
