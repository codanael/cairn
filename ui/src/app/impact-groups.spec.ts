import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ApiError } from './api.service';
import { CiImpact } from './ci-impact';
import { CiImpactLine } from './ci-impact-line';
import { CSV_BOM, WalkRow, countsText, csvCell, groupRows, impactSentenceOfCounts, ownersCsv, ownersFileName, ownersText } from './impact-groups';
import { FakeApi, providers, settled } from './testing';

const row = (id: string, cls: string, depth: number, extra: Partial<WalkRow> = {}): WalkRow => ({
  id,
  name: `item-${id}`,
  class: cls,
  depth,
  path: ['root', id],
  severity: 'down',
  ...extra,
});

const services = (code: string) => code === 'business_service' || code === 'payment_service';

describe('impact by class (UX plan U13)', () => {
  it('puts the business services and their subclasses first, then the class with the nearest item', () => {
    const rows = [row('1', 'virtual_machine', 1), row('2', 'application', 3), row('3', 'business_service', 4), row('4', 'payment_service', 5), row('5', 'database_instance', 2)];
    const groups = groupRows(rows, (c) => c, services);
    expect(groups.map((g) => g.code)).toEqual(['business_service', 'payment_service', 'virtual_machine', 'database_instance', 'application']);
    expect(groups[0].service).toBe(true);
    expect(groups[2].service).toBe(false);
  });

  it('keeps the order of the rows inside a group', () => {
    const groups = groupRows([row('b', 'server', 2), row('a', 'server', 1)], (c) => c, services);
    expect(groups[0].rows.map((r) => r.id)).toEqual(['b', 'a']);
  });

  it('says the numbers in words, with the hidden items counted', () => {
    const rows = [row('1', 'business_service', 3), row('2', 'business_service', 4), row('3', 'server', 1), row('4', 'server', 1), row('5', 'application', 2)];
    expect(countsText(rows, 0, services)).toBe('2 business services, 5 items in all');
    expect(countsText([row('1', 'server', 1)], 0, services)).toBe('no business service, 1 item in all');
    expect(countsText([row('1', 'business_service', 1)], 1, services)).toBe('1 business service, 1 item in all, and 1 hidden item of another organization');
    expect(countsText([], 0, services)).toBeNull();
    expect(impactSentenceOfCounts({ business_service: 2, server: 2, application: 1 }, 0, services)).toBe('If this item stops: 2 business services, 5 items in all.');
    expect(impactSentenceOfCounts({}, 0, services)).toBe('If this item stops: no other item is impacted.');
    // Changed in the review of U13: only hidden items read "no item you may see", not "no business service, 0 items".
    expect(impactSentenceOfCounts({}, 3, services)).toBe('If this item stops: no item you may see, and 3 hidden items of other organizations.');
    expect(countsText([], 1, services)).toBe('no item you may see, and 1 hidden item of another organization');
  });

  it('writes the owners as a CSV file, one line for each owner of each item, by owner', () => {
    const rows = [
      row('1', 'server', 2, { name: 'srv', criticality: 'high', owners: [{ id: 'p1', kind: 'person', name: 'Zoe' }, { id: 't1', kind: 'team', name: 'Ops, North' }] }),
      row('2', 'application', 1, { name: '=cmd()', owners: [] }),
      row('3', 'application', 1, { name: 'app', owners: [{ id: 'p1', kind: 'person', name: 'Zoe' }] }),
    ];
    const csv = ownersCsv(rows, (c) => (c === 'server' ? 'Server' : 'Application'));
    // Changed in the review of U13: the file starts with the byte order mark, as the export of the server.
    expect(csv.startsWith(CSV_BOM)).toBe(true);
    expect(csv.slice(CSV_BOM.length).split('\r\n')).toEqual([
      'Owner,Owner kind,Item,Class,Criticality,Depth',
      '"Ops, North",Team,srv,Server,High,2',
      'Zoe,Person,app,Application,Not set,1',
      'Zoe,Person,srv,Server,High,2',
      ",,'=cmd(),Application,Not set,1",
      '',
    ]);
    expect(csvCell('say "hi"')).toBe('"say ""hi"""');
    // Changed in the review of U13: as the export of the server (export.protect), a number stays as it is.
    expect(csvCell('-1')).toBe('-1');
    expect(csvCell('+33 1 23 45 67 89')).toBe('+33 1 23 45 67 89');
    expect(csvCell('-1+cmd')).toBe("'-1+cmd");
    expect(csvCell('@SUM(A1)')).toBe("'@SUM(A1)");
    expect(csvCell('\t1')).toBe("'\t1");
    expect(ownersText(rows[0])).toBe('Zoe, Ops, North');
    expect(ownersText(rows[1])).toBe('—');
    expect(ownersFileName('Pay DB/01', 'impact')).toBe('owners-impact-pay-db-01.csv');
    expect(ownersFileName('***', 'dependencies')).toBe('owners-needs-item.csv');
  });
});

describe('the impact section (UX plan U13)', () => {
  async function section(api: FakeApi, view: string | null = null) {
    TestBed.configureTestingModule({ providers: providers(api) });
    const fixture = TestBed.createComponent(CiImpact);
    fixture.componentRef.setInput('ciId', 'root');
    fixture.componentRef.setInput('ciName', 'pay-db');
    fixture.componentRef.setInput('view', view);
    fixture.componentRef.setInput('labels', new Map([['business_service', 'Business service'], ['server', 'Server']]));
    await settled(fixture);
    await settled(fixture);
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('lists by class with criticality and owners, the business services first, and exports the owners', async () => {
    const api = new FakeApi();
    api.impactAnswer = {
      ci_id: 'root',
      max_depth: 10,
      hidden: 1,
      impacted: [
        { id: 's', name: 'srv-1', class: 'server', depth: 1, severity: 'down', path: ['root', 's'], via: ['runs_on'], owners: [], criticality: null },
        { id: 'b', name: 'payments', class: 'business_service', depth: 3, severity: 'degraded', path: ['root', 's', 'b'], via: ['runs_on', 'depends_on'], criticality: 'critical', owners: [{ id: 'p', kind: 'person', name: 'Marie Laurent' }] },
      ],
    };
    const { el } = await section(api);
    expect(Array.from(el.querySelectorAll('.impact-group h3')).map((h) => h.textContent?.trim())).toEqual(['Business service (1)', 'Server (1)']);
    expect(el.querySelector('#impact-counts')?.textContent?.trim()).toBe('If this item stops: 1 business service, 2 items in all, and 1 hidden item of another organization.');
    const first = el.querySelector('table.walk tbody tr') as HTMLElement;
    expect(first.textContent).toContain('Critical');
    expect(first.textContent).toContain('Marie Laurent');
    expect(first.textContent).toContain('srv-1'); // the item in between
    const url = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:x');
    const names: string[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      names.push(this.download);
    });
    (el.querySelector('#impact-owners') as HTMLButtonElement).click();
    expect(names).toEqual(['owners-impact-pay-db.csv']);
    const blob = url.mock.calls[0][0] as Blob;
    expect(Array.from(new Uint8Array(await blob.arrayBuffer()).slice(0, 3))).toEqual([0xef, 0xbb, 0xbf]); // the byte order mark
    const text = await blob.text();
    expect(text).toContain('Marie Laurent,Person,payments,Business service,Critical,3');
    expect(text).toContain(',,srv-1,Server,Not set,1');
    click.mockRestore();
    url.mockRestore();
  });

  it('shows what the item needs, with no export when the list is empty', async () => {
    const api = new FakeApi();
    const { el } = await section(api, 'dependencies');
    expect(el.querySelector('nav.views a[aria-current]')?.textContent?.trim()).toBe('What does this need?');
    expect(el.querySelector('#impact-counts')?.textContent?.trim()).toBe('No item you may see is needed by this item.');
    expect(el.querySelector('#impact-owners')).toBeNull();
    expect(el.querySelector('#impact-graph')?.textContent?.trim()).toBe('Show the graph');
  });

  it('draws the graph on demand, and hides it again', async () => {
    const api = new FakeApi();
    const { el, fixture } = await section(api);
    expect(el.querySelector('app-ci-graph')).toBeNull();
    (el.querySelector('#impact-graph') as HTMLButtonElement).click();
    await settled(fixture);
    expect(el.querySelector('app-ci-graph')).toBeTruthy();
    expect(el.querySelector('#impact-graph')?.textContent?.trim()).toBe('Hide the graph');
    (el.querySelector('#impact-graph') as HTMLButtonElement).click();
    await settled(fixture);
    expect(el.querySelector('app-ci-graph')).toBeNull();
  });

  it('starts another item without the graph', async () => {
    const api = new FakeApi();
    const { el, fixture } = await section(api);
    (el.querySelector('#impact-graph') as HTMLButtonElement).click();
    await settled(fixture);
    expect(el.querySelector('app-ci-graph')).toBeTruthy();
    fixture.componentRef.setInput('ciId', 'other');
    await settled(fixture);
    await settled(fixture);
    expect(el.querySelector('app-ci-graph')).toBeNull();
    expect(el.querySelector('#impact-graph')?.textContent?.trim()).toBe('Show the graph');
  });

  it('says when only hidden items of other organizations are impacted', async () => {
    const api = new FakeApi();
    api.impactAnswer = { ci_id: 'root', max_depth: 10, hidden: 2, impacted: [] };
    const { el } = await section(api);
    expect(el.querySelector('#impact-counts')?.textContent?.trim()).toBe('If this item stops: no item you may see, and 2 hidden items of other organizations.');
    expect(el.querySelector('#impact-owners')).toBeNull();
  });
});

describe('the impact sentence of the Overview (UX plan U13)', () => {
  async function line(api: FakeApi) {
    TestBed.configureTestingModule({ providers: [...providers(api), provideRouter([])] });
    const fixture = TestBed.createComponent(CiImpactLine);
    fixture.componentRef.setInput('ciId', 'root');
    fixture.componentRef.setInput('isService', services);
    await settled(fixture);
    return fixture.nativeElement as HTMLElement;
  }

  it('says the numbers and links to the tab Relations, part Impact', async () => {
    const api = new FakeApi();
    api.impactAnswer = {
      ci_id: 'root',
      max_depth: 10,
      impacted: [
        { id: '1', name: 'a', class: 'payment_service', depth: 2, severity: 'down', path: [], via: [] },
        { id: '2', name: 'b', class: 'server', depth: 1, severity: 'down', path: [], via: [] },
      ],
    };
    const el = await line(api);
    expect(el.querySelector('#impact-line')?.textContent).toContain('If this item stops: 1 business service, 2 items in all.');
    const link = el.querySelector('#impact-line-link') as HTMLAnchorElement;
    expect(link.getAttribute('href')).toBe('/?tab=relations&view=impact#impact');
  });

  it('says nothing when the impact cannot be read', async () => {
    const api = new FakeApi();
    api.impactAnswer = new ApiError(500, 'boom');
    const el = await line(api);
    expect(el.querySelector('#impact-line')).toBeNull();
  });
});
