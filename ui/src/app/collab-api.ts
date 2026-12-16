import { Injectable } from '@angular/core';
import { Link, LinkList, LinkPatch, Note, NotePage } from './api';
import { addLink } from './api/sdk/addLink.gen';
import { addNote } from './api/sdk/addNote.gen';
import { ciLinks } from './api/sdk/ciLinks.gen';
import { ciNotes } from './api/sdk/ciNotes.gen';
import { deleteLink } from './api/sdk/deleteLink.gen';
import { removeNote } from './api/sdk/removeNote.gen';
import { updateLink } from './api/sdk/updateLink.gen';
import { Change, changeHeaders, unwrap } from './api.service';

/**
 * The calls of the notes and web links of an item (roadmap 7.1, ADR 0067). Only the sections "Notes" and "Files and
 * links" of the item page use them, and those load on first view, so this file is not in the first download.
 */
@Injectable({ providedIn: 'root' })
export class CollabApi {
  /** A page of the notes of an item, newest first. */
  notes(ciId: string, limit: number, offset = 0): Promise<NotePage> {
    return unwrap(() => ciNotes({ path: { ci_id: ciId }, query: { limit, offset } }));
  }

  addNote(ciId: string, body: string, change: Change): Promise<Note> {
    return unwrap(() => addNote({ path: { ci_id: ciId }, body: { body }, headers: changeHeaders(change) }));
  }

  /** Remove a note: its text is erased, who and when stay. */
  removeNote(noteId: string, change: Change): Promise<Note> {
    return unwrap(() => removeNote({ path: { note_id: noteId }, headers: changeHeaders(change) }));
  }

  links(ciId: string): Promise<LinkList> {
    return unwrap(() => ciLinks({ path: { ci_id: ciId } }));
  }

  addLink(ciId: string, label: string, url: string, change: Change): Promise<Link> {
    return unwrap(() => addLink({ path: { ci_id: ciId }, body: { label, url }, headers: changeHeaders(change) }));
  }

  updateLink(linkId: string, body: LinkPatch, change: Change): Promise<Link> {
    return unwrap(() => updateLink({ path: { link_id: linkId }, body, headers: changeHeaders(change) }));
  }

  removeLink(linkId: string, change: Change): Promise<void> {
    return unwrap(() => deleteLink({ path: { link_id: linkId }, headers: changeHeaders(change) })).then(() => undefined);
  }
}
