import { DatePipe } from '@angular/common';
import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { RouterLink } from '@angular/router';
import { TeamDetail as Detail, TeamMember } from './api';
import { ApiError } from './api.service';
import { PartyApi } from './party-api';
import { Auth } from './auth';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { errorText } from './format';
import { mayChangeParties, partySaveError } from './party';
import { PartyContacts } from './party-contacts';
import { PartyHistory } from './party-history';
import { PersonPicker } from './person-picker';
import { DetailLayout } from './ui/detail-layout';
import { Facts } from './ui/facts';
import { Field, FieldControl } from './ui/field';
import { Form } from './ui/form';
import { FormActions } from './ui/form-actions';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Section } from './ui/section';
import { SectionNav } from './ui/section-nav';
import { Table, TableScroll } from './ui/table';

/** A team: its organization, its members (add, change the role, remove) and its history. */
@Component({
  selector: 'app-team-detail',
  imports: [DatePipe, RouterLink, ChangeFields, DetailLayout, Facts, Field, FieldControl, Form, FormActions, Loading, Message, PageHeader, PartyHistory, PartyContacts, PersonPicker, Section, SectionNav, Table, TableScroll],
  host: { class: 'c-page--detail' },
  styles: `
    .c-team-add { margin-top: var(--space-6); }
  `,
  template: `
    <p class="c-back"><a routerLink="/teams">← All teams</a></p>
    @if (failure(); as message) {
      <header appPageHeader heading="Team"></header>
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (team(); as t) {
      <header appPageHeader [heading]="t.name">
        <ng-container ngProjectAs="[pageMeta]">
          @if (!t.active) {
            <span>Inactive</span>
          }
        </ng-container>
        <ng-container ngProjectAs="[pageActions]">
          @if (canWrite()) {
            @if (t.active) {
              <button type="button" (click)="setActive(t, false)" [disabled]="busy()">Deactivate</button>
              <a class="c-btn c-btn--primary" [routerLink]="['/teams', t.id, 'edit']">Edit</a>
            } @else {
              <button type="button" (click)="setActive(t, true)" [disabled]="busy()">Activate</button>
            }
          }
        </ng-container>
      </header>
      @if (actionError(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      }
      <nav appSectionNav [root]="main"></nav>
      <div appDetailLayout>
        <aside class="c-detail__side" aria-label="Key facts">
          <dl appFacts [stack]="true">
            @if (!t.active) {
              <dt>Status</dt>
              <dd>Inactive</dd>
            }
            <dt>Organization</dt>
            <dd><a [routerLink]="['/organizations', t.organization.id]">{{ t.organization.name }}</a></dd>
            @if (t.external_id) {
              <dt>Directory id</dt>
              <dd>{{ t.external_id }}</dd>
            }
            <dt>Last update</dt>
            <dd>{{ t.updated_at | date: 'yyyy-MM-dd HH:mm' }}</dd>
          </dl>
        </aside>
        <div class="c-detail__main" #main>
          <section appSection id="members">
            <h2>Members</h2>
            @if (t.members.length === 0) {
              <p class="muted">This team has no members.</p>
            } @else {
              <div appTableScroll label="Members of this team">
                <table appTable>
                  <caption class="visually-hidden">Members of this team</caption>
                  <thead>
                    <tr>
                      <th scope="col">Name</th>
                      <th scope="col">Role</th>
                      @if (canWrite()) {
                        <th scope="col"><span class="visually-hidden">Actions</span></th>
                      }
                    </tr>
                  </thead>
                  <tbody>
                    @for (m of t.members; track m.id) {
                      <tr>
                        <th scope="row">
                          <a class="c-table__primary" [routerLink]="['/people', m.person.id]">{{ m.person.name }}</a>
                          @if (!m.person.active) {
                            <span class="muted"> (inactive)</span>
                          }
                        </th>
                        <td>{{ m.role === 'lead' ? 'Lead' : 'Member' }}</td>
                        @if (canWrite()) {
                          <td>
                            <button type="button" class="link" (click)="setRole(t, m)" [disabled]="busy()"
                              [attr.aria-label]="(m.role === 'lead' ? 'Make member: ' : 'Make lead: ') + m.person.name">
                              {{ m.role === 'lead' ? 'Make member' : 'Make lead' }}
                            </button>
                            <button type="button" class="link" (click)="remove(t, m)" [disabled]="busy()" [attr.aria-label]="'Remove ' + m.person.name">
                              Remove
                            </button>
                          </td>
                        }
                      </tr>
                    }
                  </tbody>
                </table>
              </div>
            }

            @if (canWrite() && t.active) {
              <form appForm class="c-team-add" (submit)="add($event, t)" novalidate aria-labelledby="add-title">
                <h3 id="add-title">Add a member</h3>
                <app-person-picker label="Person" prefix="m-person" [exclude]="memberIds()" [(value)]="newMember" />
                <div appField label="Role" for="m-role">
                  <select id="m-role" appControl #rl (change)="newRole.set(rl.value === 'lead' ? 'lead' : 'member')">
                    <option value="member" [selected]="newRole() === 'member'">Member</option>
                    <option value="lead" [selected]="newRole() === 'lead'">Lead</option>
                  </select>
                </div>
                <app-change-fields prefix="m" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
                @if (addError(); as message) {
                  <p appMessage kind="error" role="alert">{{ message }}</p>
                }
                <div appFormActions>
                  <button type="submit" class="primary" [disabled]="busy()">Add</button>
                </div>
              </form>
            }
          </section>

          <section appSection id="owned-items">
            <app-party-contacts kind="team" [partyId]="t.id" />
          </section>

          <section appSection id="history">
            <app-party-history [partyId]="t.id" [version]="historyVersion()" caption="History of this team, newest first" />
          </section>
        </div>
      </div>
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class TeamDetail {
  readonly id = input.required<string>();

  private readonly party = inject(PartyApi);
  private readonly title = inject(Title);
  private readonly auth = inject(Auth);
  private readonly writer = inject(Author);
  protected readonly canWrite = computed(() => mayChangeParties(this.auth));

  protected readonly team = signal<Detail | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly actionError = signal<string | null>(null);
  protected readonly addError = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly newMember = signal<string | null>(null);
  protected readonly newRole = signal<'member' | 'lead'>('member');
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly historyVersion = signal(0);
  protected readonly memberIds = computed(() => (this.team()?.members ?? []).map((m) => m.person.id));
  private latest = 0;

  constructor() {
    effect(() => {
      const id = this.id();
      untracked(() => void this.load(id));
    });
  }

  private change() {
    this.writer.remember(this.author());
    return { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
  }

  protected async setActive(t: Detail, active: boolean): Promise<void> {
    await this.run(this.actionError, 'The team', () => this.party.updateTeam(t.id, { active, row_version: t.row_version }, this.change()));
  }

  protected async setRole(t: Detail, m: TeamMember): Promise<void> {
    const role = m.role === 'lead' ? 'member' : 'lead';
    await this.run(this.actionError, 'The role', () => this.party.setTeamRole(t.id, m.person.id, role, m.row_version, this.change()));
  }

  protected async remove(t: Detail, m: TeamMember): Promise<void> {
    await this.run(this.actionError, 'The removal', () => this.party.removeTeamMember(t.id, m.person.id, this.change()));
  }

  protected async add(event: Event, t: Detail): Promise<void> {
    event.preventDefault();
    const person = this.newMember();
    if (!person) {
      this.addError.set('Choose a person first.');
      return;
    }
    const done = await this.run(this.addError, 'The new member', () =>
      this.party.addTeamMember(t.id, { person_id: person, role: this.newRole() }, this.change()),
    );
    if (done) {
      this.newMember.set(null);
      this.newRole.set('member');
    }
  }

  private async run(error: typeof this.actionError, what: string, action: () => Promise<unknown>): Promise<boolean> {
    if (this.busy()) {
      return false;
    }
    this.busy.set(true);
    this.actionError.set(null);
    this.addError.set(null);
    try {
      await action();
      this.reason.set('');
      this.ticket.set('');
      await this.load(this.id());
      return true;
    } catch (e) {
      error.set(partySaveError(e, what, 'this person is in the team already.'));
      return false;
    } finally {
      this.busy.set(false);
    }
  }

  private async load(id: string): Promise<void> {
    const ticket = ++this.latest;
    this.title.setTitle('Team · Cairn');
    try {
      const team = await this.party.getTeam(id);
      if (ticket === this.latest) {
        this.team.set(team);
        this.failure.set(null);
        this.historyVersion.update((v) => v + 1);
        this.title.setTitle(`${team.name} · Cairn`);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.team.set(null);
        this.failure.set(errorText(e instanceof ApiError ? e.status : null, 'This team'));
      }
    }
  }
}
