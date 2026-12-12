import { Component, DestroyRef, effect, inject, input, output, signal, untracked } from '@angular/core';
import { CiSummary, RelationshipRule } from './api';
import { ApiError, ApiService } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { attributeChanges, saveErrorText } from './edit';
import { AttrFields } from './rel-attributes';
import { errorText, words } from './format';
import { Field } from './ui/field';
import { Form, focusFirstError } from './ui/form';
import { FormActions } from './ui/form-actions';

const MATCHES = 20;

/** The form that links a CI to another one, with the relationship types its class allows. */
@Component({
  selector: 'app-rel-add',
  imports: [ChangeFields, AttrFields, Field, Form, FormActions],
  template: `
    @if (rulesError(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (rules().length > 0) {
      <form appForm (submit)="add($event)" novalidate [attr.aria-labelledby]="ids('title')">
        <h3 [id]="ids('title')">{{ heading() }}</h3>
        @if (failure(); as message) {
          <p class="message error" role="alert">{{ message }}</p>
        }
        <div appField label="Relationship" [for]="ids('type')">
          <select [id]="ids('type')" #rt (change)="chooseRule(rt.value)">
            <option value="" [selected]="rule() === null">Choose a relationship</option>
            @for (r of rules(); track $index) {
              <option [value]="$index" [selected]="r === rule()">{{ r.label }} · {{ r.other_class_label }}</option>
            }
          </select>
        </div>
        @if (rule(); as r) {
          <div appField [label]="r.other_class_label" [for]="ids('search')">
            <input
              [id]="ids('search')"
              type="search"
              #q
              [value]="query()"
              (input)="search(q.value)"
              (keydown.enter)="$event.preventDefault()"
              placeholder="Part of a name"
            />
          </div>
          <label class="check c-check">
            <input type="checkbox" [id]="ids('retired')" #rr [checked]="showRetired()" (change)="onRetired(rr.checked)" />
            <span>Show retired items</span>
          </label>
          @if (matchError(); as message) {
            <p class="message error" role="alert">{{ message }}</p>
          } @else if (matches(); as found) {
            @if (found.length === 0) {
              <p class="muted">No item matches.</p>
            } @else {
              <fieldset class="choices c-choices">
                <legend class="visually-hidden">Matching items</legend>
                @for (m of found; track m.id) {
                  <label class="c-check">
                    <input type="radio" [name]="ids('other')" [value]="m.id" [checked]="m.id === picked()" (change)="picked.set(m.id)" />
                    <span>{{ m.name }} <span class="muted">· {{ classLabel(m.class) }}@if (showRetired()) { · {{ words(m.lifecycle) }} }</span></span>
                  </label>
                }
              </fieldset>
              @if (more()) {
                <p class="muted">More items match. Type more of the name.</p>
              }
            }
          }
          @if (r.attributes?.length) {
            <app-attr-fields [prefix]="prefix()" [defs]="r.attributes ?? []" [(texts)]="texts" [errors]="errors()" />
          }
          <app-change-fields [prefix]="prefix()" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
          <div appFormActions>
            <button type="submit" class="primary" [disabled]="!picked() || saving()">Add</button>
          </div>
        }
      </form>
    }
  `,
})
export class RelAdd {
  readonly ciId = input.required<string>();
  readonly classCode = input.required<string>();
  readonly labels = input<Map<string, string>>(new Map());
  /** The live relationships of the CI: items already linked by a type are not offered again for it. */
  readonly existing = input<{ rel_type: string; ci: { id: string } }[]>([]);
  /** Emitted after a relationship was created. */
  readonly added = output();
  /** Makes the ids of the fields unique when the page has two of these forms. */
  readonly prefix = input('r');
  /** Only offer these relationship types (all the class allows when null). */
  readonly only = input<readonly string[] | null>(null);
  readonly heading = input('Add a relationship');

  private readonly api = inject(ApiService);
  private readonly writer = inject(Author);

  protected readonly rules = signal<RelationshipRule[]>([]);
  protected readonly rulesError = signal<string | null>(null);
  protected readonly rule = signal<RelationshipRule | null>(null);
  protected readonly matches = signal<CiSummary[] | null>(null);
  protected readonly more = signal(false);
  protected readonly matchError = signal<string | null>(null);
  protected readonly picked = signal<string | null>(null);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly failure = signal<string | null>(null);
  protected readonly saving = signal(false);
  protected readonly query = signal('');
  /** Also offer the retired and disposed items, left out by default (ADR 0027), so a link to one stays possible
   * (for example to the item it replaced). */
  protected readonly showRetired = signal(false);
  protected readonly words = words;
  /** The texts of the attribute fields of the chosen relationship type (ADR 0025), and their errors. */
  protected readonly texts = signal<Record<string, string>>({});
  protected readonly errors = signal<Record<string, string>>({});
  private latest = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.timer));
    effect(() => {
      const code = this.classCode();
      untracked(() => void this.loadRules(code));
    });
  }

  /** The id of a field: `r-type` for the form of the item page, `rel-add-title` for its title. */
  protected ids(part: string): string {
    const p = this.prefix();
    return part === 'title' ? (p === 'r' ? 'rel-add-title' : `${p}-add-title`) : `${p}-${part}`;
  }

  protected classLabel(code: string): string {
    return this.labels().get(code) ?? code;
  }

  private async loadRules(code: string): Promise<void> {
    this.rule.set(null);
    try {
      const only = this.only();
      const rules = await this.api.relationshipRules(code);
      this.rules.set(only ? rules.filter((r) => only.includes(r.rel_type)) : rules);
      this.rulesError.set(null);
    } catch (e) {
      this.rulesError.set(errorText(e instanceof ApiError ? e.status : null, 'The relationships this item can have'));
    }
  }

  protected chooseRule(index: string): void {
    clearTimeout(this.timer);
    this.rule.set(index === '' ? null : (this.rules()[Number(index)] ?? null));
    this.picked.set(null);
    this.failure.set(null);
    this.query.set('');
    this.texts.set({});
    this.errors.set({});
    void this.find();
  }

  protected onRetired(checked: boolean): void {
    this.showRetired.set(checked);
    void this.find();
  }

  protected search(text: string): void {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      this.query.set(text.trim());
      void this.find();
    }, 250);
  }

  private async find(): Promise<void> {
    const rule = this.rule();
    const ticket = ++this.latest;
    this.matches.set(null);
    if (!rule) {
      return;
    }
    try {
      const linked = new Set(this.existing().filter((r) => r.rel_type === rule.rel_type).map((r) => r.ci.id));
      linked.add(this.ciId());
      const page = await this.api.listCis({
        q: this.query() || undefined,
        class: rule.other_class,
        include_obsolete: this.showRetired() || undefined,
        limit: Math.min(200, MATCHES + 1 + linked.size),
      });
      if (ticket === this.latest) {
        const others = page.items.filter((c) => !linked.has(c.id));
        this.more.set(others.length > MATCHES);
        this.matches.set(others.slice(0, MATCHES));
        this.matchError.set(null);
        if (!others.some((c) => c.id === this.picked())) {
          this.picked.set(null);
        }
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.matchError.set(errorText(e instanceof ApiError ? e.status : null, 'The matching items'));
      }
    }
  }

  protected async add(event: Event): Promise<void> {
    event.preventDefault();
    const rule = this.rule();
    const other = this.picked();
    if (!rule || !other || this.saving()) {
      return;
    }
    const [source, target] = rule.direction === 'outgoing' ? [this.ciId(), other] : [other, this.ciId()];
    const { attrs, errors } = attributeChanges(rule.attributes ?? [], this.texts());
    this.errors.set(errors);
    if (Object.keys(errors).length > 0) {
      this.failure.set('Some fields need a fix before saving.');
      const form = event.target as HTMLElement;
      setTimeout(() => focusFirstError(form)); // once the errors are on the page
      return;
    }
    this.writer.remember(this.author());
    this.saving.set(true);
    this.failure.set(null);
    try {
      await this.api.createRelationship(
        { rel_type: rule.rel_type, source_id: source, target_id: target, ...(Object.keys(attrs).length > 0 ? { attrs } : {}) },
        { actor: this.author(), reason: this.reason(), ticket: this.ticket() },
      );
      this.reason.set('');
      this.ticket.set('');
      this.picked.set(null);
      this.texts.set({});
      this.added.emit();
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.failure.set(
        status === 409
          ? 'These two items are already linked this way.'
          : saveErrorText(status, e instanceof ApiError ? e.message : '', 'The relationship'),
      );
    } finally {
      this.saving.set(false);
    }
  }
}
