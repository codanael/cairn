import { Injectable } from '@angular/core';
import { ListEventsData, NotifyEventPage } from './api';
import { listEvents } from './api/sdk/listEvents.gen';
import { unwrap } from './api.service';

/** The filters of `GET /events`. */
export type EventQuery = NonNullable<ListEventsData['query']>;

/**
 * The calls of the module notify (roadmap 7.2, ADR 0070): the events. Only the page "Events" uses them, and it loads
 * on first use, so this file is not in the first download.
 */
@Injectable({ providedIn: 'root' })
export class NotifyApi {
  /** A page of the events the person reads, newest first. */
  events(query: EventQuery): Promise<NotifyEventPage> {
    return unwrap(() => listEvents({ query }));
  }
}
