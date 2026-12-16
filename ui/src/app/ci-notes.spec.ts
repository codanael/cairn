import { Type } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Link, Note, NotePage } from './api';
import { addressProblem, CiFiles } from './ci-files';
import { CiNotes, NOTES_PAGE, removedText } from './ci-notes';
import { SECTION_TAB, tabHolds } from './ci-tabs';
import { CollabApi } from './collab-api';
import { FakeApi, openForms, providers, settled } from './testing';

// The sections "Notes" and "Files and links" of the item page (phase 7 step 1, ADR 0067), in the tab Activity.

function note(id: string, extra: Partial<Note> = {}): Note {
  return {
    id,
    ci_id: '1',
    body: `note ${id}`,
    author: 'ana',
    created_at: '2026-12-01T10:00:00Z',
    removed: false,
    removed_at: null,
    removed_by: null,
    mine: false,
    may_remove: false,
    ...extra,
  };
}

function link(id: string, extra: Partial<Link> = {}): Link {
  return {
    id,
    ci_id: '1',
    label: `link ${id}`,
    url: `https://wiki.example/${id}`,
    created_by: 'ana',
    created_at: '2026-12-01T10:00:00Z',
    updated_by: 'ana',
    updated_at: '2026-12-01T10:00:00Z',
    row_version: 1,
    ...extra,
  };
}

class FakeCollab {
  page: NotePage = { total: 0, limit: NOTES_PAGE, offset: 0, may_add: true, items: [] };
  links: Link[] = [];
  asked: number[] = [];
  added: string[] = [];
  removed: string[] = [];
  addedLinks: string[] = [];

  notes(_ci: string, limit: number): Promise<NotePage> {
    this.asked.push(limit);
    return Promise.resolve(this.page);
  }
  addNote(_ci: string, body: string): Promise<Note> {
    this.added.push(body);
    return Promise.resolve(note('new', { body }));
  }
  removeNote(id: string): Promise<Note> {
    this.removed.push(id);
    return Promise.resolve(note(id, { removed: true, body: null }));
  }
  linksOf(): { ci_id: string; items: Link[] } {
    return { ci_id: '1', items: this.links };
  }
}

async function render<T>(component: Type<T>, collab: FakeCollab, inputs: Record<string, unknown> = {}) {
  const fake = {
    notes: (ci: string, limit: number) => collab.notes(ci, limit),
    addNote: (ci: string, body: string) => collab.addNote(ci, body),
    removeNote: (id: string) => collab.removeNote(id),
    links: () => Promise.resolve(collab.linksOf()),
    addLink: (_ci: string, label: string, url: string) => {
      collab.addedLinks.push(`${label} ${url}`);
      return Promise.resolve(link('new'));
    },
  };
  TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: CollabApi, useValue: fake }] });
  const fixture = TestBed.createComponent(component);
  fixture.componentRef.setInput('ciId', '1');
  for (const [name, value] of Object.entries(inputs)) {
    fixture.componentRef.setInput(name, value);
  }
  await settled(fixture);
  return { fixture, el: fixture.nativeElement as HTMLElement };
}

describe('Notes of an item', () => {
  it('shows the notes newest first, as Markdown with no HTML, with who and when', async () => {
    const collab = new FakeCollab();
    collab.page = { ...collab.page, total: 2, items: [note('2', { body: '**bold** <script>alert(1)</script>' }), note('1')] };
    const { el } = await render(CiNotes, collab);
    expect(el.querySelector('h2')?.textContent).toBe('Notes');
    const items = Array.from(el.querySelectorAll('#notes-list > li'));
    expect(items.length).toBe(2);
    expect(items[0].textContent).toContain('ana · 2026-12-01');
    expect(items[0].querySelector('strong')?.textContent).toBe('bold');
    expect(items[0].querySelector('script')).toBeNull();
    expect(items[0].textContent).toContain('<script>alert(1)</script>');
    expect(el.querySelector('#notes-older')).toBeNull();
  });

  it('shows who removed a note and when, and never its text', async () => {
    const collab = new FakeCollab();
    const gone = note('1', { body: null, removed: true, removed_by: 'rita', removed_at: '2026-12-02T08:30:00Z' });
    collab.page = { ...collab.page, total: 1, items: [gone] };
    const { el } = await render(CiNotes, collab);
    const line = el.querySelector('#notes-list > li')?.textContent ?? '';
    expect(line).toContain('Note removed by rita on 2026-12-02');
    expect(line).not.toContain('note 1');
    expect(removedText(gone, (at) => at.slice(0, 10))).toBe('Note removed by rita on 2026-12-02.');
  });

  it('adds a note behind "Add a note" only when the server says the person may', async () => {
    const collab = new FakeCollab();
    collab.page = { ...collab.page, may_add: false };
    let shown = await render(CiNotes, collab);
    expect(shown.el.querySelector('#note-add-open')).toBeNull();
    expect(shown.el.querySelector('#notes-none')?.textContent).toContain('No notes yet.');
    TestBed.resetTestingModule();

    collab.page = { ...collab.page, may_add: true };
    shown = await render(CiNotes, collab);
    expect(shown.el.querySelector('#note-body')).toBeNull();
    await openForms(shown.el, shown.fixture);
    const box = shown.el.querySelector<HTMLTextAreaElement>('#note-body');
    expect(box).not.toBeNull();
    shown.el.querySelector<HTMLFormElement>('form')?.dispatchEvent(new Event('submit'));
    await settled(shown.fixture);
    expect(shown.el.textContent).toContain('Write the note first.');
    expect(collab.added).toEqual([]);
    box!.value = 'Disk full';
    box!.dispatchEvent(new Event('input'));
    shown.el.querySelector<HTMLFormElement>('form')?.dispatchEvent(new Event('submit'));
    await settled(shown.fixture);
    expect(collab.added).toEqual(['Disk full']);
    expect(shown.el.querySelector('#note-body')).toBeNull();
  });

  it('removes a note after a question, only when the person may', async () => {
    const collab = new FakeCollab();
    collab.page = { ...collab.page, total: 2, items: [note('2', { may_remove: true, mine: true }), note('1')] };
    const { el, fixture } = await render(CiNotes, collab);
    expect(el.querySelector('#remove-note-1')).toBeNull();
    el.querySelector<HTMLButtonElement>('#remove-note-2')?.click();
    await settled(fixture);
    expect(el.querySelector('dialog')?.textContent).toContain('Its text is erased for good.');
    el.querySelector<HTMLFormElement>('dialog form')?.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(collab.removed).toEqual(['2']);
    expect(el.querySelector('dialog')).toBeNull();
  });

  it('asks for older notes a page at a time', async () => {
    const collab = new FakeCollab();
    collab.page = { ...collab.page, total: NOTES_PAGE + 1, items: Array.from({ length: NOTES_PAGE }, (_, i) => note(String(i))) };
    const { el, fixture } = await render(CiNotes, collab);
    el.querySelector<HTMLButtonElement>('#notes-older')?.click();
    await settled(fixture);
    expect(collab.asked).toEqual([NOTES_PAGE, 2 * NOTES_PAGE]);
  });
});

describe('Files and links of an item', () => {
  it('links only to http and https addresses', async () => {
    const collab = new FakeCollab();
    collab.links = [link('1'), link('2', { label: 'bad', url: 'javascript:alert(1)' })];
    const { el } = await render(CiFiles, collab);
    expect(el.querySelector('h2')?.textContent).toBe('Files and links');
    const anchors = Array.from(el.querySelectorAll('#links-table a'));
    expect(anchors.map((a) => a.getAttribute('href'))).toEqual(['https://wiki.example/1']);
    expect(el.querySelector('#links-table')?.textContent).toContain('bad');
    expect(el.querySelector('#link-add-open')).toBeNull();
    expect(el.querySelector('#change-link-1')).toBeNull();
  });

  it('refuses an address that is not http or https before it asks the server', async () => {
    expect(addressProblem('javascript:alert(1)')).toContain('must start with http:// or https://');
    expect(addressProblem('https://user@host/')).not.toBeNull();
    expect(addressProblem('https://host/a b')).not.toBeNull();
    expect(addressProblem('')).toBe('Give the address.');
    expect(addressProblem(' https://wiki.example/runbook ')).toBeNull();

    const collab = new FakeCollab();
    const { el, fixture } = await render(CiFiles, collab, { canWrite: true });
    expect(el.querySelector('#links-none')?.textContent).toContain('No web links are recorded.');
    await openForms(el, fixture);
    const set = (id: string, value: string) => {
      const field = el.querySelector<HTMLInputElement>(id)!;
      field.value = value;
      field.dispatchEvent(new Event('input'));
    };
    set('#link-label', 'Runbook');
    set('#link-url', 'javascript:alert(1)');
    el.querySelector<HTMLFormElement>('form')?.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(el.textContent).toContain('must start with http:// or https://');
    expect(collab.addedLinks).toEqual([]);
    set('#link-url', 'https://wiki.example/runbook');
    el.querySelector<HTMLFormElement>('form')?.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(collab.addedLinks).toEqual(['Runbook https://wiki.example/runbook']);
  });
});

describe('the tab of the notes and the links', () => {
  it('is Activity, and "All sections" holds them too', () => {
    expect(SECTION_TAB['notes']).toBe('activity');
    expect(SECTION_TAB['links']).toBe('activity');
    expect(tabHolds('activity', 'notes') && tabHolds('all', 'links')).toBe(true);
    expect(tabHolds('overview', 'notes')).toBe(false);
  });
});
