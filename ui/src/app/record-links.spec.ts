import { TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap } from '@angular/router';
import { LinkChange, RecordLink, RecordLinks, Source, SourceRecordItem, SourceRecordPage } from './api';
import { ApiError, Change } from './api.service';
import { RecordLinksPanel, bySource, changeText } from './record-links';
import { RecordLinksApi, RecordQuery, linkedToText, methodText, recordName, roleFor, seenText, summaryLines } from './record-links-api';
import { RecordsToLink } from './records-to-link';
import { FakeApi, providers, settled } from './testing';

// Links from a record of a delivery tool to an item (roadmap 8.2, ADR 0050): the "Linked records" section of the item
// page and the page "Records to link".

const ITEM = { id: 'c1', name: 'payments-api', class_code: 'component', class_label: 'Component', deleted: false };

function link(extra: Partial<RecordLink> = {}): RecordLink {
  return {
    record_id: 7,
    source: 'git',
    source_label: 'Git',
    record_type: 'repository',
    key: 'pay/api',
    role: 'source_code',
    role_label: 'Source code',
    method: 'manual',
    evidence: null,
    linked_by: 'ana',
    linked_at: '2026-12-03T10:00:00Z',
    item: ITEM,
    own: true,
    record: {
      name: null,
      last_seen_at: '2026-12-10T08:00:00Z',
      gone: false,
      summary: { name: 'payments-api', default_branch: 'main' },
      url: 'https://git.example/pay/api',
    },
    ...extra,
  };
}

function links(extra: Partial<RecordLinks> = {}): RecordLinks {
  return {
    ci_id: 'c1',
    name: 'payments-api',
    class: 'component',
    may_change: true,
    roles: [
      { code: 'source_code', label: 'Source code' },
      { code: 'quality', label: 'Code quality' },
    ],
    links: [link()],
    refusals: [],
    history: [],
    ...extra,
  };
}

function record(extra: Partial<SourceRecordItem> = {}): SourceRecordItem {
  return {
    id: 9,
    source: 'git',
    source_label: 'Git',
    record_type: 'repository',
    key: 'pay/ui',
    decision: null,
    record: { name: null, last_seen_at: '2026-12-10T08:00:00Z', gone: false, summary: null, url: null },
    item: null,
    links: [],
    ...extra,
  };
}

/** A RecordLinksApi stand-in that keeps the writes. */
class FakeLinks {
  answer: RecordLinks | ApiError = links();
  page: SourceRecordPage = { source: 'git', items: [record()], limit: 50, offset: 0, more: false };
  writes: unknown[][] = [];
  queries: RecordQuery[] = [];
  sourceList: Source[] = [
    { code: 'manual', label: 'Edits by hand', kind: 'manual' } as Source,
    { code: 'git', label: 'Git', kind: 'push' } as Source,
  ];

  links(): Promise<RecordLinks> {
    return this.answer instanceof ApiError ? Promise.reject(this.answer) : Promise.resolve(this.answer);
  }
  add(ci: string, ids: number[], role: string, change: Change): Promise<RecordLinks> {
    this.writes.push(['add', ci, ids, role, change.actor]);
    return Promise.resolve(links({ links: [link(), link({ record_id: 9, key: 'pay/ui' })] }));
  }
  remove(ci: string, id: number, wrong: boolean): Promise<RecordLinks> {
    this.writes.push(['remove', ci, id, wrong]);
    return Promise.resolve(links({ links: [], refusals: wrong ? [{ record_id: id, source: 'git', source_label: 'Git', record_type: 'repository', key: 'pay/api', refused_by: 'ana', refused_at: '2026-12-11T00:00:00Z' }] : [] }));
  }
  removeRefusal(ci: string, id: number): Promise<RecordLinks> {
    this.writes.push(['allow', ci, id]);
    return Promise.resolve(links());
  }
  records(q: RecordQuery): Promise<SourceRecordPage> {
    this.queries.push(q);
    return Promise.resolve(this.page);
  }
  sources(): Promise<Source[]> {
    return Promise.resolve(this.sourceList);
  }
  decide(id: number, decision: string): Promise<unknown> {
    this.writes.push(['decide', id, decision]);
    return Promise.resolve({});
  }
  roles(): Promise<{ code: string; label: string }[]> {
    return Promise.resolve([
      { code: 'source_code', label: 'Source code' },
      { code: 'quality', label: 'Code quality' },
    ]);
  }
  items(): Promise<unknown> {
    return Promise.resolve({ items: [{ id: 'c1', name: 'payments-api', class: 'component' }], total: 1, limit: 10, offset: 0 });
  }
}

async function tick(fixture: { whenStable(): Promise<unknown>; detectChanges(): void }): Promise<void> {
  await settled(fixture);
  await new Promise((resolve) => setTimeout(resolve));
  await settled(fixture);
}

describe('texts of linked records', () => {
  it('says how a link was made', () => {
    expect(methodText(link())).toBe('Linked by ana on 2026-12-03');
    expect(methodText(link({ method: 'chain' }))).toBe('Found from another link on 2026-12-03');
    expect(methodText(link({ method: 'rule' }))).toBe('Linked by a rule on 2026-12-03');
  });

  it('names a record by its mapping, its data, or its key', () => {
    expect(recordName('pay/api', link().record)).toBe('payments-api');
    expect(recordName('pay/api', { ...link().record!, name: 'Payments API' })).toBe('Payments API');
    expect(recordName('pay/api', null)).toBe('pay/api');
  });

  it('says when a record was seen, and when its source no longer sends it', () => {
    expect(seenText(link().record)).toBe('Last seen 2026-12-10');
    expect(seenText({ ...link().record!, gone: true })).toBe('No longer sent, last seen 2026-12-10');
    expect(seenText(null)).toBe('Not shown to you');
  });

  it('guesses a role from the record type, only among the roles offered', () => {
    const all = ['source_code', 'quality', 'package', 'scan', 'runtime'];
    expect(roleFor('repository', all)).toBe('source_code');
    expect(roleFor('sonar_project', all)).toBe('quality');
    expect(roleFor('workload', all)).toBe('runtime');
    expect(roleFor('thing', all)).toBe('');
    expect(roleFor('repository', ['quality'])).toBe('');
  });

  it('shows the summary without the name and the address, and the other items of a record', () => {
    expect(summaryLines(link().record)).toEqual(['default_branch: main']);
    expect(linkedToText(record())).toBeNull();
    const other = record({ links: [{ item: ITEM, role: 'package', role_label: 'Package', method: 'manual' }] });
    expect(linkedToText(other)).toBe('Linked to payments-api');
  });

  it('groups links by source and says what a change did', () => {
    const groups = bySource([link(), link({ record_id: 8 }), link({ source: 'sonar', source_label: 'SonarQube' })]);
    expect(groups.map((g) => [g.label, g.links.length])).toEqual([
      ['Git', 2],
      ['SonarQube', 1],
    ]);
    const h: LinkChange = { kind: 'link', op: 'I', at: '2026-12-03T10:00:00Z', record_id: 7, source_label: 'Git', record_type: 'repository', key: 'pay/api', role_label: 'Source code', actor: 'ana', reason: null, ticket: null };
    expect(changeText(h)).toBe('Linked Git pay/api (Source code)');
    expect(changeText({ ...h, op: 'D' })).toBe('Unlinked Git pay/api');
    expect(changeText({ ...h, kind: 'refusal', op: 'I' })).toBe('Marked wrong: Git pay/api');
  });
});

describe('Linked records section', () => {
  async function render(fake: FakeLinks, isApplication = false) {
    TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: RecordLinksApi, useValue: fake }] });
    const fixture = TestBed.createComponent(RecordLinksPanel);
    fixture.componentRef.setInput('ciId', 'c1');
    fixture.componentRef.setInput('isApplication', isApplication);
    await tick(fixture);
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('lists the links by source with their role, when they were seen and how they were made', async () => {
    const { el } = await render(new FakeLinks());
    expect(el.querySelector('h2')?.textContent).toBe('Linked records');
    expect(el.querySelector('h3')?.textContent).toBe('Git');
    const row = el.querySelector('table.record-links tbody tr')?.textContent ?? '';
    expect(row).toContain('payments-api');
    expect(row).toContain('Source code');
    expect(row).toContain('Last seen 2026-12-10');
    expect(row).toContain('Linked by ana on 2026-12-03');
    const open = el.querySelector('table.record-links a') as HTMLAnchorElement;
    expect([open.textContent, open.getAttribute('href'), open.getAttribute('rel')]).toEqual(['Open in Git', 'https://git.example/pay/api', 'noopener noreferrer']);
  });

  it('marks a record that its source no longer sends', async () => {
    const fake = new FakeLinks();
    fake.answer = links({ links: [link({ record: { ...link().record!, gone: true } })] });
    const { el } = await render(fake);
    expect(el.querySelector('td.gone')?.textContent).toContain('No longer sent');
  });

  it('unlinks a link and marks it wrong', async () => {
    const fake = new FakeLinks();
    const { fixture, el } = await render(fake);
    (Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.includes('Unlink')) as HTMLButtonElement).click();
    await tick(fixture);
    (el.querySelector('.confirm input[type=checkbox]') as HTMLInputElement).click();
    (el.querySelector('.confirm button.danger') as HTMLButtonElement).click();
    await tick(fixture);
    expect(fake.writes).toEqual([['remove', 'c1', 7, true]]);
    expect(el.querySelector('#record-refusals')?.textContent).toContain('pay/api');
    (Array.from(el.querySelectorAll('#record-refusals button')).find((b) => b.textContent?.includes('Allow again')) as HTMLButtonElement).click();
    await tick(fixture);
    expect(fake.writes.at(-1)).toEqual(['allow', 'c1', 7]);
  });

  it('links a record found in a source, with the role that fits its type', async () => {
    const fake = new FakeLinks();
    const { fixture, el } = await render(fake);
    (Array.from(el.querySelectorAll('button')).find((b) => b.textContent === 'Link a source') as HTMLButtonElement).click();
    await tick(fixture);
    const tool = el.querySelector('#link-source-tool') as HTMLSelectElement;
    expect(Array.from(tool.options).map((o) => o.textContent)).toEqual(['Choose a source', 'Git']);
    tool.value = 'git';
    tool.dispatchEvent(new Event('change'));
    await tick(fixture);
    expect(fake.queries.at(-1)).toEqual({ source: 'git', q: undefined, limit: 50 });
    (el.querySelector('#link-source fieldset input[type=checkbox]') as HTMLInputElement).click();
    await tick(fixture);
    expect((el.querySelector('#link-source-role') as HTMLSelectElement).value).toBe('source_code');
    (el.querySelector('#link-source') as HTMLFormElement).dispatchEvent(new Event('submit'));
    await tick(fixture);
    expect(fake.writes[0].slice(0, 4)).toEqual(['add', 'c1', [9], 'source_code']);
    expect(el.querySelector('#link-source')).toBeNull();
    expect(el.querySelectorAll('table.record-links tbody tr').length).toBe(2);
  });

  it('asks for a record before it links', async () => {
    const fake = new FakeLinks();
    const { fixture, el } = await render(fake);
    (Array.from(el.querySelectorAll('button')).find((b) => b.textContent === 'Link a source') as HTMLButtonElement).click();
    await tick(fixture);
    (el.querySelector('#link-source') as HTMLFormElement).dispatchEvent(new Event('submit'));
    await tick(fixture);
    expect(el.querySelector('#link-source [role=alert]')?.textContent).toContain('Choose at least one record.');
    expect(fake.writes).toEqual([]);
  });

  it('on an application, shows the links of its parts read only, with the item of each', async () => {
    const fake = new FakeLinks();
    fake.answer = links({ class: 'application', links: [link({ own: false })] });
    const { el } = await render(fake, true);
    expect(el.querySelector('thead')?.textContent).toContain('Linked to');
    expect(el.querySelector('tbody a[href="/cis/c1"]')?.textContent).toBe('payments-api');
    expect(Array.from(el.querySelectorAll('button')).map((b) => b.textContent)).toEqual([]);
  });

  it('offers no change to a caller who may not change the item', async () => {
    const fake = new FakeLinks();
    fake.answer = links({ may_change: false, links: [] });
    const { el } = await render(fake);
    expect(el.querySelector('#record-links-none')?.textContent).toContain('No records of the delivery tools are linked');
    expect(el.querySelectorAll('button').length).toBe(0);
  });

  it('says so when the links cannot be read', async () => {
    const fake = new FakeLinks();
    fake.answer = new ApiError(503, '');
    const { el } = await render(fake);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('The linked records could not be loaded');
  });
});

describe('Records to link page', () => {
  async function render(fake: FakeLinks, query: Record<string, string> = {}) {
    TestBed.configureTestingModule({
      providers: [
        ...providers(new FakeApi()),
        { provide: RecordLinksApi, useValue: fake },
        { provide: ActivatedRoute, useValue: { snapshot: { queryParamMap: convertToParamMap(query) } } },
      ],
    });
    const fixture = TestBed.createComponent(RecordsToLink);
    await tick(fixture);
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('lists the records to link of a source', async () => {
    const fake = new FakeLinks();
    const { el } = await render(fake, { source: 'git' });
    expect(el.querySelector('h1')?.textContent).toBe('Records to link');
    expect(fake.queries[0]).toEqual({ source: 'git', filter: 'to_link', limit: 100 });
    expect(el.querySelector('#records-to-link tbody tr')?.textContent).toContain('pay/ui');
  });

  it('links a record to an item it finds', async () => {
    const fake = new FakeLinks();
    const { fixture, el } = await render(fake);
    (Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.startsWith('Link to an item')) as HTMLButtonElement).click();
    await tick(fixture);
    const q = el.querySelector('#rtl-q-9') as HTMLInputElement;
    q.value = 'payments';
    q.dispatchEvent(new Event('input'));
    (Array.from(el.querySelectorAll('form button')).find((b) => b.textContent === 'Search') as HTMLButtonElement).click();
    await tick(fixture);
    (el.querySelector('form fieldset input[type=radio]') as HTMLInputElement).click();
    (el.querySelector('form') as HTMLFormElement).dispatchEvent(new Event('submit'));
    await tick(fixture);
    expect(fake.writes[0].slice(0, 4)).toEqual(['add', 'c1', [9], 'source_code']);
    expect(el.querySelector('#rtl-none')?.textContent).toContain('Every record is linked to an item, or ignored.');
  });

  it('ignores a record, and lists the ignored ones to stop ignoring them', async () => {
    const fake = new FakeLinks();
    const { fixture, el } = await render(fake);
    (Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.trim().startsWith('Ignore')) as HTMLButtonElement).click();
    await tick(fixture);
    expect(fake.writes).toEqual([['decide', 9, 'ignore']]);
    TestBed.resetTestingModule();
    const again = await render(fake, { show: 'ignored' });
    expect(fake.queries.at(-1)?.filter).toBe('ignored');
    (Array.from(again.el.querySelectorAll('button')).find((b) => b.textContent?.trim().startsWith('Stop ignoring')) as HTMLButtonElement).click();
    await tick(again.fixture);
    expect(fake.writes.at(-1)).toEqual(['decide', 9, 'clear']);
  });
});
