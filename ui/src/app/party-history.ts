import { DatePipe } from '@angular/common';
import { Component, effect, inject, input, signal, untracked } from '@angular/core';
import { PartyVersion } from './api';
import { ApiError } from './api.service';
import { PartyApi } from './party-api';
import { errorText } from './format';
import { describePartyChange } from './party';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { Table, TableScroll } from './ui/table';

/** The history of an organization, team or person, newest first. `version` changes reload it after a save. */
@Component({
  selector: 'app-party-history',
  imports: [DatePipe, Loading, Message, Table, TableScroll],
  template: `
    <h2>History</h2>
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (versions(); as list) {
      @if (list.length === 0) {
        <p class="muted">No history is recorded.</p>
      } @else {
        <div appTableScroll [label]="caption()">
        <table appTable>
          <caption class="visually-hidden">
            {{ caption() }}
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
            @for (v of list; track v.entity_id + '-' + v.version) {
              <tr>
                <td>{{ v.at | date: 'yyyy-MM-dd HH:mm:ss' }}</td>
                <td class="is-wrap">
                  @for (line of describe(v); track $index) {
                    <div [class.change-head]="$first">{{ line }}</div>
                  }
                </td>
                <td>{{ v.change_set.actor }}</td>
                <td class="is-wrap">
                  {{ v.change_set.reason ?? '—' }}
                  @if (v.change_set.ticket_ref) {
                    <span class="muted"> ({{ v.change_set.ticket_ref }})</span>
                  }
                </td>
              </tr>
            }
          </tbody>
        </table>
        </div>
      }
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class PartyHistory {
  readonly partyId = input.required<string>();
  /** Bumped by the page after a change, to read the history again. */
  readonly version = input(0);
  readonly caption = input('History, newest first');

  private readonly party = inject(PartyApi);
  protected readonly versions = signal<PartyVersion[] | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly describe = describePartyChange;
  private latest = 0;

  constructor() {
    effect(() => {
      const id = this.partyId();
      this.version();
      untracked(() => void this.load(id));
    });
  }

  private async load(id: string): Promise<void> {
    const ticket = ++this.latest;
    try {
      const versions = await this.party.partyHistory(id);
      if (ticket === this.latest) {
        this.versions.set([...versions].reverse());
        this.error.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The history'));
      }
    }
  }
}
