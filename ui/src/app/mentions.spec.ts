import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Note, NotePage, Notification, PersonPage } from './api';
import { PartyQuery } from './api.service';
import { CiNotes, NOTES_PAGE } from './ci-notes';
import { CollabApi } from './collab-api';
import { InboxApi } from './inbox-api';
import { parseMarkdown } from './markdown';
import { MENTION, mentionParts, mentionsIn } from './mentions';
import { insertMention, mentionable, mentionQuery, MentionPicker } from './mention-picker';
import { mentionText, noteFragment, notificationSource } from './notification-text';
import { BellPanel } from './notifications-panel';
import { FakeApi, providers, settled } from './testing';
import { UNREAD_COUNT } from './bell';

// Phase 7 step 9 (ADR 0075): `@username` in notes, the person picker, the mention as a link, the notification.

const JDOE = 'p-jdoe';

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
    mentions: [],
    ...extra,
  };
}

class PeopleApi extends FakeApi {
  queries: PartyQuery[] = [];
  listPeople(query: PartyQuery): Promise<PersonPage> {
    this.queries.push(query);
    const items = [
      { id: JDOE, name: 'John Doe', email: null, active: true, organization: { id: 'o', name: 'Alpha Retail', active: true }, username: 'jdoe' },
      { id: 'p-odd', name: 'Odd Name', email: null, active: true, organization: null, username: 'odd name' },
    ];
    return Promise.resolve({ items, total: items.length, limit: 8, offset: 0 });
  }
}

describe('the names of a mention', () => {
  it('follows the rule of collab.mention_names', () => {
    const text = '@Ann, (@bob) a@carl.example x@ @dan. @e.f_g- **@hal** `@ivy` @-no @_no mid@no /@no';
    expect([...text.matchAll(MENTION)].map((m) => m[1].toLowerCase())).toEqual(['ann', 'bob', 'dan', 'e.f_g', 'hal', 'ivy']);
  });

  it('links only the names the server resolved, never in code, and keeps the rest as text', () => {
    const people = new Map([['jdoe', JDOE]]);
    expect(mentionParts('ask @JDoe and @ghost.', people)).toEqual([
      { kind: 'text', text: 'ask ' },
      { kind: 'mention', text: '@JDoe', person: JDOE },
      { kind: 'text', text: ' and @ghost.' },
    ]);
    const blocks = parseMarkdown('@jdoe `@jdoe`\n\n```\n@jdoe\n```', mentionsIn(people));
    expect(blocks[0]).toEqual({ kind: 'paragraph', parts: [{ kind: 'mention', text: '@jdoe', person: JDOE }, { kind: 'text', text: ' ' }, { kind: 'code', text: '@jdoe' }] });
    expect(blocks[1]).toEqual({ kind: 'code', text: '@jdoe' });
    expect(parseMarkdown('@jdoe')[0]).toEqual({ kind: 'paragraph', parts: [{ kind: 'text', text: '@jdoe' }] });
  });

  it('reads the character before @ in the text as written, as the server does', () => {
    const people = new Map([['ana', JDOE]]);
    const linked = (text: string) =>
      parseMarkdown(text, mentionsIn(people)).flatMap((b) => (b.kind === 'paragraph' ? b.parts : [])).filter((p) => p.kind === 'mention').map((p) => p.text);
    const server = (text: string) => [...text.matchAll(MENTION)].map((m) => `@${m[1]}`);
    for (const text of ['_x_@ana', '**x**@ana', '*x*@ana', '`x`@ana', '[w](https://w.example)@ana', 'x @ana']) {
      expect(linked(text)).toEqual(server(text).filter((n) => people.has(n.slice(1).toLowerCase())));
    }
    expect(linked('_x_@ana')).toEqual([]);
    expect(linked('**x**@ana')).toEqual(['@ana']);
  });

  it('finds the mention being typed and inserts the user name', () => {
    expect(mentionQuery('hi @jd', 6)).toEqual({ start: 3, query: 'jd' });
    expect(mentionQuery('hi @', 4)).toEqual({ start: 3, query: '' });
    expect(mentionQuery('mail a@jd', 9)).toBeNull();
    expect(mentionQuery('hi @jd now', 10)).toBeNull();
    expect(insertMention('hi @jd, ok', 3, 6, 'jdoe')).toEqual({ text: 'hi @jdoe , ok', caret: 9 });
    expect(insertMention('hi @jd', 3, 6, 'jdoe')).toEqual({ text: 'hi @jdoe ', caret: 9 });
    expect(mentionable('jdoe')).toBe(true);
    expect(mentionable('odd name')).toBe(false);
    expect(mentionable(null)).toBe(false);
  });
});

@Component({
  imports: [MentionPicker],
  template: `<textarea id="box" #box [value]="text()" (input)="text.set(box.value)"></textarea><app-mention-picker [field]="box" />`,
})
class Host {
  readonly text = signal('');
}

describe('the person picker of the note editor', () => {
  it('suggests people with a user name when @ is typed, and Down then Enter inserts one', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const api = new PeopleApi();
      TestBed.configureTestingModule({ providers: providers(api) });
      const fixture = TestBed.createComponent(Host);
      document.body.appendChild(fixture.nativeElement);
      await settled(fixture);
      const el = fixture.nativeElement as HTMLElement;
      const box = el.querySelector<HTMLTextAreaElement>('#box')!;
      box.focus();
      box.value = 'Look @jd';
      box.setSelectionRange(8, 8);
      box.dispatchEvent(new Event('input'));
      await vi.advanceTimersByTimeAsync(300);
      await settled(fixture);
      expect(api.queries).toEqual([{ q: 'jd', with_username: true, limit: 8 }]);
      const options = [...el.querySelectorAll('[role=option]')];
      expect(options.map((o) => o.textContent?.replace(/\s+/g, ' ').trim())).toEqual(['John Doe, @jdoe, Alpha Retail']);
      expect(box.getAttribute('aria-controls')).toBe(el.querySelector('[role=listbox]')?.id);
      expect(box.getAttribute('aria-activedescendant')).toBe(options[0].id);
      expect(el.querySelector('[aria-live]')?.textContent).toContain('1 person found');
      box.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown' }));
      const enter = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true });
      box.dispatchEvent(enter);
      await settled(fixture);
      expect(enter.defaultPrevented).toBe(true);
      expect(fixture.componentInstance.text()).toBe('Look @jdoe ');
      expect(el.querySelector('[role=listbox]')?.hasAttribute('hidden')).toBe(true);
      expect(box.hasAttribute('aria-activedescendant')).toBe(false);

      // Escape closes the list only.
      box.value = 'Look @jdoe and @j';
      box.setSelectionRange(17, 17);
      box.dispatchEvent(new Event('input'));
      await vi.advanceTimersByTimeAsync(300);
      await settled(fixture);
      expect(el.querySelector('[role=listbox]')?.hasAttribute('hidden')).toBe(false);
      const escape = new KeyboardEvent('keydown', { key: 'Escape', cancelable: true });
      box.dispatchEvent(escape);
      await settled(fixture);
      expect(escape.defaultPrevented).toBe(true);
      expect(el.querySelector('[role=listbox]')?.hasAttribute('hidden')).toBe(true);
      fixture.nativeElement.remove();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('a note with mentions', () => {
  it('shows a resolved mention as a link to the person, an unknown one as text, and has the anchor of the note', async () => {
    const page: NotePage = {
      total: 1,
      limit: NOTES_PAGE,
      offset: 0,
      may_add: false,
      items: [note('n1', { body: 'Ask @jdoe or @ghost', mentions: [{ person_id: JDOE, username: 'jdoe', name: 'John Doe' }] })],
    };
    TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: CollabApi, useValue: { notes: () => Promise.resolve(page) } }] });
    const fixture = TestBed.createComponent(CiNotes);
    fixture.componentRef.setInput('ciId', '1');
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    const item = el.querySelector('#note-n1')!;
    expect(item).not.toBeNull();
    const links = [...item.querySelectorAll('.markdown a')];
    expect(links.map((a) => [a.textContent, a.getAttribute('href')])).toEqual([['@jdoe', `/people/${JDOE}`]]);
    expect(item.textContent).toContain('or @ghost');
  });
});

describe('a mention notification', () => {
  const mention: Notification = {
    id: 3,
    kind: 'mention',
    created_at: '2026-12-17T10:00:00Z',
    read_at: null,
    organization: { id: 'org-a', name: 'Alpha Retail' },
    ci_id: 'ci-1',
    item_count: 1,
    change_set_id: 9,
    params: { note_id: '0190a0a0-0000-7000-8000-000000000001', actor: 'ana', item: { name: 'pay-api', class: 'application' } },
  };

  it('says who mentioned the person and links to the note on the tab Activity', async () => {
    expect(mentionText(mention)).toBe('ana mentioned you in a note on');
    expect(notificationSource(mention)).toBe('A mention');
    expect(noteFragment(mention)).toBe('note-0190a0a0-0000-7000-8000-000000000001');
    expect(noteFragment({ ...mention, params: { note_id: 'x"><' } })).toBeNull();
    expect(noteFragment({ ...mention, kind: 'trigger' })).toBeNull();

    const inbox = { list: () => Promise.resolve({ limit: 8, offset: 0, more: false, unread: 1, items: [mention] }), markRead: () => Promise.resolve({ marked: 1, unread: 0 }) };
    TestBed.configureTestingModule({
      providers: [...providers(new FakeApi()), { provide: UNREAD_COUNT, useValue: () => Promise.resolve({ person: true, unread: 1 }) }, { provide: InboxApi, useValue: inbox }],
    });
    const fixture = TestBed.createComponent(BellPanel);
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    const line = el.querySelector('li')!;
    expect(line.textContent?.replace(/\s+/g, ' ')).toContain('ana mentioned you in a note on pay-api.');
    expect(line.querySelector('a')?.getAttribute('href')).toBe('/cis/ci-1?tab=activity#note-0190a0a0-0000-7000-8000-000000000001');
  });
});
