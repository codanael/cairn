import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { CiRelationship } from './api';
import { rackView } from './rack-units';
import { FakeApi, ci, providers, settled } from './testing';

function inRack(id: string, name: string, attrs: Record<string, unknown> = {}): CiRelationship {
  return { id: `r-${id}`, rel_type: 'located_in', direction: 'incoming', label: 'houses', ci: { id, name, class: 'server' }, attrs, row_version: 1 };
}

const RELS: CiRelationship[] = [
  inRack('s-1', 'srv-1', { position_u: 2, height_units: 2 }),
  inRack('s-2', 'sw-1', { position_u: 5 }),
  inRack('p-1', 'pdu-a'),
  { id: 'r-x', rel_type: 'located_in', direction: 'outgoing', label: 'is located in', ci: { id: 'room', name: 'room', class: 'room' }, attrs: {}, row_version: 1 },
];

describe('units of a rack', () => {
  it('lists the units from the top, an item on its top unit with the units it takes', () => {
    const v = rackView(6, RELS);
    expect(v.rows.map((r) => [r.unit, r.item?.name ?? null, r.span])).toEqual([
      [6, null, 0],
      [5, 'sw-1', 1],
      [4, null, 0],
      [3, 'srv-1', 2],
      [2, 'srv-1', 0],
      [1, null, 0],
    ]);
    expect(v.used).toBe(3);
    expect(v.unplaced.map((i) => i.name)).toEqual(['pdu-a']);
  });

  it('cuts an item at the top of the rack', () => {
    const v = rackView(3, [inRack('s-1', 'big', { position_u: 2, height_units: 4 })]);
    expect(v.rows.map((r) => [r.unit, r.item?.name ?? null, r.span])).toEqual([
      [3, 'big', 2],
      [2, 'big', 0],
      [1, null, 0],
    ]);
  });
});

describe('Units on the page of a rack', () => {
  async function open(api: FakeApi, url: string) {
    TestBed.configureTestingModule({ providers: providers(api) });
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl(url);
    await settled(harness.fixture);
    return harness.routeNativeElement as HTMLElement;
  }

  it('shows each unit with the item that takes it, and the items with no position', async () => {
    const api = new FakeApi();
    api.ci = ci('k-1', 'rack-1', 'rack', { height_u: 6 });
    api.rels = RELS;
    const el = await open(api, '/cis/k-1');
    expect(el.querySelector('#rack-usage')?.textContent).toBe('3 of 6 units taken');
    const rows = Array.from(el.querySelectorAll('#rack-units tbody tr'));
    expect(rows.map((r) => r.querySelector('th')?.textContent?.trim())).toEqual(['6', '5', '4', '3', '2', '1']);
    const srv = rows[2 + 1].querySelector('td');
    expect(srv?.getAttribute('rowspan')).toBe('2');
    expect(srv?.querySelector('a')?.getAttribute('href')).toBe('/cis/s-1');
    expect(rows[4].querySelector('td')).toBeNull(); // covered by the server above
    expect(el.querySelector('#rack-unplaced')?.textContent).toContain('pdu-a');
  });

  it('is shown on a subclass of rack too (class tree of the metamodel)', async () => {
    const api = new FakeApi();
    api.classList = [
      ...api.classList,
      { code: 'location', label: 'Location', parent: 'ci', is_abstract: true },
      { code: 'rack', label: 'Rack', parent: 'location', is_abstract: false },
      { code: 'open_frame_rack', label: 'Open frame rack', parent: 'rack', is_abstract: false },
    ];
    api.ci = ci('k-1', 'rack-1', 'open_frame_rack', { height_u: 6 });
    api.rels = RELS;
    const el = await open(api, '/cis/k-1');
    expect(el.querySelector('#rack-usage')?.textContent).toBe('3 of 6 units taken');
  });

  it('says when the height is not recorded, and is not shown on other items', async () => {
    const api = new FakeApi();
    api.ci = ci('k-1', 'rack-1', 'rack');
    let el = await open(api, '/cis/k-1');
    expect(el.textContent).toContain('The height of the rack is not recorded.');
    TestBed.resetTestingModule();
    el = await open(new FakeApi(), '/cis/1');
    expect(el.querySelector('#rack-units')).toBeNull();
  });
});
