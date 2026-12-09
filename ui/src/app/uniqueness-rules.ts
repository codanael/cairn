import { DatePipe } from '@angular/common';
import { Component, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { AttributeDefinition, CiClass, IdentifierKind, UniquenessRule, UniquenessRuleChange } from './api';
import { ApiError, ApiService, Change } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { saveErrorText } from './edit';
import { errorText } from './format';
import { IdentifierApi } from './identifier-api';
import { Rights } from './rights';

/** Attribute types a rule may not use: the database refuses them too. */
const NOT_UNIQUE_TYPES: readonly string[] = ['bool', 'json', 'text', 'markdown'];

/** The words of a scope. */
export function scopeText(scope: string): string {
  return scope === 'organization' ? 'Within each organization' : 'Across all organizations';
}

/** A change of a rule in words, e.g. `Added: Server, serial number, across all organizations`. */
export function ruleChangeText(change: Pick<UniquenessRuleChange, 'op' | 'rule'>): string {
  const rule = change.rule;
  const parts = [rule['class_label'], rule['field_label'], typeof rule['scope'] === 'string' ? scopeText(rule['scope']).toLowerCase() : null];
  const what = parts.filter((p) => typeof p === 'string' && p).join(', ');
  return `${change.op === 'D' ? 'Removed' : 'Added'}: ${what}`;
}

/** The fields a rule may use on a class: an identifier kind (`kind:<code>`), the name, or an attribute (`attr:<code>`). */
export function ruleFields(kinds: readonly IdentifierKind[], attributes: readonly AttributeDefinition[]): { value: string; label: string }[] {
  return [
    ...kinds.map((k) => ({ value: `kind:${k.code}`, label: `Identifier: ${k.label}` })),
    { value: 'attr:name', label: 'Name' },
    ...attributes.filter((a) => !NOT_UNIQUE_TYPES.includes(a.data_type)).map((a) => ({ value: `attr:${a.code}`, label: `Attribute: ${a.label}` })),
  ];
}

/**
 * The uniqueness rules (`/uniqueness-rules`, ADR 0023): no two live items of a class (and its subclasses) may share
 * the value of an identifier kind or of an attribute, across all organizations or within each one. Everyone may
 * read them; administrators add and remove them.
 */
@Component({
  selector: 'app-uniqueness-rules',
  imports: [ChangeFields, DatePipe, RouterLink],
  template: `
    <h1>Uniqueness rules</h1>
    <p class="muted">
      Under a rule, no two items of a class and its subclasses may have the same value. Identifiers are compared as for
      their kind (a serial number without case, a MAC address without separators); names and attributes without case
      and without the spaces around them. Deleted items are not counted. See also the
      <a routerLink="/duplicates">possible duplicates</a>.
    </p>
    @if (done(); as message) {
      <p class="message" role="status">{{ message }}</p>
    }
    @if (rights.isAdmin() && !adding() && removing() === null) {
      <div class="actions">
        <button type="button" id="new-rule" (click)="openAdd()">Add a rule</button>
      </div>
    }
    @if (adding()) {
      <form class="edit confirm" (submit)="create($event)" novalidate aria-labelledby="new-rule-title">
        <h2 id="new-rule-title">New rule</h2>
        @if (failure(); as message) {
          <p class="message error" role="alert">{{ message }}</p>
        }
        <div class="field">
          <label for="r-class">Class</label>
          <select id="r-class" #rc aria-required="true" (change)="chooseClass(rc.value)">
            <option value="" [selected]="!cls()">Choose a class</option>
            @for (c of classes(); track c.code) {
              <option [value]="c.code" [selected]="c.code === cls()">{{ c.label }}</option>
            }
          </select>
        </div>
        <div class="field">
          <label for="r-field">Value that must be unique</label>
          <select id="r-field" #rf aria-required="true" (change)="field.set(rf.value)" [disabled]="!cls()">
            <option value="" [selected]="!field()">Choose a value</option>
            @for (f of fields(); track f.value) {
              <option [value]="f.value" [selected]="f.value === field()">{{ f.label }}</option>
            }
          </select>
        </div>
        <fieldset class="choices">
          <legend class="label">Scope</legend>
          @for (s of scopes; track s) {
            <label><input type="radio" name="r-scope" [value]="s" [checked]="scope() === s" (change)="scope.set(s)" /> {{ scopeText(s) }}</label>
          }
        </fieldset>
        <p class="muted hint">The rule cannot be added while items share a value: the message names a few of them.</p>
        <app-change-fields prefix="r" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
        <div class="actions">
          <button type="submit" class="primary" [disabled]="busy()">Add the rule</button>
          <button type="button" (click)="close()">Cancel</button>
        </div>
      </form>
    }

    @if (error(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (rules(); as all) {
      @if (all.length === 0) {
        <p class="muted">There are no uniqueness rules.</p>
      } @else {
        <table id="rules">
          <caption class="visually-hidden">Uniqueness rules</caption>
          <thead>
            <tr>
              <th scope="col">Class</th>
              <th scope="col">Unique value</th>
              <th scope="col">Scope</th>
              <th scope="col">Added</th>
              @if (rights.isAdmin()) {
                <th scope="col"><span class="visually-hidden">Actions</span></th>
              }
            </tr>
          </thead>
          <tbody>
            @for (r of all; track r.id) {
              <tr>
                <th scope="row">{{ r.class_label }}</th>
                <td>{{ r.field_label }}</td>
                <td>{{ scopeText(r.scope) }}</td>
                <td>{{ r.created_at | date: 'yyyy-MM-dd' }}</td>
                @if (rights.isAdmin()) {
                  <td>
                    @if (!adding() && removing() === null) {
                      <button type="button" class="link" (click)="openRemove(r)" [attr.aria-label]="'Remove the rule on ' + r.field_label + ' of ' + r.class_label">Remove</button>
                    }
                  </td>
                }
              </tr>
            }
          </tbody>
        </table>
      }
      @if (removing(); as r) {
        <form class="edit confirm" (submit)="remove($event, r)" novalidate aria-labelledby="remove-rule-title">
          <h2 id="remove-rule-title">Remove the rule on {{ r.field_label }} of {{ r.class_label }}?</h2>
          @if (failure(); as message) {
            <p class="message error" role="alert">{{ message }}</p>
          }
          <app-change-fields prefix="d" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
          <div class="actions">
            <button type="submit" class="danger" [disabled]="busy()">Remove</button>
            <button type="button" (click)="close()">Cancel</button>
          </div>
        </form>
      }
      @if (history().length > 0) {
        <h2>Latest changes</h2>
        <ul id="rule-history">
          @for (h of history(); track h.id) {
            <li>
              {{ h.at | date: 'yyyy-MM-dd HH:mm' }} · {{ ruleChangeText(h) }}
              @if (h.change_set; as cs) {
                <span class="muted">· {{ cs.actor }}</span>
              }
            </li>
          }
        </ul>
      }
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class UniquenessRules {
  protected readonly rights = inject(Rights);
  private readonly api = inject(ApiService);
  private readonly ident = inject(IdentifierApi);
  private readonly writer = inject(Author);

  protected readonly scopes = ['global', 'organization'] as const;
  protected readonly scopeText = scopeText;
  protected readonly ruleChangeText = ruleChangeText;
  protected readonly rules = signal<UniquenessRule[] | null>(null);
  protected readonly history = signal<UniquenessRuleChange[]>([]);
  protected readonly error = signal<string | null>(null);
  protected readonly classes = signal<CiClass[]>([]);
  private readonly kinds = signal<IdentifierKind[]>([]);
  private readonly attributes = signal<AttributeDefinition[]>([]);
  protected readonly fields = computed(() => ruleFields(this.kinds(), this.attributes()));
  protected readonly adding = signal(false);
  protected readonly removing = signal<UniquenessRule | null>(null);
  protected readonly cls = signal('');
  protected readonly field = signal('');
  protected readonly scope = signal<'global' | 'organization'>('global');
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly failure = signal<string | null>(null);
  protected readonly done = signal<string | null>(null);
  protected readonly busy = signal(false);
  private latestAttributes = 0;

  constructor() {
    void this.load();
  }

  protected async openAdd(): Promise<void> {
    this.cls.set('');
    this.field.set('');
    this.scope.set('global');
    this.failure.set(null);
    this.done.set(null);
    this.adding.set(true);
    try {
      const [classes, kinds] = await Promise.all([this.api.classes(), this.api.identifierKinds()]);
      this.classes.set(classes);
      this.kinds.set(kinds);
    } catch (e) {
      this.failure.set(errorText(e instanceof ApiError ? e.status : null, 'The classes'));
    }
  }

  protected openRemove(rule: UniquenessRule): void {
    this.failure.set(null);
    this.done.set(null);
    this.removing.set(rule);
  }

  protected close(): void {
    this.adding.set(false);
    this.removing.set(null);
    this.failure.set(null);
  }

  protected async chooseClass(code: string): Promise<void> {
    this.cls.set(code);
    this.field.set('');
    this.attributes.set([]);
    const ticket = ++this.latestAttributes;
    if (!code) {
      return;
    }
    try {
      const defs = await this.api.attributes(code);
      if (ticket === this.latestAttributes) {
        this.attributes.set(defs);
      }
    } catch {
      // Without the attributes, the identifiers and the name are still offered.
    }
  }

  protected async create(event: Event): Promise<void> {
    event.preventDefault();
    const field = this.field();
    if (!this.cls() || !field) {
      this.failure.set('Choose a class and the value that must be unique.');
      return;
    }
    const [type, code] = [field.slice(0, field.indexOf(':')), field.slice(field.indexOf(':') + 1)];
    const body = { class: this.cls(), scope: this.scope(), ...(type === 'kind' ? { identifier_kind: code } : { attribute: code }) };
    await this.run(() => this.ident.createUniquenessRule(body, this.change()), 'The rule is added.', 'The rule');
  }

  protected async remove(event: Event, rule: UniquenessRule): Promise<void> {
    event.preventDefault();
    await this.run(() => this.ident.deleteUniquenessRule(rule.id, this.change()), 'The rule is removed.', 'The rule');
  }

  private change(): Change {
    this.writer.remember(this.author());
    return { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
  }

  private async run(write: () => Promise<unknown>, done: string, what: string): Promise<void> {
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.failure.set(null);
    try {
      await write();
      this.close();
      this.done.set(done);
      await this.load();
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      const detail = e instanceof ApiError ? e.message : '';
      this.failure.set(status === 409 ? `${what} could not be saved: this rule exists already.` : saveErrorText(status, detail, what));
    } finally {
      this.busy.set(false);
    }
  }

  private async load(): Promise<void> {
    try {
      this.rules.set(await this.ident.uniquenessRules());
      this.error.set(null);
    } catch (e) {
      this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The rules'));
      return;
    }
    this.ident.uniquenessRuleHistory(10).then(
      (h) => this.history.set(h),
      () => this.history.set([]),
    );
  }
}
