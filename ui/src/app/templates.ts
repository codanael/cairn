import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { Router, RouterLink } from '@angular/router';
import { AttributeDefinition, ModelKinds, ProductModel, Template, TemplateValues } from './api';
import { ApiError, ApiService } from './api.service';
import { Author } from './author';
import { Auth } from './auth';
import { ChangeFields } from './change-fields';
import { attributeChanges, choicesFor, concreteClasses, controlFor, exampleFor, fieldText, inputTypeFor, saveErrorText } from './edit';
import { CRITICALITIES, Criticality, criticalityOf, errorText, modelText, words } from './format';
import { OrganizationChoice, organizationChoices } from './party';
import { Rights } from './rights';
import { TemplatesApi, setValues, templateFor } from './templates-api';
import { Field, FieldControl } from './ui/field';
import { Form, focusFirstError } from './ui/form';
import { FormActions } from './ui/form-actions';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Pill } from './ui/status';
import { Table, TableScroll } from './ui/table';
import { whenDrawn } from './ui/later';

type ModelField = 'product_model' | 'os_model';

const MODEL_FIELDS: { field: ModelField; label: string }[] = [
  { field: 'product_model', label: 'Product model' },
  { field: 'os_model', label: 'Operating system' },
];

/**
 * The types of attribute that "Save as template" copies from an item: values that describe a kind of item (a size, a
 * family, a flag). Names, addresses, free texts, dates and references to other items name one item: they are left
 * empty, so that a template does not show them to its readers (references are refused by the server).
 */
const COPIED_TYPES: ReadonlySet<AttributeDefinition['data_type']> = new Set(['enum', 'lookup', 'bool', 'int', 'decimal', 'duration']);

/** The attributes of an item that a template made from it starts with. */
export function copiedAttributes(defs: AttributeDefinition[], attrs: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(defs.filter((d) => COPIED_TYPES.has(d.data_type) && d.code in attrs).map((d) => [d.code, attrs[d.code]]));
}

/** The page "Templates": the templates the user may use, to start a new item from, and to manage. */
@Component({
  selector: 'app-templates',
  imports: [RouterLink, Loading, Message, PageHeader, Pill, Table, TableScroll],
  host: { class: 'c-page--list' },
  template: `
    <header appPageHeader heading="Templates">
      <ng-container ngProjectAs="[pageActions]">
        @if (canWrite()) {
          <a class="c-btn c-btn--primary" routerLink="/templates/new">New template</a>
        }
      </ng-container>
    </header>
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (list(); as l) {
      @if (l.length === 0) {
        <p class="c-empty__text">No templates yet. Open an item, then use "Save as template".</p>
      } @else {
        <div appTableScroll label="Templates">
          <table appTable>
            <caption class="visually-hidden">
              Templates
            </caption>
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Class</th>
                <th scope="col">For</th>
                <th scope="col">Changed by</th>
                <th scope="col"><span class="visually-hidden">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              @for (t of l; track t.code) {
                <tr>
                  <th scope="row" class="is-wrap">
                    <span class="c-table__primary">{{ t.name }}</span>
                    @if (t.needs_fix) {
                      {{ ' ' }}<span appPill>Needs a fix</span><span class="visually-hidden">: </span><span class="c-tpl-problem">{{ t.problem }}</span>
                    }
                    @if (t.description) {
                      <br /><span class="muted">{{ t.description }}</span>
                    }
                  </th>
                  <td>{{ t.class_label }}</td>
                  <td>{{ templateFor(t) }}</td>
                  <td>{{ t.updated_by }}</td>
                  <td class="c-tpl-actions">
                    @if (rights.can('create', t.class)) {
                      <a routerLink="/cis/new" [queryParams]="{ template: t.code }" [attr.aria-label]="'New item from ' + t.name">New item</a>
                    }
                    @if (t.may_change) {
                      <a [routerLink]="['/templates', t.code, 'edit']" [attr.aria-label]="'Edit ' + t.name">Edit</a>
                    }
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      }
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
  styles: `
    .c-table th.is-wrap { white-space: normal; min-width: 24ch; }
    .c-tpl-problem { margin-left: var(--space-1); color: var(--error-text); }
    .c-tpl-actions a + a { margin-left: var(--space-4); }
    @media print { .c-tpl-actions { display: none; } }
  `,
})
export class Templates {
  private readonly templates = inject(TemplatesApi);
  protected readonly rights = inject(Rights);
  protected readonly canWrite = inject(Auth).canWrite;
  protected readonly list = signal<Template[] | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly templateFor = templateFor;

  constructor() {
    this.templates.list().then(
      (l) => this.list.set(l.items),
      (e) => this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The templates')),
    );
  }
}

/**
 * A new template (`/templates/new`, or `?from=<item id>` to start from the values of an item: "Save as template"), or
 * the change of one (`/templates/:code/edit`). Every value is optional: the form of a new item asks for the required
 * attributes.
 */
@Component({
  selector: 'app-template-form',
  imports: [RouterLink, ChangeFields, Field, FieldControl, Form, FormActions, Loading, Message, PageHeader],
  host: { class: 'c-page--form' },
  template: `
    <p class="c-back"><a routerLink="/templates">← All templates</a></p>
    <header appPageHeader [heading]="code() ? 'Edit ' + (original()?.name ?? 'template') : 'New template'"></header>
    @if (loadError(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (ready()) {
      <form appForm (submit)="save($event)" novalidate>
        @if (failure(); as message) {
          <p appMessage kind="error" role="alert">{{ message }}</p>
        }
        @if (original()?.needs_fix) {
          <p appMessage kind="error" role="alert">This template needs a fix: {{ original()?.problem }}.</p>
        }
        @if (sourceName(); as n) {
          <p appMessage role="status">
            The values come from {{ n }}. Names, addresses, texts, dates and references to other items are left empty: add only
            what every new item should share.
          </p>
        }
        <p class="c-form__note">Fields marked * are required.</p>
        <div class="c-form__section">
          <div appField label="Name" for="t-name" [required]="true" [error]="errors()['name']" errorId="e-name">
            <input id="t-name" appControl #nm [value]="name()" (input)="name.set(nm.value)" />
          </div>
          <div appField label="Description" [optional]="true" for="t-description">
            <textarea id="t-description" appControl #ds rows="2" [value]="description()" (input)="description.set(ds.value)"></textarea>
          </div>
          @if (code()) {
            <div appField label="Class" [value]="original()?.class_label ?? ''"></div>
          } @else {
            <div appField label="Class" for="t-class" [required]="true" [error]="errors()['class']" errorId="e-class">
              <select id="t-class" appControl #cls (change)="chooseClass(cls.value)">
                <option value="" [selected]="!classCode()">Choose a class</option>
                @for (c of classChoices(); track c.code) {
                  <option [value]="c.code" [selected]="c.code === classCode()">{{ c.label }}</option>
                }
              </select>
            </div>
          }
          <div appField label="For" for="t-organization" [required]="!rights.isAdmin()" [error]="errors()['organization']" errorId="e-organization">
            <select id="t-organization" appControl #og (change)="organization.set(og.value)">
              @if (rights.isAdmin()) {
                <option value="" [selected]="!organization()">Every organization</option>
              } @else {
                <option value="" disabled [selected]="!organization()">Choose an organization</option>
              }
              @for (o of orgChoices(); track o.id) {
                <option [value]="o.id" [selected]="o.id === organization()">{{ o.label }}</option>
              }
            </select>
          </div>
        </div>

        <div class="c-form__section">
          <h2>Values of a new item</h2>
          <div appField label="Lifecycle" [optional]="true" for="t-lifecycle">
            <select id="t-lifecycle" appControl #lc (change)="lifecycle.set(lc.value)">
              <option value="" [selected]="!lifecycle()">Not set</option>
              @for (s of states(); track s.code) {
                <option [value]="s.code" [selected]="s.code === lifecycle()">{{ s.label }}</option>
              }
            </select>
          </div>
          <div appField label="Business criticality" [optional]="true" for="t-criticality">
            <select id="t-criticality" appControl #cr (change)="criticality.set(criticalityOf(cr.value))">
              <option value="" [selected]="!criticality()">Not set</option>
              @for (c of criticalities; track c) {
                <option [value]="c" [selected]="c === criticality()">{{ words(c) }}</option>
              }
            </select>
          </div>
          @for (f of modelFields(); track f.field) {
            <div appField [label]="f.label" [optional]="true" [for]="'t-' + f.field">
              <select [id]="'t-' + f.field" appControl #pm (change)="setModel(f.field, pm.value)">
                <option value="" [selected]="!f.value">Not set</option>
                @for (m of f.choices; track m.id) {
                  <option [value]="m.id" [selected]="m.id === f.value">{{ m.label }}</option>
                }
              </select>
            </div>
          }
        </div>
        @if (classCode()) {
          <div class="c-form__section">
            <h2>Attributes</h2>
            @if (defs().length === 0) {
              <p class="muted">This class has no attributes.</p>
            }
            @for (d of defs(); track d.code) {
              <div appField [label]="d.label" [optional]="true" [for]="'a-' + d.code" [error]="errors()[d.code]" [errorId]="'e-' + d.code">
                @switch (control(d)) {
                  @case ('select') {
                    <select [id]="'a-' + d.code" appControl #sel (change)="setText(d.code, sel.value)">
                      <option value="" [selected]="!texts()[d.code]">Not set</option>
                      @for (c of choices(d, texts()[d.code] ?? ''); track c.value) {
                        <option [value]="c.value" [selected]="c.value === texts()[d.code]">{{ c.label }}</option>
                      }
                    </select>
                  }
                  @case ('textarea') {
                    <textarea [id]="'a-' + d.code" appControl #ta rows="3" [value]="texts()[d.code] ?? ''" (input)="setText(d.code, ta.value)"></textarea>
                  }
                  @case ('date') {
                    <input type="date" [id]="'a-' + d.code" appControl #dt [value]="texts()[d.code] ?? ''" (input)="setText(d.code, dt.value)" />
                  }
                  @default {
                    <input [id]="'a-' + d.code" appControl #tx [attr.type]="inputType(d)" [value]="texts()[d.code] ?? ''" [attr.placeholder]="example(d) || null"
                      (input)="setText(d.code, tx.value)" />
                  }
                }
              </div>
            }
          </div>
        }

        <app-change-fields prefix="t" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
        <div appFormActions [sticky]="true">
          <button type="submit" class="primary" [disabled]="saving()">{{ code() ? 'Save' : 'Save the template' }}</button>
          <a routerLink="/templates">Cancel</a>
          @if (code() && original()?.may_change) {
            @if (!confirmDelete()) {
              <button type="button" class="danger" (click)="confirmDelete.set(true)">Delete</button>
            }
          }
        </div>
        @if (confirmDelete()) {
          <p appMessage kind="warning" role="alert">
            Delete the template "{{ original()?.name }}"? Items made from it do not change.
            <button type="button" class="danger" (click)="remove()" [disabled]="saving()">Delete the template</button>
            <button type="button" (click)="confirmDelete.set(false)">Keep it</button>
          </p>
        }
      </form>
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class TemplateForm {
  /** The `:code` of the route when editing. */
  readonly code = input<string>();
  /** `?from=` names the item whose values a new template starts with. */
  readonly from = input<string>();

  private readonly api = inject(ApiService);
  private readonly templates = inject(TemplatesApi);
  private readonly router = inject(Router);
  private readonly writer = inject(Author);
  private readonly title = inject(Title);
  protected readonly rights = inject(Rights);

  protected readonly classChoices = signal<{ code: string; label: string }[]>([]);
  protected readonly states = signal<{ code: string; label: string }[]>([]);
  protected readonly original = signal<Template | null>(null);
  protected readonly sourceName = signal<string | null>(null);
  protected readonly classCode = signal('');
  protected readonly defs = signal<AttributeDefinition[]>([]);
  protected readonly name = signal('');
  protected readonly description = signal('');
  protected readonly organization = signal('');
  protected readonly lifecycle = signal('');
  protected readonly criticality = signal<Criticality | null>(null);
  protected readonly criticalities = CRITICALITIES;
  protected readonly criticalityOf = criticalityOf;
  protected readonly words = words;
  private readonly allOrgChoices = signal<OrganizationChoice[]>([]);
  /** The organizations the user may choose: those they may write (and the template's own, when editing). */
  protected readonly orgChoices = computed(() => {
    const writable = this.rights.writableOrganizations();
    const all = this.allOrgChoices();
    if (writable === null) {
      return all;
    }
    const ids = new Set(writable.map((o) => o.id));
    const current = this.original()?.organization?.id;
    return all.filter((c) => ids.has(c.id) || c.id === current);
  });
  private readonly kinds = signal<ModelKinds>({ product_model: [], os_model: [] });
  private readonly models = signal<ProductModel[]>([]);
  private modelsAsked = false;
  protected readonly chosen = signal<Record<ModelField, string>>({ product_model: '', os_model: '' });
  protected readonly modelFields = computed(() =>
    MODEL_FIELDS.flatMap(({ field, label }) => {
      const kinds: string[] = this.kinds()[field];
      const value = this.chosen()[field];
      const choices = this.models()
        .filter((m) => kinds.includes(m.kind) || m.id === value)
        .map((m) => ({ id: m.id, label: modelText(m) }));
      return kinds.length > 0 || value ? [{ field, label, value, choices }] : [];
    }),
  );
  protected readonly texts = signal<Record<string, string>>({});
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly errors = signal<Record<string, string>>({});
  protected readonly failure = signal<string | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly saving = signal(false);
  protected readonly ready = signal(false);
  protected readonly confirmDelete = signal(false);
  private latestDefs = 0;

  protected control = controlFor;
  protected choices = choicesFor;
  protected example = exampleFor;
  protected inputType = inputTypeFor;

  constructor() {
    effect(() => {
      const code = this.code();
      const from = this.from();
      untracked(() => void this.load(code, from));
    });
  }

  protected setText(code: string, value: string): void {
    this.texts.update((t) => ({ ...t, [code]: value }));
  }

  protected setModel(field: ModelField, id: string): void {
    this.chosen.update((c) => ({ ...c, [field]: id }));
  }

  protected chooseClass(code: string): void {
    this.classCode.set(code);
    this.chosen.set({ product_model: '', os_model: '' });
    void this.loadDefs(code, {});
  }

  private async load(code: string | undefined, from: string | undefined): Promise<void> {
    this.title.setTitle(code ? 'Edit a template · Cairn' : 'New template · Cairn');
    void organizationChoices(this.api).then((choices) => this.allOrgChoices.set(choices));
    try {
      const [classes, states] = await Promise.all([this.api.classes(), this.api.lifecycleStates(), this.rights.settled()]);
      this.classChoices.set(concreteClasses(classes).filter((c) => this.rights.can('create', c.code)));
      this.states.set(states);
      if (code) {
        const t = await this.templates.get(code);
        this.original.set(t);
        this.title.setTitle(`Edit ${t.name} · Cairn`);
        this.name.set(t.name);
        this.description.set(t.description ?? '');
        this.organization.set(t.organization?.id ?? '');
        this.takeValues(t.class, t.values);
        await this.loadDefs(t.class, t.values.attrs ?? {});
      } else if (from) {
        const ci = await this.api.getCi(from);
        this.sourceName.set(ci.name);
        this.organization.set(ci.organization_id ?? '');
        this.takeValues(ci.class, {
          lifecycle: ci.lifecycle,
          criticality: ci.criticality ?? null,
          product_model_id: ci.product_model?.id ?? null,
          os_model_id: ci.os_model?.id ?? null,
        });
        await this.loadDefs(ci.class, ci.attrs, true);
      } else {
        this.organization.set(this.rights.isAdmin() ? '' : (this.rights.defaultOrganization() ?? ''));
      }
      this.ready.set(true);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.loadError.set(errorText(status, code ? 'This template' : from ? 'This configuration item' : 'The form'));
    }
  }

  private takeValues(cls: string, values: TemplateValues): void {
    this.classCode.set(cls);
    this.lifecycle.set(values.lifecycle ?? '');
    this.criticality.set(criticalityOf(values.criticality));
    this.chosen.set({ product_model: values.product_model_id ?? '', os_model: values.os_model_id ?? '' });
    if (values.product_model_id || values.os_model_id) {
      this.loadModels();
    }
  }

  private loadModels(): void {
    if (this.modelsAsked) {
      return;
    }
    this.modelsAsked = true;
    this.api.productModels().then(
      (models) => this.models.set(models),
      () => {
        this.modelsAsked = false;
      },
    );
  }

  /** The attributes of the class, all optional here, filled from `attrs` (only those a template copies `fromItem`). */
  private async loadDefs(code: string, attrs: Record<string, unknown>, fromItem = false): Promise<void> {
    const ticket = ++this.latestDefs;
    this.defs.set([]);
    this.kinds.set({ product_model: [], os_model: [] });
    if (!code) {
      return;
    }
    this.api.modelKinds(code).then(
      (kinds) => {
        if (ticket === this.latestDefs) {
          this.kinds.set(kinds);
          if (kinds.product_model.length > 0 || kinds.os_model.length > 0) {
            this.loadModels();
          }
        }
      },
      () => undefined,
    );
    const defs = (await this.api.attributes(code)).map((d) => ({ ...d, is_required: false }));
    if (ticket === this.latestDefs) {
      const start = fromItem ? copiedAttributes(defs, attrs) : attrs;
      this.defs.set(defs);
      this.texts.set(Object.fromEntries(defs.map((d) => [d.code, fieldText(d, start[d.code])])));
    }
  }

  /** The values of the form, as the template keeps them: only those set. */
  private values(attrs: Record<string, unknown>): TemplateValues {
    return setValues({
      lifecycle: this.lifecycle() || null,
      criticality: this.criticality(),
      product_model_id: this.chosen().product_model || null,
      os_model_id: this.chosen().os_model || null,
      attrs: attrs as TemplateValues['attrs'],
    });
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    if (this.saving()) {
      return;
    }
    this.failure.set(null);
    const { attrs, errors } = attributeChanges(this.defs(), this.texts());
    const name = this.name().trim();
    if (!name) {
      errors['name'] = 'Name is required.';
    }
    if (!this.code() && !this.classCode()) {
      errors['class'] = 'Choose a class.';
    }
    if (!this.organization() && !this.rights.isAdmin()) {
      errors['organization'] = 'Choose an organization.';
    }
    this.errors.set(errors);
    if (Object.keys(errors).length > 0) {
      this.failure.set('Some fields need a fix before saving.');
      const form = event.target as HTMLElement;
      whenDrawn(() => focusFirstError(form));
      return;
    }
    const change = { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
    this.writer.remember(this.author());
    this.saving.set(true);
    const body = {
      name,
      description: this.description().trim() || null,
      organization_id: this.organization() || null,
      values: this.values(attrs),
    };
    try {
      const original = this.original();
      if (original) {
        await this.templates.update(original.code, { ...body, row_version: original.row_version }, change);
      } else {
        await this.templates.create({ ...body, class: this.classCode() }, change);
      }
      await this.router.navigate(['/templates']);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.failure.set(saveErrorText(status, e instanceof ApiError ? e.message : '', 'The template'));
    } finally {
      this.saving.set(false);
    }
  }

  protected async remove(): Promise<void> {
    const original = this.original();
    if (!original || this.saving()) {
      return;
    }
    this.failure.set(null);
    this.saving.set(true);
    this.writer.remember(this.author());
    try {
      await this.templates.remove(original.code, { actor: this.author(), reason: this.reason(), ticket: this.ticket() });
      await this.router.navigate(['/templates']);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.failure.set(saveErrorText(status, e instanceof ApiError ? e.message : '', 'The template'));
      this.confirmDelete.set(false);
    } finally {
      this.saving.set(false);
    }
  }
}
