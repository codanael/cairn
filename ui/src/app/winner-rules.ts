import { Component, computed, inject, signal } from '@angular/core';
import { ReconRule, ReconRuleIn, Source } from './api';
import { ApiError, ApiService } from './api.service';
import { Auth } from './auth';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { saveErrorText } from './edit';
import { classOptions, errorText } from './format';
import { ReconApi } from './recon-api';
import { mayChangeSources } from './sources-access';
import { Form } from './ui/form';
import { FormActions } from './ui/form-actions';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { PageIntro } from './ui/page-intro';
import { Section } from './ui/section';
import { Table } from './ui/table';

// Which source wins (ADR 0030): when several sources give a value for the same field of an item, the one with the
// lowest priority wins. A page of its own, loaded on first use (ADR 0023).

/** The fields of an item a rule may name, apart from attributes; `*` is every field. */
export const RULE_FIELDS: { value: string; label: string }[] = [
  { value: '*', label: 'Every field' },
  { value: 'name', label: 'Name' },
  { value: 'lifecycle', label: 'Lifecycle' },
  { value: 'organization', label: 'Owner organization' },
  { value: 'criticality', label: 'Criticality' },
  { value: 'product_model', label: 'Product model' },
  { value: 'os_model', label: 'Operating system' },
  { value: 'attr', label: 'An attribute' },
];

/** A rule of the form, as typed. */
export interface WinnerDraft {
  classCode: string;
  /** A value of RULE_FIELDS. */
  field: string;
  /** The code of the attribute, when `field` is `attr`. */
  attr: string;
  source: string;
  priority: string;
}

/** A rule of the API as a draft of the form. */
export function toWinnerDraft(rule: Pick<ReconRule, 'class_code' | 'attr' | 'source' | 'priority'>): WinnerDraft {
  const isAttr = rule.attr.startsWith('attr:');
  return {
    classCode: rule.class_code,
    field: isAttr ? 'attr' : rule.attr,
    attr: isAttr ? rule.attr.slice(5) : '',
    source: rule.source,
    priority: String(rule.priority),
  };
}

/** The drafts as rules for the API, or the first problem in words. */
export function fromWinnerDrafts(drafts: WinnerDraft[]): ReconRuleIn[] | string {
  const rules: ReconRuleIn[] = [];
  for (const [i, d] of drafts.entries()) {
    const n = i + 1;
    if (!d.classCode) return `Rule ${n}: choose a class.`;
    if (!d.source) return `Rule ${n}: choose a source.`;
    const code = d.attr.trim();
    if (d.field === 'attr' && !/^[a-z][a-z0-9_]*$/.test(code)) {
      return `Rule ${n}: give the code of the attribute (small letters, digits and _), for example cpu_count.`;
    }
    const priority = Number(d.priority.trim());
    if (d.priority.trim() === '' || !Number.isInteger(priority) || priority < 0 || priority > 1000) {
      return `Rule ${n}: the priority is a whole number from 0 to 1000.`;
    }
    rules.push({
      class_code: d.classCode,
      attr: d.field === 'attr' ? `attr:${code}` : d.field,
      source: d.source,
      priority,
    });
  }
  return rules;
}

/** Which source wins (`/recon-rules`): the priorities of the sources and the rules; administrators change the rules. */
@Component({
  selector: 'app-winner-rules',
  imports: [ChangeFields, Form, FormActions, Loading, Message, PageHeader, PageIntro, Section, Table],
  host: { class: 'c-page--list' },
  styles: `
    .c-winner__table { max-width: var(--content-detail); }
    .c-winner__rule { display: grid; gap: var(--space-4); padding: var(--space-3) 0 0; border: 0; border-top: var(--stroke-1) solid var(--border); margin: 0; min-width: 0; }
    .c-winner__rule > legend { padding: 0; font-weight: 600; color: var(--text-strong); }
    .c-winner__rule > p { margin: 0; }
  `,
  template: `
    <header appPageHeader heading="Which source wins">
      <ng-container ngProjectAs="[pageMeta]">
        <span>
          When several sources give a value for the same field of an item, the lowest priority wins; with the same priority, the newest value. A rule gives a
          source another priority for a field of a class and its subclasses. Edits by hand have priority 0: they win unless a rule puts a source before them.
        </span>
      </ng-container>
    </header>
    <div
      appPageIntro
      decides="Which value an item shows when several sources give a different value for the same field."
      example="vCenter and the endpoint agent both give the memory of a VM: with a rule, the value of vCenter wins for the memory, and the agent still wins for the operating system."
    ></div>
    @if (loadError(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (rules(); as list) {
      <section appSection id="priorities">
        <h2>Priority of each source</h2>
        <table appTable id="source-priorities" class="c-winner__table">
          <caption class="visually-hidden">
            Priority of each source, without a rule
          </caption>
          <thead>
            <tr>
              <th scope="col">Source</th>
              <th scope="col" class="is-num">Priority</th>
            </tr>
          </thead>
          <tbody>
            @for (s of sources(); track s.code) {
              <tr>
                <th scope="row">{{ s.label }}</th>
                <td class="is-num">{{ s.priority }}</td>
              </tr>
            }
          </tbody>
        </table>
      </section>

      <section appSection id="rules">
        <h2>Rules</h2>
        @if (list.length === 0) {
          <p class="muted">No rules: the priority of each source holds for every field.</p>
        } @else {
          <table appTable id="winner-rules" class="c-winner__table">
            <caption class="visually-hidden">
              Rules, by class and field
            </caption>
            <thead>
              <tr>
                <th scope="col">Class</th>
                <th scope="col">Field</th>
                <th scope="col">Source</th>
                <th scope="col" class="is-num">Priority</th>
              </tr>
            </thead>
            <tbody>
              @for (r of list; track r.class_code + r.attr + r.source) {
                <tr>
                  <th scope="row">{{ r.class_label }}</th>
                  <td>{{ r.attr_label }}</td>
                  <td>{{ r.source_label }}</td>
                  <td class="is-num">{{ r.priority }}</td>
                </tr>
              }
            </tbody>
          </table>
        }
      </section>

      @if (admin()) {
        <section appSection id="change-rules">
          <h2>Change the rules</h2>
          <form appForm (submit)="save($event)" novalidate aria-label="Rules of which source wins">
            @if (failure(); as m) {
              <p appMessage kind="error" role="alert">{{ m }}</p>
            }
            @for (d of drafts(); track $index; let i = $index) {
              <fieldset class="c-winner__rule">
                <legend>Rule {{ i + 1 }}</legend>
                <div class="field c-field">
                  <label class="c-field__label" [for]="'wr-class-' + i">Class</label>
                  <select [id]="'wr-class-' + i" #cl (change)="editDraft(i, { classCode: cl.value })">
                    <option value="" [selected]="!d.classCode">Choose a class</option>
                    @for (c of classes(); track c.code) {
                      <option [value]="c.code" [selected]="c.code === d.classCode">{{ indent(c.depth) }}{{ c.label }}</option>
                    }
                  </select>
                </div>
                <div class="field c-field">
                  <label class="c-field__label" [for]="'wr-field-' + i">Field</label>
                  <select [id]="'wr-field-' + i" #fd (change)="editDraft(i, { field: fd.value })">
                    @for (f of fields; track f.value) {
                      <option [value]="f.value" [selected]="f.value === d.field">{{ f.label }}</option>
                    }
                  </select>
                </div>
                @if (d.field === 'attr') {
                  <div class="field c-field">
                    <label class="c-field__label" [for]="'wr-attr-' + i">Code of the attribute</label>
                    <input [id]="'wr-attr-' + i" #at [value]="d.attr" (input)="editDraft(i, { attr: at.value })" [attr.aria-describedby]="'h-wr-' + i" />
                    <p class="c-field__hint" [id]="'h-wr-' + i">For example cpu_count. The class or one of its subclasses must have it.</p>
                  </div>
                }
                <div class="field c-field">
                  <label class="c-field__label" [for]="'wr-source-' + i">Source</label>
                  <select [id]="'wr-source-' + i" #so (change)="editDraft(i, { source: so.value })">
                    <option value="" [selected]="!d.source">Choose a source</option>
                    @for (s of sources(); track s.code) {
                      <option [value]="s.code" [selected]="s.code === d.source">{{ s.label }}</option>
                    }
                  </select>
                </div>
                <div class="field c-field">
                  <label class="c-field__label" [for]="'wr-priority-' + i">Priority</label>
                  <input [id]="'wr-priority-' + i" #pr inputmode="numeric" [value]="d.priority" (input)="editDraft(i, { priority: pr.value })" />
                </div>
                <p>
                  <button type="button" class="link" (click)="removeDraft(i)">Remove rule {{ i + 1 }}</button>
                </p>
              </fieldset>
            }
            <p>
              <button type="button" (click)="addDraft()">Add a rule</button>
            </p>
            <app-change-fields prefix="wr" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
            <div appFormActions>
              <button type="submit" class="primary" [disabled]="saving()">Save the rules</button>
            </div>
            @if (saved()) {
              <p appMessage kind="success" role="status">The rules are saved.</p>
            }
          </form>
        </section>
      }
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class WinnerRules {
  private readonly recon = inject(ReconApi);
  private readonly api = inject(ApiService);
  private readonly auth = inject(Auth);
  private readonly writer = inject(Author);
  protected readonly fields = RULE_FIELDS;
  protected readonly admin = computed(() => mayChangeSources(this.auth));
  protected readonly rules = signal<ReconRule[] | null>(null);
  protected readonly sources = signal<Source[]>([]);
  protected readonly classes = signal<{ code: string; label: string; depth: number }[]>([]);
  protected readonly drafts = signal<WinnerDraft[]>([]);
  protected readonly loadError = signal<string | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly saving = signal(false);
  protected readonly saved = signal(false);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');

  constructor() {
    void this.load();
  }

  protected indent(depth: number): string {
    return '  '.repeat(depth);
  }

  private async load(): Promise<void> {
    try {
      const [rules, sources] = await Promise.all([this.recon.reconRules(), this.recon.sources()]);
      this.sources.set([...sources].sort((a, b) => a.priority - b.priority || a.label.localeCompare(b.label)));
      this.rules.set(rules);
      this.drafts.set(rules.map(toWinnerDraft));
      if (this.admin()) {
        const classes = await this.api.classes();
        // The root class holds rules for every item: it is offered first.
        const root = classes.find((c) => c.parent === null);
        this.classes.set([
          ...(root ? [{ code: root.code, label: root.label, depth: 0 }] : []),
          ...classOptions(classes).map((c) => ({ ...c, depth: c.depth + 1 })),
        ]);
      }
    } catch (e) {
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The rules of which source wins'));
    }
  }

  protected editDraft(i: number, change: Partial<WinnerDraft>): void {
    this.saved.set(false);
    this.drafts.update((list) => list.map((d, j) => (j === i ? { ...d, ...change } : d)));
  }

  protected addDraft(): void {
    this.saved.set(false);
    this.drafts.update((list) => [...list, { classCode: '', field: '*', attr: '', source: '', priority: '' }]);
  }

  protected removeDraft(i: number): void {
    this.saved.set(false);
    this.drafts.update((list) => list.filter((_, j) => j !== i));
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    this.failure.set(null);
    this.saved.set(false);
    const rules = fromWinnerDrafts(this.drafts());
    if (typeof rules === 'string') {
      this.failure.set(rules);
      return;
    }
    this.writer.remember(this.author());
    this.saving.set(true);
    try {
      const saved = await this.recon.setReconRules(rules, { actor: this.author(), reason: this.reason(), ticket: this.ticket() });
      this.rules.set(saved);
      this.drafts.set(saved.map(toWinnerDraft));
      this.saved.set(true);
    } catch (e) {
      this.failure.set(saveErrorText(e instanceof ApiError ? e.status : null, e instanceof ApiError ? e.message : '', 'The rules'));
    } finally {
      this.saving.set(false);
    }
  }
}
