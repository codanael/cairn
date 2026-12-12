import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { Router, RouterLink } from '@angular/router';
import { AttributeDefinition, Ci, CiClass, CiRelationship, JsonValue, UniquenessRule } from './api';
import { ApiError, ApiService } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { CiCopyApi } from './ci-copy-api';
import { classUnder } from './ci-detail';
import { inputTypeFor, parseField, saveErrorText } from './edit';
import { errorText } from './format';
import { IdentifierApi } from './identifier-api';
import { OrganizationChoice, organizationChoices } from './party';
import { Rights } from './rights';

/** A relationship type the copy may take, with the number of relationships of the item of that type. */
export interface RelChoice {
  type: string;
  label: string;
  count: number;
}

/**
 * The relationship types of an item that a copy can take: those in which the item is the source, and the symmetric
 * ones in either direction (the API copies the same set). By label.
 */
export function relationshipChoices(rels: CiRelationship[], symmetric: ReadonlySet<string>): RelChoice[] {
  const byType = new Map<string, RelChoice>();
  for (const r of rels) {
    if (r.direction !== 'outgoing' && !symmetric.has(r.rel_type)) {
      continue;
    }
    const choice = byType.get(r.rel_type) ?? { type: r.rel_type, label: r.label, count: 0 };
    if (r.direction === 'outgoing') {
      choice.label = r.label;
    }
    choice.count++;
    byType.set(r.rel_type, choice);
  }
  return [...byType.values()].sort((a, b) => a.label.localeCompare(b.label));
}

/**
 * The required attributes of item `c` that a uniqueness rule of its class (or of a class above it) covers: the copy
 * does not take their value, so it needs a new one. In the order of the definitions.
 */
export function uniqueRequired(c: Ci, defs: AttributeDefinition[], rules: UniquenessRule[], classes: CiClass[]): AttributeDefinition[] {
  const parents = new Map(classes.map((k) => [k.code, k.parent]));
  return defs.filter(
    (d) => d.is_required && d.code in c.attrs && rules.some((r) => r.attribute === d.code && classUnder(parents, c.class, r.class)),
  );
}

/** Copy an item (`/cis/:id/copy`): the copy is made at once, then its edit form opens. */
@Component({
  selector: 'app-ci-copy',
  imports: [RouterLink, ChangeFields],
  template: `
    <p><a [routerLink]="['/cis', id()]">← Back to the item</a></p>
    <h1>Copy {{ original()?.name ?? 'configuration item' }}</h1>

    @if (loadError(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (original(); as c) {
      <p id="copy-rule">
        The copy is a new item in the lifecycle Planned, with the class, attributes, criticality and product models of
        {{ c.name }}. Identifiers, attributes that must be unique, what the sources say, software, vulnerabilities,
        linked records and history are not copied.
      </p>
      <form class="edit" (submit)="save($event)" novalidate>
        @if (failure(); as message) {
          <p class="message error" role="alert">{{ message }}</p>
        }
        <div class="field">
          <label for="copy-name">Name</label>
          <input
            id="copy-name"
            #nm
            aria-required="true"
            [value]="name()"
            (input)="name.set(nm.value)"
            [attr.aria-invalid]="!!errors()['name']"
            [attr.aria-describedby]="errors()['name'] ? 'e-copy-name' : null"
          />
          @if (errors()['name']; as e) {
            <p class="field-error" id="e-copy-name">{{ e }}</p>
          }
        </div>

        @if (orgChoices().length > 0) {
          <div class="field">
            <label for="copy-organization">Organization</label>
            <select
              id="copy-organization"
              #og
              (change)="organization.set(og.value)"
              [attr.aria-invalid]="!!errors()['organization']"
              [attr.aria-describedby]="errors()['organization'] ? 'e-copy-organization' : null"
            >
              @if (!organization()) {
                <option value="" disabled selected>Choose an organization</option>
              }
              @for (o of orgChoices(); track o.id) {
                <option [value]="o.id" [selected]="o.id === organization()">{{ o.label }}</option>
              }
            </select>
            @if (errors()['organization']; as e) {
              <p class="field-error" id="e-copy-organization">{{ e }}</p>
            }
          </div>
        }

        @for (d of uniqueFields(); track d.code) {
          <div class="field">
            <label [for]="'copy-attr-' + d.code">{{ d.label }}</label>
            <input
              [id]="'copy-attr-' + d.code"
              #av
              [type]="inputType(d)"
              aria-required="true"
              [value]="attrTexts()[d.code] ?? ''"
              (input)="setAttr(d.code, av.value)"
              [attr.aria-invalid]="!!errors()['attr:' + d.code]"
              [attr.aria-describedby]="'h-copy-attr-' + d.code + (errors()['attr:' + d.code] ? ' e-copy-attr-' + d.code : '')"
            />
            <p class="muted hint" [id]="'h-copy-attr-' + d.code">Must be unique: the value of {{ c.name }} is not copied.</p>
            @if (errors()['attr:' + d.code]; as e) {
              <p class="field-error" [id]="'e-copy-attr-' + d.code">{{ e }}</p>
            }
          </div>
        }

        @if (mayAddContacts() || relChoices().length > 0) {
          <fieldset class="choices" id="copy-also">
            <legend class="label">Also copy</legend>
            @if (mayAddContacts()) {
              <label>
                <input type="checkbox" id="copy-contacts" #ct [checked]="contacts()" (change)="contacts.set(ct.checked)" />
                The contacts ({{ contactCount() }})
              </label>
            }
            @for (r of relChoices(); track r.type) {
              <label>
                <input type="checkbox" [id]="'copy-rel-' + r.type" #rc [checked]="types().has(r.type)" (change)="setType(r.type, rc.checked)" />
                The relationships "{{ r.label }}" ({{ r.count }})
              </label>
            }
          </fieldset>
        }

        <h2>About this change</h2>
        <app-change-fields prefix="copy" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />

        <div class="actions">
          <button type="submit" class="primary" [disabled]="saving()">Copy</button>
          <a [routerLink]="['/cis', c.id]">Cancel</a>
        </div>
      </form>
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class CiCopy {
  /** The `:id` of the route: the item to copy. */
  readonly id = input.required<string>();

  private readonly api = inject(ApiService);
  private readonly copies = inject(CiCopyApi);
  private readonly router = inject(Router);
  private readonly writer = inject(Author);
  private readonly title = inject(Title);
  private readonly rights = inject(Rights);
  private readonly identifiers = inject(IdentifierApi);

  protected readonly original = signal<Ci | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly name = signal('');
  protected readonly organization = signal('');
  protected readonly contacts = signal(false);
  protected readonly contactCount = signal(0);
  /** Adding contacts changes the copy: only with the right to change items of its class. */
  protected readonly mayAddContacts = computed(() => {
    const c = this.original();
    return this.contactCount() > 0 && !!c && this.rights.can('update', c.class);
  });
  /** The required attributes that must be unique: the copy needs a new value of each. */
  protected readonly uniqueFields = signal<AttributeDefinition[]>([]);
  /** The text of each of those fields, by attribute code. */
  protected readonly attrTexts = signal<Record<string, string>>({});
  protected inputType = inputTypeFor;
  protected readonly relChoices = signal<RelChoice[]>([]);
  /** The chosen relationship types. */
  protected readonly types = signal(new Set<string>());
  private readonly allOrgChoices = signal<OrganizationChoice[]>([]);
  /** The organizations the user may write; every one when they have no limit. */
  protected readonly orgChoices = computed(() => {
    const writable = this.rights.writableOrganizations();
    const all = this.allOrgChoices();
    if (writable === null) {
      return all;
    }
    const ids = new Set(writable.map((o) => o.id));
    return all.filter((c) => ids.has(c.id));
  });
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly errors = signal<Record<string, string>>({});
  protected readonly failure = signal<string | null>(null);
  protected readonly saving = signal(false);

  constructor() {
    effect(() => {
      const id = this.id();
      untracked(() => void this.load(id));
    });
    // The organization of the item when the user may write it; else their only write grant; else they choose.
    effect(() => {
      const choices = this.orgChoices();
      const c = this.original();
      untracked(() => {
        if (!c || this.organization() || choices.length === 0) {
          return;
        }
        const own = choices.some((o) => o.id === c.organization_id) ? c.organization_id : null;
        this.organization.set(own ?? this.rights.defaultOrganization() ?? '');
      });
    });
  }

  protected setType(type: string, on: boolean): void {
    this.types.update((s) => {
      const next = new Set(s);
      if (on) {
        next.add(type);
      } else {
        next.delete(type);
      }
      return next;
    });
  }

  protected setAttr(code: string, text: string): void {
    this.attrTexts.update((t) => ({ ...t, [code]: text }));
  }

  private async load(id: string): Promise<void> {
    this.title.setTitle('Copy a configuration item · Cairn');
    void organizationChoices(this.api).then((choices) => this.allOrgChoices.set(choices));
    try {
      const [c] = await Promise.all([this.api.getCi(id), this.rights.settled()]);
      if (c.deleted_at) {
        this.loadError.set('This configuration item is deleted. Restore it before you copy it.');
        return;
      }
      this.name.set(`${c.name} (copy)`);
      this.reason.set(`Copy of ${c.name}`);
      this.title.setTitle(`Copy ${c.name} · Cairn`);
      this.original.set(c);
    } catch (e) {
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'This configuration item'));
      return;
    }
    // Without them, the choices are left out: the item is still copied.
    this.api.contacts(id).then(
      (list) => this.contactCount.set(list.length),
      () => this.contactCount.set(0),
    );
    Promise.all([this.api.relationships(id), this.copies.symmetricTypes().catch(() => new Set<string>())]).then(
      ([rels, symmetric]) => this.relChoices.set(relationshipChoices(rels, symmetric)),
      () => this.relChoices.set([]),
    );
    // Without them, the copy is refused by the server with a message that names the attribute.
    const c = this.original();
    if (c) {
      Promise.all([this.api.attributes(c.class), this.identifiers.uniquenessRules(), this.api.classes()]).then(
        ([defs, rules, classes]) => this.uniqueFields.set(uniqueRequired(c, defs, rules, classes)),
        () => this.uniqueFields.set([]),
      );
    }
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    const c = this.original();
    if (!c || this.saving()) {
      return;
    }
    this.failure.set(null);
    const errors: Record<string, string> = {};
    const name = this.name().trim();
    if (!name) {
      errors['name'] = 'Name is required.';
    }
    if (this.orgChoices().length > 0 && !this.organization()) {
      errors['organization'] = 'Choose an organization.';
    }
    const attrs: Record<string, JsonValue> = {};
    for (const d of this.uniqueFields()) {
      const parsed = parseField(d, this.attrTexts()[d.code] ?? '');
      if (!parsed.ok) {
        errors['attr:' + d.code] = parsed.error;
      } else if (parsed.value !== null) {
        attrs[d.code] = parsed.value;
      }
    }
    this.errors.set(errors);
    if (Object.keys(errors).length > 0) {
      this.failure.set('Some fields need a fix before copying.');
      return;
    }
    const offered = new Set(this.relChoices().map((r) => r.type));
    const body = {
      name,
      ...(this.organization() ? { organization_id: this.organization() } : {}),
      contacts: this.mayAddContacts() && this.contacts(),
      relationship_types: [...this.types()].filter((t) => offered.has(t)).sort(),
      ...(Object.keys(attrs).length > 0 ? { attrs } : {}),
    };
    this.writer.remember(this.author());
    this.saving.set(true);
    try {
      const copy = await this.copies.copy(c.id, body, { actor: this.author(), reason: this.reason(), ticket: this.ticket() });
      // Without the right to change the copy, the guard of the edit form opens the page of the copy.
      await this.router.navigate(['/cis', copy.id, 'edit']);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.failure.set(saveErrorText(status, e instanceof ApiError ? e.message : '', 'The copy'));
    } finally {
      this.saving.set(false);
    }
  }
}
