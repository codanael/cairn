import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Ci, LocationNode } from './api';
import { ApiError } from './api.service';
import { FakeApi, ci, providers, settled } from './testing';
import { treeKey, visibleRows } from './tree';

function place(id: string, name: string, cls: string, parent: string | null, depth: number, children = 0, items = 0): LocationNode {
  return { id, name, class: cls, lifecycle: 'active', parent_id: parent, depth, children, items };
}

const TREE: LocationNode[] = [
  place('s-1', 'Lyon', 'site', null, 0, 2),
  place('b-1', 'Building A', 'building', 's-1', 1, 1),
  place('r-1', 'Room 1', 'room', 'b-1', 2, 0, 3),
  place('d-1', 'DC North', 'datacenter', 's-1', 1, 0, 1),
  place('s-2', 'Annex', 'site', null, 0),
];

/** FakeApi with the location tree. */
class LocationApi extends FakeApi {
  tree: LocationNode[] | ApiError = TREE;
  constructor() {
    super();
    this.classList = [
      ...this.classList,
      { code: 'location', label: 'Location', parent: 'ci', is_abstract: true },
      { code: 'site', label: 'Site', parent: 'location', is_abstract: false },
      { code: 'building', label: 'Building', parent: 'location', is_abstract: false },
      { code: 'room', label: 'Room', parent: 'location', is_abstract: false },
    ];
  }
  locationTree(): Promise<LocationNode[]> {
    return this.tree instanceof ApiError ? Promise.reject(this.tree) : Promise.resolve(this.tree);
  }
}

async function open(api: FakeApi, url: string) {
  TestBed.configureTestingModule({ providers: providers(api) });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function key(el: Element, name: string): void {
  el.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true }));
}

function treeNames(el: HTMLElement): string[] {
  return Array.from(el.querySelectorAll('[role=treeitem] a')).map((a) => a.textContent?.trim() ?? '');
}

describe('tree helpers', () => {
  it('work for any node with an id, a parent, a depth and children', () => {
    const rows = visibleRows(TREE, new Set(['s-1']));
    expect(rows.map((r) => [r.node.name, r.level, r.position, r.siblings])).toEqual([
      ['Lyon', 1, 1, 2],
      ['Building A', 2, 1, 2],
      ['DC North', 2, 2, 2],
      ['Annex', 1, 2, 2],
    ]);
    expect(treeKey('ArrowRight', rows, rows[1])).toEqual({ expand: 'b-1', open: true });
    expect(treeKey('ArrowLeft', rows, rows[1])).toEqual({ focus: 's-1' });
    expect(treeKey('ArrowLeft', rows, rows[0])).toEqual({ expand: 's-1', open: false });
    expect(treeKey('End', rows, rows[0])).toEqual({ focus: 's-2' });
    expect(treeKey('Enter', rows, rows[2])).toEqual({ activate: 'd-1' });
    expect(treeKey('a', rows, rows[2])).toBeNull();
  });
});

describe('Locations page', () => {
  it('shows the places as a tree with their class and items, and moves with the keyboard', async () => {
    const { harness, el } = await open(new LocationApi(), '/locations');
    expect(el.querySelector('h1')?.textContent).toBe('Locations');
    expect(el.querySelector('[role=tree]')?.getAttribute('aria-label')).toBe('Locations');
    expect(treeNames(el)).toEqual(['Lyon', 'Building A', 'DC North', 'Annex']);
    const items = () => Array.from(el.querySelectorAll<HTMLElement>('[role=treeitem]'));
    expect(items()[2].textContent).toContain('Datacenter · 1 item'); // no label from the API: the code in words
    expect(items()[1].textContent).toContain('Building');
    expect(items()[0].getAttribute('aria-expanded')).toBe('true');

    key(items()[1], 'ArrowRight'); // opens Building A
    await settled(harness.fixture);
    expect(treeNames(el)).toEqual(['Lyon', 'Building A', 'Room 1', 'DC North', 'Annex']);
    expect(items()[2].textContent).toContain('Room · 3 items');
    expect(items()[2].getAttribute('aria-level')).toBe('3');
    key(items()[2], 'Enter');
    await settled(harness.fixture);
    expect(TestBed.inject(Router).url).toBe('/cis/r-1');
  });

  it('says when no place is recorded, and when the tree cannot be read', async () => {
    const api = new LocationApi();
    api.tree = [];
    let { el } = await open(api, '/locations');
    expect(el.textContent).toContain('No locations are recorded.');
    TestBed.resetTestingModule();
    const broken = new LocationApi();
    broken.tree = new ApiError(500, 'boom');
    ({ el } = await open(broken, '/locations'));
    expect(el.querySelector('[role=alert]')?.textContent).toContain('The locations');
  });

  it('has its own page title', async () => {
    const { el } = await open(new LocationApi(), '/locations');
    expect(el.ownerDocument.title).toBe('Locations · Cairn');
  });
});

describe('Location of an item', () => {
  it('shows the full location path, outermost first, as links', async () => {
    const api = new LocationApi();
    const server: Ci = {
      ...ci('c-1', 'srv-1', 'server'),
      location_path: [
        { id: 's-1', name: 'Lyon', class: 'site' },
        { id: 'b-1', name: 'Building A', class: 'building' },
        { id: 'r-1', name: 'Room 1', class: 'room' },
      ],
    };
    api.ci = server;
    const { el } = await open(api, '/cis/c-1');
    expect(el.querySelector('h1')?.textContent).toBe('srv-1');
    const path = el.querySelector('dd.location-path');
    expect(path?.textContent?.replace(/\s+/g, ' ').trim()).toBe('Lyon > Building A > Room 1');
    expect(Array.from(path?.querySelectorAll('a') ?? []).map((a) => a.getAttribute('href'))).toEqual(['/cis/s-1', '/cis/b-1', '/cis/r-1']);
    expect(el.textContent).toContain('Location');
  });

  it('shows no location for an item in no place', async () => {
    const api = new LocationApi();
    api.ci = ci('c-2', 'app', 'application');
    const { el } = await open(api, '/cis/c-2');
    expect(el.querySelector('h1')?.textContent).toBe('app');
    expect(el.querySelector('dd.location-path')).toBeNull();
  });
});
