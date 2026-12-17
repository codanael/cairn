import { Injectable } from '@angular/core';
import { Attachment, AttachmentList, Link, LinkList, LinkPatch, Note, NotePage } from './api';
import { addAttachment } from './api/sdk/addAttachment.gen';
import { addLink } from './api/sdk/addLink.gen';
import { attachmentContent } from './api/sdk/attachmentContent.gen';
import { ciAttachments } from './api/sdk/ciAttachments.gen';
import { addNote } from './api/sdk/addNote.gen';
import { ciLinks } from './api/sdk/ciLinks.gen';
import { ciNotes } from './api/sdk/ciNotes.gen';
import { deleteLink } from './api/sdk/deleteLink.gen';
import { removeAttachment } from './api/sdk/removeAttachment.gen';
import { removeNote } from './api/sdk/removeNote.gen';
import { updateLink } from './api/sdk/updateLink.gen';
import { Change, changeHeaders, unwrap } from './api.service';

/**
 * The calls of the notes, web links and files of an item (roadmap 7.1, ADR 0067, ADR 0068). Only the sections "Notes" and "Files and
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

  /** The files of an item, newest first, without their content. */
  files(ciId: string): Promise<AttachmentList> {
    return unwrap(() => ciAttachments({ path: { ci_id: ciId } }));
  }

  /** Add a file: its bytes are the body; the server finds its type and may scan it. */
  addFile(ciId: string, file: Blob, name: string, change: Change): Promise<Attachment> {
    return unwrap(() => addAttachment({ path: { ci_id: ciId }, query: { name }, body: file, headers: changeHeaders(change) }));
  }

  /**
   * The content of a file, through the generated client (the bearer token, a 401 and the errors as for every call),
   * to save it with `saveFile`: a plain link would go without the token.
   */
  fileContent(id: string): Promise<Blob> {
    return unwrap(() => attachmentContent({ query: { id }, parseAs: 'blob' }));
  }

  /** Remove a file: it is no longer listed; who removed it and when stay. */
  removeFile(id: string, change: Change): Promise<void> {
    return unwrap(() => removeAttachment({ path: { attachment_id: id }, headers: changeHeaders(change) })).then(() => undefined);
  }
}
