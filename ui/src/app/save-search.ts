import { Component, inject, input, model, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { SavedQuery, SearchQuery } from './api';
import { ApiError, ApiService } from './api.service';
import { Auth } from './auth';
import { Author } from './author';
import { Rights } from './rights';
import { SavedQueriesApi } from './saved-queries-api';
import { Message } from './ui/message';

export type Visibility = SavedQuery['visibility'];

export interface ShareOption {
  id: string;
  name: string;
}

/**
 * Who sees a saved search: only the owner; the people who read an organization the user may write (a writer role);
 * everyone (an administrator). The server checks the same rules.
 */
@Component({
  selector: 'app-share-fields',
  styles: `
    fieldset { display: grid; gap: var(--space-1); border: none; padding: 0; margin: 0; min-width: 0; }
    legend { font-weight: 600; padding: 0; margin-bottom: var(--space-1); color: var(--text-strong); }
    label.check { display: flex; gap: var(--space-2); align-items: center; font-weight: 400; }
    label.check input { min-width: 0; }
    select { justify-self: start; margin-left: var(--space-6); }
  `,
  template: `
    <fieldset>
      <legend>Who sees it</legend>
      <label class="check">
        <input type="radio" [name]="prefix() + '-who'" value="private" [checked]="visibility() === 'private'" (change)="visibility.set('private')" />
        Only me
      </label>
      @if (organizations().length > 0) {
        <label class="check">
          <input type="radio" [name]="prefix() + '-who'" value="organization" [checked]="visibility() === 'organization'" (change)="pickOrganization()" />
          The people who read an organization
        </label>
        @if (visibility() === 'organization') {
          <select aria-label="Organization" #org (change)="organization.set(org.value)">
            @for (o of organizations(); track o.id) {
              <option [value]="o.id" [selected]="o.id === organization()">{{ o.name }}</option>
            }
          </select>
        }
      }
      @if (rights.isAdmin()) {
        <label class="check">
          <input type="radio" [name]="prefix() + '-who'" value="everyone" [checked]="visibility() === 'everyone'" (change)="visibility.set('everyone')" />
          Everyone
        </label>
      }
    </fieldset>
  `,
})
export class ShareFields {
  private readonly api = inject(ApiService);
  private readonly auth = inject(Auth);
  protected readonly rights = inject(Rights);

  readonly prefix = input('share');
  readonly visibility = model<Visibility>('private');
  readonly organization = model<string | null>(null);
  protected readonly organizations = signal<ShareOption[]>([]);

  constructor() {
    if (this.auth.canWrite()) {
      // Through a promise, so a missing answer never breaks the page that holds this form.
      Promise.resolve()
        .then(() => this.api.myOrganizations())
        .then(
        (mine) =>
          this.organizations.set(
            mine.organizations.filter((o) => mine.all || o.level !== 'read').map((o) => ({ id: o.id, name: o.name })),
          ),
        () => undefined,
      );
    }
  }

  protected pickOrganization(): void {
    this.visibility.set('organization');
    if (!this.organizations().some((o) => o.id === this.organization())) {
      this.organization.set(this.organizations()[0]?.id ?? null);
    }
  }
}

/** The words of a refused save or change of a saved search. */
export function saveRefusal(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 403 || e.status === 409 || (e.status === 422 && e.message)) {
      return e.message ? `${e.message[0].toUpperCase()}${e.message.slice(1)}.` : 'The server refused the change.';
    }
    if (e.status === 422) {
      return 'The name or the search is not valid.';
    }
    if (e.status === null) {
      return 'The server cannot be reached.';
    }
  }
  return 'The search could not be saved.';
}

/**
 * "Save this search" on the search page: a name, a description and who sees it. Opened from the page of a saved search
 * ("Edit the filter", the address holds `saved=<code>`), it also offers to save the filter into that search: its code,
 * and so the address of its export, stay the same.
 */
@Component({
  selector: 'app-save-search',
  imports: [Message, RouterLink, ShareFields],
  styles: `
    /* On the line of the tools of the results (search.ts): the buttons on the line, a form or a message under it. */
    .save { display: contents; }
    .save > form, .save > p { flex: 1 0 100%; order: 1; min-width: 0; }
    form { display: grid; gap: var(--space-4); max-width: var(--content-form); margin: var(--space-2) 0 0; padding: var(--space-4); border: var(--stroke-1) solid var(--border); border-radius: var(--radius-md); }
    form > label { display: grid; gap: var(--space-1); font-weight: 600; color: var(--text-strong); }
    form > label > input, form > label > textarea { font-weight: 400; max-width: none; width: 100%; box-sizing: border-box; }
  `,
  template: `
    <div class="save">
      @if (replacing(); as code) {
        <button type="button" (click)="update(code)" [disabled]="saving()">Save the filter into the saved search</button>
        @if (updateError(); as e) {
          <p appMessage kind="error" role="alert">{{ e }}</p>
        }
      }
      <button type="button" (click)="toggle()" [attr.aria-expanded]="open()" aria-controls="s-save">Save this search</button>
      @if (open()) {
        <form id="s-save" aria-label="Save this search" (submit)="$event.preventDefault(); save()">
          <label>
            Name
            <input #nameBox maxlength="200" [value]="name()" (input)="name.set(nameBox.value)" />
          </label>
          <label>
            Description
            <textarea #descBox maxlength="2000" rows="2" [value]="description()" (input)="description.set(descBox.value)"></textarea>
          </label>
          <app-share-fields prefix="s-save" [(visibility)]="visibility" [(organization)]="organization" />
          <div>
            <button type="submit" [disabled]="saving()">{{ saving() ? 'Saving…' : 'Save' }}</button>
          </div>
          @if (error(); as e) {
            <p appMessage kind="error" role="alert">{{ e }}</p>
          }
        </form>
      }
      @if (saved(); as s) {
        <p appMessage kind="success" role="status">Saved as <a [routerLink]="['/saved-searches', s.code]">{{ s.name }}</a>.</p>
      }
    </div>
  `,
})
export class SaveSearch {
  private readonly savedApi = inject(SavedQueriesApi);
  private readonly author = inject(Author);

  /** The search to save: the one the page ran. */
  readonly query = input.required<SearchQuery>();

  /** The code of the saved search whose filter is edited here, from the address; null for a new search. */
  protected readonly replacing = signal<string | null>(null);
  protected readonly updateError = signal<string | null>(null);

  protected readonly open = signal(false);
  protected readonly name = signal('');
  protected readonly description = signal('');
  protected readonly visibility = signal<Visibility>('private');
  protected readonly organization = signal<string | null>(null);
  protected readonly saving = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly saved = signal<SavedQuery | null>(null);

  constructor() {
    inject(ActivatedRoute)
      .queryParamMap.pipe(takeUntilDestroyed())
      .subscribe((params) => this.replacing.set(params.get('saved') || null));
  }

  /** Save the filter that ran into the saved search of the address. */
  protected async update(code: string): Promise<void> {
    if (this.saving()) {
      return;
    }
    this.saving.set(true);
    this.updateError.set(null);
    this.saved.set(null);
    try {
      this.saved.set(await this.savedApi.update(code, { query: this.query() }, { actor: this.author.name() }));
    } catch (e) {
      this.updateError.set(saveRefusal(e));
    } finally {
      this.saving.set(false);
    }
  }

  protected toggle(): void {
    this.open.set(!this.open());
    this.error.set(null);
  }

  protected async save(): Promise<void> {
    if (this.saving()) {
      return;
    }
    const name = this.name().trim();
    if (!name) {
      this.error.set('Give the search a name.');
      return;
    }
    const visibility = this.visibility();
    if (visibility === 'organization' && !this.organization()) {
      this.error.set('Choose the organization.');
      return;
    }
    this.saving.set(true);
    this.error.set(null);
    try {
      const saved = await this.savedApi.save(
        {
          name,
          description: this.description().trim() || null,
          query: this.query(),
          visibility,
          organization_id: visibility === 'organization' ? this.organization() : null,
        },
        { actor: this.author.name() },
      );
      this.saved.set(saved);
      this.open.set(false);
      this.name.set('');
      this.description.set('');
    } catch (e) {
      this.error.set(saveRefusal(e));
    } finally {
      this.saving.set(false);
    }
  }
}
