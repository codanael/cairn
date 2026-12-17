import { DatePipe } from '@angular/common';
import { Component, inject, input, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { TicketSystemList } from './api';
import type { HistoryRow, Loadable } from './ci-detail';
import { changeTicketUrl } from './ticket-links';
import { TicketApi } from './ticket-api';

/**
 * The history of an item: each change of the item, of its relationships and of its contacts, newest first, with a
 * link to the item at that date. The item page reads the history (its Overview shows the last lines too) and gives
 * it here. The page loads this file on first use (`@defer`), so the first download does not grow. Phase 7 adds the
 * notes, files and tickets of the Activity tab next to it. The ticket of a change is a link to it when a default
 * ticket tool is set and the reference has the form of its references (ADR 0069).
 */
@Component({
  selector: 'app-ci-history',
  imports: [DatePipe, RouterLink],
  template: `
      <h2>History</h2>
      @switch (history().state) {
        @case ('loading') {
          <p class="message" role="status">Loading…</p>
        }
        @case ('error') {
          <p class="message error" role="alert">{{ errorOf(history()) }}</p>
        }
        @default {
          @if (versions().length === 0) {
            <p class="muted">No history is recorded.</p>
          } @else {
            <table>
              <caption class="visually-hidden">
                History of this item, newest first
              </caption>
              <thead>
                <tr>
                  <th scope="col">When</th>
                  <th scope="col">What changed</th>
                  <th scope="col">By</th>
                  <th scope="col">Reason</th>
                </tr>
              </thead>
              <tbody>
                @for (v of versions(); track v.key) {
                  <tr>
                    <td>
                      {{ v.at | date: 'yyyy-MM-dd HH:mm:ss' }}
                      <div>
                        <a [routerLink]="['/cis', ciId(), 'at']" [queryParams]="{ at: v.at }" [attr.aria-label]="'See the item at this date: ' + (v.at | date: 'yyyy-MM-dd HH:mm:ss')">See the item at this date</a>
                      </div>
                    </td>
                    <td>
                      @for (line of v.lines; track $index) {
                        <div [class.change-head]="$first">{{ line }}</div>
                      }
                    </td>
                    <td>{{ v.change_set.actor }}</td>
                    <td>
                      {{ v.change_set.reason ?? '—' }}
                      @if (v.change_set.ticket_ref; as ref) {
                        @if (ticketUrl(ref); as url) {
                          <span class="muted"> (<a [href]="url" rel="noreferrer">{{ ref }}</a>)</span>
                        } @else {
                          <span class="muted"> ({{ ref }})</span>
                        }
                      }
                    </td>
                  </tr>
                }
              </tbody>
            </table>
          }
        }
      }
  `,
})
export class CiHistory {
  readonly ciId = input.required<string>();
  /** The state of the read: loading, error, or ready. */
  readonly history = input.required<Loadable<HistoryRow[]>>();
  /** The rows, newest first. */
  readonly versions = input.required<HistoryRow[]>();

  private readonly systems = signal<TicketSystemList | null>(null);

  constructor() {
    // Without the ticket tools, the ticket of a change stays plain text.
    inject(TicketApi)
      .systems()
      .then(
        (s) => this.systems.set(s),
        () => this.systems.set(null),
      );
  }

  protected ticketUrl(ref: string): string | null {
    return changeTicketUrl(this.systems(), ref);
  }

  protected errorOf(section: Loadable<unknown>): string {
    return section.state === 'error' ? section.message : '';
  }
}
