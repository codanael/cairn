import { Component, effect, inject, input, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { PartyContact } from './api';
import { ApiError } from './api.service';
import { PartyApi } from './party-api';
import { errorText } from './format';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { Crit, OrgTag } from './ui/status';
import { Table, TableScroll } from './ui/table';

/** "Owned items": the items a person (also through their teams) or a team has a role on, by role then name. */
@Component({
  selector: 'app-party-contacts',
  imports: [RouterLink, Crit, Loading, Message, OrgTag, Table, TableScroll],
  template: `
    <h2>Owned items</h2>
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (contacts(); as list) {
      @if (list.length === 0) {
        <p class="muted">{{ kind() === 'team' ? 'This team has' : 'This person has' }} no role on any item.</p>
      } @else {
        <div appTableScroll [label]="'Items ' + (kind() === 'team' ? 'this team' : 'this person') + ' has a role on'">
        <table appTable>
          <caption class="visually-hidden">Items {{ kind() === 'team' ? 'this team' : 'this person' }} has a role on</caption>
          <thead>
            <tr>
              <th scope="col">Item</th>
              <th scope="col">Class</th>
              <th scope="col">Role</th>
              <th scope="col">Criticality</th>
              <th scope="col">Organization</th>
            </tr>
          </thead>
          <tbody>
            @for (c of list; track c.id) {
              <tr>
                <th scope="row"><a class="c-truncate c-table__primary" [routerLink]="['/cis', c.ci.id]">{{ c.ci.name }}</a></th>
                <td>{{ c.ci.class_label }}</td>
                <td>
                  {{ c.role_label }}
                  @if (c.via_team; as t) {
                    <span class="muted"> · through <a [routerLink]="['/teams', t.id]">{{ t.name }}</a></span>
                  }
                </td>
                <td><span [appCrit]="c.ci.criticality"></span></td>
                <td>
                  @if (c.ci.organization_name; as org) {
                    <span [appOrg]="org"></span>
                  } @else {
                    —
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
export class PartyContacts {
  readonly kind = input.required<'person' | 'team'>();
  readonly partyId = input.required<string>();

  private readonly party = inject(PartyApi);
  protected readonly contacts = signal<PartyContact[] | null>(null);
  protected readonly error = signal<string | null>(null);
  private latest = 0;

  constructor() {
    effect(() => {
      const kind = this.kind();
      const id = this.partyId();
      untracked(() => void this.load(kind, id));
    });
  }

  private async load(kind: 'person' | 'team', id: string): Promise<void> {
    const ticket = ++this.latest;
    try {
      const list = await this.party.partyContacts(kind, id);
      if (ticket === this.latest) {
        this.contacts.set(list);
        this.error.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.contacts.set(null);
        this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The owned items'));
      }
    }
  }
}
