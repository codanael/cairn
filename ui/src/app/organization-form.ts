import { Component, effect, inject, input, signal, untracked } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { Router, RouterLink } from '@angular/router';
import { OrganizationDetail, OrganizationNode, OrganizationPatch } from './api';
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

/** The organization and every organization under it, in a depth-first list: they cannot become its parent. */
export function subtree(nodes: OrganizationNode[], id: string): Set<string> {
  const out = new Set<string>();
  const start = nodes.findIndex((n) => n.id === id);
  if (start < 0) {
    return out;
  }
  out.add(id);
  for (let i = start + 1; i < nodes.length && nodes[i].depth > nodes[start].depth; i++) {
    out.add(nodes[i].id);
  }
  return out;
}

/** Create an organization (`/organizations/new`, `?parent=` preselects the parent) or edit one. */
@Component({
  selector: 'app-organization-form',
  imports: [RouterLink, ChangeFields, Field, FieldControl, Form, FormActions, Loading, Message, PageHeader],
  host: { class: 'c-page--form' },
  template: `
    @if (id(); as orgId) {
      <p class="c-back"><a [routerLink]="['/organizations', orgId]">← Back to the organization</a></p>
      <header appPageHeader [heading]="'Edit ' + (original()?.name ?? 'organization')"></header>
    } @else {
      <p class="c-back"><a routerLink="/organizations">← All organizations</a></p>
      <header appPageHeader heading="New organization"></header>
    }
    @if (loadError(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (ready()) {
      <form appForm (submit)="save($event)" novalidate>
        @if (failure(); as message) {
          <p appMessage kind="error" role="alert">{{ message }}</p>
        }
        <p class="c-form__note">Fields marked * are required.</p>
        <div appField label="Name" for="o-name" [required]="true" [error]="nameError()" errorId="e-o-name">
          <input id="o-name" appControl #nm [value]="name()" (input)="name.set(nm.value)" />
        </div>
        <div appField label="Belongs to" for="o-parent">
          <select id="o-parent" appControl #pr (change)="parentChoice.set(pr.value)">
            <option value="" [selected]="!parentChoice()">Nothing (top level)</option>
            @for (o of parents(); track o.id) {
              <option [value]="o.id" [selected]="o.id === parentChoice()">{{ o.label }}</option>
            }
          </select>
        </div>
        <div appField label="Directory id" [optional]="true" for="o-external">
          <input id="o-external" appControl #ex [value]="externalId()" (input)="externalId.set(ex.value)" />
        </div>
        <app-change-fields prefix="o" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
        <div appFormActions [sticky]="true">
          <button type="submit" class="primary" [disabled]="saving()">{{ id() ? 'Save' : 'Create' }}</button>
          @if (id(); as orgId) {
            <a [routerLink]="['/organizations', orgId]">Cancel</a>
          } @else {
            <a routerLink="/organizations">Cancel</a>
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
export class OrganizationForm {
  readonly id = input<string>();
  /** `?parent=` when creating. */
  readonly parent = input<string>();

  private readonly api = inject(ApiService);
  private readonly party = inject(PartyApi);
  private readonly router = inject(Router);
  private readonly title = inject(Title);
  private readonly writer = inject(Author);

  protected readonly original = signal<OrganizationDetail | null>(null);
  protected readonly parents = signal<{ id: string; label: string }[]>([]);
  protected readonly name = signal('');
  protected readonly parentChoice = signal('');
  protected readonly externalId = signal('');
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly nameError = signal<string | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly saving = signal(false);
  protected readonly unchanged = signal(false);
  protected readonly ready = signal(false);

  constructor() {
    effect(() => {
      const id = this.id();
      const parent = this.parent();
      untracked(() => void this.load(id, parent));
    });
  }

  private async load(id: string | undefined, parent: string | undefined): Promise<void> {
    this.title.setTitle(id ? 'Edit organization · Cairn' : 'New organization · Cairn');
    try {
      const tree = await this.api.organizationTree(false);
      if (id) {
        const org = await this.party.getOrganization(id);
        if (!org.active) {
          this.loadError.set('This organization is inactive. Activate it first to change it.');
          return;
        }
        const excluded = subtree(tree, id);
        this.parents.set(organizationOptions(tree.filter((n) => !excluded.has(n.id))));
        this.original.set(org);
        this.name.set(org.name);
        this.parentChoice.set(org.parent_id ?? '');
        this.externalId.set(org.external_id ?? '');
        this.title.setTitle(`Edit ${org.name} · Cairn`);
      } else {
        this.parents.set(organizationOptions(tree));
        this.parentChoice.set(parent && tree.some((n) => n.id === parent) ? parent : '');
      }
      this.ready.set(true);
    } catch (e) {
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, id ? 'This organization' : 'The form'));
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
    this.nameError.set(name ? null : 'Name is required.');
    if (!name) {
      this.failure.set('Some fields need a fix before saving.');
      const form = event.target as HTMLElement;
      whenDrawn(() => focusFirstError(form));
      return;
    }
    const parent = this.parentChoice() || null;
    const externalId = this.externalId().trim() || null;
    const change = { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
    this.writer.remember(this.author());
    const original = this.original();
    this.saving.set(true);
    try {
      let savedId: string;
      if (original) {
        const patch: OrganizationPatch = {
          ...(name !== original.name ? { name } : {}),
          ...(parent !== original.parent_id ? { parent_id: parent } : {}),
          ...(externalId !== original.external_id ? { external_id: externalId } : {}),
        };
        if (Object.keys(patch).length === 0) {
          this.unchanged.set(true);
          return;
        }
        savedId = (await this.party.updateOrganization(original.id, { ...patch, row_version: original.row_version }, change)).id;
      } else {
        savedId = (await this.party.createOrganization({ name, parent_id: parent, external_id: externalId }, change)).id;
      }
      await this.router.navigate(['/organizations', savedId]);
    } catch (e) {
      this.failure.set(
        partySaveError(e, original ? 'The organization' : 'The new organization', 'another organization has this name there, or this directory id.'),
      );
    } finally {
      this.saving.set(false);
    }
  }
}
