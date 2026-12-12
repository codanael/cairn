import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { Router, RouterLink } from '@angular/router';
import { AttributeDefinition, Ci, CiSources, FieldSources, IdentifierKind, LifecycleState, ModelKinds, ProductModel, Template } from './api';
import { ApiError, ApiService } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { CiIdentifiers, IdentifierRow, identifierChanges, identifierRows } from './ci-identifiers';
import { HandMark, fieldId, itemNames, marked, valueText } from './ci-sources';
import { attributeChanges, choicesFor, concreteClasses, controlFor, exampleFor, fieldText, inputTypeFor, saveErrorText } from './edit';
import { CRITICALITIES, Criticality, criticalityOf, errorText, modelText, words } from './format';
import { Rights } from './rights';
import { OrganizationChoice, organizationChoices } from './party';
import { ReconApi } from './recon-api';
import { TemplatesApi } from './templates-api';

type ModelField = 'product_model' | 'os_model';

const MODEL_FIELDS: { field: ModelField; label: string }[] = [
  { field: 'product_model', label: 'Product model' },
  { field: 'os_model', label: 'Operating system' },
];

/** Create a configuration item (`/cis/new`) or edit one (`/cis/:id/edit`). */
@Component({
  selector: 'app-ci-form',
  imports: [RouterLink, ChangeFields, CiIdentifiers, HandMark],
  template: `
    @if (id(); as ciId) {
      <p><a [routerLink]="['/cis', ciId]">← Back to the item</a></p>
      <h1>Edit {{ original()?.name ?? 'configuration item' }}</h1>
    } @else {
      <p><a routerLink="/">← All configuration items</a></p>
      <h1>New configuration item</h1>
    }

    @if (loadError(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (ready()) {
      <form class="edit" (submit)="save($event)" novalidate>
        @if (failure(); as message) {
          <p class="message error" role="alert">{{ message }}</p>
        }
        @if (unlocked(); as message) {
          <p class="message" role="status">{{ message }}</p>
        }
        <div class="field">
          @if (id()) {
            <span class="label">Class</span>
            <p class="value">{{ classLabel() }}</p>
          } @else {
            <label for="f-class">Class</label>
            <select
              id="f-class"
              #cls
              aria-required="true"
              (change)="chooseClass(cls.value)"
              [attr.aria-invalid]="!!errors()['class']"
              [attr.aria-describedby]="errors()['class'] ? 'e-class' : null"
            >
              <option value="" [selected]="!classCode()">Choose a class</option>
              @for (c of classChoices(); track c.code) {
                <option [value]="c.code" [selected]="c.code === classCode()">{{ c.label }}</option>
              }
            </select>
            @if (errors()['class']; as e) {
              <p class="field-error" id="e-class">{{ e }}</p>
            }
          }
        </div>

        @if (!id() && classTemplates().length > 0) {
          <div class="field">
            <label for="f-template">Start from a template <span class="muted">(optional)</span></label>
            <select id="f-template" #tp (change)="useTemplate(tp.value)">
              <option value="" [selected]="!templateCode()">No template</option>
              @for (t of classTemplates(); track t.code) {
                <option [value]="t.code" [selected]="t.code === templateCode()">{{ t.name }}</option>
              }
            </select>
          </div>
        }

        <div class="field">
          <label for="f-name">Name</label>
          <input
            id="f-name"
            #nm
            aria-required="true"
            [value]="name()"
            (input)="name.set(nm.value)"
            [attr.aria-invalid]="!!errors()['name']"
            [attr.aria-describedby]="ids(errors()['name'] ? 'e-name' : '', markRef('name'))"
          />
          @if (hand('name'); as h) {
            <app-hand-mark [field]="h" [names]="names()" [mayUnlock]="!!sources()?.may_unlock" [busy]="saving()" (unlock)="unlock(h)" />
          }
          @if (errors()['name']; as e) {
            <p class="field-error" id="e-name">{{ e }}</p>
          }
        </div>

        <div class="field">
          <label for="f-lifecycle">Lifecycle</label>
          <select id="f-lifecycle" #lc (change)="lifecycle.set(lc.value)" [attr.aria-describedby]="markRef('lifecycle')">
            @for (s of stateChoices(); track s.code) {
              <option [value]="s.code" [selected]="s.code === lifecycle()">{{ s.label }}</option>
            }
          </select>
          @if (hand('lifecycle'); as h) {
            <app-hand-mark [field]="h" [names]="names()" [mayUnlock]="!!sources()?.may_unlock" [busy]="saving()" (unlock)="unlock(h)" />
          }
        </div>

        @if (orgChoices().length > 0) {
          <div class="field">
            <label for="f-organization">Organization</label>
            <select
              id="f-organization"
              #og
              (change)="organization.set(og.value)"
              [attr.aria-required]="limited() || null"
              [attr.aria-invalid]="!!errors()['organization']"
              [attr.aria-describedby]="ids(errors()['organization'] ? 'e-organization' : '', markRef('organization'))"
            >
              @if (!id() && !limited()) {
                <option value="" [selected]="!organization()">The default organization</option>
              }
              @if (!id() && limited()) {
                <option value="" disabled [selected]="!organization()">Choose an organization</option>
              }
              @for (o of orgChoices(); track o.id) {
                <option [value]="o.id" [selected]="o.id === organization()">{{ o.label }}</option>
              }
            </select>
            @if (hand('organization'); as h) {
              <app-hand-mark [field]="h" [names]="names()" [mayUnlock]="!!sources()?.may_unlock" [busy]="saving()" (unlock)="unlock(h)" />
            }
            @if (errors()['organization']; as e) {
              <p class="field-error" id="e-organization">{{ e }}</p>
            }
          </div>
        }

        <div class="field">
          <label for="f-criticality">Business criticality <span class="muted">(optional)</span></label>
          <select id="f-criticality" #cr (change)="criticality.set(criticalityOf(cr.value))" [attr.aria-describedby]="markRef('criticality')">
            <option value="" [selected]="!criticality()">Not set</option>
            @for (c of criticalities; track c) {
              <option [value]="c" [selected]="c === criticality()">{{ words(c) }}</option>
            }
          </select>
          @if (hand('criticality'); as h) {
            <app-hand-mark [field]="h" [names]="names()" [mayUnlock]="!!sources()?.may_unlock" [busy]="saving()" (unlock)="unlock(h)" />
          }
        </div>

        @for (f of modelFields(); track f.field) {
          <div class="field">
            <label [for]="'f-' + f.field">{{ f.label }} <span class="muted">(optional)</span></label>
            <select [id]="'f-' + f.field" #pm (change)="setModel(f.field, pm.value)" [attr.aria-describedby]="markRef(f.field)">
              <option value="" [selected]="!f.value">Not set</option>
              @for (m of f.choices; track m.id) {
                <option [value]="m.id" [selected]="m.id === f.value">{{ m.label }}</option>
              }
            </select>
            @if (hand(f.field); as h) {
              <app-hand-mark [field]="h" [names]="names()" [mayUnlock]="!!sources()?.may_unlock" [busy]="saving()" (unlock)="unlock(h)" />
            }
          </div>
        }

        @if (classCode()) {
          <h2>Attributes</h2>
          @if (defsLoading()) {
            <p class="message" role="status">Loading…</p>
          } @else if (defs().length === 0) {
            <p class="muted">This class has no attributes.</p>
          }
          @for (d of defs(); track d.code) {
            <div class="field">
              <label [for]="'a-' + d.code">
                {{ d.label }}
                @if (!d.is_required) {
                  <span class="muted">(optional)</span>
                }
              </label>
              @switch (control(d)) {
                @case ('select') {
                  <select [id]="'a-' + d.code" #sel (change)="setText(d.code, sel.value)" [attr.aria-invalid]="!!errors()[d.code]"
                    [attr.aria-required]="d.is_required || null"
                    [attr.aria-describedby]="describedBy(d)">
                    <option value="" [selected]="!texts()[d.code]">Not set</option>
                    @for (c of choices(d, texts()[d.code] ?? ''); track c.value) {
                      <option [value]="c.value" [selected]="c.value === texts()[d.code]">{{ c.label }}</option>
                    }
                  </select>
                }
                @case ('textarea') {
                  <textarea
                    [id]="'a-' + d.code"
                    #ta
                    rows="4"
                    [value]="texts()[d.code] ?? ''"
                    (input)="setText(d.code, ta.value)"
                    [attr.aria-invalid]="!!errors()[d.code]"
                    [attr.aria-required]="d.is_required || null"
                    [attr.aria-describedby]="describedBy(d)"
                  ></textarea>
                }
                @case ('date') {
                  <input
                    type="date"
                    [id]="'a-' + d.code"
                    #dt
                    [value]="texts()[d.code] ?? ''"
                    (input)="setText(d.code, dt.value)"
                    [attr.aria-invalid]="!!errors()[d.code]"
                    [attr.aria-required]="d.is_required || null"
                    [attr.aria-describedby]="describedBy(d)"
                  />
                }
                @default {
                  <input
                    [id]="'a-' + d.code"
                    #tx
                    [attr.type]="inputType(d)"
                    [value]="texts()[d.code] ?? ''"
                    [attr.placeholder]="example(d) || null"
                    [attr.inputmode]="d.data_type === 'int' || d.data_type === 'decimal' ? 'decimal' : null"
                    (input)="setText(d.code, tx.value)"
                    [attr.aria-invalid]="!!errors()[d.code]"
                    [attr.aria-required]="d.is_required || null"
                    [attr.aria-describedby]="describedBy(d)"
                  />
                }
              }
              @if (d.help_text) {
                <p class="muted hint" [id]="'h-' + d.code">{{ d.help_text }}</p>
              }
              @if (hand('attr:' + d.code); as h) {
                <app-hand-mark [field]="h" [names]="names()" [mayUnlock]="!!sources()?.may_unlock" [busy]="saving()" (unlock)="unlock(h)" />
              }
              @if (errors()[d.code]; as e) {
                <p class="field-error" [id]="'e-' + d.code">{{ e }}</p>
              }
            </div>
          }
        }

        @if (classCode()) {
          <app-ci-identifiers [kinds]="identifierKinds()" [(rows)]="identifiers" [error]="errors()['identifiers'] ?? null" />
        }

        <h2>About this change</h2>
        <app-change-fields prefix="f" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />

        <div class="actions">
          <button type="submit" class="primary" [disabled]="saving()">{{ id() ? 'Save' : 'Create' }}</button>
          @if (id(); as ciId) {
            <a [routerLink]="['/cis', ciId]">Cancel</a>
          } @else {
            <a routerLink="/">Cancel</a>
          }
        </div>
        @if (unchanged()) {
          <p class="message" role="status">There are no changes to save.</p>
        }
      </form>
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class CiForm {
  /** The `:id` of the route when editing; empty when creating. */
  readonly id = input<string>();
  /** `?class=` preselects a class when creating. */
  readonly class = input<string>();
  /** `?template=` fills the form of a new item from a template (its class too). */
  readonly template = input<string>();

  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  private readonly writer = inject(Author);
  private readonly title = inject(Title);
  private readonly rights = inject(Rights);
  private readonly recon = inject(ReconApi);
  private readonly templates = inject(TemplatesApi);

  protected readonly classChoices = signal<{ code: string; label: string }[]>([]);
  private readonly labels = signal(new Map<string, string>());
  protected readonly states = signal<LifecycleState[]>([]);
  /**
   * The states an existing item may go to from the state it is in (ADR 0027), or null when every change is allowed
   * (no rules, a new item, or the rules could not be read: the server still decides).
   */
  private readonly allowedTargets = signal<Set<string> | null>(null);
  /** The states offered: the one the item is in, and those the rules of its class allow from there. */
  protected readonly stateChoices = computed(() => {
    const allowed = this.allowedTargets();
    const current = this.original()?.lifecycle;
    return allowed === null ? this.states() : this.states().filter((s) => s.code === current || allowed.has(s.code));
  });
  protected readonly original = signal<Ci | null>(null);
  protected readonly classCode = signal('');
  /** The templates of the chosen class, for a new item; none when they cannot be read. */
  protected readonly classTemplates = signal<Template[]>([]);
  /** The template the form was filled from; empty for none. */
  protected readonly templateCode = signal('');
  protected readonly defs = signal<AttributeDefinition[]>([]);
  protected readonly defsLoading = signal(false);
  protected readonly name = signal('');
  protected readonly lifecycle = signal('planned');
  protected readonly criticality = signal<Criticality | null>(null);
  protected readonly criticalities = CRITICALITIES;
  protected readonly criticalityOf = criticalityOf;
  protected readonly words = words;
  /** The owner organization; empty when creating means the default organization of the API. */
  protected readonly organization = signal('');
  /** The active organizations; empty (and the field hidden) when they cannot be read. */
  private readonly allOrgChoices = signal<OrganizationChoice[]>([]);
  /** True when the user may change the items of some organizations only: they choose among those. */
  protected readonly limited = computed(() => this.rights.writableOrganizations() !== null);
  /** The organizations the user may choose: those they may write (and, when editing, the current one). */
  protected readonly orgChoices = computed(() => {
    const writable = this.rights.writableOrganizations();
    const all = this.allOrgChoices();
    if (writable === null) {
      return all;
    }
    const ids = new Set(writable.map((o) => o.id));
    const current = this.original()?.organization_id;
    return all.filter((c) => ids.has(c.id) || c.id === current);
  });
  /** The kinds of model the class allows in each field; no kind hides the field. */
  private readonly kinds = signal<ModelKinds>({ product_model: [], os_model: [] });
  /** Every product model, to choose from (loaded when the class takes a model). */
  private readonly models = signal<ProductModel[]>([]);
  private modelsAsked = false;
  /** The chosen models, by field; empty means none. */
  protected readonly chosen = signal<Record<ModelField, string>>({ product_model: '', os_model: '' });
  /** The product model and operating system fields, when the class allows them or the item has one. */
  protected readonly modelFields = computed(() => {
    const original = this.original();
    return MODEL_FIELDS.flatMap(({ field, label }) => {
      const kinds: string[] = this.kinds()[field];
      const value = this.chosen()[field];
      const current = original?.[field] ?? null;
      const choices = this.models()
        .filter((m) => kinds.includes(m.kind) || m.id === value || m.id === current?.id)
        .map((m) => ({ id: m.id, label: modelText(m) }));
      // A model the user cannot list any more is still shown, so the form does not lose it.
      if (current && !choices.some((c) => c.id === current.id)) {
        choices.unshift({ id: current.id, label: modelText(current) });
      }
      return kinds.length > 0 || value ? [{ field, label, value, choices }] : [];
    });
  });
  protected readonly texts = signal<Record<string, string>>({});
  /** The kinds of identifier to choose from; none when they cannot be read. */
  protected readonly identifierKinds = signal<IdentifierKind[]>([]);
  protected readonly identifiers = signal<IdentifierRow[]>([]);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly errors = signal<Record<string, string>>({});
  protected readonly failure = signal<string | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly saving = signal(false);
  protected readonly unchanged = signal(false);
  protected readonly ready = signal(false);
  /** What the sources say about the item being edited; null for a new item, or when it cannot be read. */
  protected readonly sources = signal<CiSources | null>(null);
  /** The fields set by hand that a source claims too, by field: they get a mark. */
  private readonly handFields = computed(
    () => new Map((this.sources()?.fields ?? []).filter(marked).map((f) => [f.field, f])),
  );
  protected readonly unlocked = signal<string | null>(null);
  /** Names of the organization and models of the item, for the values of the marks. */
  protected readonly names = computed(() => itemNames(this.original()));
  protected readonly classLabel = computed(() => this.labels().get(this.classCode()) ?? words(this.classCode()));
  private latestDefs = 0;

  constructor() {
    effect(() => {
      const id = this.id();
      const preset = this.class();
      const template = this.template();
      untracked(() => void this.load(id, preset, template));
    });
  }

  protected control = controlFor;
  protected choices = choicesFor;
  protected example = exampleFor;
  protected inputType = inputTypeFor;

  /** The ids of the error and of the help text of a field, for aria-describedby. */
  protected describedBy(d: AttributeDefinition): string | null {
    return this.ids(this.errors()[d.code] ? 'e-' + d.code : '', d.help_text ? 'h-' + d.code : '', this.markRef('attr:' + d.code));
  }

  /** The ids given, for aria-describedby; null when there are none. */
  protected ids(...ids: (string | null)[]): string | null {
    const set = ids.filter((id) => id);
    return set.length > 0 ? set.join(' ') : null;
  }

  /** The field of the item `field` when it is set by hand; null otherwise, or while the sources are not known. */
  protected hand(field: string): FieldSources | null {
    return this.handFields().get(field) ?? null;
  }

  /** The id of the "set by hand" mark of a field, for aria-describedby; null when it has none. */
  protected markRef(field: string): string | null {
    return this.hand(field) ? 'm-' + fieldId(field) : null;
  }

  protected setText(code: string, value: string): void {
    this.texts.update((t) => ({ ...t, [code]: value }));
  }

  protected chooseClass(code: string): void {
    this.classCode.set(code);
    this.chosen.set({ product_model: '', os_model: '' });
    this.templateCode.set('');
    this.loadTemplates(code);
    void this.loadDefs(code, {});
  }

  /** The templates of class `code`, to start from. Without them, the choice is not shown. */
  private loadTemplates(code: string): void {
    this.classTemplates.set([]);
    if (!code) {
      return;
    }
    this.templates.list(code).then(
      (list) => {
        if (this.classCode() === code) {
          this.classTemplates.set(list.items);
        }
      },
      () => undefined,
    );
  }

  /** Fill the form from the template `code` of the chosen class; "No template" keeps the values as they are. */
  protected useTemplate(code: string): void {
    const t = this.classTemplates().find((x) => x.code === code);
    this.templateCode.set(t ? t.code : '');
    if (t) {
      this.applyTemplate(t);
    }
  }

  /** The values of template `t` in the form: the ones it sets, and every attribute (empty when it has none). */
  private applyTemplate(t: Template): void {
    const v = t.values;
    if (v.lifecycle && this.states().some((s) => s.code === v.lifecycle)) {
      this.lifecycle.set(v.lifecycle);
    }
    this.criticality.set(criticalityOf(v.criticality));
    const org = t.organization?.id;
    const writable = this.rights.writableOrganizations();
    if (org && (writable === null || writable.some((o) => o.id === org))) {
      this.organization.set(org);
    }
    this.chosen.set({ product_model: v.product_model_id ?? '', os_model: v.os_model_id ?? '' });
    if (v.product_model_id || v.os_model_id) {
      this.loadModels();
    }
    const attrs = v.attrs ?? {};
    this.texts.set(Object.fromEntries(this.defs().map((d) => [d.code, fieldText(d, attrs[d.code])])));
  }

  protected setModel(field: ModelField, id: string): void {
    this.chosen.update((c) => ({ ...c, [field]: id }));
  }

  private async load(id: string | undefined, preset: string | undefined, template: string | undefined): Promise<void> {
    this.title.setTitle(id ? 'Edit configuration item · Cairn' : 'New configuration item · Cairn');
    void organizationChoices(this.api).then((choices) => this.allOrgChoices.set(choices));
    // Without the kinds, the identifiers keep their codes and new ones cannot be added.
    Promise.resolve()
      .then(() => this.api.identifierKinds())
      .then(
        (kinds) => this.identifierKinds.set(kinds),
        () => this.identifierKinds.set([]),
      );
    try {
      // The classes and organizations offered follow the user's rights: wait for them (a page opened directly).
      const [classes, states] = await Promise.all([this.api.classes(), this.api.lifecycleStates(), this.rights.settled()]);
      this.labels.set(new Map(classes.map((c) => [c.code, c.label])));
      this.classChoices.set(concreteClasses(classes).filter((c) => id || this.rights.can('create', c.code)));
      this.states.set(states);
      if (id) {
        const ci = await this.api.getCi(id);
        if (ci.deleted_at) {
          this.loadError.set('This configuration item is deleted and cannot be changed.');
          return;
        }
        this.original.set(ci);
        this.classCode.set(ci.class);
        this.name.set(ci.name);
        this.lifecycle.set(ci.lifecycle);
        this.loadTransitions(ci);
        this.criticality.set(criticalityOf(ci.criticality));
        this.organization.set(ci.organization_id ?? '');
        this.chosen.set({ product_model: ci.product_model?.id ?? '', os_model: ci.os_model?.id ?? '' });
        this.identifiers.set(identifierRows(ci.identifiers ?? []));
        this.title.setTitle(`Edit ${ci.name} · Cairn`);
        this.loadSources(ci.id);
        await this.loadDefs(ci.class, ci.attrs);
      } else {
        // A user of some organizations only: their only write grant, else they choose.
        this.organization.set(this.rights.defaultOrganization() ?? '');
        // A template gone since the link was made: the form opens without it.
        const start = template ? await this.templates.get(template).catch(() => null) : null;
        const cls = start?.class ?? preset;
        if (cls && classes.some((c) => c.code === cls && !c.is_abstract)) {
          this.classCode.set(cls);
          this.loadTemplates(cls);
          await this.loadDefs(cls, {});
          if (start) {
            this.classTemplates.update((list) => (list.some((t) => t.code === start.code) ? list : [start, ...list]));
            this.templateCode.set(start.code);
            this.applyTemplate(start);
          }
        }
      }
      this.ready.set(true);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.loadError.set(errorText(status, id ? 'This configuration item' : 'The form'));
    }
  }

  /** What the sources say about the item, for the "set by hand" marks. Without it the form has no marks. */
  private loadSources(id: string): void {
    this.recon.ciSources(id).then(
      (sources) => {
        if (this.original()?.id === id) {
          this.sources.set(sources);
        }
      },
      () => this.sources.set(null),
    );
  }

  /**
   * Unlock field `f` (with the author, reason and ticket of the form): the value of the next source is written to the
   * item at once. The field takes the new value; the other changes of the form stay as typed, not saved yet.
   */
  protected async unlock(f: FieldSources): Promise<void> {
    const original = this.original();
    if (!original || this.saving()) {
      return;
    }
    this.failure.set(null);
    this.unlocked.set(null);
    this.saving.set(true);
    this.writer.remember(this.author());
    try {
      const sources = await this.recon.unlock(original.id, f.field, { actor: this.author(), reason: this.reason(), ticket: this.ticket() });
      this.sources.set(sources);
      const ci = await this.api.getCi(original.id);
      this.original.set(ci);
      this.takeValue(f.field, ci);
      this.unlocked.set(`${f.label} is unlocked. Its value: ${valueText(f.field, sources.fields.find((x) => x.field === f.field)?.value ?? null, itemNames(ci))}.`);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.failure.set(saveErrorText(status, e instanceof ApiError ? e.message : '', 'The unlock'));
    } finally {
      this.saving.set(false);
    }
  }

  /** Put the value of field `field` of `ci` in the form, after an unlock wrote it. */
  private takeValue(field: string, ci: Ci): void {
    if (field === 'name') {
      this.name.set(ci.name);
    } else if (field === 'lifecycle') {
      this.lifecycle.set(ci.lifecycle);
      this.loadTransitions(ci);
    } else if (field === 'organization') {
      this.organization.set(ci.organization_id ?? '');
    } else if (field === 'criticality') {
      this.criticality.set(criticalityOf(ci.criticality));
    } else if (field === 'product_model' || field === 'os_model') {
      this.chosen.update((c) => ({ ...c, [field]: ci[field]?.id ?? '' }));
    } else if (field.startsWith('attr:')) {
      const code = field.slice(5);
      const def = this.defs().find((d) => d.code === code);
      if (def) {
        this.setText(code, fieldText(def, ci.attrs[code]));
      }
    }
  }

  /** The product models to choose from: loaded once, and only for a class that takes a model. */
  private loadModels(): void {
    if (this.modelsAsked) {
      return;
    }
    this.modelsAsked = true;
    this.api.productModels().then(
      (models) => this.models.set(models),
      () => {
        this.modelsAsked = false;
        this.models.set([]);
      },
    );
  }

  /** The rules of the class of the item, to offer only the changes of lifecycle they allow. */
  private loadTransitions(ci: Ci): void {
    Promise.resolve()
      .then(() => this.api.classLifecycleTransitions(ci.class))
      .then(
        (rules) => {
          if (this.original()?.id === ci.id && rules.defined_on) {
            this.allowedTargets.set(new Set(rules.transitions.filter((t) => t.from === ci.lifecycle).map((t) => t.to)));
          }
        },
        () => undefined,
      );
  }

  private async loadDefs(code: string, attrs: Record<string, unknown>): Promise<void> {
    const ticket = ++this.latestDefs;
    this.defs.set([]);
    this.kinds.set({ product_model: [], os_model: [] });
    if (!code) {
      return;
    }
    this.defsLoading.set(true);
    // Without the rules, the model fields stay hidden; the item's own models are still shown.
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
    try {
      const defs = await this.api.attributes(code);
      if (ticket === this.latestDefs) {
        this.defs.set(defs);
        this.texts.set(Object.fromEntries(defs.map((d) => [d.code, fieldText(d, attrs[d.code])])));
      }
    } catch (e) {
      if (ticket === this.latestDefs) {
        this.failure.set(errorText(e instanceof ApiError ? e.status : null, 'The attributes of this class'));
      }
    } finally {
      if (ticket === this.latestDefs) {
        this.defsLoading.set(false);
      }
    }
  }

  /** The model fields to send: for a new item the ones set, for an edit the changed ones (`null` removes one). */
  private modelChanges(original: Ci | null): { product_model_id?: string | null; os_model_id?: string | null } {
    const out: { product_model_id?: string | null; os_model_id?: string | null } = {};
    for (const { field } of MODEL_FIELDS) {
      const value = this.chosen()[field];
      if (value !== (original?.[field]?.id ?? '')) {
        out[`${field}_id`] = value || null;
      }
    }
    return out;
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    if (this.saving()) {
      return;
    }
    this.failure.set(null);
    this.unchanged.set(false);
    const original = this.original();
    const { attrs, errors } = attributeChanges(this.defs(), this.texts(), original?.attrs);
    const name = this.name().trim();
    const idents = identifierChanges(this.identifiers(), original ? (original.identifiers ?? []) : null);
    if (idents.error) {
      errors['identifiers'] = idents.error;
    }
    const identifiers = idents.identifiers ? { identifiers: idents.identifiers } : {};
    if (!name) {
      errors['name'] = 'Name is required.';
    }
    if (!original && !this.classCode()) {
      errors['class'] = 'Choose a class.';
    }
    if (!original && this.limited() && !this.organization() && this.orgChoices().length > 0) {
      errors['organization'] = 'Choose an organization.';
    }
    this.errors.set(errors);
    if (Object.keys(errors).length > 0) {
      this.failure.set('Some fields need a fix before saving.');
      return;
    }
    const change = { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
    this.writer.remember(this.author());
    this.saving.set(true);
    try {
      let saved: Ci;
      if (original) {
        const patch = {
          ...(name !== original.name ? { name } : {}),
          ...(this.lifecycle() !== original.lifecycle ? { lifecycle: this.lifecycle() } : {}),
          ...(this.organization() && this.organization() !== original.organization_id ? { organization_id: this.organization() } : {}),
          ...(this.criticality() !== (original.criticality ?? null) ? { criticality: this.criticality() } : {}),
          ...this.modelChanges(original),
          ...(Object.keys(attrs).length > 0 ? { attrs } : {}),
          ...identifiers,
        };
        if (Object.keys(patch).length === 0) {
          this.unchanged.set(true);
          return;
        }
        saved = await this.api.updateCi(original.id, { ...patch, row_version: original.row_version }, change);
      } else {
        const owner = this.organization() ? { organization_id: this.organization() } : {};
        const level = this.criticality() ? { criticality: this.criticality() } : {};
        const models = this.modelChanges(null);
        saved = await this.api.createCi({ class: this.classCode(), name, lifecycle: this.lifecycle(), attrs, ...owner, ...level, ...models, ...identifiers }, change);
      }
      await this.router.navigate(['/cis', saved.id]);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.failure.set(saveErrorText(status, e instanceof ApiError ? e.message : '', original ? 'The item' : 'The new item'));
    } finally {
      this.saving.set(false);
    }
  }
}
