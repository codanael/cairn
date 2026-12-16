import { Component, effect, inject, input, signal, untracked } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { Router, RouterLink } from '@angular/router';
import { PartyRef, PersonDetail, PersonPatch } from './api';
import { ApiError, ApiService } from './api.service';
import { PartyApi } from './party-api';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { errorText } from './format';
import { organizationOptions, partySaveError } from './party';
import { PersonPicker } from './person-picker';
import { Field, FieldControl } from './ui/field';
import { Form, focusFirstError } from './ui/form';
import { FormActions } from './ui/form-actions';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { whenDrawn } from './ui/later';

const EMAIL = /^[^@\s]+@[^@\s]+$/;

type Text = 'name' | 'email' | 'username' | 'keycloak_subject' | 'external_id';

/** Create a person (`/people/new`, `?organization=` preselects it) or edit one (`/people/:id/edit`). */
@Component({
  selector: 'app-person-form',
  imports: [RouterLink, ChangeFields, Field, FieldControl, Form, FormActions, Loading, Message, PageHeader, PersonPicker],
  host: { class: 'c-page--form' },
  template: `
    @if (id(); as personId) {
      <p class="c-back"><a [routerLink]="['/people', personId]">← Back to the person</a></p>
      <header appPageHeader [heading]="'Edit ' + (original()?.name ?? 'person')"></header>
    } @else {
      <p class="c-back"><a routerLink="/people">← All people</a></p>
      <header appPageHeader heading="New person"></header>
    }
    @if (loadError(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (ready()) {
      <form appForm (submit)="save($event)" novalidate>
        @if (failure(); as message) {
          <p appMessage kind="error" role="alert">{{ message }}</p>
        }
        <p class="c-form__note">Fields marked * are required.</p>
        @for (f of fields; track f.key) {
          <div appField [label]="f.label" [for]="'p-' + f.key" [required]="f.key === 'name'" [optional]="f.key !== 'name'"
            [error]="errors()[f.key]" [errorId]="'e-p-' + f.key">
            <input
              [id]="'p-' + f.key"
              appControl
              #inp
              [attr.type]="f.key === 'email' ? 'email' : null"
              [value]="texts()[f.key]"
              (input)="setText(f.key, inp.value)"
            />
          </div>
        }
        <div appField label="Organization" [optional]="true" for="p-org">
          <select id="p-org" appControl #og (change)="orgChoice.set(og.value)">
            <option value="" [selected]="!orgChoice()">None</option>
            @for (o of organizations(); track o.id) {
              <option [value]="o.id" [selected]="o.id === orgChoice()">{{ o.label }}</option>
            }
          </select>
        </div>
        <app-person-picker
          label="Manager"
          prefix="p-manager"
          [allowNone]="true"
          [current]="currentManager()"
          [exclude]="id() ? [id()!] : []"
          [(value)]="manager"
        />
        <app-change-fields prefix="p" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
        <div appFormActions [sticky]="true">
          <button type="submit" class="primary" [disabled]="saving()">{{ id() ? 'Save' : 'Create' }}</button>
          @if (id(); as personId) {
            <a [routerLink]="['/people', personId]">Cancel</a>
          } @else {
            <a routerLink="/people">Cancel</a>
          }
        </div>
        @if (unchanged()) {
          <p class="message" role="status">There are no changes to save.</p>
        }
      </form>
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class PersonForm {
  readonly id = input<string>();
  readonly organization = input<string>();

  private readonly api = inject(ApiService);
  private readonly party = inject(PartyApi);
  private readonly router = inject(Router);
  private readonly title = inject(Title);
  private readonly writer = inject(Author);

  protected readonly fields: { key: Text; label: string }[] = [
    { key: 'name', label: 'Name' },
    { key: 'email', label: 'Email' },
    { key: 'username', label: 'Account (AD / LDAP)' },
    { key: 'keycloak_subject', label: 'Sign-in subject' },
    { key: 'external_id', label: 'Directory id' },
  ];
  protected readonly original = signal<PersonDetail | null>(null);
  protected readonly organizations = signal<{ id: string; label: string }[]>([]);
  protected readonly texts = signal<Record<Text, string>>({ name: '', email: '', username: '', keycloak_subject: '', external_id: '' });
  protected readonly orgChoice = signal('');
  protected readonly manager = signal<string | null>(null);
  protected readonly currentManager = signal<PartyRef | null>(null);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly errors = signal<Partial<Record<Text, string>>>({});
  protected readonly failure = signal<string | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly saving = signal(false);
  protected readonly unchanged = signal(false);
  protected readonly ready = signal(false);

  constructor() {
    effect(() => {
      const id = this.id();
      const org = this.organization();
      untracked(() => void this.load(id, org));
    });
  }

  protected setText(key: Text, value: string): void {
    this.texts.update((t) => ({ ...t, [key]: value }));
  }

  private async load(id: string | undefined, org: string | undefined): Promise<void> {
    this.title.setTitle(id ? 'Edit person · Cairn' : 'New person · Cairn');
    try {
      const tree = await this.api.organizationTree(false);
      this.organizations.set(organizationOptions(tree));
      if (id) {
        const p = await this.party.getPerson(id);
        if (!p.active) {
          this.loadError.set('This person is inactive. Activate them first to change them.');
          return;
        }
        this.original.set(p);
        this.texts.set({
          name: p.name,
          email: p.email ?? '',
          username: p.username ?? '',
          keycloak_subject: p.keycloak_subject ?? '',
          external_id: p.external_id ?? '',
        });
        this.orgChoice.set(p.organization_id ?? '');
        this.manager.set(p.manager_id);
        this.currentManager.set(p.manager);
        this.title.setTitle(`Edit ${p.name} · Cairn`);
      } else if (org && tree.some((n) => n.id === org)) {
        this.orgChoice.set(org);
      }
      this.ready.set(true);
    } catch (e) {
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, id ? 'This person' : 'The form'));
    }
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    if (this.saving()) {
      return;
    }
    this.failure.set(null);
    this.unchanged.set(false);
    const value = (key: Text) => this.texts()[key].trim() || null;
    const errors: Partial<Record<Text, string>> = {};
    if (!value('name')) {
      errors.name = 'Name is required.';
    }
    const email = value('email');
    if (email && !EMAIL.test(email)) {
      errors.email = 'Enter an email address like name@example.org.';
    }
    this.errors.set(errors);
    if (Object.keys(errors).length > 0) {
      this.failure.set('Some fields need a fix before saving.');
      const form = event.target as HTMLElement;
      whenDrawn(() => focusFirstError(form));
      return;
    }
    const body = {
      name: value('name') ?? '',
      email,
      username: value('username'),
      keycloak_subject: value('keycloak_subject'),
      external_id: value('external_id'),
      organization_id: this.orgChoice() || null,
      manager_id: this.manager(),
    };
    const change = { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
    this.writer.remember(this.author());
    const original = this.original();
    this.saving.set(true);
    try {
      let savedId: string;
      if (original) {
        const patch: PersonPatch = Object.fromEntries(
          Object.entries(body).filter(([key, v]) => v !== (original[key as keyof typeof body] ?? null)),
        );
        if (Object.keys(patch).length === 0) {
          this.unchanged.set(true);
          return;
        }
        savedId = (await this.party.updatePerson(original.id, { ...patch, row_version: original.row_version }, change)).id;
      } else {
        savedId = (await this.party.createPerson(body, change)).id;
      }
      await this.router.navigate(['/people', savedId]);
    } catch (e) {
      this.failure.set(partySaveError(e, original ? 'The person' : 'The new person', 'this account, sign-in subject or directory id is used by someone else.'));
    } finally {
      this.saving.set(false);
    }
  }
}
