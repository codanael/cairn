import { DatePipe } from '@angular/common';
import { Component, ViewEncapsulation, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { AccessChange, Grant, GrantIn, Grantee, TeamSummary } from './api';
import { ApiError, ApiService } from './api.service';
import { AccessApi } from './access-api';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { saveErrorText } from './edit';
import { errorText } from './format';
import { OrganizationChoice, organizationChoices } from './party';
import { PersonPicker } from './person-picker';
import { Rights } from './rights';
import { Field, FieldControl } from './ui/field';
import { Form } from './ui/form';
import { FormActions } from './ui/form-actions';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Section } from './ui/section';
import { Table, TableScroll } from './ui/table';
import { LEVELS, Level, Overseer, accessChangeText, granteeKind, levelLabel, overseers } from './access';
import { Dialog } from './ui/dialog';
import { focusWhenDrawn } from './ui/later';

// Kept here too for the older imports (tests).
export { LEVELS, accessChangeText, granteeKind, levelLabel, overseers };
export type { Level, Overseer };

/** One line on each level, in the form "Give access". */
export const LEVEL_HELP: Readonly<Record<Level, string>> = {
  read: 'Sees the items of the organization and may link their own items to them.',
  write: 'Also changes the items of the organization, as far as the role allows.',
  overseer: 'The same as write, and is named as an overseer of the organization.',
};

/**
 * Who may change or read the items of which organization (`/access`). It opens on the task "Give access" (UX plan
 * step U17): who, which organization, which level. The grants, the overseers and their history follow, then the
 * set-up: the two switches with their state. Administrators change it here; others read it.
 */
@Component({
  selector: 'app-access-page',
  imports: [Dialog, DatePipe, RouterLink, ChangeFields, PersonPicker, Field, FieldControl, Form, FormActions, Loading, Message, PageHeader, Section, Table, TableScroll],
  host: { class: 'c-page--detail c-access' },
  encapsulation: ViewEncapsulation.None,
  styles: `
    .c-access .c-section > p { max-width: var(--content-prose); }
    .c-access__overseers { width: auto; min-width: min(100%, 480px); }
    .c-access__grants select { min-width: 0; padding: 1px var(--space-1); }
    .c-access__grants .confirm { margin: var(--space-2) 0; }
    .c-access__add.edit { max-width: var(--content-form); }
    .c-access__add.edit .field { margin-bottom: 0; }
    .c-access__add.edit .field input:not([type=radio]), .c-access__add.edit .field select { max-width: none; }
    .c-access__add > h2 { margin: 0; }
    .c-access__done { margin: 0; color: var(--success-text); }
    .c-access__intro { margin: 0; max-width: var(--content-prose); color: var(--text-muted); }
    .c-access__levels .c-check > span { display: grid; }
    .c-access__level-help { color: var(--text-muted); font-weight: 400; }
    .c-access__setup-change { display: grid; gap: var(--space-2); max-width: var(--content-form); margin: var(--space-4) 0; }
    .c-access__setup-change app-change-fields { display: grid; gap: var(--space-4); }
    .c-access #set-up h3 { margin: var(--space-4) 0 var(--space-1); font-size: 14px; }
  `,
  template: `
    <header appPageHeader heading="Access by organization">
      <ng-container ngProjectAs="[pageMeta]">
        <span>
          Who may change the items of which organization. Access to an organization also counts for the organizations under it. Read access lets
          people link their items to the items of that organization. What each role may do on each class is set on the
          <a routerLink="/rights">Rights by role</a> page; a change needs both.
        </span>
      </ng-container>
    </header>
    @if (failure(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (loaded()) {
      @if (rights.isAdmin()) {
        <section appSection id="give-access">
          <form appForm class="edit c-access__add" (submit)="add($event)" novalidate aria-labelledby="add-title">
            <h2 id="add-title">Give access</h2>
            <p class="c-access__intro">Pick who, then the organization, then the level.</p>
            @if (addError(); as message) {
              <p appMessage kind="error" role="alert">{{ message }}</p>
            }
            <div appField label="1. Who" for="g-kind">
              <select id="g-kind" appControl #kd (change)="chooseKind(kd.value)">
                <option value="person" [selected]="newKind() === 'person'">A person</option>
                <option value="team" [selected]="newKind() === 'team'">A team</option>
                <option value="machine" [selected]="newKind() === 'machine'">A machine client</option>
              </select>
            </div>
            @switch (newKind()) {
              @case ('person') {
                <app-person-picker label="Person" prefix="g-person" [(value)]="newPerson" />
              }
              @case ('team') {
                <div appField label="Team" for="g-team">
                  <select id="g-team" appControl #tm (change)="newTeam.set(tm.value)">
                    <option value="" [selected]="!newTeam()">Choose a team</option>
                    @for (t of teams(); track t.id) {
                      <option [value]="t.id" [selected]="t.id === newTeam()">{{ t.name }} ({{ t.organization.name }})</option>
                    }
                  </select>
                </div>
              }
              @case ('machine') {
                <div appField label="Sign-in subject of the machine client" for="g-subject">
                  <input id="g-subject" appControl #sb [value]="newSubject()" (input)="newSubject.set(sb.value)" autocomplete="off" />
                </div>
              }
            }
            <div appField label="2. Organization" for="g-org">
              <select id="g-org" appControl #og (change)="newOrg.set(og.value)">
                <option value="" [selected]="!newOrg()">Choose an organization</option>
                @for (o of orgChoices(); track o.id) {
                  <option [value]="o.id" [selected]="o.id === newOrg()">{{ o.label }}</option>
                }
              </select>
            </div>
            <fieldset class="choices c-choices c-access__levels">
              <legend class="label">3. Level</legend>
              @for (l of levels; track l.code) {
                <label class="c-check">
                  <input type="radio" name="g-level" [id]="'g-level-' + l.code" [value]="l.code" [checked]="l.code === newLevel()" (change)="newLevel.set(l.code)" />
                  <span><strong>{{ l.label }}</strong><span class="c-access__level-help">{{ levelHelp[l.code] }}</span></span>
                </label>
              }
            </fieldset>
            <app-change-fields prefix="g" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
            <div appFormActions>
              <button type="submit" class="primary" [disabled]="busy()">Give access</button>
              @if (done(); as message) {
                <p class="c-access__done" role="status">{{ message }}</p>
              }
            </div>
          </form>
        </section>
      }

      <section appSection id="access">
        <h2>Access</h2>
        @if (saveError(); as message) {
          <p appMessage kind="error" role="alert">{{ message }}</p>
        }
        @if (grants().length === 0) {
          <p class="muted">No one has access to an organization yet.</p>
        } @else {
          <div appTableScroll label="Access by organization">
            <table appTable class="c-access__grants">
              <caption class="visually-hidden">
                Access by organization
              </caption>
              <thead>
                <tr>
                  <th scope="col">Who</th>
                  <th scope="col">Kind</th>
                  <th scope="col">Organization</th>
                  <th scope="col">Access</th>
                  @if (rights.isAdmin()) {
                    <th scope="col"><span class="visually-hidden">Remove</span></th>
                  }
                </tr>
              </thead>
              <tbody>
                @for (g of grants(); track g.id) {
                  <tr>
                    <th scope="row">
                      @if (g.grantee.kind === 'person' && g.grantee.id) {
                        <a [routerLink]="['/people', g.grantee.id]">{{ g.grantee.name }}</a>
                      } @else if (g.grantee.kind === 'team' && g.grantee.id) {
                        <a [routerLink]="['/teams', g.grantee.id]">{{ g.grantee.name }}</a>
                      } @else {
                        {{ g.grantee.name }}
                      }
                      @if (!g.grantee.active) {
                        <span class="muted"> (inactive)</span>
                      }
                    </th>
                    <td>{{ kind(g.grantee) }}</td>
                    <td>
                      <a [routerLink]="['/organizations', g.organization.id]">{{ g.organization.name }}</a>
                      @if (!g.organization.active) {
                        <span class="muted"> (inactive)</span>
                      }
                    </td>
                    <td>
                      @if (rights.isAdmin()) {
                        <select
                          #lv
                          [id]="'level-' + g.id"
                          [attr.aria-label]="'Access of ' + g.grantee.name + ' to ' + g.organization.name"
                          [value]="shownLevel(g)"
                          (change)="askLevel(g, lv.value)"
                          [disabled]="busy()"
                        >
                          @for (l of levels; track l.code) {
                            <option [value]="l.code" [selected]="l.code === shownLevel(g)">{{ l.label }}</option>
                          }
                        </select>
                      } @else {
                        {{ label(g.level) }}
                      }
                    </td>
                    @if (rights.isAdmin()) {
                      <td>
                        <button
                          type="button"
                          class="link"
                          [id]="'remove-' + g.id"
                          (click)="askRemove(g)"
                          [disabled]="busy()"
                          [attr.aria-label]="'Remove the access of ' + g.grantee.name + ' to ' + g.organization.name"
                        >
                          Remove
                        </button>
                        @if (changing(); as c) {
                          @if (c.id === g.id) {
                            <dialog appDialog [labelledby]="'change-' + g.id" (cancelled)="cancelLevel(g)">
                              <form class="edit confirm" (submit)="setLevel($event, g)" novalidate [attr.aria-labelledby]="'change-' + g.id">
                                <h3 [id]="'change-' + g.id" tabindex="-1">
                                  Change the access of {{ g.grantee.name }} to {{ g.organization.name }} from {{ label(g.level) }} to {{ label(c.level) }}?
                                </h3>
                                <app-change-fields prefix="lv" [(author)]="author" [(reason)]="levelReason" [(ticket)]="levelTicket" />
                                <div class="actions">
                                  <button type="submit" class="primary" [disabled]="busy()">Change</button>
                                  <button type="button" (click)="cancelLevel(g)">Cancel</button>
                                </div>
                              </form>
                            </dialog>
                          }
                        }
                        @if (removing() === g.id) {
                          <dialog appDialog [labelledby]="'unset-' + g.id" (cancelled)="cancelRemove(g)">
                            <form class="edit confirm" (submit)="remove($event, g)" novalidate [attr.aria-labelledby]="'unset-' + g.id">
                              <h3 [id]="'unset-' + g.id" tabindex="-1">Remove the access of {{ g.grantee.name }} to {{ g.organization.name }}?</h3>
                              @if (removeError(); as message) {
                                <p appMessage kind="error" role="alert">{{ message }}</p>
                              }
                              <app-change-fields prefix="rm" [(author)]="author" [(reason)]="removeReason" [(ticket)]="removeTicket" />
                              <div class="actions">
                                <button type="submit" class="danger" [disabled]="busy()">Remove</button>
                                <button type="button" (click)="cancelRemove(g)">Cancel</button>
                              </div>
                            </form>
                          </dialog>
                        }
                      </td>
                    }
                  </tr>
                }
              </tbody>
            </table>
          </div>
        }
      </section>

      <section appSection id="overseers">
        <h2>Overseers</h2>
        @if (overseerList().length === 0) {
          <p class="muted">No one oversees organizations.</p>
        } @else {
          <table appTable class="c-access__overseers">
            <caption class="visually-hidden">
              Overseers
            </caption>
            <thead>
              <tr>
                <th scope="col">Who</th>
                <th scope="col">Overseer of</th>
              </tr>
            </thead>
            <tbody>
              @for (o of overseerList(); track o.grantee.id ?? o.grantee.name) {
                <tr>
                  <th scope="row">{{ o.grantee.name }}</th>
                  <td class="is-wrap">{{ o.organizations.join(', ') }}</td>
                </tr>
              }
            </tbody>
          </table>
        }
      </section>

      <section appSection id="changes">
        <h2>Recent changes</h2>
        @if (history().length === 0) {
          <p class="muted">Access has not been changed yet.</p>
        } @else {
          <div appTableScroll label="Recent changes of access">
            <table appTable>
              <caption class="visually-hidden">
                Recent changes of access, newest first
              </caption>
              <thead>
                <tr>
                  <th scope="col">When</th>
                  <th scope="col">Who</th>
                  <th scope="col">Organization</th>
                  <th scope="col">Change</th>
                  <th scope="col">By</th>
                  <th scope="col">Reason</th>
                </tr>
              </thead>
              <tbody>
                @for (h of history(); track $index) {
                  <tr>
                    <td>{{ h.at | date: 'yyyy-MM-dd HH:mm:ss' }}</td>
                    <td>{{ h.grantee?.name ?? '—' }}</td>
                    <td>{{ h.organization?.name ?? '—' }}</td>
                    <td>{{ changeText(h) }}</td>
                    <td>{{ h.actor }}</td>
                    <td class="is-wrap">{{ h.reason ?? '—' }}</td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
        }
      </section>
      <section appSection id="set-up">
        <h2>Set-up</h2>
        <p>Two switches turn access by organization on, one after the other.</p>
        @if (switchError(); as message) {
          <p appMessage kind="error" role="alert">{{ message }}</p>
        }
        @if (rights.isAdmin()) {
          <div class="c-access__setup-change" role="group" aria-labelledby="setup-change-title">
            <p id="setup-change-title" class="c-access__intro">The reason and the ticket go with the next switch you turn, in the history.</p>
            <app-change-fields prefix="su" [(author)]="author" [(reason)]="setupReason" [(ticket)]="setupTicket" />
          </div>
        }
        <h3 id="check">Check of changes: {{ checked() ? 'on' : 'off' }}</h3>
        @if (checked()) {
          <p>On: people change only the items of the organizations they have access to. Administrators change everything.</p>
        } @else {
          <p>Off: everyone whose role allows a change may make it in every organization. Give access first, then turn the check on.</p>
        }
        @if (rights.isAdmin()) {
          <p class="actions c-access__switch">
            <button type="button" (click)="toggle()" [disabled]="busy()">{{ checked() ? 'Turn the check off' : 'Turn the check on' }}</button>
          </p>
        }
        @if (readChecked() !== null) {
          <h3 id="reading">Reading by organization: {{ readChecked() ? 'on' : 'off' }}</h3>
          @if (readChecked()) {
            <p>
              On: people see only the items of the organizations they have access to, and of the shared organizations. Other items are not
              found, and impact shows them only as a number. Administrators see everything.
            </p>
          } @else {
            <p>Off: everyone sees every item. Turn the check of changes on first, then this.</p>
          }
          @if (rights.isAdmin()) {
            <p class="actions c-access__switch">
              <button type="button" (click)="toggleRead()" [disabled]="busy() || (!readChecked() && !checked())">
                {{ readChecked() ? 'Turn reading by organization off' : 'Turn reading by organization on' }}
              </button>
            </p>
          }
        }
      </section>

    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class AccessPage {
  private readonly api = inject(ApiService);
  private readonly access = inject(AccessApi);
  private readonly writer = inject(Author);
  protected readonly rights = inject(Rights);

  protected readonly levels = LEVELS;
  protected readonly levelHelp = LEVEL_HELP;
  protected readonly label = levelLabel;
  protected readonly kind = granteeKind;
  protected readonly changeText = accessChangeText;

  protected readonly loaded = signal(false);
  protected readonly failure = signal<string | null>(null);
  protected readonly grants = signal<Grant[]>([]);
  protected readonly checked = signal(false);
  /** Reading by organization (ADR 0017, step 3); null while unknown. */
  protected readonly readChecked = signal<boolean | null>(null);
  protected readonly history = signal<AccessChange[]>([]);
  protected readonly teams = signal<TeamSummary[]>([]);
  protected readonly orgChoices = signal<OrganizationChoice[]>([]);
  protected readonly overseerList = computed(() => overseers(this.grants()));

  protected readonly newKind = signal<Grantee['kind']>('person');
  protected readonly newPerson = signal<string | null>(null);
  protected readonly newTeam = signal('');
  protected readonly newSubject = signal('');
  protected readonly newOrg = signal('');
  protected readonly newLevel = signal<Level>('write');
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly busy = signal(false);
  protected readonly saveError = signal<string | null>(null);
  protected readonly addError = signal<string | null>(null);
  /** A failure of one of the two switches of the set-up. */
  protected readonly switchError = signal<string | null>(null);
  /** The reason and ticket of the switches of the set-up: their own, not those of the form "Give access". */
  protected readonly setupReason = signal('');
  protected readonly setupTicket = signal('');
  /** The level change waiting for its confirmation, and its own reason and ticket. */
  protected readonly changing = signal<{ id: string; level: Level } | null>(null);
  protected readonly levelReason = signal('');
  protected readonly levelTicket = signal('');
  /** The grant whose removal waits for its confirmation, and its own reason and ticket. */
  protected readonly removing = signal<string | null>(null);
  protected readonly removeReason = signal('');
  protected readonly removeTicket = signal('');
  protected readonly removeError = signal<string | null>(null);
  protected readonly done = signal<string | null>(null);

  constructor() {
    void this.load();
  }

  protected asLevel(value: string): Level {
    return LEVELS.find((l) => l.code === value)?.code ?? 'read';
  }

  protected chooseKind(value: string): void {
    this.newKind.set(value === 'team' ? 'team' : value === 'machine' ? 'machine' : 'person');
    if (value === 'team' && this.teams().length === 0) {
      void this.api
        .listTeams({ limit: 200 })
        .then((page) => this.teams.set(page.items))
        .catch(() => this.teams.set([]));
    }
  }

  private change(reason = this.reason(), ticket = this.ticket()) {
    this.writer.remember(this.author());
    return { actor: this.author(), reason, ticket };
  }

  protected async toggle(): Promise<void> {
    const ok = await this.run(this.switchError, async () => {
      const scope = await this.access.setWriteScope(!this.checked(), this.change(this.setupReason(), this.setupTicket()));
      this.checked.set(scope.checked);
      this.rights.reload();
    }, 'The check');
    if (ok) {
      this.setupReason.set('');
      this.setupTicket.set('');
    }
  }

  protected async toggleRead(): Promise<void> {
    const ok = await this.run(this.switchError, async () => {
      const scope = await this.access.setReadScope(!this.readChecked(), this.change(this.setupReason(), this.setupTicket()));
      this.readChecked.set(scope.checked);
    }, 'Reading by organization');
    if (ok) {
      this.setupReason.set('');
      this.setupTicket.set('');
    }
  }

  /** The level the select of a grant shows: the one waiting for its confirmation, otherwise the stored one. */
  protected shownLevel(grant: Grant): Level {
    const pending = this.changing();
    return pending?.id === grant.id ? pending.level : grant.level;
  }

  protected askLevel(grant: Grant, value: string): void {
    const level = this.asLevel(value);
    this.removing.set(null);
    this.removeError.set(null);
    if (level === grant.level) {
      this.changing.set(null);
      return;
    }
    this.changing.set({ id: grant.id, level });
    focusSoon(`change-${grant.id}`);
  }

  protected cancelLevel(grant: Grant): void {
    this.changing.set(null);
    focusSoon(`level-${grant.id}`);
  }

  /** Save the confirmed level. On a failure the select shows the stored level again, and the error is shown above. */
  protected async setLevel(event: Event, grant: Grant): Promise<void> {
    event.preventDefault();
    const pending = this.changing();
    if (pending?.id !== grant.id) {
      return;
    }
    const ok = await this.run(this.saveError, async () => {
      try {
        await this.access.setGrantLevel(grant.id, pending.level, grant.row_version, this.change(this.levelReason(), this.levelTicket()));
      } finally {
        this.changing.set(null);
      }
    }, 'The access');
    if (ok) {
      this.levelReason.set('');
      this.levelTicket.set('');
    }
  }

  protected askRemove(grant: Grant): void {
    this.changing.set(null);
    this.removeError.set(null);
    this.removing.set(grant.id);
    focusSoon(`unset-${grant.id}`);
  }

  protected cancelRemove(grant: Grant): void {
    this.removing.set(null);
    this.removeError.set(null);
    focusSoon(`remove-${grant.id}`);
  }

  protected async remove(event: Event, grant: Grant): Promise<void> {
    event.preventDefault();
    const ok = await this.run(this.removeError, async () => {
      await this.access.removeGrant(grant.id, this.change(this.removeReason(), this.removeTicket()));
    }, 'The removal');
    if (ok) {
      this.removing.set(null);
      this.removeReason.set('');
      this.removeTicket.set('');
    }
  }

  protected async add(event: Event): Promise<void> {
    event.preventDefault();
    this.done.set(null);
    const kind = this.newKind();
    const grantee: Partial<GrantIn> =
      kind === 'person'
        ? { party_id: this.newPerson() }
        : kind === 'team'
          ? { party_id: this.newTeam() || null }
          : { subject: this.newSubject().trim() || null };
    if (!grantee.party_id && !grantee.subject) {
      this.addError.set(kind === 'person' ? 'Choose a person.' : kind === 'team' ? 'Choose a team.' : 'Give the sign-in subject.');
      return;
    }
    if (!this.newOrg()) {
      this.addError.set('Choose an organization.');
      return;
    }
    const body: GrantIn = { ...grantee, organization_id: this.newOrg(), level: this.newLevel() };
    const ok = await this.run(this.addError, async () => {
      await this.access.createGrant(body, this.change());
    }, 'The access', 'This person, team or machine client has access to this organization already.');
    if (ok) {
      this.reason.set('');
      this.ticket.set('');
      this.done.set('The access is given.');
      this.newPerson.set(null);
      this.newTeam.set('');
      this.newSubject.set('');
    }
  }

  /** Run a change, then read the grants and the history again. A failure is shown in `target`. */
  private async run(target: typeof this.saveError, work: () => Promise<void>, what: string, taken = ''): Promise<boolean> {
    if (this.busy()) {
      return false;
    }
    this.busy.set(true);
    this.saveError.set(null);
    this.addError.set(null);
    this.removeError.set(null);
    this.switchError.set(null);
    try {
      await work();
      return true;
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      const detail = e instanceof ApiError ? e.message : '';
      target.set(
        status === 409 && detail === 'already exists' && taken
          ? taken
          : status === 409
            ? 'Someone else changed this access since you opened the page. Nothing is saved. Reload the page to see the change.'
            : saveErrorText(status, detail, what),
      );
      return false;
    } finally {
      this.busy.set(false);
      await this.refresh();
    }
  }

  private async load(): Promise<void> {
    try {
      const [grants, scope] = await Promise.all([this.access.grants(), this.access.writeScope()]);
      this.grants.set(grants);
      this.checked.set(scope.checked);
    } catch (e) {
      this.failure.set(errorText(e instanceof ApiError ? e.status : null, 'Access by organization'));
      return;
    }
    this.loaded.set(true);
    void Promise.resolve()
      .then(() => this.access.readScope())
      .then((scope) => this.readChecked.set(scope.checked))
      .catch(() => this.readChecked.set(null));
    void organizationChoices(this.api).then((choices) => this.orgChoices.set(choices));
    await this.loadHistory();
  }

  private async refresh(): Promise<void> {
    try {
      this.grants.set(await this.access.grants());
    } catch {
      // The list stays as it was; the next action reads it again.
    }
    await this.loadHistory();
  }

  private async loadHistory(): Promise<void> {
    try {
      this.history.set(await this.access.grantHistory());
    } catch {
      this.history.set([]);
    }
  }
}

/** Move the focus to an element once the view has drawn it. */
function focusSoon(id: string): void {
  focusWhenDrawn(id);
}
