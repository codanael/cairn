import { Component, computed, inject, signal } from '@angular/core';
import { Location } from '@angular/common';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { AttributeDefinition, BulkChanges, LifecycleState, ProductModel, SearchQuery, UpdatePreview } from './api';
import { ApiError, ApiService } from './api.service';
import { Author } from './author';
import { BULK_MAX, BulkTarget } from './bulk-api';
import { chosenOf, idsOf } from './bulk-target';
import { BulkUpdateApi } from './bulk-update-api';
import { ChangeFields } from './change-fields';
import { itemCount } from './delete-preview';
import { choicesFor, concreteClasses, controlFor, exampleFor, inputTypeFor, parseField } from './edit';
import { CRITICALITIES, Criticality, criticalityText, modelText, words } from './format';
import { OrganizationChoice, organizationChoices } from './party';
import { Rights } from './rights';
import { QUERY_PARAM, fromAddress, toAddress } from './search-query';
import { Field, FieldControl, FieldError } from './ui/field';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Steps } from './ui/steps';
import { Table, TableScroll } from './ui/table';
import { focusWhenDrawn } from './ui/later';

/** The fields of an item that change in bulk, apart from the attributes. */
export type ItemField = 'lifecycle' | 'organization' | 'criticality' | 'product_model' | 'os_model';

/** What the user chose on the first step: the fields to change and their new values ('' means empty). */
export interface BulkChoice {
  on: Partial<Record<ItemField, boolean>>;
  lifecycle: string;
  organization: string;
  criticality: Criticality | '';
  product_model: string;
  os_model: string;
  /** The attributes to change, by code, with the text typed ('' empties the attribute). */
  attrs: Record<string, string>;
}

/** The change to send, or the errors of the fields (by field or attribute code). */
export function changesOf(choice: BulkChoice, defs: AttributeDefinition[]): { changes: BulkChanges | null; errors: Record<string, string> } {
  const changes: BulkChanges = {};
  const errors: Record<string, string> = {};
  if (choice.on.lifecycle) {
    if (choice.lifecycle) {
      changes.lifecycle = choice.lifecycle;
    } else {
      errors['lifecycle'] = 'Choose a lifecycle.';
    }
  }
  if (choice.on.organization) {
    if (choice.organization) {
      changes.organization_id = choice.organization;
    } else {
      errors['organization'] = 'Choose an organization.';
    }
  }
  if (choice.on.criticality) {
    changes.criticality = choice.criticality || null;
  }
  if (choice.on.product_model) {
    changes.product_model_id = choice.product_model || null;
  }
  if (choice.on.os_model) {
    changes.os_model_id = choice.os_model || null;
  }
  const attrs: NonNullable<BulkChanges['attrs']> = {};
  for (const [code, text] of Object.entries(choice.attrs)) {
    const def = defs.find((d) => d.code === code);
    if (!def) {
      continue;
    }
    const parsed = parseField(def, text);
    if (parsed.ok) {
      attrs[code] = parsed.value;
    } else {
      errors[code] = def.is_required && !text.trim() ? `${def.label} is required: it cannot be emptied.` : parsed.error;
    }
  }
  if (Object.keys(attrs).length > 0) {
    changes.attrs = attrs;
  }
  if (Object.keys(errors).length > 0) {
    return { changes: null, errors };
  }
  if (Object.keys(changes).length === 0) {
    return { changes: null, errors: { form: 'Choose at least one field to change.' } };
  }
  return { changes, errors };
}

/** A value of the preview as the page shows it; empty is "Not set". */
export function valueText(field: string, value: string | null): string {
  if (value === null) {
    return 'Not set';
  }
  return field === 'criticality' ? criticalityText(value) : value;
}

/** The lock warning of a preview, or null when no item changes. */
export function lockText(preview: UpdatePreview): string | null {
  const { items, sourced } = preview.locks;
  if (items === 0) {
    return null;
  }
  const base = `This change locks these fields against the sources on ${itemCount(items)}: a change by hand wins, so the next sync no longer changes them.`;
  return sourced > 0 ? `${base} On ${itemCount(sourced)}, a source gives one of these fields today.` : base;
}

/** The words of an error of the preview or of the change. */
export function updateErrorText(status: number | null, detail: string, what: 'preview' | 'change'): string {
  if (status === null) {
    return 'The server cannot be reached. Nothing was changed.';
  }
  if (status === 409 && detail.includes('already')) {
    return `Nothing was changed: ${detail}.`;
  }
  if (status === 409) {
    return 'The items changed since the preview. Nothing was changed. Look at the preview again.';
  }
  if (status === 403) {
    return `Nothing was changed: ${detail || 'you may not change one of the items'}.`;
  }
  if (status === 422 && detail) {
    return what === 'preview' ? `This change cannot be previewed: ${detail}.` : `Nothing was changed: ${detail}.`;
  }
  if (status === 503) {
    return 'The preview takes too long. Add a class or a condition to the search.';
  }
  return `The ${what} failed: the server answered with an error (${status}).`;
}

type Step = 'choose' | 'preview' | 'confirm' | 'done';
const STEP_INDEX: Record<Step, number> = { choose: 0, preview: 1, confirm: 2, done: 3 };

const ITEM_FIELDS: { field: ItemField; label: string }[] = [
  { field: 'lifecycle', label: 'Lifecycle' },
  { field: 'organization', label: 'Organization' },
  { field: 'criticality', label: 'Business criticality' },
  { field: 'product_model', label: 'Product model' },
  { field: 'os_model', label: 'Operating system' },
];

/**
 * Change many items at once (`/bulk/update`, roadmap 6.7, ADR 0060), in three steps: the items (the ticked rows or
 * every result of the search page, or ids pasted here) and the fields to change, the preview (which items change from
 * what to what, which are refused and why, and how many get the lock against the sources), and the confirmation with a
 * reason. All or nothing, in one change set.
 */
@Component({
  selector: 'app-bulk-update',
  imports: [RouterLink, ChangeFields, Field, FieldControl, FieldError, Message, PageHeader, Steps, Table, TableScroll],
  host: { class: 'c-page--form' },
  styles: `
    textarea { font-family: inherit; }
    h2 { margin-top: 0; }
    h2 ~ h2 { margin-top: var(--space-8); }
    ul.compact { margin: var(--space-1) 0 var(--space-2); padding-left: var(--space-6); }
    fieldset { border: none; padding: 0; margin: 0 0 var(--space-4); }
    .pick { display: grid; gap: var(--space-1); margin: 0 0 var(--space-3); }
    label.check { display: inline-flex; gap: var(--space-2); align-items: center; }
    label.check input { min-width: 0; }
    .pick .value-control { display: grid; gap: var(--space-1); margin: 0 0 0 var(--space-6); }
    .pick .value-control > :is(input, select, textarea) { box-sizing: border-box; width: 100%; max-width: 30rem; }
  `,
  template: `
    <p class="c-back"><a routerLink="/search">← Search</a></p>
    <header appPageHeader heading="Change items"></header>
    <ol appSteps class="steps" [steps]="stepWords" [current]="stepIndex()"></ol>

    @switch (step()) {
      @case ('choose') {
        <form (submit)="$event.preventDefault(); showPreview()" novalidate aria-labelledby="bulk-choose">
          <h2 id="bulk-choose" tabindex="-1">Which items</h2>
          @if (chosen(); as c) {
            @if ('ids' in c) {
              <p id="bulk-chosen">The {{ itemCount(c.ids.length) }} you ticked on the search page.</p>
            } @else {
              <p id="bulk-chosen">Every result of <a routerLink="/search" [queryParams]="searchParams(c.query)">your search</a>, {{ max }} at most.</p>
            }
            <p><button type="button" class="link" (click)="chosen.set(null)">Paste ids instead</button></p>
          } @else {
            <div appField label="Ids of the items, one per line" for="bulk-ids">
              <textarea id="bulk-ids" [appControl]="'bulk-ids-hint'" rows="6" #ids [value]="pasted()" (input)="pasted.set(ids.value)"></textarea>
              <p class="hint" id="bulk-ids-hint">To change the results of a search, tick them on the <a routerLink="/search">search page</a>. {{ max }} items at most.</p>
            </div>
          }

          <h2>What to change</h2>
          <p class="hint">Tick each field to change. A value left empty empties the field.</p>
          @for (f of itemFields; track f.field) {
            <div class="field pick">
              <label class="check"><input type="checkbox" [id]="'bulk-on-' + f.field" [checked]="!!on()[f.field]" (change)="toggle(f.field, $any($event.target).checked)" />{{ f.label }}</label>
              @if (on()[f.field]) {
                <div class="value-control">
                  <label class="visually-hidden" [for]="'bulk-' + f.field">New {{ f.label.toLowerCase() }}</label>
                  @switch (f.field) {
                    @case ('lifecycle') {
                      <select id="bulk-lifecycle" #lc (change)="lifecycle.set(lc.value)" [attr.aria-invalid]="!!errors()['lifecycle'] || null" [attr.aria-describedby]="errors()['lifecycle'] ? 'bulk-e-lifecycle' : null">
                        <option value="" [selected]="!lifecycle()">Choose a state</option>
                        @for (s of states(); track s.code) {
                          <option [value]="s.code" [selected]="s.code === lifecycle()">{{ s.label }}</option>
                        }
                      </select>
                    }
                    @case ('organization') {
                      <select id="bulk-organization" #og (change)="organization.set(og.value)" [attr.aria-invalid]="!!errors()['organization'] || null" [attr.aria-describedby]="errors()['organization'] ? 'bulk-e-organization' : null">
                        <option value="" [selected]="!organization()">Choose an organization</option>
                        @for (o of orgChoices(); track o.id) {
                          <option [value]="o.id" [selected]="o.id === organization()">{{ o.label }}</option>
                        }
                      </select>
                    }
                    @case ('criticality') {
                      <select id="bulk-criticality" #cr (change)="criticality.set(criticalityValue(cr.value))">
                        <option value="" [selected]="!criticality()">Not set</option>
                        @for (c of criticalities; track c) {
                          <option [value]="c" [selected]="c === criticality()">{{ words(c) }}</option>
                        }
                      </select>
                    }
                    @default {
                      <select [id]="'bulk-' + f.field" #pm (change)="setModel(f.field, pm.value)">
                        <option value="" [selected]="!models()[f.field]">Not set</option>
                        @for (m of modelChoices(); track m.id) {
                          <option [value]="m.id" [selected]="m.id === models()[f.field]">{{ m.label }}</option>
                        }
                      </select>
                    }
                  }
                  @if (errors()[f.field]; as e) {
                    <p appFieldError [id]="'bulk-e-' + f.field">{{ e }}</p>
                  }
                </div>
              }
            </div>
          }

          <div appField label="Attributes of the class" for="bulk-class" hint="An item of a class without the attribute is refused in the preview." hintId="bulk-class-hint">
            <select id="bulk-class" appControl #cls (change)="chooseClass(cls.value)">
              <option value="" [selected]="!attrClass()">No attribute</option>
              @for (c of classChoices(); track c.code) {
                <option [value]="c.code" [selected]="c.code === attrClass()">{{ c.label }}</option>
              }
            </select>
          </div>
          @for (d of defs(); track d.code) {
            <div class="field pick">
              <label class="check"><input type="checkbox" [id]="'bulk-on-a-' + d.code" [checked]="d.code in attrs()" (change)="toggleAttr(d.code, $any($event.target).checked)" />{{ d.label }}</label>
              @if (d.code in attrs()) {
                <div class="value-control">
                  <label class="visually-hidden" [for]="'bulk-a-' + d.code">New {{ d.label }}</label>
                  @switch (control(d)) {
                    @case ('select') {
                      <select [id]="'bulk-a-' + d.code" #sel (change)="setAttr(d.code, sel.value)" [attr.aria-invalid]="!!errors()[d.code] || null" [attr.aria-describedby]="errors()[d.code] ? 'bulk-e-' + d.code : null">
                        <option value="" [selected]="!attrs()[d.code]">Not set</option>
                        @for (c of choices(d, attrs()[d.code] ?? ''); track c.value) {
                          <option [value]="c.value" [selected]="c.value === attrs()[d.code]">{{ c.label }}</option>
                        }
                      </select>
                    }
                    @case ('textarea') {
                      <textarea [id]="'bulk-a-' + d.code" #ta rows="3" [value]="attrs()[d.code] ?? ''" (input)="setAttr(d.code, ta.value)" [attr.aria-invalid]="!!errors()[d.code] || null" [attr.aria-describedby]="errors()[d.code] ? 'bulk-e-' + d.code : null"></textarea>
                    }
                    @case ('date') {
                      <input type="date" [id]="'bulk-a-' + d.code" #dt [value]="attrs()[d.code] ?? ''" (input)="setAttr(d.code, dt.value)" [attr.aria-invalid]="!!errors()[d.code] || null" [attr.aria-describedby]="errors()[d.code] ? 'bulk-e-' + d.code : null" />
                    }
                    @default {
                      <input [id]="'bulk-a-' + d.code" #tx [attr.type]="inputType(d)" [value]="attrs()[d.code] ?? ''" [attr.placeholder]="example(d) || null" (input)="setAttr(d.code, tx.value)" [attr.aria-invalid]="!!errors()[d.code] || null" [attr.aria-describedby]="errors()[d.code] ? 'bulk-e-' + d.code : null" />
                    }
                  }
                  @if (errors()[d.code]; as e) {
                    <p appFieldError [id]="'bulk-e-' + d.code">{{ e }}</p>
                  }
                </div>
              }
            </div>
          }

          @if (error(); as e) {
            <p appMessage kind="error" role="alert">{{ e }}</p>
          }
          <p class="actions"><button type="submit" class="primary" [disabled]="busy()">Preview</button></p>
        </form>
      }
      @case ('preview') {
        @if (preview(); as p) {
          <section aria-labelledby="bulk-preview">
            <h2 id="bulk-preview" tabindex="-1">What the change does</h2>
            @if (error(); as e) {
              <p appMessage kind="error" role="alert">{{ e }}</p>
            }
            <p id="bulk-count">{{ p.changed_count === 0 ? 'No item changes.' : itemCount(p.changed_count) + ' will change.' }}</p>
            @if (p.unchanged_count > 0) {
              <p class="hint" id="bulk-unchanged">{{ itemCount(p.unchanged_count) }} {{ p.unchanged_count === 1 ? 'has' : 'have' }} these values already.</p>
            }
            @if (p.missing_count > 0) {
              <p class="hint" id="bulk-missing">{{ itemCount(p.missing_count) }} of the list {{ p.missing_count === 1 ? 'is' : 'are' }} deleted, or not found.</p>
            }
            @if (p.fields.length > 0) {
              <ul class="compact" aria-label="Fields that change" id="bulk-fields">
                @for (f of p.fields; track f.field) {
                  <li>{{ f.label }}: {{ itemCount(f.count) }}</li>
                }
              </ul>
            }
            @if (lockText(p); as lock) {
              <p id="bulk-locks">{{ lock }}</p>
            }
            @if (p.refused_count > 0) {
              <h3>Items that cannot be changed so ({{ p.refused_count }})</h3>
              <p>Nothing is changed while one of these items is in the list. Remove them, or change the values.</p>
              <ul class="compact" id="bulk-refused">
                @for (r of p.refused; track r.id) {
                  <li><a [routerLink]="['/cis', r.id]">{{ r.name }}</a>: {{ r.reason }}</li>
                }
              </ul>
              @if (p.refused_count > p.refused.length) {
                <p class="hint">And {{ p.refused_count - p.refused.length }} more.</p>
              }
            }
            @if (p.items.length > 0) {
              <div appTableScroll label="The changes">
              <table appTable id="bulk-items">
                <caption>The changes{{ p.changed_count > p.items.length ? ' of the first ' + p.items.length + ' items' : '' }}</caption>
                <thead>
                  <tr><th scope="col">Item</th><th scope="col">Field</th><th scope="col">Now</th><th scope="col">New</th></tr>
                </thead>
                @for (x of p.items; track x.id) {
                  <tbody>
                    @for (c of x.changes; track c.field; let first = $first) {
                      <tr>
                        @if (first) {
                          <th scope="rowgroup" [attr.rowspan]="x.changes.length"><a class="c-table__primary" [routerLink]="['/cis', x.id]">{{ x.name }}</a></th>
                        }
                        <td>{{ c.label }}</td>
                        <td>{{ valueText(c.field, c.from) }}</td>
                        <td>{{ valueText(c.field, c.to) }}</td>
                      </tr>
                    }
                  </tbody>
                }
              </table>
              </div>
            }
            <p class="actions">
              <button type="button" class="primary" [disabled]="p.changed_count === 0 || p.refused_count > 0" (click)="toConfirm()">Continue</button>
              <button type="button" (click)="back()">Back</button>
            </p>
          </section>
        }
      }
      @case ('confirm') {
        @if (preview(); as p) {
          <form class="edit confirm" (submit)="change($event, p)" novalidate aria-labelledby="bulk-confirm">
            <h2 id="bulk-confirm" tabindex="-1">Change {{ itemCount(p.changed_count) }}?</h2>
            <p>Each item gets a new version in its history, with your reason.</p>
            @if (lockText(p); as lock) {
              <p>{{ lock }}</p>
            }
            @if (error(); as e) {
              <p appMessage kind="error" role="alert">{{ e }}</p>
            }
            <app-change-fields prefix="bulk" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" [reasonRequired]="true" [reasonError]="reasonError()" />
            <div class="actions">
              <button type="submit" class="primary" [disabled]="busy()" id="bulk-update">Change {{ itemCount(p.changed_count) }}</button>
              <button type="button" (click)="backToPreview()">Back</button>
            </div>
          </form>
        }
      }
      @case ('done') {
        <div appMessage kind="success" role="status" id="bulk-done">
          <p>{{ itemCount(updated()) }} changed.</p>
        </div>
        <p><a routerLink="/search">Search</a></p>
      }
    }
  `,
})
export class BulkUpdate {
  private readonly api = inject(BulkUpdateApi);
  private readonly items = inject(ApiService);
  private readonly route = inject(ActivatedRoute);
  private readonly writer = inject(Author);
  private readonly rights = inject(Rights);

  protected readonly max = BULK_MAX.toLocaleString('en');
  protected readonly itemCount = itemCount;
  protected readonly lockText = lockText;
  protected readonly valueText = valueText;
  protected readonly words = words;
  protected readonly itemFields = ITEM_FIELDS;
  protected readonly criticalities = CRITICALITIES;
  protected readonly control = controlFor;
  protected readonly choices = choicesFor;
  protected readonly example = exampleFor;
  protected readonly inputType = inputTypeFor;

  protected readonly step = signal<Step>('choose');
  /** The words of the steps, in order. */
  protected readonly stepWords = ['Items and fields', 'Preview', 'Change'];
  /** The step the person is at, from 0; all three are done once the change is made. */
  protected readonly stepIndex = computed(() => STEP_INDEX[this.step()]);
  /** The items chosen on the search page; null: the ids pasted here. */
  protected readonly chosen = signal<BulkTarget | null>(null);
  protected readonly pasted = signal('');

  protected readonly on = signal<Partial<Record<ItemField, boolean>>>({});
  protected readonly lifecycle = signal('');
  protected readonly organization = signal('');
  protected readonly criticality = signal<Criticality | ''>('');
  protected readonly models = signal<Record<'product_model' | 'os_model', string>>({ product_model: '', os_model: '' });
  protected readonly attrs = signal<Record<string, string>>({});
  protected readonly attrClass = signal('');
  protected readonly defs = signal<AttributeDefinition[]>([]);

  protected readonly states = signal<LifecycleState[]>([]);
  private readonly allOrgChoices = signal<OrganizationChoice[]>([]);
  /** The organizations the user may move items to: those they may write. */
  protected readonly orgChoices = computed(() => {
    const writable = this.rights.writableOrganizations();
    const all = this.allOrgChoices();
    if (writable === null) {
      return all;
    }
    const ids = new Set(writable.map((o) => o.id));
    return all.filter((c) => ids.has(c.id));
  });
  protected readonly classChoices = signal<{ code: string; label: string }[]>([]);
  private readonly productModels = signal<ProductModel[]>([]);
  private modelsAsked = false;
  protected readonly modelChoices = computed(() => this.productModels().map((m) => ({ id: m.id, label: modelText(m) })));

  protected readonly preview = signal<UpdatePreview | null>(null);
  protected readonly errors = signal<Record<string, string>>({});
  protected readonly error = signal<string | null>(null);
  protected readonly reasonError = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly updated = signal(0);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  /** The items and the change of the preview: the same are sent on apply. */
  private target: BulkTarget | null = null;
  private changes: BulkChanges | null = null;
  private latestDefs = 0;

  constructor() {
    // The items come with the navigation from the search page, and stay in the history state after a reload.
    const navigation = inject(Router).currentNavigation();
    let chosen = chosenOf(navigation?.extras.state) ?? chosenOf(inject(Location).getState());
    if (!chosen) {
      try {
        const query = fromAddress(this.route.snapshot.queryParamMap.get(QUERY_PARAM));
        chosen = query ? { query } : null;
      } catch {
        chosen = null;
      }
    }
    this.chosen.set(chosen);
    void this.load(chosen);
  }

  private async load(chosen: BulkTarget | null): Promise<void> {
    void organizationChoices(this.items).then((choices) => this.allOrgChoices.set(choices));
    try {
      const [states, classes] = await Promise.all([this.items.lifecycleStates(), this.items.classes()]);
      this.states.set(states);
      this.classChoices.set(concreteClasses(classes));
      // A search of one class offers the attributes of that class first.
      const queried = chosen && 'query' in chosen ? chosen.query.class : undefined;
      if (typeof queried === 'string' && classes.some((c) => c.code === queried && !c.is_abstract)) {
        await this.chooseClass(queried);
      }
    } catch (e) {
      this.error.set(`The choices of the form cannot be read: ${e instanceof ApiError ? e.message || `error ${e.status}` : 'the server cannot be reached'}.`);
    }
  }

  protected searchParams(query: SearchQuery): Record<string, string> {
    return { [QUERY_PARAM]: toAddress(query) };
  }

  protected toggle(field: ItemField, on: boolean): void {
    this.on.update((o) => ({ ...o, [field]: on }));
    if (on && (field === 'product_model' || field === 'os_model')) {
      this.loadModels();
    }
  }

  protected criticalityValue(value: string): Criticality | '' {
    return (CRITICALITIES as readonly string[]).includes(value) ? (value as Criticality) : '';
  }

  protected setModel(field: ItemField, id: string): void {
    if (field === 'product_model' || field === 'os_model') {
      this.models.update((m) => ({ ...m, [field]: id }));
    }
  }

  protected async chooseClass(code: string): Promise<void> {
    const ticket = ++this.latestDefs;
    this.attrClass.set(code);
    this.attrs.set({});
    this.defs.set([]);
    if (!code) {
      return;
    }
    try {
      const defs = await this.items.attributes(code);
      if (ticket === this.latestDefs) {
        this.defs.set(defs);
      }
    } catch (e) {
      if (ticket === this.latestDefs) {
        this.error.set(`The attributes of this class cannot be read (${e instanceof ApiError ? e.status : 'no answer'}).`);
      }
    }
  }

  protected toggleAttr(code: string, on: boolean): void {
    this.attrs.update((a) => {
      const next = { ...a };
      if (on) {
        next[code] = '';
      } else {
        delete next[code];
      }
      return next;
    });
  }

  protected setAttr(code: string, text: string): void {
    this.attrs.update((a) => ({ ...a, [code]: text }));
  }

  private loadModels(): void {
    if (this.modelsAsked) {
      return;
    }
    this.modelsAsked = true;
    this.items.productModels().then(
      (models) => this.productModels.set(models),
      () => {
        this.modelsAsked = false;
        this.error.set('The product models cannot be read.');
      },
    );
  }

  protected async showPreview(): Promise<void> {
    this.error.set(null);
    const chosen = this.chosen();
    let target: BulkTarget;
    if (chosen) {
      if ('ids' in chosen && chosen.ids.length > BULK_MAX) {
        this.error.set(`At most ${this.max} items at a time: you ticked ${chosen.ids.length.toLocaleString('en')}.`);
        return;
      }
      target = chosen;
    } else {
      const ids = idsOf(this.pasted());
      if (ids.length === 0) {
        this.error.set('Paste the ids of the items to change.');
        return;
      }
      if (ids.length > BULK_MAX) {
        this.error.set(`At most ${this.max} items at a time: the list has ${ids.length.toLocaleString('en')}.`);
        return;
      }
      target = { ids };
    }
    const choice: BulkChoice = {
      on: this.on(),
      lifecycle: this.lifecycle(),
      organization: this.organization(),
      criticality: this.criticality(),
      product_model: this.models().product_model,
      os_model: this.models().os_model,
      attrs: this.attrs(),
    };
    const { changes, errors } = changesOf(choice, this.defs());
    this.errors.set(errors);
    if (!changes) {
      this.error.set(errors['form'] ?? 'Some values are not valid: see the fields.');
      return;
    }
    await this.loadPreview(target, changes);
  }

  private async loadPreview(target: BulkTarget, changes: BulkChanges): Promise<void> {
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.error.set(null);
    try {
      const preview = await this.api.preview(target, changes);
      this.target = target;
      this.changes = changes;
      this.preview.set(preview);
      this.step.set('preview');
      focusSoon('bulk-preview');
    } catch (e) {
      this.step.set('choose');
      this.error.set(updateErrorText(e instanceof ApiError ? e.status : null, e instanceof ApiError ? e.message : '', 'preview'));
    } finally {
      this.busy.set(false);
    }
  }

  protected back(): void {
    this.step.set('choose');
    this.error.set(null);
    focusSoon('bulk-choose');
  }

  protected toConfirm(): void {
    this.error.set(null);
    this.reasonError.set(null);
    this.step.set('confirm');
    focusSoon('bulk-confirm');
  }

  protected backToPreview(): void {
    this.step.set('preview');
    focusSoon('bulk-preview');
  }

  protected async change(event: Event, preview: UpdatePreview): Promise<void> {
    event.preventDefault();
    if (this.busy() || !this.target || !this.changes) {
      return;
    }
    if (!this.reason().trim()) {
      this.reasonError.set('Say why these items change.');
      focusSoon('bulk-reason');
      return;
    }
    this.reasonError.set(null);
    this.busy.set(true);
    this.error.set(null);
    this.writer.remember(this.author());
    try {
      const done = await this.api.apply(this.target, this.changes, preview, { actor: this.author(), reason: this.reason(), ticket: this.ticket() });
      this.updated.set(done.updated);
      this.step.set('done');
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      const detail = e instanceof ApiError ? e.message : '';
      if (status === 409 && !detail.includes('already')) {
        // The items changed: show the new preview, with the reason kept. When the new preview fails too, keep its
        // reason after the word that nothing was changed.
        this.busy.set(false);
        await this.loadPreview(this.target, this.changes);
        const changed = updateErrorText(409, '', 'change');
        this.error.set(this.step() === 'preview' ? changed : `${changed} ${this.error() ?? ''}`.trim());
        return;
      }
      this.error.set(updateErrorText(status, detail, 'change'));
    } finally {
      this.busy.set(false);
    }
  }
}

function focusSoon(id: string): void {
  focusWhenDrawn(id);
}
