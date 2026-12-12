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
import { DetailLayout } from './ui/detail-layout';
import { Facts } from './ui/facts';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Section } from './ui/section';
import { SectionNav } from './ui/section-nav';

/** A person: organization, manager, teams, the people they manage, and their history. */
@Component({
  selector: 'app-person-detail',
  imports: [DatePipe, RouterLink, DetailLayout, Facts, Loading, Message, PageHeader, PartyHistory, PartyContacts, Section, SectionNav],
  host: { class: 'c-page--detail' },
  template: `
    <p class="c-back"><a routerLink="/people">← All people</a></p>
    @if (failure(); as message) {
      <header appPageHeader heading="Person"></header>
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (person(); as p) {
      <header appPageHeader [heading]="p.name">
        <ng-container ngProjectAs="[pageMeta]">
          @if (!p.active) {
            <span>Inactive</span>
          }
        </ng-container>
        <ng-container ngProjectAs="[pageActions]">
          @if (canWrite()) {
            @if (p.active) {
              <button type="button" (click)="setActive(p, false)" [disabled]="busy()">Deactivate</button>
              <a class="c-btn c-btn--primary" [routerLink]="['/people', p.id, 'edit']">Edit</a>
            } @else {
              <button type="button" (click)="setActive(p, true)" [disabled]="busy()">Activate</button>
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
            @if (!p.active) {
              <dt>Status</dt>
              <dd>Inactive</dd>
            }
            <dt>Email</dt>
            <dd>
              @if (p.email) {
                {{ p.email }}
              } @else {
                <span class="c-facts__empty">Not set</span>
              }
            </dd>
            <dt>Organization</dt>
            <dd>
              @if (p.organization; as o) {
                <a [routerLink]="['/organizations', o.id]">{{ o.name }}</a>
              } @else {
                <span class="c-facts__empty">Not set</span>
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
                <span class="c-facts__empty">Not set</span>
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
        </aside>
        <div class="c-detail__main" #main>
          <section appSection id="teams">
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
          </section>

          <section appSection id="manages">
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
          </section>

          <section appSection id="owned-items">
            <app-party-contacts kind="person" [partyId]="p.id" />
          </section>

          <section appSection id="history">
            <app-party-history [partyId]="p.id" [version]="historyVersion()" caption="History of this person, newest first" />
          </section>
        </div>
      </div>
    } @else {
      <p appLoading>Loading…</p>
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
