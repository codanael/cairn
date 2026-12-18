import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { Note, NotePage } from './api';
import { CiNotes, NOTES_MOST, NOTES_REACH, noteOfFragment } from './ci-notes';
import { CollabApi } from './collab-api';
import { FakeApi, providers, settled } from './testing';
import { whenDrawn } from './ui/later';

// The link of a mention notification (`?tab=activity#note-<id>`, ADR 0075): the notes are read until the note is
// shown, then it comes into view and takes the focus.

function note(id: string): Note {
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
  };
}

/** `count` notes, newest first (`n<count>` ... `n1`); the server answers its slice of them. */
function server(count: number) {
  const all = Array.from({ length: count }, (_, i) => note(`n${count - i}`));
  const asked: [number, number][] = [];
  const fake = {
    asked,
    notes: (_ci: string, limit: number, offset = 0): Promise<NotePage> => {
      asked.push([limit, offset]);
      if (limit > NOTES_MOST) {
        return Promise.reject(new Error(`limit ${limit} is more than the server allows`));
      }
      return Promise.resolve({ total: all.length, limit, offset, may_add: false, items: all.slice(offset, offset + limit) });
    },
  };
  return fake;
}

async function open(url: string, collab: ReturnType<typeof server>) {
  TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: CollabApi, useValue: collab }] });
  await TestBed.inject(Router).navigateByUrl(url);
  const fixture = TestBed.createComponent(CiNotes);
  fixture.componentRef.setInput('ciId', '1');
  await until(fixture, () => !!fixture.nativeElement.querySelector('#notes-list, #notes-none'));
  return { fixture, el: fixture.nativeElement as HTMLElement };
}

/** Lets the page work (answers, drawing, `whenDrawn`) until `done` is true; fails after 50 rounds. */
async function until(fixture: { whenStable(): Promise<unknown>; detectChanges(): void }, done: () => boolean): Promise<void> {
  for (let round = 0; round < 50 && !done(); round++) {
    await settled(fixture);
    await new Promise<void>((resolve) => whenDrawn(resolve));
  }
  expect(done()).toBe(true);
}

describe('The link to a note', () => {
  it('reads the fragment note-<id> only', () => {
    expect(noteOfFragment('note-abc')).toBe('abc');
    expect(noteOfFragment('note-')).toBeNull();
    expect(noteOfFragment('contacts')).toBeNull();
    expect(noteOfFragment(null)).toBeNull();
  });

  it('reads older pages until the note is shown, then focuses it', async () => {
    const collab = server(300);
    const { fixture, el } = await open('/#note-n20', collab);
    await until(fixture, () => document.activeElement?.id === 'note-n20');
    expect(el.querySelectorAll('#notes-list > li').length).toBeGreaterThanOrEqual(281);
    expect(collab.asked.every(([limit]) => limit <= NOTES_MOST)).toBe(true);
    expect(el.querySelector('#notes-missing')).toBeNull();
  });

  it('focuses a note of the first page at once, and another one after a link followed on the page', async () => {
    const collab = server(10);
    const { fixture } = await open('/#note-n9', collab);
    await until(fixture, () => document.activeElement?.id === 'note-n9');
    expect(collab.asked.length).toBe(1);
    await TestBed.inject(Router).navigateByUrl('/#note-n2');
    await until(fixture, () => document.activeElement?.id === 'note-n2');
  });

  it(`stops after ${NOTES_REACH} notes with a short message`, async () => {
    const collab = server(NOTES_REACH + 50);
    const { fixture, el } = await open('/#note-n3', collab);
    await until(fixture, () => !!el.querySelector('#notes-missing'));
    expect(el.querySelector('#notes-missing')?.textContent).toContain('not among the 1,000 newest notes');
    expect(el.querySelectorAll('#notes-list > li').length).toBe(NOTES_REACH);
  });

  it('says so when the item has no such note', async () => {
    const collab = server(5);
    const { fixture, el } = await open('/#note-other', collab);
    await until(fixture, () => !!el.querySelector('#notes-missing'));
    expect(el.querySelector('#notes-missing')?.textContent).toContain('not found on this item');
  });
});
