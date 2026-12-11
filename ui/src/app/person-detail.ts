import { DatePipe } from '@angular/common';
import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { RouterLink } from '@angular/router';
import { PersonDetail as Detail } from './api';
import { ApiError } from './api.service';
import { PartyApi } from './party-api';
import { AccessApi } from './access-api';
import { Auth } from './auth';
import { Author } from './author';
import { errorText } from './format';
import { mayChangeParties, partySaveError } from './party';
import { PartyContacts } from './party-contacts';
import { PartyHistory } from './party-history';
import { overseers } from './access';

/** A person: organization, manager, teams, the people they manage, and their history. */
@Component({
  selector: 'app-person-detail',
  imports: [DatePipe, RouterLink, PartyHistory, PartyContacts],
  template: `
    <p><a routerLink="/people">← All people</a></p>
    @if (failure(); as message) {
      <h1>Person</h1>
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (person(); as p) {
      <h1>{{ p.name }}</h1>
      @if (canWrite()) {
        <div class="actions">
          @if (p.active) {
            <a [routerLink]="['/people', p.id, 'edit']">Edit</a>
            <button type="button" (click)="setActive(p, false)" [disabled]="busy()">Deactivate</button>
          } @else {
            <button type="button" (click)="setActive(p, true)" [disabled]="busy()">Activate</button>
          }
        </div>
      }
      @if (actionError(); as message) {
        <p class="message error" role="alert">{{ message }}</p>
      }
      <dl class="facts">
        @if (!p.active) {
          <dt>Status</dt>
          <dd>Inactive</dd>
        }
        <dt>Email</dt>
        <dd>{{ p.email ?? '—' }}</dd>
        <dt>Organization</dt>
        <dd>
          @if (p.organization; as o) {
            <a [routerLink]="['/organizations', o.id]">{{ o.name }}</a>
          } @else {
            —
          }
        </dd>
        <dt>Manager</dt>
        <dd>
          @if (p.manager; as m) {
            <a [routerLink]="['/people', m.id]">{{ m.name }}</a>
            @if (!m.active) {
              <span class="muted"> (inactive)</span>
            }
          } @else {
            —
          }
        </dd>
        @if (p.username) {
          <dt>Account</dt>
          <dd>{{ p.username }}</dd>
        }
        @if (p.external_id) {
          <dt>Directory id</dt>
          <dd>{{ p.external_id }}</dd>
        }
        @if (overseerOf().length > 0) {
          <dt>Overseer of</dt>
          <dd>{{ overseerOf().join(', ') }}</dd>
        }
        <dt>Last update</dt>
        <dd>{{ p.updated_at | date: 'yyyy-MM-dd HH:mm' }}</dd>
      </dl>

      <h2>Teams</h2>
      @if (p.teams.length === 0) {
        <p class="muted">Not in a team.</p>
      } @else {
        <ul>
          @for (t of p.teams; track t.team.id) {
            <li>
              <a [routerLink]="['/teams', t.team.id]">{{ t.team.name }}</a>
              <span class="muted"> · {{ t.organization.name }}{{ t.role === 'lead' ? ' · lead' : '' }}</span>
            </li>
          }
        </ul>
      }

      <h2>Manages</h2>
      @if (p.reports.length === 0) {
        <p class="muted">Nobody.</p>
      } @else {
        <ul>
          @for (r of p.reports; track r.id) {
            <li><a [routerLink]="['/people', r.id]">{{ r.name }}</a></li>
          }
        </ul>
      }

      <app-party-contacts kind="person" [partyId]="p.id" />

      <app-party-history [partyId]="p.id" [version]="historyVersion()" caption="History of this person, newest first" />
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class PersonDetail {
  readonly id = input.required<string>();

  private readonly party = inject(PartyApi);
  private readonly access = inject(AccessApi);
  private readonly title = inject(Title);
  private readonly auth = inject(Auth);
  private readonly writer = inject(Author);
  protected readonly canWrite = computed(() => mayChangeParties(this.auth));

  protected readonly person = signal<Detail | null>(null);
  protected readonly overseerOf = signal<string[]>([]);
  protected readonly failure = signal<string | null>(null);
  protected readonly actionError = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly historyVersion = signal(0);
  private latest = 0;

  constructor() {
    effect(() => {
      const id = this.id();
      untracked(() => void this.load(id));
    });
  }

  protected async setActive(p: Detail, active: boolean): Promise<void> {
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.actionError.set(null);
    try {
      await this.party.updatePerson(p.id, { active, row_version: p.row_version }, { actor: this.writer.name() });
      await this.load(p.id);
    } catch (e) {
      this.actionError.set(partySaveError(e, 'The person', 'this account or id is used by someone else.'));
    } finally {
      this.busy.set(false);
    }
  }

  /** The organizations this person oversees (grants of level `overseer`), by name; empty when they cannot be read. */
  private async loadOverseer(id: string, ticket: number): Promise<void> {
    let names: string[];
    try {
      names = overseers(await this.access.grants(id)).flatMap((o) => o.organizations);
    } catch {
      names = [];
    }
    if (ticket === this.latest) {
      this.overseerOf.set(names);
    }
  }

  private async load(id: string): Promise<void> {
    const ticket = ++this.latest;
    this.title.setTitle('Person · Cairn');
    void this.loadOverseer(id, ticket);
    try {
      const person = await this.party.getPerson(id);
      if (ticket === this.latest) {
        this.person.set(person);
        this.failure.set(null);
        this.historyVersion.update((v) => v + 1);
        this.title.setTitle(`${person.name} · Cairn`);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.person.set(null);
        this.failure.set(errorText(e instanceof ApiError ? e.status : null, 'This person'));
      }
    }
  }
}
