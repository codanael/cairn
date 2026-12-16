import { Component, effect, inject, input, signal, untracked } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { Router, RouterLink } from '@angular/router';
import { TeamDetail, TeamPatch } from './api';
import { ApiError, ApiService } from './api.service';
import { PartyApi } from './party-api';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { errorText } from './format';
import { organizationOptions, partySaveError } from './party';
import { Field, FieldControl } from './ui/field';
import { Form, focusFirstError } from './ui/form';
import { FormActions } from './ui/form-actions';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { whenDrawn } from './ui/later';

/** Create a team (`/teams/new`, `?organization=` preselects it) or edit one (`/teams/:id/edit`). */
@Component({
  selector: 'app-team-form',
  imports: [RouterLink, ChangeFields, Field, FieldControl, Form, FormActions, Loading, Message, PageHeader],
  host: { class: 'c-page--form' },
  template: `
    @if (id(); as teamId) {
      <p class="c-back"><a [routerLink]="['/teams', teamId]">← Back to the team</a></p>
      <header appPageHeader [heading]="'Edit ' + (original()?.name ?? 'team')"></header>
    } @else {
      <p class="c-back"><a routerLink="/teams">← All teams</a></p>
      <header appPageHeader heading="New team"></header>
    }
    @if (loadError(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (ready()) {
      <form appForm (submit)="save($event)" novalidate>
        @if (failure(); as message) {
          <p appMessage kind="error" role="alert">{{ message }}</p>
        }
        <p class="c-form__note">Fields marked * are required.</p>
        <div appField label="Name" for="t-name" [required]="true" [error]="errors()['name']" errorId="e-t-name">
          <input id="t-name" appControl #nm [value]="name()" (input)="name.set(nm.value)" />
        </div>
        <div appField label="Organization" for="t-org" [required]="true" [error]="errors()['organization']" errorId="e-t-org">
          <select id="t-org" appControl #og (change)="orgChoice.set(og.value)">
            <option value="" [selected]="!orgChoice()">Choose an organization</option>
            @for (o of organizations(); track o.id) {
              <option [value]="o.id" [selected]="o.id === orgChoice()">{{ o.label }}</option>
            }
          </select>
        </div>
        <div appField label="Directory id" [optional]="true" for="t-external">
          <input id="t-external" appControl #ex [value]="externalId()" (input)="externalId.set(ex.value)" />
        </div>
        <app-change-fields prefix="t" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
        <div appFormActions [sticky]="true">
          <button type="submit" class="primary" [disabled]="saving()">{{ id() ? 'Save' : 'Create' }}</button>
          @if (id(); as teamId) {
            <a [routerLink]="['/teams', teamId]">Cancel</a>
          } @else {
            <a routerLink="/teams">Cancel</a>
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
export class TeamForm {
  readonly id = input<string>();
  readonly organization = input<string>();

  private readonly api = inject(ApiService);
  private readonly party = inject(PartyApi);
  private readonly router = inject(Router);
  private readonly title = inject(Title);
  private readonly writer = inject(Author);

  protected readonly original = signal<TeamDetail | null>(null);
  protected readonly organizations = signal<{ id: string; label: string }[]>([]);
  protected readonly name = signal('');
  protected readonly orgChoice = signal('');
  protected readonly externalId = signal('');
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly errors = signal<Record<string, string>>({});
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

  private async load(id: string | undefined, org: string | undefined): Promise<void> {
    this.title.setTitle(id ? 'Edit team · Cairn' : 'New team · Cairn');
    try {
      const tree = await this.api.organizationTree(false);
      this.organizations.set(organizationOptions(tree));
      if (id) {
        const team = await this.party.getTeam(id);
        if (!team.active) {
          this.loadError.set('This team is inactive. Activate it first to change it.');
          return;
        }
        this.original.set(team);
        this.name.set(team.name);
        this.orgChoice.set(team.organization_id);
        this.externalId.set(team.external_id ?? '');
        this.title.setTitle(`Edit ${team.name} · Cairn`);
      } else if (org && tree.some((n) => n.id === org)) {
        this.orgChoice.set(org);
      }
      this.ready.set(true);
    } catch (e) {
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, id ? 'This team' : 'The form'));
    }
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    if (this.saving()) {
      return;
    }
    this.failure.set(null);
    this.unchanged.set(false);
    const name = this.name().trim();
    const organization = this.orgChoice();
    const errors: Record<string, string> = {};
    if (!name) {
      errors['name'] = 'Name is required.';
    }
    if (!organization) {
      errors['organization'] = 'Choose an organization.';
    }
    this.errors.set(errors);
    if (Object.keys(errors).length > 0) {
      this.failure.set('Some fields need a fix before saving.');
      const form = event.target as HTMLElement;
      whenDrawn(() => focusFirstError(form));
      return;
    }
    const externalId = this.externalId().trim() || null;
    const change = { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
    this.writer.remember(this.author());
    const original = this.original();
    this.saving.set(true);
    try {
      let savedId: string;
      if (original) {
        const patch: TeamPatch = {
          ...(name !== original.name ? { name } : {}),
          ...(organization !== original.organization_id ? { organization_id: organization } : {}),
          ...(externalId !== original.external_id ? { external_id: externalId } : {}),
        };
        if (Object.keys(patch).length === 0) {
          this.unchanged.set(true);
          return;
        }
        savedId = (await this.party.updateTeam(original.id, { ...patch, row_version: original.row_version }, change)).id;
      } else {
        savedId = (await this.party.createTeam({ name, organization_id: organization, external_id: externalId }, change)).id;
      }
      await this.router.navigate(['/teams', savedId]);
    } catch (e) {
      this.failure.set(partySaveError(e, original ? 'The team' : 'The new team', 'the organization has a team with this name, or this directory id is used.'));
    } finally {
      this.saving.set(false);
    }
  }
}
