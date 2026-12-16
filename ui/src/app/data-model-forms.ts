import { Component, ElementRef, OnInit, OutputEmitterRef, computed, inject, input, output, signal } from '@angular/core';
import {
  AttributeDefinition,
  AttributePatch,
  LookupList,
  MetaAttribute,
  MetaClass,
  MetaRelRule,
  MetaRelType,
  Metamodel,
  RelAttributeIn,
  RelAttributePatch,
  RelTypePatch,
} from './api';
import { ApiError, ApiService, Change } from './api.service';
import { Author } from './author';
import { MetamodelApi } from './metamodel-api';
import { ChangeFields } from './change-fields';
import { DATA_TYPES, DataType, IMPACT_FLOWS, ImpactFlow, classChoices } from './data-model-logic';
import { parseField, saveErrorText } from './edit';
import { Field, FieldControl } from './ui/field';
import { Form, focusFirstError } from './ui/form';
import { FormActions } from './ui/form-actions';
import { Message } from './ui/message';
import { whenDrawn } from './ui/later';

/** The types of an attribute of a relationship: every type of an attribute of a class but a link to an item. */
type RelDataType = RelAttributeIn['data_type'];

const CODE = /^[a-z][a-z0-9_]{0,49}$/;
const CODE_HINT = 'Lower-case letters, digits and _, starting with a letter. It cannot change later.';

/** What every form of the data model page shares: who makes the change and why, the errors, and saving. */
abstract class MetaForm {
  protected readonly api = inject(ApiService);
  protected readonly meta = inject(MetamodelApi);
  private readonly writer = inject(Author);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly errors = signal<Record<string, string>>({});
  protected readonly failure = signal<string | null>(null);
  protected readonly saving = signal(false);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  abstract readonly cancelled: OutputEmitterRef<void>;
  abstract readonly saved: OutputEmitterRef<void>;

  protected change(): Change {
    this.writer.remember(this.author());
    return { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
  }

  /** Run a write; on success tell the page, else show why. `what` names the thing in the message. */
  protected async run(what: string, write: () => Promise<unknown>): Promise<void> {
    if (Object.keys(this.errors()).length > 0) {
      this.failure.set('Some fields need a fix before saving.');
      whenDrawn(() => focusFirstError(this.host.nativeElement));
      return;
    }
    this.failure.set(null);
    this.saving.set(true);
    try {
      await write();
      this.saved.emit();
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.failure.set(
        status === 409 ? `${what} could not be saved: one with this code exists already.` : saveErrorText(status, e instanceof ApiError ? e.message : '', what),
      );
    } finally {
      this.saving.set(false);
    }
  }
}

/** Add a class under `parent`, or change `existing`. */
@Component({
  selector: 'app-class-form',
  imports: [ChangeFields, Field, FieldControl, Form, FormActions, Message],
  template: `
    <form appForm (submit)="save($event)" novalidate [attr.aria-label]="existing() ? 'Change the class' : 'Add a class'">
      @if (failure(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      }
      <p class="c-form__note">Fields marked * are required.</p>
      @if (!existing()) {
        <div appField label="Code" for="cf-code" [required]="true" [hint]="codeHint" [error]="errors()['cf-code']">
          <input id="cf-code" appControl #cd [value]="code()" (input)="code.set(cd.value)" />
        </div>
      }
      <div appField label="Label" for="cf-label" [required]="true" [error]="errors()['cf-label']">
        <input id="cf-label" appControl #lb [value]="label()" (input)="label.set(lb.value)" />
      </div>
      <div appField label="Description" [optional]="true" for="cf-description">
        <textarea id="cf-description" appControl #ds rows="2" [value]="description()" (input)="description.set(ds.value)"></textarea>
      </div>
      <label class="c-check">
        <input type="checkbox" id="cf-abstract" #ab [checked]="abstract()" (change)="abstract.set(ab.checked)" />
        <span>Abstract: groups other classes and has no items of its own</span>
      </label>
      @if (existing()) {
        <label class="c-check">
          <input type="checkbox" id="cf-deprecated" #dp [checked]="deprecated()" (change)="deprecated.set(dp.checked)" />
          <span>Deprecated: no new items in this class and the classes under it</span>
        </label>
      }
      <app-change-fields prefix="cf" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
      <div appFormActions>
        <button type="submit" class="primary" [disabled]="saving()">{{ existing() ? 'Save the class' : 'Add the class' }}</button>
        <button type="button" (click)="cancelled.emit()">Cancel</button>
      </div>
    </form>
  `,
})
export class ClassForm extends MetaForm implements OnInit {
  readonly cancelled = output<void>();
  readonly saved = output<void>();
  readonly parent = input<string>('ci');
  readonly existing = input<MetaClass | null>(null);
  protected readonly codeHint = CODE_HINT;
  protected readonly code = signal('');
  protected readonly label = signal('');
  protected readonly description = signal('');
  protected readonly abstract = signal(false);
  protected readonly deprecated = signal(false);

  ngOnInit(): void {
    const c = this.existing();
    if (c) {
      this.label.set(c.label);
      this.description.set(c.description ?? '');
      this.abstract.set(c.is_abstract);
      this.deprecated.set(c.deprecated);
    }
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    const errors: Record<string, string> = {};
    const existing = this.existing();
    if (!existing && !CODE.test(this.code().trim())) {
      errors['cf-code'] = 'The code must start with a lower-case letter and have only lower-case letters, digits and _.';
    }
    if (!this.label().trim()) {
      errors['cf-label'] = 'The label is required.';
    }
    this.errors.set(errors);
    const description = this.description().trim() || null;
    await this.run('The class', () =>
      existing
        ? this.meta.updateClass(
            existing.code,
            {
              ...(this.label().trim() !== existing.label ? { label: this.label().trim() } : {}),
              ...(description !== existing.description ? { description } : {}),
              ...(this.abstract() !== existing.is_abstract ? { is_abstract: this.abstract() } : {}),
              ...(this.deprecated() !== existing.deprecated ? { deprecated: this.deprecated() } : {}),
            },
            this.change(),
          )
        : this.meta.createClass(
            { code: this.code().trim(), label: this.label().trim(), parent: this.parent(), description, is_abstract: this.abstract() },
            this.change(),
          ),
    );
  }
}

/**
 * Add an attribute to class `classCode`, or change `existing` (an attribute defined on that class). With `relType`, the
 * attribute belongs to the relationships of that type instead (ADR 0025): no link to an item, no value to fill.
 */
@Component({
  selector: 'app-attribute-form',
  imports: [ChangeFields, Field, FieldControl, Form, FormActions, Message],
  template: `
    <form appForm (submit)="save($event)" novalidate [attr.aria-label]="existing() ? 'Change the attribute' : 'Add an attribute'">
      @if (failure(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      }
      <p class="c-form__note">Fields marked * are required.</p>
      @if (!existing()) {
        <div appField label="Code" for="af-code" [required]="true" [hint]="codeHint" [error]="errors()['af-code']">
          <input id="af-code" appControl #cd [value]="code()" (input)="code.set(cd.value)" />
        </div>
      }
      <div appField label="Label" for="af-label" [required]="true" [error]="errors()['af-label']">
        <input id="af-label" appControl #lb [value]="label()" (input)="label.set(lb.value)" />
      </div>
      <div appField label="Type" for="af-type" [hint]="existing() ? typeHint() : null">
        <select id="af-type" appControl #tp (change)="type.set(asType(tp.value))">
          @for (t of types(); track t.code) {
            <option [value]="t.code" [selected]="t.code === type()">{{ t.label }}</option>
          }
        </select>
      </div>
      @if (type() === 'enum') {
        <div appField label="Values, one per line" for="af-values" [required]="true" [error]="errors()['af-values']">
          <textarea id="af-values" appControl #vl rows="4" [value]="values()" (input)="values.set(vl.value)"></textarea>
        </div>
      }
      @if (type() === 'lookup') {
        <div appField label="List" for="af-list" [required]="true" hint="Administrators change the values on the Lists page." [error]="errors()['af-list']">
          <select id="af-list" appControl #ls (change)="listCode.set(ls.value)">
            <option value="" disabled [selected]="!listCode()">Choose a list</option>
            @for (l of lists(); track l.code) {
              <option [value]="l.code" [selected]="l.code === listCode()">{{ l.label }}</option>
            }
          </select>
        </div>
      }
      @if (type() === 'ci_ref') {
        <div appField label="Items of class" for="af-ref">
          <select id="af-ref" appControl #rf (change)="refClass.set(rf.value)">
            <option value="" [selected]="!refClass()">Any class</option>
            @for (c of classes(); track c.code) {
              <option [value]="c.code" [selected]="c.code === refClass()">{{ c.label }}</option>
            }
          </select>
        </div>
      }
      <label class="c-check">
        <input type="checkbox" id="af-required" #rq [checked]="required()" (change)="required.set(rq.checked)" />
        <span>Required</span>
      </label>
      @if (asksFill()) {
        <div appField label="Value for the items that have none" [optional]="true" for="af-fill"
          hint="Without it, the attribute can be required only when every item has a value." [error]="errors()['af-fill']">
          <input id="af-fill" appControl #fl [value]="fill()" (input)="fill.set(fl.value)" />
        </div>
      }
      <div appField label="Help text" [optional]="true" for="af-help">
        <input id="af-help" appControl #hp [value]="help()" (input)="help.set(hp.value)" />
      </div>
      <app-change-fields prefix="af" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
      <div appFormActions>
        <button type="submit" class="primary" [disabled]="saving()">{{ existing() ? 'Save the attribute' : 'Add the attribute' }}</button>
        <button type="button" (click)="cancelled.emit()">Cancel</button>
      </div>
    </form>
  `,
})
export class AttributeForm extends MetaForm implements OnInit {
  readonly cancelled = output<void>();
  readonly saved = output<void>();
  readonly classCode = input<string>('');
  /** The relationship type whose attribute this is; empty for an attribute of a class. */
  readonly relType = input<string>('');
  readonly existing = input<MetaAttribute | null>(null);
  readonly model = input.required<Metamodel>();
  protected readonly types = computed(() => (this.relType() ? DATA_TYPES.filter((t) => t.code !== 'ci_ref') : DATA_TYPES));
  protected readonly codeHint = CODE_HINT;
  protected readonly code = signal('');
  protected readonly label = signal('');
  protected readonly type = signal<DataType>('string');
  protected readonly values = signal('');
  protected readonly refClass = signal('');
  /** The list of a lookup attribute, and the lists to choose from. */
  protected readonly listCode = signal('');
  protected readonly lists = signal<LookupList[]>([]);
  protected readonly required = signal(false);
  protected readonly fill = signal('');
  protected readonly help = signal('');
  protected readonly classes = computed(() => classChoices(this.model()));
  protected readonly typeHint = computed(() => `A new type must fit the values ${this.relType() ? 'the relationships' : 'the items'} have.`);
  /** A value to fill is asked when the attribute becomes required. */
  protected readonly asksFill = computed(() => !this.relType() && this.required() && !this.existing()?.is_required);

  ngOnInit(): void {
    this.api.lookupLists().then(
      (lists) => this.lists.set(lists),
      () => undefined,
    );
    const a = this.existing();
    if (a) {
      this.listCode.set(a.lookup_list ?? '');
      this.label.set(a.label);
      this.type.set(a.data_type);
      this.values.set((a.enum_values ?? []).join('\n'));
      this.refClass.set(a.ref_class ?? '');
      this.required.set(a.is_required);
      this.help.set(a.help_text ?? '');
    }
  }

  protected asType(value: string): DataType {
    return DATA_TYPES.find((t) => t.code === value)?.code ?? 'string';
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    const errors: Record<string, string> = {};
    const existing = this.existing();
    const label = this.label().trim();
    const type = this.type();
    const values = type === 'enum' ? this.values().split('\n').map((v) => v.trim()).filter((v) => v) : null;
    const ref = type === 'ci_ref' ? this.refClass() || null : null;
    const list = type === 'lookup' ? this.listCode() || null : null;
    if (type === 'lookup' && !list) {
      errors['af-list'] = 'Choose a list.';
    }
    if (!existing && !CODE.test(this.code().trim())) {
      errors['af-code'] = 'The code must start with a lower-case letter and have only lower-case letters, digits and _.';
    }
    if (!label) {
      errors['af-label'] = 'The label is required.';
    }
    if (values !== null && values.length === 0) {
      errors['af-values'] = 'Give at least one value.';
    }
    let fillValue: unknown = null;
    if (this.asksFill() && this.fill().trim()) {
      const lookupValues = this.lists().find((l) => l.code === list)?.values ?? null;
      const def: AttributeDefinition = {
        code: 'fill',
        label: 'The value',
        data_type: type,
        enum_values: values,
        ref_class: ref,
        is_required: false,
        lookup_values: lookupValues,
      };
      const parsed = parseField(def, this.fill());
      if (parsed.ok) {
        fillValue = parsed.value;
      } else {
        errors['af-fill'] = parsed.error;
      }
    }
    this.errors.set(errors);
    const help = this.help().trim() || null;
    const fill = fillValue === null ? {} : { fill_value: fillValue as AttributePatch['fill_value'] };
    const relType = this.relType();
    if (relType) {
      await this.run('The attribute', () => {
        if (!existing) {
          const body = { code: this.code().trim(), label, data_type: type as RelDataType, enum_values: values, is_required: this.required(), help_text: help };
          return this.meta.createRelAttribute(relType, list ? { ...body, lookup_list: list } : body, this.change());
        }
        const patch: RelAttributePatch = {
          ...(label !== existing.label ? { label } : {}),
          ...(type !== existing.data_type ? { data_type: type as RelDataType } : {}),
          ...(JSON.stringify(values) !== JSON.stringify(existing.enum_values) ? { enum_values: values } : {}),
          ...(list && list !== existing.lookup_list ? { lookup_list: list } : {}),
          ...(this.required() !== existing.is_required ? { is_required: this.required() } : {}),
          ...(help !== existing.help_text ? { help_text: help } : {}),
        };
        return this.meta.updateRelAttribute(relType, existing.code, patch, this.change());
      });
      return;
    }
    await this.run('The attribute', () => {
      if (!existing) {
        return this.meta.createAttribute(
          this.classCode(),
          {
            code: this.code().trim(),
            label,
            data_type: type,
            enum_values: values,
            ref_class: ref,
            ...(list ? { lookup_list: list } : {}),
            is_required: this.required(),
            help_text: help,
            ...fill,
          },
          this.change(),
        );
      }
      const sameValues = JSON.stringify(values) === JSON.stringify(existing.enum_values);
      const patch: AttributePatch = {
        ...(label !== existing.label ? { label } : {}),
        ...(type !== existing.data_type ? { data_type: type } : {}),
        ...(!sameValues ? { enum_values: values } : {}),
        ...(ref !== existing.ref_class ? { ref_class: ref } : {}),
        ...(list && list !== existing.lookup_list ? { lookup_list: list } : {}),
        ...(this.required() !== existing.is_required ? { is_required: this.required() } : {}),
        ...(help !== existing.help_text ? { help_text: help } : {}),
        ...fill,
      };
      return this.meta.updateAttribute(this.classCode(), existing.code, patch, this.change());
    });
  }
}

/** Allow a relationship type between two classes, or change `existing` (its maximum and its direction of impact). */
@Component({
  selector: 'app-rule-form',
  imports: [ChangeFields, Field, FieldControl, Form, FormActions, Message],
  template: `
    <form appForm (submit)="save($event)" novalidate [attr.aria-label]="existing() ? 'Change the rule' : 'Add a rule'">
      @if (failure(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      }
      @if (!existing()) {
        <div appField label="Relationship" for="rf-type">
          <select id="rf-type" appControl #tp (change)="relType.set(tp.value)">
            @for (t of model().rel_types; track t.code) {
              <option [value]="t.code" [selected]="t.code === relType()">{{ t.forward_label }}</option>
            }
          </select>
        </div>
        <div appField label="From items of class" for="rf-source">
          <select id="rf-source" appControl #sc (change)="source.set(sc.value)">
            @for (c of classes(); track c.code) {
              <option [value]="c.code" [selected]="c.code === source()">{{ c.label }}</option>
            }
          </select>
        </div>
        <div appField label="To items of class" for="rf-target">
          <select id="rf-target" appControl #tg (change)="target.set(tg.value)">
            @for (c of classes(); track c.code) {
              <option [value]="c.code" [selected]="c.code === target()">{{ c.label }}</option>
            }
          </select>
        </div>
      }
      <div appField for="rf-max" [error]="errors()['rf-max']">
        <label class="c-field__label" for="rf-max">Most targets per item <span class="c-field__opt">(empty: no limit)</span></label>
        <input id="rf-max" appControl #mx inputmode="numeric" [value]="max()" (input)="max.set(mx.value)" />
      </div>
      <div appField label="Impact" for="rf-impact">
        <select id="rf-impact" appControl #im (change)="impact.set(im.value)">
          <option value="" [selected]="!impact()">As the relationship type</option>
          @for (f of flows; track f.code) {
            <option [value]="f.code" [selected]="f.code === impact()">{{ f.label }}</option>
          }
        </select>
      </div>
      <app-change-fields prefix="rf" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
      <div appFormActions>
        <button type="submit" class="primary" [disabled]="saving()">{{ existing() ? 'Save the rule' : 'Add the rule' }}</button>
        <button type="button" (click)="cancelled.emit()">Cancel</button>
      </div>
    </form>
  `,
})
export class RuleForm extends MetaForm implements OnInit {
  readonly cancelled = output<void>();
  readonly saved = output<void>();
  readonly model = input.required<Metamodel>();
  readonly existing = input<MetaRelRule | null>(null);
  /** The class the new rule starts from. */
  readonly from = input<string>('ci');
  protected readonly flows = IMPACT_FLOWS;
  protected readonly classes = computed(() => classChoices(this.model()));
  protected readonly relType = signal('');
  protected readonly source = signal('');
  protected readonly target = signal('');
  protected readonly max = signal('');
  protected readonly impact = signal('');

  ngOnInit(): void {
    const r = this.existing();
    this.relType.set(r?.rel_type ?? this.model().rel_types[0]?.code ?? '');
    this.source.set(r?.source_class ?? this.from());
    this.target.set(r?.target_class ?? this.from());
    this.max.set(r?.max_targets?.toString() ?? '');
    this.impact.set(r?.impact_flows ?? '');
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    const errors: Record<string, string> = {};
    const text = this.max().trim();
    const max = text === '' ? null : Number(text);
    if (max !== null && !(/^\d+$/.test(text) && max >= 1 && max <= 2_147_483_647)) {
      errors['rf-max'] = 'Give a whole number from 1, or leave it empty.';
    }
    this.errors.set(errors);
    const impact = (IMPACT_FLOWS.find((f) => f.code === this.impact())?.code ?? null) as ImpactFlow | null;
    const existing = this.existing();
    await this.run('The rule', () =>
      existing
        ? this.meta.updateRelRule(existing, { max_targets: max, impact_flows: impact }, this.change())
        : this.meta.createRelRule(
            { rel_type: this.relType(), source_class: this.source(), target_class: this.target(), max_targets: max, impact_flows: impact },
            this.change(),
          ),
    );
  }
}

/** Add a relationship type, or change `existing`. */
@Component({
  selector: 'app-rel-type-form',
  imports: [ChangeFields, Field, FieldControl, Form, FormActions, Message],
  template: `
    <form appForm (submit)="save($event)" novalidate [attr.aria-label]="existing() ? 'Change the relationship type' : 'Add a relationship type'">
      @if (failure(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      }
      <p class="c-form__note">Fields marked * are required.</p>
      @if (!existing()) {
        <div appField label="Code" for="tf-code" [required]="true" [hint]="codeHint" [error]="errors()['tf-code']">
          <input id="tf-code" appControl #cd [value]="code()" (input)="code.set(cd.value)" />
        </div>
      }
      <div appField label='Read from the source, for example "runs on"' for="tf-forward" [required]="true" [error]="errors()['tf-forward']">
        <input id="tf-forward" appControl #fw [value]="forward()" (input)="forward.set(fw.value)" />
      </div>
      <div appField label='Read from the target, for example "hosts"' for="tf-reverse" [required]="true" [error]="errors()['tf-reverse']">
        <input id="tf-reverse" appControl #rv [value]="reverse()" (input)="reverse.set(rv.value)" />
      </div>
      <div appField label="Impact" for="tf-impact">
        <select id="tf-impact" appControl #im (change)="impact.set(asFlow(im.value))">
          @for (f of flows; track f.code) {
            <option [value]="f.code" [selected]="f.code === impact()">{{ f.label }}</option>
          }
        </select>
      </div>
      <div appField label="When an item has several of them" for="tf-mode">
        <select id="tf-mode" appControl #md (change)="mode.set(md.value === 'any_of' ? 'any_of' : 'all_required')">
          <option value="all_required" [selected]="mode() === 'all_required'">Each one is needed</option>
          <option value="any_of" [selected]="mode() === 'any_of'">They are alternatives</option>
        </select>
      </div>
      <label class="c-check">
        <input type="checkbox" id="tf-symmetric" #sy [checked]="symmetric()" (change)="symmetric.set(sy.checked)" />
        <span>The same in both directions</span>
      </label>
      <app-change-fields prefix="tf" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
      <div appFormActions>
        <button type="submit" class="primary" [disabled]="saving()">{{ existing() ? 'Save the relationship type' : 'Add the relationship type' }}</button>
        <button type="button" (click)="cancelled.emit()">Cancel</button>
      </div>
    </form>
  `,
})
export class RelTypeForm extends MetaForm implements OnInit {
  readonly cancelled = output<void>();
  readonly saved = output<void>();
  readonly existing = input<MetaRelType | null>(null);
  protected readonly flows = IMPACT_FLOWS;
  protected readonly codeHint = CODE_HINT;
  protected readonly code = signal('');
  protected readonly forward = signal('');
  protected readonly reverse = signal('');
  protected readonly impact = signal<ImpactFlow>('to_source');
  protected readonly mode = signal<MetaRelType['provider_mode']>('all_required');
  protected readonly symmetric = signal(false);

  ngOnInit(): void {
    const t = this.existing();
    if (t) {
      this.forward.set(t.forward_label);
      this.reverse.set(t.reverse_label);
      this.impact.set(t.impact_flows);
      this.mode.set(t.provider_mode);
      this.symmetric.set(t.is_symmetric);
    }
  }

  protected asFlow(value: string): ImpactFlow {
    return IMPACT_FLOWS.find((f) => f.code === value)?.code ?? 'to_source';
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    const errors: Record<string, string> = {};
    const existing = this.existing();
    const forward = this.forward().trim();
    const reverse = this.reverse().trim();
    if (!existing && !CODE.test(this.code().trim())) {
      errors['tf-code'] = 'The code must start with a lower-case letter and have only lower-case letters, digits and _.';
    }
    if (!forward) {
      errors['tf-forward'] = 'This label is required.';
    }
    if (!reverse) {
      errors['tf-reverse'] = 'This label is required.';
    }
    this.errors.set(errors);
    await this.run('The relationship type', () => {
      if (!existing) {
        return this.meta.createRelType(
          { code: this.code().trim(), forward_label: forward, reverse_label: reverse, impact_flows: this.impact(), provider_mode: this.mode(), is_symmetric: this.symmetric() },
          this.change(),
        );
      }
      const patch: RelTypePatch = {
        ...(forward !== existing.forward_label ? { forward_label: forward } : {}),
        ...(reverse !== existing.reverse_label ? { reverse_label: reverse } : {}),
        ...(this.impact() !== existing.impact_flows ? { impact_flows: this.impact() } : {}),
        ...(this.mode() !== existing.provider_mode ? { provider_mode: this.mode() } : {}),
        ...(this.symmetric() !== existing.is_symmetric ? { is_symmetric: this.symmetric() } : {}),
      };
      return this.meta.updateRelType(existing.code, patch, this.change());
    });
  }
}
