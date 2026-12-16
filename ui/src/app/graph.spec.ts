import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Graph, GraphNode } from './api';
import { ApiError } from './api.service';
import { CiDetail } from './ci-detail';
import { CiGraph, PAN_STEP, mergeGraph, shortName } from './ci-graph';
import { hiddenText, sortRows, throughText, WalkRow } from './ci-impact';
import { GAP_X, NODE_HEIGHT, NODE_WIDTH, PADDING, edgePath, layoutGraph } from './graph-layout';
import { FakeApi, ci, providers, settled } from './testing';

const node = (key: string, depth: number, extra: Partial<GraphNode> = {}): GraphNode => ({
  key,
  id: key,
  name: `name-${key}`,
  class: 'server',
  hidden: false,
  impact_depth: depth,
  dependency_depth: null,
  ...extra,
});

const graph = (root: string, nodes: GraphNode[], edges: [string, string][], extra: Partial<Graph> = {}): Graph => ({
  ci_id: root,
  direction: 'impact',
  max_depth: 3,
  max_nodes: 150,
  total: nodes.length - 1,
  hidden: nodes.filter((n) => n.hidden).length,
  truncated: false,
  nodes,
  edges: edges.map(([from, to]) => ({ from, to, rel_type: 'runs_on' })),
  ...extra,
});

describe('graph layout', () => {
  it('puts one column per layer, left to right, and centres each column on the tallest', () => {
    const layout = layoutGraph(
      [
        { key: 'r', layer: 0 },
        { key: 'a', layer: 1 },
        { key: 'b', layer: 1 },
        { key: 'c', layer: 1 },
        { key: 'd', layer: 2 },
      ],
      [],
    );
    const at = (k: string) => layout.nodes.get(k)!;
    expect([at('r').x, at('a').x, at('d').x]).toEqual([PADDING, PADDING + NODE_WIDTH + GAP_X, PADDING + 2 * (NODE_WIDTH + GAP_X)]);
    expect([at('a').order, at('b').order, at('c').order]).toEqual([0, 1, 2]);
    expect(at('r').y).toBe(at('b').y); // centred
    expect(layout.width).toBe(2 * PADDING + 3 * NODE_WIDTH + 2 * GAP_X);
    expect(layout.height).toBe(2 * PADDING + 3 * NODE_HEIGHT + 2 * 12);
  });

  it('orders a column by the mean position of its neighbours, so linked nodes stay close', () => {
    // a1 is linked to b2, a2 to b1: the second column is swapped to remove the crossing.
    const layout = layoutGraph(
      [
        { key: 'a1', layer: 0 },
        { key: 'a2', layer: 0 },
        { key: 'b1', layer: 1 },
        { key: 'b2', layer: 1 },
      ],
      [
        { from: 'a1', to: 'b2' },
        { from: 'a2', to: 'b1' },
      ],
    );
    const order = (k: string) => layout.nodes.get(k)!.order;
    expect(order('a1') < order('a2')).toBe(order('b2') < order('b1'));
  });

  it('is deterministic: the same input gives the same positions, also with negative and sparse layers', () => {
    const nodes = Array.from({ length: 30 }, (_, i) => ({ key: `n${i}`, layer: (i % 5) * 2 - 4 }));
    const edges = nodes.slice(1).map((n, i) => ({ from: nodes[(i * 7) % 30].key, to: n.key }));
    const first = layoutGraph(nodes, edges);
    const second = layoutGraph(nodes.map((n) => ({ ...n })), edges.map((e) => ({ ...e })));
    expect([...second.nodes.entries()]).toEqual([...first.nodes.entries()]);
    expect(new Set([...first.nodes.values()].map((n) => n.x)).size).toBe(5);
    // Every node has its own place.
    const places = new Set([...first.nodes.values()].map((n) => `${n.x},${n.y}`));
    expect(places.size).toBe(30);
  });

  it('ignores edges to unknown nodes and gives an empty layout for no node', () => {
    expect(layoutGraph([], []).nodes.size).toBe(0);
    const layout = layoutGraph([{ key: 'a', layer: 0 }], [{ from: 'a', to: 'zz' }]);
    expect(layout.nodes.get('a')!.order).toBe(0);
  });

  it('draws an edge between columns from its first node to its second, between their facing sides', () => {
    const layout = layoutGraph(
      [
        { key: 'a', layer: 0 },
        { key: 'b', layer: 1 },
      ],
      [],
    );
    const right = PADDING + NODE_WIDTH + GAP_X;
    const forward = edgePath(layout.nodes.get('a')!, layout.nodes.get('b')!);
    expect(forward.startsWith(`M ${PADDING + NODE_WIDTH} `)).toBe(true);
    expect(forward.endsWith(`, ${right} ${PADDING + NODE_HEIGHT / 2}`)).toBe(true);
    // backwards (the dependencies: impact flows towards the item on the left): the arrow ends at the left node
    const back = edgePath(layout.nodes.get('b')!, layout.nodes.get('a')!);
    expect(back.startsWith(`M ${right} `)).toBe(true);
    expect(back.endsWith(`, ${PADDING + NODE_WIDTH} ${PADDING + NODE_HEIGHT / 2}`)).toBe(true);
  });
});

describe('graph merge and names', () => {
  it('adds the nodes around an item in the columns after it, and keeps hidden keys apart', () => {
    const first = mergeGraph(new Map(), [], graph('r', [node('r', 0), node('a', 1), node('hidden-1', 1, { id: null, name: null, class: null, hidden: true })], [['r', 'a'], ['r', 'hidden-1']]), 'impact', null);
    expect([...first.nodes.keys()]).toEqual(['r', 'a', 'hidden-1']);
    const base = first.nodes.get('a')!;
    const more = mergeGraph(
      first.nodes,
      first.edges,
      graph('a', [node('a', 0), node('b', 1), node('r', 1), node('hidden-1', 2, { id: null, name: null, class: null, hidden: true })], [['a', 'b'], ['b', 'hidden-1']]),
      'impact',
      base,
    );
    expect(more.nodes.get('b')!.layer).toBe(2);
    expect(more.nodes.get('r')!.layer).toBe(0); // already drawn: keeps its column
    expect(more.nodes.get('a/hidden-1')!.layer).toBe(3);
    expect(more.nodes.has('hidden-1')).toBe(true);
    expect(more.edges.map((e) => `${e.from}>${e.to}`)).toEqual(['r>a', 'r>hidden-1', 'a>b', 'b>a/hidden-1']);
  });

  it('uses the dependency depth for the dependencies', () => {
    const merged = mergeGraph(new Map(), [], graph('r', [node('r', 0, { dependency_depth: 0 }), node('a', 4, { impact_depth: null, dependency_depth: 2 })], []), 'dependencies', null);
    expect(merged.nodes.get('a')!.layer).toBe(2);
  });

  it('cuts long names', () => {
    expect(shortName('short')).toBe('short');
    expect(shortName('a'.repeat(30))).toHaveLength(24);
  });
});

describe('impact list', () => {
  const rows: WalkRow[] = [
    { id: '3', name: 'zulu', class: 'server', depth: 1, path: ['r', '3'] },
    { id: '1', name: 'alpha', class: 'server', depth: 2, path: ['r', null, '1'] },
    { id: '2', name: 'bravo', class: 'server', depth: 1, path: ['r', '2'] },
  ];

  it('sorts by depth then name, by name, and in reverse', () => {
    expect(sortRows(rows, 'depth', false).map((r) => r.name)).toEqual(['bravo', 'zulu', 'alpha']);
    expect(sortRows(rows, 'depth', true).map((r) => r.name)).toEqual(['alpha', 'zulu', 'bravo']);
    expect(sortRows(rows, 'name', false).map((r) => r.name)).toEqual(['alpha', 'bravo', 'zulu']);
  });

  it('names the items in between, never one of another organization', () => {
    const names = new Map([['r', 'root'], ['2', 'bravo']]);
    expect(throughText(rows[0], names)).toBe('—');
    expect(throughText({ ...rows[1], path: ['r', '2', null, '1'] }, names)).toBe('bravo → item of another organization');
    expect(hiddenText(1)).toBe('1 hidden item of another organization');
    expect(hiddenText(4)).toBe('4 hidden items of other organizations');
  });
});

async function openDetail(api: FakeApi, url: string) {
  TestBed.configureTestingModule({ providers: providers(api) });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url, CiDetail);
  await settled(harness.fixture);
  await settled(harness.fixture);
  return { el: harness.routeNativeElement as HTMLElement, harness };
}

describe('impact and dependencies on the item page', () => {
  // Changed for UX plan U13: the impact list shows at once (the two questions), the graph only on demand.
  it('opens on the impact list, and draws no graph until asked', async () => {
    const api = new FakeApi();
    const { el } = await openDetail(api, '/cis/1');
    expect(el.querySelector('h2:not([id])')).toBeTruthy();
    const views = Array.from(el.querySelectorAll('nav.views a')).map((a) => a.textContent?.trim());
    expect(views).toEqual(['What breaks if this stops?', 'What does this need?']);
    expect(el.querySelector('nav.views a[aria-current]')?.textContent?.trim()).toBe('What breaks if this stops?');
    expect(api.graphCalls).toEqual([]);
    expect(el.querySelector('#impact svg')).toBeNull();
    expect(el.querySelector('#impact-graph')?.textContent?.trim()).toBe('Show the graph');
  });

  it('shows the impact as a sortable list, the hidden count, and the graph with links and hidden items', async () => {
    const api = new FakeApi();
    api.ci = ci('1', 'demo-esx-01', 'server');
    api.impactAnswer = {
      ci_id: '1',
      max_depth: 10,
      hidden: 2,
      impacted: [
        { id: '2', name: 'vm-b', class: 'virtual_machine', depth: 1, severity: 'down', path: ['1', '2'], via: ['runs_on'] },
        { id: '3', name: 'app-a', class: 'application', depth: 2, severity: 'degraded', path: ['1', null, '3'], via: ['runs_on', 'contains'] },
        // Changed in the review of U13: a second row of the class of vm-b, deeper and first by name, to see the sort.
        { id: '4', name: 'vm-a', class: 'virtual_machine', depth: 2, severity: 'down', path: ['1', '2', '4'], via: ['runs_on', 'runs_on'] },
      ],
    };
    api.graphs.set(
      '1',
      graph('1', [node('1', 0, { name: 'demo-esx-01' }), node('2', 1, { name: 'vm-b' }), node('hidden-1', 1, { id: null, name: null, class: null, hidden: true })], [['1', '2'], ['1', 'hidden-1']], { truncated: true, total: 40 }),
    );
    const { el, harness } = await openDetail(api, '/cis/1?view=impact');
    // Changed for UX plan U13: the question words, and the graph behind "Show the graph".
    expect(el.querySelector('nav.views a[aria-current]')?.textContent?.trim()).toBe('What breaks if this stops?');
    expect(el.textContent).toContain('2 hidden items of other organizations');
    // Changed for UX plan U13 and its review: one table by class, so the order shows inside the table of the
    // virtual machines (vm-b at depth 1, vm-a at depth 2), first by depth.
    const tables = () => Array.from(el.querySelectorAll('table.walk'));
    const names = (table: Element) => Array.from(table.querySelectorAll('tbody th')).map((t) => t.textContent?.trim());
    expect(tables().map(names)).toEqual([['vm-b', 'vm-a'], ['app-a']]);
    expect(el.querySelector('table.walk tbody tr')?.textContent).toContain('Down');
    expect(tables()[1].querySelector('tbody tr')?.textContent).toContain('item of another organization');
    const sortName = () => tables()[0].querySelector('button.sort') as HTMLButtonElement;
    expect(sortName().textContent).toBe('Name');
    sortName().click();
    await settled(harness.fixture);
    expect(names(tables()[0])).toEqual(['vm-a', 'vm-b']);
    expect(sortName().closest('th')?.getAttribute('aria-sort')).toBe('ascending');
    sortName().click();
    await settled(harness.fixture);
    expect(names(tables()[0])).toEqual(['vm-b', 'vm-a']);
    expect(sortName().closest('th')?.getAttribute('aria-sort')).toBe('descending');
    expect(api.graphCalls).toEqual([]);
    (el.querySelector('#impact-graph') as HTMLButtonElement).click();
    await settled(harness.fixture);
    await settled(harness.fixture);
    expect(api.graphCalls[0]).toEqual(['1', 'impact', 3, 150]);

    const svg = el.querySelector('svg.graph-canvas') as SVGSVGElement;
    expect(svg.getAttribute('aria-label')).toBe('Impact of demo-esx-01, as a graph');
    const links = Array.from(svg.querySelectorAll('a'));
    expect(links.map((a) => a.getAttribute('aria-label'))).toEqual(['vm-b']);
    expect(links[0].getAttribute('href')).toBe('/cis/2');
    const hidden = svg.querySelector('g.node.hidden');
    expect(hidden?.textContent).toContain('Other organization');
    expect(hidden?.querySelector('a')).toBeNull();
    expect(svg.querySelectorAll('path.edge')).toHaveLength(2);
    expect(el.textContent).toContain('The nearest 2 of 40 items are drawn.');
  });

  it('opens an item of the graph on click, and shows more around an item', async () => {
    const api = new FakeApi();
    api.graphs.set('1', graph('1', [node('1', 0), node('2', 1)], [['1', '2']]));
    api.graphs.set('2', graph('2', [node('2', 0), node('5', 1)], [['2', '5']]));
    const { el, harness } = await openDetail(api, '/cis/1?view=impact');
    // Changed for UX plan U13: the graph is drawn on demand.
    (el.querySelector('#impact-graph') as HTMLButtonElement).click();
    await settled(harness.fixture);
    await settled(harness.fixture);
    const svg = () => el.querySelector('svg.graph-canvas') as SVGSVGElement;
    const more = svg().querySelector('g.expand') as SVGGElement;
    expect(more.getAttribute('aria-label')).toBe('Show more around name-2');
    more.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await settled(harness.fixture);
    expect(api.graphCalls.at(-1)).toEqual(['2', 'impact', 2, 60]);
    expect(Array.from(svg().querySelectorAll('a')).map((a) => a.getAttribute('aria-label'))).toEqual(['name-2', 'name-5']);
    expect(svg().querySelectorAll('g.expand')).toHaveLength(1); // only name-5 can still grow

    const router = TestBed.inject(Router);
    const link = svg().querySelector('a') as Element;
    link.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    await settled(harness.fixture);
    expect(router.url).toBe('/cis/2');
  });

  it('shows the dependencies', async () => {
    const api = new FakeApi();
    api.dependencyAnswer = {
      ci_id: '1',
      max_depth: 10,
      dependencies: [{ id: '9', name: 'db-1', class: 'database_instance', depth: 1, path: ['1', '9'], via: ['depends_on'] }],
    };
    const { el, harness } = await openDetail(api, '/cis/1?view=dependencies');
    // Changed for UX plan U13: the question words, and the graph behind "Show the graph".
    expect(el.querySelector('nav.views a[aria-current]')?.textContent?.trim()).toBe('What does this need?');
    expect(el.querySelector('table.walk tbody th a')?.getAttribute('href')).toBe('/cis/9');
    expect(el.querySelector('table.walk thead')?.textContent).not.toContain('Effect');
    (el.querySelector('#impact-graph') as HTMLButtonElement).click();
    await settled(harness.fixture);
    await settled(harness.fixture);
    expect(api.graphCalls[0]).toEqual(['1', 'dependencies', 3, 150]);
    expect(el.textContent).toContain('This item depends on no other item.');
  });

  it('shows an error when the dependencies cannot be loaded', async () => {
    const failing = new FakeApi();
    failing.dependencyAnswer = new ApiError(500, 'boom');
    const { el: el2 } = await openDetail(failing, '/cis/1?view=dependencies');
    expect(el2.querySelector('[role=alert]')?.textContent).toContain('The dependencies could not be loaded');
  });

  it('prints the page with the browser', async () => {
    const api = new FakeApi();
    const { el } = await openDetail(api, '/cis/1');
    const print = vi.spyOn(window, 'print').mockImplementation(() => undefined);
    (el.querySelector('#print-ci') as HTMLButtonElement).click();
    // Print waits until the page is complete (every section with its data).
    await vi.waitFor(() => expect(print).toHaveBeenCalledOnce());
    print.mockRestore();
  });
});

describe('graph component alone', () => {
  it('shows an error when the graph cannot be loaded', async () => {
    const api = new FakeApi();
    api.graphs.set('1', new ApiError(500, 'boom'));
    TestBed.configureTestingModule({ providers: providers(api) });
    const fixture = TestBed.createComponent(CiGraph);
    fixture.componentRef.setInput('ciId', '1');
    fixture.componentRef.setInput('direction', 'impact');
    await settled(fixture);
    expect((fixture.nativeElement as HTMLElement).querySelector('[role=alert]')?.textContent).toContain('The graph could not be loaded');
  });

  async function drawn(api: FakeApi) {
    TestBed.configureTestingModule({ providers: providers(api) });
    const fixture = TestBed.createComponent(CiGraph);
    fixture.componentRef.setInput('ciId', '1');
    fixture.componentRef.setInput('rootName', 'root');
    fixture.componentRef.setInput('direction', 'impact');
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    const svg = () => el.querySelector('svg.graph-canvas') as SVGSVGElement;
    const move = () => {
      const m = /translate\((-?[\d.]+),(-?[\d.]+)\)/.exec(svg().querySelector('g.viewport')!.getAttribute('transform')!)!;
      return [Number(m[1]), Number(m[2])];
    };
    return { fixture, el, svg, move };
  }

  it('draws each edge with an arrowhead at the item that depends on the other', async () => {
    const api = new FakeApi();
    api.graphs.set('1', graph('1', [node('1', 0), node('2', 1)], [['1', '2']]));
    const { svg } = await drawn(api);
    const marker = svg().querySelector('defs marker')!;
    expect(marker.id).toMatch(/^graph-arrow-\d+$/);
    const edge = svg().querySelector('path.edge')!;
    expect(edge.getAttribute('marker-end')).toBe(`url(#${marker.id})`);
    // from the right side of the item to the left side of the one that depends on it
    expect(edge.getAttribute('d')!.endsWith(`, ${PADDING + NODE_WIDTH + GAP_X} ${PADDING + NODE_HEIGHT / 2}`)).toBe(true);
  });

  it('moves the drawing with the arrow keys, and brings an item reached with Tab into view', async () => {
    const api = new FakeApi();
    api.graphs.set('1', graph('1', [node('1', 0), node('2', 1)], [['1', '2']]));
    const { fixture, svg, move } = await drawn(api);
    expect(svg().getAttribute('tabindex')).toBe('0');
    const key = (k: string) => {
      const event = new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true });
      svg().dispatchEvent(event);
      return event;
    };
    expect(key('ArrowRight').defaultPrevented).toBe(true);
    for (let i = 0; i < 9; i++) {
      key('ArrowRight');
    }
    key('ArrowDown');
    key('Tab');
    await settled(fixture);
    expect(move()).toEqual([-10 * PAN_STEP, -PAN_STEP]);
    // name-2 is now left of the part shown: the focus brings it back, with a small margin
    const link = svg().querySelector('a') as Element;
    link.dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
    await settled(fixture);
    const [tx, ty] = move();
    const x = tx + PADDING + NODE_WIDTH + GAP_X;
    expect(x).toBeGreaterThanOrEqual(0);
    expect(ty + PADDING).toBeGreaterThanOrEqual(0);
    expect(tx).toBeGreaterThan(-10 * PAN_STEP);
    // an item already in view does not move the drawing
    link.dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
    await settled(fixture);
    expect(move()).toEqual([tx, ty]);
  });

  it('says how many items of how many are drawn only for the first answer', async () => {
    const api = new FakeApi();
    api.graphs.set('1', graph('1', [node('1', 0), node('2', 1)], [['1', '2']], { truncated: true, total: 30 }));
    api.graphs.set('2', graph('2', [node('2', 0), node('5', 1), node('6', 1)], [['2', '5'], ['2', '6']]));
    const { fixture, el, svg } = await drawn(api);
    expect(el.textContent).toContain('The nearest 1 of 30 items are drawn.');
    svg().querySelector('g.expand')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await settled(fixture);
    expect(svg().querySelectorAll('a')).toHaveLength(3);
    expect(el.textContent).not.toContain('The nearest');
  });
});
