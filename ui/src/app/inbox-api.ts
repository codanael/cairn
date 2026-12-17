import { Injectable } from '@angular/core';
import { ListNotificationsData, MarkRead, Marked, NotificationPage } from './api';
import { unwrap } from './api.service';
import { listNotifications } from './api/sdk/listNotifications.gen';
import { markNotificationsRead } from './api/sdk/markNotificationsRead.gen';

export type InboxQuery = NonNullable<ListNotificationsData['query']>;

/**
 * The calls of the notifications in Cairn (ADR 0073), for the panel of the bell and the page "Notifications". Both load
 * on first use, so this file is not in the first download (the count of the bell is in `bell.ts`).
 */
@Injectable({ providedIn: 'root' })
export class InboxApi {
  /** A page of the person's own lines, newest first, with the count of their unread lines. */
  list(query: InboxQuery): Promise<NotificationPage> {
    return unwrap(() => listNotifications({ query }));
  }

  /** Marks some lines read (`ids`) or all of them (`all: true`). */
  markRead(body: MarkRead): Promise<Marked> {
    return unwrap(() => markNotificationsRead({ body }));
  }
}
