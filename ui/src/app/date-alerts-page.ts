import { NgTemplateOutlet } from '@angular/common';
import { Component, effect, inject, signal, untracked, viewChild } from '@angular/core';
import { Condition, ContactRole, DateAlert, DateAlertIn, DateAlertPatch, DateAlertPreview, RecipientsIn } from './api';
import { ApiError, ApiService, Change } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { ContactPicker, PartyChoice } from './contact-picker';
import { FilterData } from './filter-data';
import { errorText } from './format';
import { NotifyApi } from './notify-api';
import { partySaveError } from './party';
import { Dialog } from './ui/dialog';
import { Field, FieldControl } from './ui/field';
import { focusWhenDrawn } from './ui/later';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { OpenForm } from './ui/open-form';
import { PageHeader } from './ui/page-header';
import { Table, TableScroll } from './ui/table';

/** The most days a threshold may count, and how many thresholds an alert may have (the server checks the same). */
const MAX_DAYS = 3650;
const MAX_THRESHOLDS = 10;

/** "30, 7, 1" as the numbers 30, 7 and 1, largest first; null when a part is not a whole number of days. */
export function parseDays(text: string): number[] | null {
  const parts = text.split(/[\s,;]+/).filter((p) => p !== '');
  const days = parts.map((p) => (/^\d{1,4}$/.test(p) ? Number(p) : NaN));
  if (days.length === 0 || days.length > MAX_THRESHOLDS || days.some((d) => Number.isNaN(d) || d > MAX_DAYS)) {
    return null;
  }
  return [...new Set(days)].sort((a, b) => b - a);
}

/** Why an alert cannot be saved, in words; null when it can (the server checks the scope and the date field). */
export function dateAlertProblem(a: { code?: string; name: string; days: string; recipients: number }): string | null {
  if (a.code !== undefined && !/^[a-z][a-z0-9-]{0,39}$/.test(a.code.trim())) {
    return 'The code holds 1 to 40 small letters, digits or -, and starts with a letter.';
  }
  if (!a.name.trim()) {
    return 'Give the name.';
  }
  if (!parseDays(a.days)) {
    return `Give 1 to ${MAX_THRESHOLDS} numbers of days, from 0 to ${MAX_DAYS}, for example 90, 30, 7.`;
  }
  if (!a.recipients) {
    return 'Choose who is told: a contact role, a person or a team.';
  }
  return null;
}

/** The state of an alert in words: off, needs a fix (with why), or on. */
export function alertState(a: Pick<DateAlert, 'enabled' | 'state' | 'problem'>): string {
  if (a.state === 'needs_fix') {
    const why = a.problem ? `: ${a.problem.charAt(0).toUpperCase()}${a.problem.slice(1)}` : '';
    return `Needs a fix${why}`;
  }
  return a.enabled ? 'On' : 'Off';
}

/** Who an alert tells, in words. */
export function whoText(r: DateAlert['recipients']): string {
  const who = [
    ...r.contact_roles.map((x) => `the ${x.label.toLowerCase()}`),
    ...r.people.map((x) => x.name),
    ...r.teams.map((x) => `the team ${x.name}`),
  ];
  return who.length ? who.join(', ') : 'nobody';
}

/**
 * The page "Alerts before a date" (`/date-alerts`, roadmap 7.3, ADR 0076), in the Administration area: every night, tell
 * people about the items whose date (the end of support, or an attribute of type date) comes within the days chosen,
 * for example 90, 30 and 7 days before. Each date is told once for each threshold, and a changed date is told again.
 * A person is told only about the organizations they may read. The scope has a class and an organization; a condition
 * set through the API is kept as it is. Administrators only.
 */
@Component({
  selector: 'app-date-alerts-page',
  imports: [NgTemplateOutlet, ChangeFields, ContactPicker, Dialog, Field, FieldControl, Loading, Message, OpenForm, PageHeader, Table, TableScroll],
  host: { class: 'c-page--list' },
  providers: [FilterData],
  styles: `
    :host .c-alerts__choices { display: flex; flex-wrap: wrap; gap: var(--space-2) var(--space-4); border: 0; margin: 0 0 var(--space-3); padding: 0; }
    :host .c-alerts__choices legend { font-weight: 600; margin-bottom: var(--space-2); padding: 0; }
    :host .c-alerts__who { list-style: none; margin: 0 0 var(--space-2); padding: 0; display: grid; gap: var(--space-1); }
  `,
  template: `
    <header appPageHeader heading="Alerts before a date">
      <ng-container ngProjectAs="[pageMeta]">
        <span>
          Every night, tell people about the items whose date comes within the days you choose. Each threshold is told once for a date, and
          a changed date is told again. A person is told only about the organizations they may read. Their notifications are under the bell
          of the top bar. Times are in UTC.
        </span>
      </ng-container>
    </header>
    @if (done(); as message) {
      <p appMessage kind="success" role="status">{{ message }}</p>
    }
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (list(); as items) {
      @if (items.length === 0) {
        <p class="muted" id="alerts-none">No alert is set up.</p>
      } @else {
        <div appTableScroll label="Alerts before a date">
          <table appTable id="alerts">
            <caption class="visually-hidden">Alerts before a date</caption>
            <thead>
              <tr>
                <th scope="col">Alert</th>
                <th scope="col">Date</th>
                <th scope="col">Items</th>
                <th scope="col">Tells</th>
                <th scope="col">State</th>
                <th scope="col"><span class="visually-hidden">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              @for (a of items; track a.code) {
                <tr>
                  <th scope="row" class="c-table__primary">{{ a.name }} <span class="muted">· {{ a.code }}</span></th>
                  <td class="is-wrap">{{ a.date_field_label ?? a.date_field }}, {{ daysText(a.days_before) }} before</td>
                  <td class="is-wrap">
                    {{ a.organization?.name ?? 'Every organization' }} · {{ a.class_label ?? (a.class_code ? a.class_code : 'Every class') }}
                    @if (a.condition) {
                      <div class="muted">Only the items that fit its conditions</div>
                    }
                  </td>
                  <td class="is-wrap">{{ who(a.recipients) }}</td>
                  <td class="is-wrap">{{ state(a) }}</td>
                  <td>
                    @if (!changing() && !removing()) {
                      <button type="button" class="link" [id]="'change-' + a.code" (click)="askChange(a)" [attr.aria-label]="'Change the alert ' + a.name">Change</button>
                      <button type="button" class="link" [id]="'remove-' + a.code" (click)="askRemove(a)" [attr.aria-label]="'Remove the alert ' + a.name">Remove</button>
                    }
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      }

      @if (changing(); as a) {
        <dialog appDialog labelledby="alert-change-title" (cancelled)="close()">
          <form class="edit confirm" (submit)="saveChange($event, a)" novalidate aria-labelledby="alert-change-title">
            <h2 id="alert-change-title" tabindex="-1">Change the alert {{ a.name }}</h2>
            <ng-container *ngTemplateOutlet="fields; context: { p: 'ac', a: a }" />
            <label class="c-check"><input type="checkbox" id="ac-enabled" [checked]="enabled()" (change)="enabled.set(!enabled())" /><span>On: it runs every night</span></label>
            <app-change-fields prefix="acc" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
            @if (failure(); as message) {
              <p class="message error" role="alert">{{ message }}</p>
            }
            <div class="actions">
              <button type="submit" class="primary" [disabled]="busy()">Save</button>
              <button type="button" (click)="close()">Cancel</button>
            </div>
          </form>
        </dialog>
      }
      @if (removing(); as a) {
        <dialog appDialog labelledby="alert-remove-title" (cancelled)="close()">
          <form class="edit confirm" (submit)="remove($event, a)" novalidate aria-labelledby="alert-remove-title">
            <h2 id="alert-remove-title" tabindex="-1">Remove the alert {{ a.name }}?</h2>
            <p>The notifications it made stay. To stop it for a while, turn it off instead.</p>
            <app-change-fields prefix="ar" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
            @if (failure(); as message) {
              <p class="message error" role="alert">{{ message }}</p>
            }
            <div class="actions">
              <button type="submit" class="danger" [disabled]="busy()">Remove</button>
              <button type="button" (click)="close()">Cancel</button>
            </div>
          </form>
        </dialog>
      }
      @if (!changing() && !removing()) {
        <app-open-form label="Add an alert" buttonId="alert-add-open" (openChange)="opened($event)">
          <ng-template>
            <form class="edit" (submit)="add($event)" novalidate aria-labelledby="alert-add-title">
              <h2 id="alert-add-title">Add an alert</h2>
              <div appField label="Code" for="aa-code" hint="Small letters, digits or -, for example licences. It never changes.">
                <input id="aa-code" appControl #acode maxlength="40" [value]="code()" (input)="code.set(acode.value)" />
              </div>
              <ng-container *ngTemplateOutlet="fields; context: { p: 'aa', a: null }" />
              <app-change-fields prefix="aac" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
              @if (failure(); as message) {
                <p class="message error" role="alert">{{ message }}</p>
              }
              <div class="actions">
                <button type="submit" class="primary" [disabled]="busy()">Add alert</button>
                <button type="button" (click)="cancelAdd()">Cancel</button>
              </div>
            </form>
          </ng-template>
        </app-open-form>
      }
    } @else {
      <p appLoading>Loading…</p>
    }

    <ng-template #fields let-p="p" let-a="a">
      <div appField label="Name" [for]="p + '-name'" hint="For example: Licences ending">
        <input [id]="p + '-name'" appControl #an maxlength="200" [value]="name()" (input)="name.set(an.value)" />
      </div>
      <div appField label="Description" [for]="p + '-description'" [optional]="true">
        <textarea [id]="p + '-description'" appControl #ad maxlength="2000" rows="2" [value]="description()" (input)="description.set(ad.value)"></textarea>
      </div>
      <div appField label="Class" [for]="p + '-class'" hint="Items of this class and of its subclasses. Choose a class to see its date attributes.">
        <select [id]="p + '-class'" appControl #ak (change)="onClass(ak.value)">
          <option value="" [selected]="cls() === ''">Every class</option>
          @for (c of data.classChoices(); track c.code) {
            <option [value]="c.code" [selected]="c.code === cls()" [style.padding-left.em]="c.depth * 1.5">{{ c.label }}</option>
          }
        </select>
      </div>
      <div appField label="Date" [for]="p + '-field'" hint="The date to watch">
        <select [id]="p + '-field'" appControl #af (change)="onDateField(af.value)">
          @for (f of dateChoices(a); track f.value) {
            <option [value]="f.value" [selected]="dateField() === f.value">{{ f.label }}</option>
          }
        </select>
      </div>
      <div appField label="Days before" [for]="p + '-days'" hint="Numbers of days, from 0 to 3650, for example 90, 30, 7. Each one is told once for a date.">
        <input [id]="p + '-days'" appControl #ay maxlength="80" [value]="days()" (input)="onDays(ay.value)" />
      </div>
      <div appField label="Organization" [for]="p + '-org'" hint="The items of this organization and of those under it">
        <select [id]="p + '-org'" appControl #ao (change)="onOrg(ao.value)">
          <option value="" [selected]="org() === ''">Every organization</option>
          @for (o of data.orgs(); track o.id) {
            <option [value]="o.id" [selected]="org() === o.id">{{ o.label }}</option>
          }
        </select>
      </div>
      <fieldset class="c-alerts__choices" [id]="p + '-roles'">
        <legend>Tell the contacts of the item with these roles</legend>
        @for (r of roles(); track r.code) {
          <label class="c-check"><input type="checkbox" [id]="p + '-role-' + r.code" [checked]="contactRoles().includes(r.code)" (change)="toggleRole(r.code)" /><span>{{ r.label }}</span></label>
        }
      </fieldset>
      @if (parties().length > 0) {
        <ul class="c-alerts__who" [attr.aria-label]="'Also told'">
          @for (w of parties(); track w.id) {
            <li>
              {{ w.name }} <span class="muted">· {{ w.kind === 'team' ? 'Team: its members' : 'Person' }}</span>
              <button type="button" class="link" (click)="dropParty(w.id)" [attr.aria-label]="'Take ' + w.name + ' off the people told'">Take off</button>
            </li>
          }
        </ul>
      }
      <app-contact-picker label="Also tell a person or a team" [prefix]="p + '-who'" (chosen)="addParty($event)" />
      <p>
        <button type="button" [id]="p + '-preview'" (click)="preview(a)" [disabled]="busy()">Count tonight's items</button>
      </p>
      @if (counted(); as c) {
        <p class="muted" [id]="p + '-count'">
          {{ c.items }} {{ c.items === 1 ? 'item' : 'items' }} among those you may read would be told tonight.
        </p>
      }
    </ng-template>
  `,
})
export class DateAlertsPage {
  protected readonly data = inject(FilterData);
  private readonly api = inject(NotifyApi);
  private readonly cmdb = inject(ApiService);
  private readonly writer = inject(Author);
  private readonly adder = viewChild(OpenForm);

  protected readonly state = alertState;
  protected readonly who = whoText;
  protected readonly list = signal<DateAlert[] | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly done = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly changing = signal<DateAlert | null>(null);
  protected readonly removing = signal<DateAlert | null>(null);
  protected readonly counted = signal<DateAlertPreview | null>(null);
  protected readonly code = signal('');
  protected readonly name = signal('');
  protected readonly description = signal('');
  protected readonly cls = signal('');
  protected readonly org = signal('');
  protected readonly dateField = signal('end_of_support');
  protected readonly days = signal('90, 30, 7');
  protected readonly contactRoles = signal<string[]>([]);
  protected readonly parties = signal<PartyChoice[]>([]);
  protected readonly roles = signal<ContactRole[]>([]);
  protected readonly enabled = signal(true);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');

  constructor() {
    void this.load();
    // The fields of the class of the alert, for the date attributes.
    effect(() => {
      const cls = this.cls();
      untracked(() => this.data.loadFields(cls || this.data.rootClass()));
    });
  }

  /** "30, 7 and 1 days" for the table. */
  protected daysText(days: number[]): string {
    return `${days.join(', ')} ${days.length === 1 && days[0] === 1 ? 'day' : 'days'}`;
  }

  /** The end of support, and the attributes of type date of the class; the date of the alert is always among them. */
  protected dateChoices(alert: DateAlert | null): { value: string; label: string }[] {
    const known = this.data.fields(this.cls() || this.data.rootClass());
    const choices = [{ value: 'end_of_support', label: 'End of support' }];
    for (const f of known) {
      if (f.field.startsWith('attr:') && f.kind === 'date') {
        choices.push({ value: f.field, label: f.label });
      }
    }
    const now = alert?.date_field ?? this.dateField();
    if (!choices.some((c) => c.value === now)) {
      choices.push({ value: now, label: alert?.date_field_label ?? now });
    }
    return choices;
  }

  protected onClass(value: string): void {
    this.cls.set(value);
    this.counted.set(null);
  }

  protected onDateField(value: string): void {
    this.dateField.set(value);
    this.counted.set(null);
  }

  protected onDays(value: string): void {
    this.days.set(value);
    this.counted.set(null);
  }

  protected onOrg(value: string): void {
    this.org.set(value);
    this.counted.set(null);
  }

  protected toggleRole(code: string): void {
    const now = this.contactRoles();
    this.contactRoles.set(now.includes(code) ? now.filter((c) => c !== code) : this.roles().map((r) => r.code).filter((c) => c === code || now.includes(c)));
  }

  protected addParty(choice: PartyChoice): void {
    if (!this.parties().some((p) => p.id === choice.id)) {
      this.parties.update((all) => [...all, choice]);
    }
  }

  protected dropParty(id: string): void {
    this.parties.update((all) => all.filter((p) => p.id !== id));
  }

  private recipients(): RecipientsIn {
    const people = this.parties().filter((p) => p.kind === 'person').map((p) => p.id);
    const teams = this.parties().filter((p) => p.kind === 'team').map((p) => p.id);
    return { people, teams, contact_roles: this.contactRoles() };
  }

  /** Puts the values of alert `a` (or those of a new one) in the fields. */
  protected fill(a: DateAlert | null, keepDone = false): void {
    this.code.set('');
    this.name.set(a?.name ?? '');
    this.description.set(a?.description ?? '');
    this.cls.set(a?.class_code ?? '');
    this.org.set(a?.organization?.id ?? '');
    this.dateField.set(a?.date_field ?? 'end_of_support');
    this.days.set(a ? a.days_before.join(', ') : '90, 30, 7');
    const r = a?.recipients;
    this.contactRoles.set(r ? r.contact_roles.map((x) => x.code) : []);
    this.parties.set(r ? [...r.people.map((x) => ({ ...x, kind: 'person' as const })), ...r.teams.map((x) => ({ ...x, kind: 'team' as const }))] : []);
    this.enabled.set(a?.enabled ?? true);
    this.counted.set(null);
    this.failure.set(null);
    if (!keepDone) {
      this.done.set(null);
    }
  }

  protected opened(open: boolean): void {
    if (open) {
      this.fill(null);
    }
  }

  protected askChange(a: DateAlert): void {
    this.fill(a);
    this.changing.set(a);
    focusWhenDrawn('alert-change-title');
  }

  protected askRemove(a: DateAlert): void {
    this.failure.set(null);
    this.done.set(null);
    this.removing.set(a);
    focusWhenDrawn('alert-remove-title');
  }

  protected close(): void {
    const a = this.changing() ?? this.removing();
    this.changing.set(null);
    this.removing.set(null);
    this.failure.set(null);
    if (a) {
      focusWhenDrawn(`change-${a.code}`);
    }
  }

  protected cancelAdd(): void {
    this.fill(null);
    this.adder()?.close();
  }

  private problem(code?: string): string | null {
    const r = this.recipients();
    return dateAlertProblem({ code, name: this.name(), days: this.days(), recipients: r.people!.length + r.teams!.length + r.contact_roles!.length });
  }

  /** How many items the alert would tell tonight: the scope as it is on the form, the condition of the alert as it is. */
  protected async preview(a: DateAlert | null): Promise<void> {
    const days = parseDays(this.days());
    if (!days) {
      this.failure.set(this.problem() ?? 'Give the days.');
      return;
    }
    this.busy.set(true);
    this.failure.set(null);
    try {
      this.counted.set(
        await this.api.previewDateAlert({
          code: a?.code ?? (this.code().trim() || null),
          date_field: this.dateField(),
          days_before: days,
          class_code: this.cls() || null,
          organization_id: this.org() || null,
          condition: (a?.condition as Condition | null | undefined) ?? null,
        }),
      );
    } catch (e) {
      this.failure.set(partySaveError(e, 'The alert', 'an alert with this code exists already.'));
    } finally {
      this.busy.set(false);
    }
  }

  protected async add(event: Event): Promise<void> {
    event.preventDefault();
    const problem = this.problem(this.code());
    if (problem) {
      this.failure.set(problem);
      return;
    }
    const body: DateAlertIn = {
      code: this.code().trim(),
      name: this.name().trim(),
      description: this.description().trim() || null,
      date_field: this.dateField(),
      days_before: parseDays(this.days()) ?? [],
      organization_id: this.org() || null,
      class_code: this.cls() || null,
      recipients: this.recipients(),
    };
    if (await this.run(() => this.api.addDateAlert(body, this.change()), `${body.name} is added.`)) {
      this.fill(null, true);
      this.adder()?.close();
    }
  }

  protected async saveChange(event: Event, a: DateAlert): Promise<void> {
    event.preventDefault();
    const problem = this.problem();
    if (problem) {
      this.failure.set(problem);
      return;
    }
    // The class is sent only when it changed: an alert that needs a fix stays so until its scope or date does change.
    const body: DateAlertPatch = {
      name: this.name().trim(),
      description: this.description().trim() || null,
      date_field: this.dateField(),
      days_before: parseDays(this.days()) ?? [],
      organization_id: this.org() || null,
      recipients: this.recipients(),
      enabled: this.enabled(),
      row_version: a.row_version,
    };
    if ((this.cls() || null) !== a.class_code) {
      body.class_code = this.cls() || null;
    }
    if (await this.run(() => this.api.updateDateAlert(a.code, body, this.change()), `${body.name} is saved.`)) {
      this.changing.set(null);
      focusWhenDrawn(`change-${a.code}`);
    }
  }

  protected async remove(event: Event, a: DateAlert): Promise<void> {
    event.preventDefault();
    if (await this.run(() => this.api.removeDateAlert(a.code, this.change()), `${a.name} is removed.`)) {
      this.removing.set(null);
      focusWhenDrawn('alert-add-open');
    }
  }

  private change(): Change {
    this.writer.remember(this.author());
    return { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
  }

  private async run(write: () => Promise<unknown>, done: string): Promise<boolean> {
    if (this.busy()) {
      return false;
    }
    this.busy.set(true);
    this.failure.set(null);
    this.done.set(null);
    try {
      await write();
      this.reason.set('');
      this.ticket.set('');
      await this.load();
      this.done.set(done);
      return true;
    } catch (e) {
      this.failure.set(partySaveError(e, 'The alert', 'an alert with this code exists already.'));
      return false;
    } finally {
      this.busy.set(false);
    }
  }

  private async load(): Promise<void> {
    try {
      this.list.set((await this.api.dateAlerts()).items);
      this.error.set(null);
      if (this.roles().length === 0) {
        try {
          this.roles.set(await this.cmdb.contactRoles());
        } catch {
          // the form still works without them: people and teams
        }
      }
    } catch (e) {
      this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The alerts'));
    }
  }
}
