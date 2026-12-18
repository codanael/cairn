import { TestBed } from '@angular/core/testing';
import { ChangeSet, ChangeTicketLinks, TicketLink, TicketLinkList, TicketSystem, TicketSystemList } from './api';
import { ApiError } from './api.service';
import type { HistoryRow } from './ci-detail';
import { CiHistory } from './ci-history';
import { CiTickets, refProblem } from './ci-tickets';
import { TicketApi } from './ticket-api';
import { encodeRef, templateProblem, ticketUrl } from './ticket-links';
import { TicketTools, toolProblem } from './ticket-tools';
import { FakeApi, openForms, providers, settled } from './testing';

// Ticket links of an item, the ticket of a change in the history, and the page "Ticket tools" (phase 7 step 3,
// ADR 0069).

function tool(code: string, extra: Partial<TicketSystem> = {}): TicketSystem {
  return {
    code,
    name: code === 'jira' ? 'Jira' : code.toUpperCase(),
    url_template: `https://${code}.example/browse/{ref}`,
    ref_pattern: null,
    is_default: false,
    active: true,
    created_by: 'olga',
    created_at: '2026-12-01T10:00:00Z',
    updated_by: 'olga',
    updated_at: '2026-12-01T10:00:00Z',
    row_version: 1,
    ...extra,
  };
}

function link(id: string, ref: string, extra: Partial<TicketLink> = {}): TicketLink {
  return {
    id,
    ci_id: '1',
    system: 'jira',
    system_name: 'Jira',
    ref,
    label: null,
    url: `https://jira.example/browse/${ref}`,
    created_by: 'ana',
    created_at: '2026-12-01T10:00:00Z',
    ...extra,
  };
}

class FakeTickets {
  systemList: TicketSystemList = { items: [], default_code: null, may_manage: false };
  list: TicketLinkList = { ci_id: '1', items: [] };
  added: { system: string; ref: string; label: string | null; reason: string }[] = [];
  removed: string[] = [];
  addFails: ApiError | null = null;
  addedSystems: unknown[] = [];
  changedSystems: { code: string; body: unknown }[] = [];
  /** The answer of `GET /ticket-links`: the address of each reference the server links. */
  changeUrls: Record<string, string> = {};
  askedLinks: string[][] = [];

  systems(): Promise<TicketSystemList> {
    return Promise.resolve(this.systemList);
  }
  changeLinks(refs: string[]): Promise<ChangeTicketLinks> {
    this.askedLinks.push(refs);
    return Promise.resolve({ items: refs.map((ref) => ({ ref, url: this.changeUrls[ref] ?? null })) });
  }
  tickets(): Promise<TicketLinkList> {
    return Promise.resolve(this.list);
  }
  addTicket(_ci: string, system: string, ref: string, label: string | null, change: { reason: string }): Promise<TicketLink> {
    if (this.addFails) {
      return Promise.reject(this.addFails);
    }
    this.added.push({ system, ref, label, reason: change.reason });
    const made = link(`n${this.added.length}`, ref, { label });
    this.list = { ...this.list, items: [...this.list.items, made] };
    return Promise.resolve(made);
  }
  removeTicket(id: string): Promise<void> {
    this.removed.push(id);
    this.list = { ...this.list, items: this.list.items.filter((t) => t.id !== id) };
    return Promise.resolve();
  }
  addSystem(body: TicketSystem): Promise<TicketSystem> {
    this.addedSystems.push(body);
    this.systemList = { ...this.systemList, items: [...this.systemList.items, tool(body.code, body)] };
    return Promise.resolve(tool(body.code, body));
  }
  updateSystem(code: string, body: unknown): Promise<TicketSystem> {
    this.changedSystems.push({ code, body });
    return Promise.resolve(tool(code));
  }
}

function setup(fake: FakeTickets) {
  TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: TicketApi, useValue: fake }] });
}

async function renderTickets(fake: FakeTickets, canWrite: boolean) {
  setup(fake);
  const fixture = TestBed.createComponent(CiTickets);
  fixture.componentRef.setInput('ciId', '1');
  fixture.componentRef.setInput('canWrite', canWrite);
  await settled(fixture);
  return { fixture, el: fixture.nativeElement as HTMLElement };
}

function type(el: HTMLElement, selector: string, value: string): void {
  const input = el.querySelector<HTMLInputElement>(selector)!;
  input.value = value;
  input.dispatchEvent(new Event('input'));
}

describe('the rules of ticket links', () => {
  it('encode a reference as the server does, also !\'()*', () => {
    expect(encodeRef('OPS-12')).toBe('OPS-12');
    expect(encodeRef('OPS-12/../x')).toBe('OPS-12%2F..%2Fx');
    expect(encodeRef('A?b#c')).toBe('A%3Fb%23c');
    expect(encodeRef("x'(y)*!")).toBe('x%27%28y%29%2A%21');
    expect(encodeRef('Été_1~2')).toBe('%C3%89t%C3%A9_1~2');
    expect(ticketUrl(tool('jira'), 'a b')).toBe('https://jira.example/browse/a%20b');
  });

  it('refuse a template without {ref} once after the host, or with javascript:', () => {
    expect(templateProblem('https://jira.example/browse/{ref}')).toBeNull();
    expect(templateProblem('http://desk.example/t?id={ref}&v=1')).toBeNull();
    for (const bad of [
      '',
      'https://jira.example/browse/',
      'https://jira.example/{ref}/{ref}',
      'https://{ref}.example/',
      'javascript:alert(1)//{ref}',
      'https://jira.example/go?u=javascript:{ref}',
      'https://jira.example/{REF}',
      'https://jira.example/a b/{ref}',
    ]) {
      expect(templateProblem(bad), bad).not.toBeNull();
    }
    expect(toolProblem({ code: 'Jira', name: 'Jira', url_template: 'https://j/{ref}', ref_pattern: '' })).toContain('code');
    expect(toolProblem({ name: 'Jira', url_template: 'https://j/{ref}', ref_pattern: '(a)\\1' })).toContain('back reference');
  });
});

describe('Tickets of an item', () => {
  it('lists each ticket as a link with its label, and a reader may not add or remove', async () => {
    const fake = new FakeTickets();
    fake.systemList = { items: [tool('jira')], default_code: null, may_manage: false };
    fake.list.items = [link('1', 'OPS-12', { label: 'Disk replaced' })];
    const { el } = await renderTickets(fake, false);
    expect(el.querySelector('h3')?.textContent).toBe('Tickets');
    const a = el.querySelector<HTMLAnchorElement>('#tickets-table tbody a')!;
    expect(a.textContent).toBe('Jira OPS-12');
    expect(a.getAttribute('href')).toBe('https://jira.example/browse/OPS-12');
    expect(a.getAttribute('rel')).toBe('noreferrer');
    expect(el.querySelector('#tickets-table')?.textContent).toContain('Disk replaced');
    expect(el.querySelector('#ticket-add-open')).toBeNull();
    expect(el.querySelector('#remove-ticket-1')).toBeNull();
  });

  it('never draws an address that is not http or https as a link', async () => {
    const fake = new FakeTickets();
    fake.list.items = [link('1', 'X', { url: 'javascript:alert(1)' })];
    const { el } = await renderTickets(fake, false);
    expect(el.querySelector('#tickets-table a')).toBeNull();
    expect(el.querySelector('#tickets-table')?.textContent).toContain('Jira X');
  });

  it('says when no tool is set up, with a link for an administrator', async () => {
    const fake = new FakeTickets();
    fake.systemList = { items: [tool('jira', { active: false })], default_code: null, may_manage: true };
    const { el } = await renderTickets(fake, true);
    expect(el.querySelector('#tickets-none')?.textContent).toContain('No tickets are linked.');
    expect(el.querySelector('#tickets-no-tool')?.textContent).toContain('No ticket tool is set up.');
    expect(el.querySelector('#tickets-no-tool a')?.getAttribute('href')).toBe('/ticket-tools');
    expect(el.querySelector('#ticket-add-open')).toBeNull();
  });

  it('adds a ticket link with the default tool first; the server checks the form of the reference', async () => {
    const fake = new FakeTickets();
    fake.systemList = {
      items: [tool('glpi'), tool('jira', { is_default: true, ref_pattern: '^[A-Z][A-Z0-9]+-[0-9]+$' }), tool('off', { active: false })],
      default_code: 'jira',
      may_manage: false,
    };
    const { el, fixture } = await renderTickets(fake, true);
    await openForms(el, fixture);
    const options = Array.from(el.querySelectorAll('#ticket-system option')).map((o) => o.textContent);
    expect(options).toEqual(['Jira', 'GLPI']);
    // The browser never runs the pattern of the tool: the server refuses, and its words are shown.
    fake.addFails = new ApiError(422, 'the reference does not have the form of the references of Jira');
    type(el, '#ticket-ref', 'OPS-12/../x');
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('does not have the form of the references of Jira');
    expect(fake.added).toEqual([]);
    fake.addFails = null;
    type(el, '#ticket-ref', ' OPS-12 ');
    type(el, '#ticket-label', 'Disk replaced');
    type(el, '#ta-reason', 'outage');
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(fake.added).toEqual([{ system: 'jira', ref: 'OPS-12', label: 'Disk replaced', reason: 'outage' }]);
    expect(el.querySelector('#ticket-add-open')).not.toBeNull();
    expect(el.querySelector('#tickets-table')?.textContent).toContain('Jira OPS-12');
  });

  it('shows why the server refused, and removes a ticket link after a question', async () => {
    const fake = new FakeTickets();
    fake.systemList = { items: [tool('jira')], default_code: null, may_manage: false };
    fake.list.items = [link('1', 'OPS-1')];
    fake.addFails = new ApiError(409, 'already exists');
    const { el, fixture } = await renderTickets(fake, true);
    await openForms(el, fixture);
    type(el, '#ticket-ref', 'OPS-1');
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('the item has a link to this ticket already');

    el.querySelector<HTMLButtonElement>('#remove-ticket-1')!.click();
    await settled(fixture);
    const dialog = el.querySelector('dialog')!;
    expect(dialog.textContent).toContain('Remove the link to Jira OPS-1?');
    dialog.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(fake.removed).toEqual(['1']);
    expect(el.querySelector('#tickets-none')).not.toBeNull();
  });

  it('refuses an empty reference before it asks the server', () => {
    expect(refProblem(' ')).toBe('Give the reference of the ticket.');
    expect(refProblem('a\u202eb')).toContain('invisible');
    expect(refProblem('x'.repeat(101))).toContain('100');
    expect(refProblem('OPS-1')).toBeNull();
    // A pattern that a JavaScript regular expression would take very long on is never run in the browser.
    expect(refProblem('A'.repeat(60) + '!')).toBeNull();
  });
});

describe('the ticket of a change in the history', () => {
  function row(ref: string | null): HistoryRow {
    const change: ChangeSet = { id: 1, actor: 'ana', reason: 'fix', ticket_ref: ref, request_id: null };
    return { key: 'k', at: '2026-12-01T10:00:00Z', lines: ['Changed'], change_set: change };
  }

  async function renderHistory(fake: FakeTickets, rows: HistoryRow[]) {
    setup(fake);
    const fixture = TestBed.createComponent(CiHistory);
    fixture.componentRef.setInput('ciId', '1');
    fixture.componentRef.setInput('history', { state: 'ready', value: [] });
    fixture.componentRef.setInput('versions', rows);
    await settled(fixture);
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('asks the server once for the distinct references, and links only the addresses it gives', async () => {
    const fake = new FakeTickets();
    fake.changeUrls = { 'OPS-7': 'https://jira.example/browse/OPS-7', 'OPS-8': 'javascript:alert(1)' };
    const rows = [
      row('OPS-7'),
      { ...row(' OPS-7 '), key: 'k2' },
      { ...row('not a ticket'), key: 'k3' },
      { ...row('OPS-8'), key: 'k4' },
      { ...row('x'.repeat(101)), key: 'k5' },
      { ...row(null), key: 'k6' },
    ];
    const { el } = await renderHistory(fake, rows);
    expect(fake.askedLinks).toEqual([['OPS-7', 'not a ticket', 'OPS-8']]);
    const links = Array.from(el.querySelectorAll<HTMLAnchorElement>('tbody a[rel=noreferrer]'));
    expect(links.map((a) => [a.textContent, a.getAttribute('href')])).toEqual([
      ['OPS-7', 'https://jira.example/browse/OPS-7'],
      [' OPS-7 ', 'https://jira.example/browse/OPS-7'],
    ]);
    const body = el.querySelector('tbody')!.textContent!;
    expect(body).toContain('(not a ticket)');
    expect(body).toContain('(OPS-8)');
  });

  it('asks nothing when no change has a ticket, and keeps the tickets as text when the call fails', async () => {
    const fake = new FakeTickets();
    await renderHistory(fake, [row(null)]);
    expect(fake.askedLinks).toEqual([]);

    TestBed.resetTestingModule();
    const failing = new FakeTickets();
    failing.changeLinks = () => Promise.reject(new ApiError(500, 'down'));
    const { el } = await renderHistory(failing, [row('OPS-7')]);
    expect(el.querySelector('tbody a[rel=noreferrer]')).toBeNull();
    expect(el.querySelector('tbody')?.textContent).toContain('(OPS-7)');
  });

  it('asks at most 100 references in one call', async () => {
    const fake = new FakeTickets();
    const rows = Array.from({ length: 120 }, (_, i) => ({ ...row(`OPS-${i}`), key: `k${i}` }));
    await renderHistory(fake, rows);
    expect(fake.askedLinks.length).toBe(1);
    expect(fake.askedLinks[0].length).toBe(100);
  });
});

describe('the page Ticket tools', () => {
  async function renderPage(fake: FakeTickets) {
    setup(fake);
    const fixture = TestBed.createComponent(TicketTools);
    await settled(fixture);
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('lists the tools with an example link; a person who may not manage them gets no form', async () => {
    const fake = new FakeTickets();
    fake.systemList = { items: [tool('jira', { is_default: true, ref_pattern: '[A-Z]+-[0-9]+' })], default_code: 'jira', may_manage: false };
    const { el } = await renderPage(fake);
    expect(el.querySelector('h1')?.textContent).toContain('Ticket tools');
    const table = el.querySelector('#ticket-tools')!.textContent!;
    expect(table).toContain('Jira');
    expect(table).toContain('Default');
    expect(table).toContain('OPS-12 gives https://jira.example/browse/OPS-12');
    expect(table).toContain('[A-Z]+-[0-9]+');
    expect(el.querySelector('#tool-add-open')).toBeNull();
    expect(el.querySelector('#change-tool-jira')).toBeNull();
    expect(el.querySelector('#tools-admin-only')?.textContent).toContain('Only an administrator');
  });

  it('adds a tool, and refuses a template without {ref} before it asks the server', async () => {
    const fake = new FakeTickets();
    fake.systemList = { items: [], default_code: null, may_manage: true };
    const { el, fixture } = await renderPage(fake);
    expect(el.querySelector('#tools-none')?.textContent).toContain('No ticket tool is set up.');
    await openForms(el, fixture);
    type(el, '#ta-name', 'Jira');
    type(el, '#ta-code', 'jira');
    type(el, '#ta-template', 'https://jira.example/browse/');
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('{ref} once');
    expect(fake.addedSystems).toEqual([]);
    type(el, '#ta-template', 'https://jira.example/browse/{ref}');
    type(el, '#ta-pattern', '[A-Z]+-[0-9]+');
    el.querySelector<HTMLInputElement>('#ta-default')!.click();
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(fake.addedSystems).toEqual([
      { code: 'jira', name: 'Jira', url_template: 'https://jira.example/browse/{ref}', ref_pattern: '[A-Z]+-[0-9]+', is_default: true },
    ]);
    expect(el.querySelector('[role=status]')?.textContent).toContain('Jira is added.');
    expect(el.querySelector('#ticket-tools')?.textContent).toContain('Jira');
  });

  it('turns a tool off in its dialog', async () => {
    const fake = new FakeTickets();
    fake.systemList = { items: [tool('jira')], default_code: null, may_manage: true };
    const { el, fixture } = await renderPage(fake);
    el.querySelector<HTMLButtonElement>('#change-tool-jira')!.click();
    await settled(fixture);
    expect(el.querySelector('#tool-add-open')).toBeNull();
    const dialog = el.querySelector('dialog')!;
    dialog.querySelector<HTMLInputElement>('#tc-active')!.click();
    dialog.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(fake.changedSystems).toEqual([
      {
        code: 'jira',
        body: { name: 'Jira', url_template: 'https://jira.example/browse/{ref}', ref_pattern: null, is_default: false, active: false, row_version: 1 },
      },
    ]);
    expect(el.querySelector('dialog')).toBeNull();
  });
});
