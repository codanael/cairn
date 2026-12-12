import { DatePipe } from '@angular/common';
import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { RouterLink } from '@angular/router';
import { OrganizationDetail as Detail } from './api';
import { ApiError } from './api.service';
import { PartyApi } from './party-api';
import { Auth } from './auth';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { saveErrorText } from './edit';
import { errorText } from './format';
import { mayChangeParties } from './party';
import { PartyHistory } from './party-history';
import { Breadcrumb, Crumb } from './ui/breadcrumb';
import { DetailLayout } from './ui/detail-layout';
import { Facts } from './ui/facts';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Section } from './ui/section';
import { SectionNav } from './ui/section-nav';
import { Dialog } from './ui/dialog';

/** An organization: where it sits in the tree, its sub-organizations, teams and people, and its history. */
@Component({
  selector: 'app-organization-detail',
  imports: [Dialog, DatePipe, RouterLink, Breadcrumb, ChangeFields, DetailLayout, Facts, Loading, Message, PageHeader, PartyHistory, Section, SectionNav],
  host: { class: 'c-page--detail' },
  template: `
    <p class="c-back"><a routerLink="/organizations">← All organizations</a></p>
    @if (failure(); as message) {
      <header appPageHeader heading="Organization"></header>
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (org(); as o) {
      <header appPageHeader [heading]="o.name">
        @if (o.ancestors.length > 0) {
          <nav appBreadcrumb class="crumbs" label="Belongs to" [crumbs]="crumbs()"></nav>
        }
        <ng-container ngProjectAs="[pageMeta]">
          @if (!o.active) {
            <span>Inactive</span>
          }
        </ng-container>
        <ng-container ngProjectAs="[pageActions]">
          @if (canWrite()) {
            <a routerLink="/organizations/new" [queryParams]="{ parent: o.id }">New sub-organization</a>
            <a routerLink="/teams/new" [queryParams]="{ organization: o.id }">New team</a>
            @if (o.active && !confirming()) {
              <button type="button" id="deactivate" (click)="ask()">Deactivate</button>
            }
            @if (!o.active) {
              <button type="button" (click)="setActive(o, true)" [disabled]="busy()">Activate</button>
            }
            <a class="c-btn c-btn--primary" [routerLink]="['/organizations', o.id, 'edit']">Edit</a>
          }
        </ng-container>
      </header>
      @if (canWrite()) {
        @if (confirming()) {
          <dialog appDialog labelledby="deact-title" (cancelled)="cancel()">
            <form class="edit confirm" (submit)="deactivate($event, o)" novalidate aria-labelledby="deact-title">
              <h2 id="deact-title" tabindex="-1">Deactivate {{ o.name }}?</h2>
              <p>It is no longer shown in the tree. Its history is kept, and it can be activated again.</p>
              @if (actionError(); as message) {
                <p appMessage kind="error" role="alert">{{ message }}</p>
              }
              <app-change-fields prefix="d" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
              <div class="actions">
                <button type="submit" class="danger" [disabled]="busy()">Deactivate</button>
                <button type="button" (click)="cancel()">Cancel</button>
              </div>
            </form>
          </dialog>
        }
        @if (!confirming() && actionError(); as message) {
          <p appMessage kind="error" role="alert">{{ message }}</p>
        }
      }
      <nav appSectionNav [root]="main"></nav>
      <div appDetailLayout>
        <aside class="c-detail__side" aria-label="Key facts">
          <dl appFacts [stack]="true">
            @if (!o.active) {
              <dt>Status</dt>
              <dd>Inactive</dd>
            }
            <dt>People</dt>
            <dd>
              <a routerLink="/people" [queryParams]="{ organization: o.id }">{{ o.people_count }} {{ o.people_count === 1 ? 'person' : 'people' }}</a>
            </dd>
            @if (o.external_id) {
              <dt>Directory id</dt>
              <dd>{{ o.external_id }}</dd>
            }
            <dt>Last update</dt>
            <dd>{{ o.updated_at | date: 'yyyy-MM-dd HH:mm' }}</dd>
          </dl>
        </aside>
        <div class="c-detail__main" #main>
          <section appSection id="sub-organizations">
            <h2>Sub-organizations</h2>
            @if (o.children.length === 0) {
              <p class="muted">None.</p>
            } @else {
              <ul>
                @for (c of o.children; track c.id) {
                  <li>
                    <a [routerLink]="['/organizations', c.id]">{{ c.name }}</a>
                    @if (!c.active) {
                      <span class="muted"> (inactive)</span>
                    }
                  </li>
                }
              </ul>
            }
          </section>

          <section appSection id="teams">
            <h2>Teams</h2>
            @if (o.teams.length === 0) {
              <p class="muted">None.</p>
            } @else {
              <ul>
                @for (t of o.teams; track t.id) {
                  <li>
                    <a [routerLink]="['/teams', t.id]">{{ t.name }}</a>
                    @if (!t.active) {
                      <span class="muted"> (inactive)</span>
                    }
                  </li>
                }
              </ul>
            }
          </section>

          <section appSection id="history">
            <app-party-history [partyId]="o.id" [version]="o.row_version" caption="History of this organization, newest first" />
          </section>
        </div>
      </div>
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class OrganizationDetail {
  readonly id = input.required<string>();

  private readonly party = inject(PartyApi);
  private readonly title = inject(Title);
  private readonly auth = inject(Auth);
  private readonly writer = inject(Author);
  protected readonly canWrite = computed(() => mayChangeParties(this.auth));

  protected readonly org = signal<Detail | null>(null);
  protected readonly failure = signal<string | null>(null);
  /** The organizations above this one, then this one: where it sits in the tree. */
  protected readonly crumbs = computed<Crumb[]>(() => {
    const o = this.org();
    return o ? [...o.ancestors.map((a) => ({ label: a.name, link: ['/organizations', a.id] })), { label: o.name }] : [];
  });
  protected readonly confirming = signal(false);
  protected readonly actionError = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  private latest = 0;

  constructor() {
    effect(() => {
      const id = this.id();
      untracked(() => void this.load(id));
    });
  }

  protected ask(): void {
    this.confirming.set(true);
    this.actionError.set(null);
    setTimeout(() => document.getElementById('deact-title')?.focus());
  }

  protected cancel(): void {
    this.confirming.set(false);
    setTimeout(() => document.getElementById('deactivate')?.focus());
  }

  private change() {
    this.writer.remember(this.author());
    return { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
  }

  protected async deactivate(event: Event, o: Detail): Promise<void> {
    event.preventDefault();
    await this.run(() => this.party.deactivateOrganization(o.id, this.change()), 'The deactivation');
  }

  protected async setActive(o: Detail, active: boolean): Promise<void> {
    await this.run(() => this.party.updateOrganization(o.id, { active, row_version: o.row_version }, this.change()), 'The organization');
  }

  private async run(action: () => Promise<unknown>, what: string): Promise<void> {
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.actionError.set(null);
    try {
      await action();
      this.confirming.set(false);
      this.reason.set('');
      this.ticket.set('');
      await this.load(this.id());
    } catch (e) {
      this.actionError.set(saveErrorText(e instanceof ApiError ? e.status : null, e instanceof ApiError ? e.message : '', what));
    } finally {
      this.busy.set(false);
    }
  }

  private async load(id: string): Promise<void> {
    const ticket = ++this.latest;
    this.title.setTitle('Organization · Cairn');
    try {
      const org = await this.party.getOrganization(id);
      if (ticket === this.latest) {
        this.org.set(org);
        this.failure.set(null);
        this.title.setTitle(`${org.name} · Cairn`);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.org.set(null);
        this.failure.set(errorText(e instanceof ApiError ? e.status : null, 'This organization'));
      }
    }
  }
}
