import { DatePipe } from '@angular/common';
import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { RouterLink } from '@angular/router';
import { IdentRule, IdentifierKind, ItemRef, MappingRow, OwnerRule, OwnerRuleIn, ReviewRecord, Source } from './api';
import { ApiError, ApiService } from './api.service';
import { Auth } from './auth';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { saveErrorText } from './edit';
import { classOptions, errorText } from './format';
import { organizationOptions } from './party';
import { ReconApi } from './recon-api';
import { mayChangeSources } from './sources-access';
import { SourceSteps } from './source-steps';
import { Field, FieldControl } from './ui/field';
import { Form } from './ui/form';
import { FormActions } from './ui/form-actions';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { PageIntro } from './ui/page-intro';
import { Section } from './ui/section';
import { Table, TableScroll } from './ui/table';

// The pages of reconciliation rules (ADR 0029): the mapping and owner rules of a source, the identification rules,
// and the records that wait for a person. One download for the three, loaded on first use (ADR 0023).

const TRANSFORMS: Record<MappingRow['transform'] & string, string> = {
  none: 'As it is',
  trim: 'Without outer spaces',
  lower: 'Lower case',
  upper: 'Upper case',
  map: 'Value table',
  const: 'Fixed value',
};
const MATCHES: Record<OwnerRule['match'], string> = {
  equals: 'Is',
  prefix: 'Starts with',
  org_path: 'Names the organization',
};
const REVIEW_STATES: Record<string, string> = {
  ambiguous: 'Several items match',
  conflict: 'Item of another class',
  unmatched: 'No item matches',
  suppressed: 'Its item was deleted by a person',
};

/** `attr:cpu_count` → `Attribute cpu_count`; `identifier:hostname` → `Identifier hostname`; `name` → `Name`. */
export function targetText(target: string): string {
  const [kind, code] = target.split(':');
  if (kind === 'attr') return `Attribute ${code}`;
  if (kind === 'identifier') return `Identifier ${code}`;
  return (
    {
      identity: "Cairn's field names",
      class: 'Class',
      name: 'Name',
      lifecycle: 'Lifecycle',
      organization: 'Organization',
    }[kind] ?? target
  );
}

/** The kinds of a rule in words: `serial_number` → `Serial number`; `name` → `Class and name`. */
export function kindsText(kinds: string[], labels: ReadonlyMap<string, string>): string {
  return kinds.map((k) => (k === 'name' ? 'Class and name' : (labels.get(k) ?? k))).join(' and ');
}

/** How a record found its item: `sticky`, `decision` or the kinds of a rule. */
export function matchedByText(matchedBy: string | null | undefined, labels: ReadonlyMap<string, string>): string {
  if (!matchedBy) return '—';
  if (matchedBy === 'sticky') return 'Same item as the run before';
  if (matchedBy === 'decision') return 'Decided by a person';
  return kindsText(matchedBy.split('+'), labels);
}

export function reviewStateText(status: string): string {
  return REVIEW_STATES[status] ?? status;
}

/** A mapping row as the form edits it: the transform's value as text (JSON for a value table). */
export interface RowDraft {
  record_type: string;
  target: string;
  from_field: string;
  transform: MappingRow['transform'] & string;
  arg: string;
  class_code: string;
  may_create: boolean;
}

export function toDraft(row: MappingRow): RowDraft {
  const arg = row.transform_arg;
  return {
    record_type: row.record_type,
    target: row.target,
    from_field: row.from_field ?? '',
    transform: row.transform ?? 'none',
    arg: arg === null || arg === undefined ? '' : typeof arg === 'string' ? arg : JSON.stringify(arg),
    class_code: row.class_code ?? '',
    may_create: row.may_create ?? false,
  };
}

/** The rows to save, or the first problem in plain words. */
export function fromDrafts(drafts: RowDraft[]): MappingRow[] | string {
  const rows: MappingRow[] = [];
  for (const [i, d] of drafts.entries()) {
    const line = `Row ${i + 1}`;
    if (!/^[a-z][a-z0-9_]{0,62}$/.test(d.record_type.trim())) return `${line}: give the record type in lower case, e.g. vm.`;
    const target = d.target.trim();
    if (target === 'identity') {
      // The record type uses Cairn's field names: no field of the record, no change, no class.
      rows.push({
        record_type: d.record_type.trim(),
        target,
        from_field: null,
        transform: 'none',
        transform_arg: null,
        class_code: null,
        may_create: d.may_create,
      });
      continue;
    }
    if (!/^(class|name|lifecycle|organization|attr:[a-z][a-z0-9_]*|identifier:[a-z][a-z0-9_]*)$/.test(target)) {
      return `${line}: give the field of the item: class, name, lifecycle, organization, attr:<code>, identifier:<kind> or identity.`;
    }
    let arg: unknown = null;
    if (d.transform === 'map') {
      try {
        arg = JSON.parse(d.arg);
      } catch {
        arg = null;
      }
      if (typeof arg !== 'object' || arg === null || Array.isArray(arg)) {
        return `${line}: give the value table as a JSON object, e.g. {"poweredOn": "active"}.`;
      }
    } else if (d.transform === 'const') {
      if (!d.arg.trim()) return `${line}: give the fixed value.`;
      try {
        arg = JSON.parse(d.arg);
      } catch {
        arg = d.arg.trim();
      }
    }
    if (d.transform !== 'const' && !d.from_field.trim()) return `${line}: give the field of the record.`;
    rows.push({
      record_type: d.record_type.trim(),
      target,
      from_field: d.transform === 'const' ? null : d.from_field.trim(),
      transform: d.transform,
      transform_arg: arg as MappingRow['transform_arg'],
      class_code: d.class_code.trim() || null,
      may_create: target === 'name' && d.may_create,
    });
  }
  return rows;
}

function failure(e: unknown, what: string): string {
  return saveErrorText(e instanceof ApiError ? e.status : null, e instanceof ApiError ? e.message : '', what);
}

/** The mapping and the owner rules of one source (`/sources/:code/mapping`). Administrators change them. */
@Component({
  selector: 'app-source-mapping',
  imports: [RouterLink, ChangeFields, FormActions, Loading, Message, PageHeader, Section, SourceSteps, Table, TableScroll],
  host: { class: 'c-page--list c-recon' },
  styles: `
    :host .c-table :is(input:not([type='checkbox']), select) { width: 100%; min-width: 9rem; box-sizing: border-box; }
    .c-recon__note { max-width: 80ch; }
    .c-recon__form { display: grid; gap: var(--space-4); max-width: none; }
    .c-recon__form > app-change-fields { max-width: var(--content-form); }
    .c-recon__form > p { margin: 0; }
  `,
  template: `
    <p class="c-back"><a [routerLink]="['/sources', code()]">← Back to the source</a></p>
    <header appPageHeader [heading]="'Mapping of ' + (source()?.label ?? code())"></header>
    @if (guide()) {
      <app-source-steps [current]="1" [code]="code()" />
      <p class="c-recon__note">
        The mapping says which field of the item each field of a record fills. A connector brings its own mapping at its first run: you can go to the next
        step without one.
      </p>
    }
    @if (loadError(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (ready()) {
      <section appSection id="fields">
        <h2>Fields</h2>
        @if (rows().length === 0) {
          <p class="muted c-recon__note">
            No mapping: the records of this source use Cairn's field names (class, name, attrs, identifiers) and create no items. To let them
            create items, add a row with the field of the item <code>identity</code> and check Creates items.
          </p>
        }
        @if (admin()) {
          <form class="c-recon__form" (submit)="saveMapping($event)" novalidate aria-label="Mapping">
            @if (mappingError(); as m) {
              <p appMessage kind="error" role="alert">{{ m }}</p>
            }
            @if (rows().length > 0) {
              <div appTableScroll label="Fields of the mapping">
                <table appTable id="mapping">
                  <caption class="visually-hidden">
                    Fields of the items, from the fields of the records
                  </caption>
                  <thead>
                    <tr>
                      <th scope="col">Record type</th>
                      <th scope="col">Field of the item</th>
                      <th scope="col">Field of the record</th>
                      <th scope="col">Change</th>
                      <th scope="col">Value table or value</th>
                      <th scope="col">Class</th>
                      <th scope="col">Creates items</th>
                      <th scope="col">
                        <span class="visually-hidden">Remove</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    @for (r of rows(); track $index; let i = $index) {
                      <tr>
                        <td>
                          <input [attr.aria-label]="'Record type, row ' + (i + 1)" [value]="r.record_type" #rt (input)="edit(i, 'record_type', rt.value)" />
                        </td>
                        <td>
                          <input [attr.aria-label]="'Field of the item, row ' + (i + 1)" [value]="r.target" #tg (input)="edit(i, 'target', tg.value)" />
                        </td>
                        <td>
                          <input [attr.aria-label]="'Field of the record, row ' + (i + 1)" [value]="r.from_field" #ff (input)="edit(i, 'from_field', ff.value)" />
                        </td>
                        <td>
                          <select [attr.aria-label]="'Change, row ' + (i + 1)" #tr (change)="edit(i, 'transform', tr.value)">
                            @for (t of transforms; track t.value) {
                              <option [value]="t.value" [selected]="t.value === r.transform">
                                {{ t.label }}
                              </option>
                            }
                          </select>
                        </td>
                        <td>
                          <input [attr.aria-label]="'Value table or value, row ' + (i + 1)" [value]="r.arg" #ag (input)="edit(i, 'arg', ag.value)" />
                        </td>
                        <td>
                          <input [attr.aria-label]="'Class, row ' + (i + 1)" [value]="r.class_code" #cc (input)="edit(i, 'class_code', cc.value)" />
                        </td>
                        <td>
                          @if (r.target === 'name' || r.target === 'identity') {
                            <input
                              type="checkbox"
                              [attr.aria-label]="'Creates items, row ' + (i + 1)"
                              [checked]="r.may_create"
                              (change)="edit(i, 'may_create', !r.may_create)"
                            />
                          }
                        </td>
                        <td>
                          <button type="button" class="link" (click)="remove(i)">
                            Remove<span class="visually-hidden"> row {{ i + 1 }}</span>
                          </button>
                        </td>
                      </tr>
                    }
                  </tbody>
                </table>
              </div>
            }
            <p>
              <button type="button" (click)="add()">Add a field</button>
            </p>
            <app-change-fields prefix="m" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
            <div appFormActions>
              <button type="submit" class="primary" [disabled]="saving()">Save the mapping</button>
            </div>
            @if (mappingSaved()) {
              <p appMessage kind="success" role="status">The mapping is saved. The next run maps every record again.</p>
            }
          </form>
        } @else if (rows().length > 0) {
          <table appTable id="mapping">
            <caption class="visually-hidden">
              Fields of the items, from the fields of the records
            </caption>
            <thead>
              <tr>
                <th scope="col">Record type</th>
                <th scope="col">Field of the item</th>
                <th scope="col">Field of the record</th>
                <th scope="col">Change</th>
                <th scope="col">Class</th>
              </tr>
            </thead>
            <tbody>
              @for (r of rows(); track $index) {
                <tr>
                  <td>{{ r.record_type }}</td>
                  <td>{{ target(r.target) }}{{ r.may_create ? ' (creates items)' : '' }}</td>
                  <td>{{ r.from_field || '—' }}</td>
                  <td>{{ transformText(r.transform) }} {{ r.arg }}</td>
                  <td>{{ r.class_code || '—' }}</td>
                </tr>
              }
            </tbody>
          </table>
        }

      </section>

      <section appSection id="owner">
        <h2>Owner of new items</h2>
        <p class="muted">The first rule that fits gives the owner; without one, the owner of the source.</p>
        @if (admin()) {
          <form class="c-recon__form" (submit)="saveRules($event)" novalidate aria-label="Owner rules">
            @if (rulesError(); as m) {
              <p appMessage kind="error" role="alert">{{ m }}</p>
            }
            @if (rules().length > 0) {
              <div appTableScroll label="Owner rules, in order">
                <table appTable id="owner-rules">
                  <caption class="visually-hidden">
                    Owner rules, in order
                  </caption>
                  <thead>
                    <tr>
                      <th scope="col">Field of the record</th>
                      <th scope="col">Test</th>
                      <th scope="col">Value</th>
                      <th scope="col">Owner</th>
                      <th scope="col">Items that exist</th>
                      <th scope="col">
                        <span class="visually-hidden">Remove</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    @for (r of rules(); track $index; let i = $index) {
                      <tr>
                        <td>
                          <input [attr.aria-label]="'Field, rule ' + (i + 1)" [value]="r.from_field" #rf (input)="editRule(i, { from_field: rf.value })" />
                        </td>
                        <td>
                          <select [attr.aria-label]="'Test, rule ' + (i + 1)" #rm (change)="editRule(i, { match: asMatch(rm.value) })">
                            @for (m of matches; track m.value) {
                              <option [value]="m.value" [selected]="m.value === r.match">
                                {{ m.label }}
                              </option>
                            }
                          </select>
                        </td>
                        <td>
                          @if (r.match !== 'org_path') {
                            <input [attr.aria-label]="'Value, rule ' + (i + 1)" [value]="r.value ?? ''" #rv (input)="editRule(i, { value: rv.value })" />
                          }
                        </td>
                        <td>
                          @if (r.match !== 'org_path') {
                            <select [attr.aria-label]="'Owner, rule ' + (i + 1)" #ro (change)="editRule(i, { organization_id: ro.value || null })">
                              <option value="" [selected]="!r.organization_id">Choose an organization</option>
                              @for (o of organizations(); track o.id) {
                                <option [value]="o.id" [selected]="o.id === r.organization_id">
                                  {{ o.label }}
                                </option>
                              }
                            </select>
                          }
                        </td>
                        <td>
                          <select
                            [attr.aria-label]="'Items that exist, rule ' + (i + 1)"
                            #re
                            (change)="
                              editRule(i, {
                                on_existing: re.value === 'move' ? 'move' : 'keep',
                              })
                            "
                          >
                            <option value="keep" [selected]="r.on_existing !== 'move'">Keep their owner</option>
                            <option value="move" [selected]="r.on_existing === 'move'">Move to this owner</option>
                          </select>
                        </td>
                        <td>
                          <button type="button" class="link" (click)="removeRule(i)">
                            Remove<span class="visually-hidden"> rule {{ i + 1 }}</span>
                          </button>
                        </td>
                      </tr>
                    }
                  </tbody>
                </table>
              </div>
            } @else {
              <p class="muted">No owner rules.</p>
            }
            <p>
              <button type="button" (click)="addRule()">Add a rule</button>
            </p>
            <app-change-fields prefix="o" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
            <div appFormActions>
              <button type="submit" class="primary" [disabled]="saving()">Save the owner rules</button>
            </div>
            @if (rulesSaved()) {
              <p appMessage kind="success" role="status">The owner rules are saved.</p>
            }
          </form>
        } @else {
          @if (rules().length === 0) {
            <p class="muted">No owner rules.</p>
          } @else {
            <ol id="owner-rules">
              @for (r of rules(); track $index) {
                <li>{{ ruleText(r) }}</li>
              }
            </ol>
          }
        }
      </section>
      @if (guide()) {
        <app-source-steps [current]="1" [code]="code()" [next]="true" />
      }
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class SourceMapping {
  readonly code = input.required<string>();
  /** `?guide=1`: the page is the step "Mapping" of "Add a source" (UX plan step U16), with the Steps line and "Next". */
  readonly guide = input<string>();
  private readonly recon = inject(ReconApi);
  private readonly api = inject(ApiService);
  private readonly auth = inject(Auth);
  private readonly writer = inject(Author);
  private readonly title = inject(Title);
  protected readonly admin = computed(() => mayChangeSources(this.auth));
  protected readonly transforms = Object.entries(TRANSFORMS).map(([value, label]) => ({ value, label }));
  protected readonly matches = (Object.keys(MATCHES) as OwnerRule['match'][]).map((value) => ({ value, label: MATCHES[value] }));
  protected readonly target = targetText;

  protected readonly source = signal<Source | null>(null);
  protected readonly rows = signal<RowDraft[]>([]);
  protected readonly version = signal<number | null>(null);
  protected readonly rules = signal<OwnerRuleIn[]>([]);
  protected readonly ruleNames = signal(new Map<string, string>());
  protected readonly organizations = signal<{ id: string; label: string }[]>([]);
  protected readonly ready = signal(false);
  protected readonly loadError = signal<string | null>(null);
  protected readonly mappingError = signal<string | null>(null);
  protected readonly rulesError = signal<string | null>(null);
  protected readonly mappingSaved = signal(false);
  protected readonly rulesSaved = signal(false);
  protected readonly saving = signal(false);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');

  constructor() {
    effect(() => {
      const code = this.code();
      untracked(() => void this.load(code));
    });
  }

  protected transformText(t: string): string {
    return TRANSFORMS[t as RowDraft['transform']] ?? t;
  }

  protected asMatch(value: string): OwnerRule['match'] {
    return value in MATCHES ? (value as OwnerRule['match']) : 'equals';
  }

  protected ruleText(r: OwnerRuleIn): string {
    const owner = r.organization_id ? (this.ruleNames().get(r.organization_id) ?? 'an organization you cannot see') : '';
    const keep = r.on_existing === 'move' ? 'items that exist move' : 'items that exist keep their owner';
    return r.match === 'org_path'
      ? `${r.from_field} names the organization (${keep})`
      : `${r.from_field} ${MATCHES[r.match].toLowerCase()} "${r.value}": ${owner} (${keep})`;
  }

  protected edit<K extends keyof RowDraft>(i: number, key: K, value: RowDraft[K] | string): void {
    this.rows.update((rows) => rows.map((r, j) => (j === i ? { ...r, [key]: value } : r)));
  }

  protected add(): void {
    const last = this.rows().at(-1);
    this.rows.update((rows) => [
      ...rows,
      {
        record_type: last?.record_type ?? '',
        target: '',
        from_field: '',
        transform: 'none',
        arg: '',
        class_code: last?.class_code ?? '',
        may_create: false,
      },
    ]);
  }

  protected remove(i: number): void {
    this.rows.update((rows) => rows.filter((_, j) => j !== i));
  }

  protected editRule(i: number, change: Partial<OwnerRuleIn>): void {
    this.rules.update((rules) =>
      rules.map((r, j) => {
        if (j !== i) return r;
        const next = { ...r, ...change };
        return next.match === 'org_path' ? { ...next, value: null, organization_id: null } : next;
      }),
    );
  }

  protected addRule(): void {
    this.rules.update((rules) => [
      ...rules,
      {
        from_field: '',
        match: 'equals',
        value: '',
        organization_id: null,
        on_existing: 'keep',
      },
    ]);
  }

  protected removeRule(i: number): void {
    this.rules.update((rules) => rules.filter((_, j) => j !== i));
  }

  private async load(code: string): Promise<void> {
    try {
      const [source, mapping, owners] = await Promise.all([this.recon.source(code), this.recon.mapping(code), this.recon.ownerRules(code)]);
      this.source.set(source);
      this.title.setTitle(`Mapping of ${source.label} · Cairn`);
      this.rows.set(mapping.rows.map(toDraft));
      this.version.set(mapping.version ?? null);
      this.setRules(owners.rules);
      if (this.admin()) {
        this.organizations.set(organizationOptions(await this.api.organizationTree(false)));
      }
      this.ready.set(true);
    } catch (e) {
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'This source'));
    }
  }

  private setRules(rules: OwnerRule[]): void {
    this.rules.set(
      rules.map((r) => ({
        from_field: r.from_field,
        match: r.match,
        value: r.value,
        organization_id: r.organization_id,
        on_existing: r.on_existing,
      })),
    );
    this.ruleNames.set(new Map(rules.filter((r) => r.organization).map((r) => [r.organization!.id, r.organization!.name])));
  }

  private change() {
    this.writer.remember(this.author());
    return {
      actor: this.author(),
      reason: this.reason(),
      ticket: this.ticket(),
    };
  }

  protected async saveMapping(event: Event): Promise<void> {
    event.preventDefault();
    this.mappingError.set(null);
    this.mappingSaved.set(false);
    const rows = fromDrafts(this.rows());
    if (typeof rows === 'string') {
      this.mappingError.set(rows);
      return;
    }
    this.saving.set(true);
    try {
      const saved = await this.recon.setMapping(this.code(), rows, this.version(), this.change());
      this.rows.set(saved.rows.map(toDraft));
      this.version.set(saved.version ?? null);
      this.mappingSaved.set(true);
    } catch (e) {
      this.mappingError.set(failure(e, 'The mapping'));
    } finally {
      this.saving.set(false);
    }
  }

  protected async saveRules(event: Event): Promise<void> {
    event.preventDefault();
    this.rulesError.set(null);
    this.rulesSaved.set(false);
    const rules = this.rules();
    const bad = rules.findIndex((r) => !r.from_field.trim() || (r.match !== 'org_path' && (!r.value?.trim() || !r.organization_id)));
    if (bad >= 0) {
      this.rulesError.set(`Rule ${bad + 1}: give the field, and for "Is" or "Starts with" the value and the owner.`);
      return;
    }
    this.saving.set(true);
    try {
      const saved = await this.recon.setOwnerRules(
        this.code(),
        rules.map((r) => ({
          ...r,
          from_field: r.from_field.trim(),
          value: r.match === 'org_path' ? null : (r.value ?? '').trim(),
        })),
        this.change(),
      );
      this.setRules(saved.rules);
      this.rulesSaved.set(true);
    } catch (e) {
      this.rulesError.set(failure(e, 'The owner rules'));
    } finally {
      this.saving.set(false);
    }
  }
}

/** A rule of the form: the kinds as typed (comma separated). */
interface RuleDraft {
  kinds: string;
  scope: IdentRule['scope'];
}

/** How records find their items (`/identification-rules`). Administrators change the rules of a class. */
@Component({
  selector: 'app-identification-rules',
  imports: [ChangeFields, Field, FieldControl, Form, FormActions, Loading, Message, PageHeader, PageIntro, Section, Table],
  host: { class: 'c-page--list' },
  styles: `
    .c-ident__rule { display: grid; gap: var(--space-4); padding: var(--space-3) 0 0; border: 0; border-top: var(--stroke-1) solid var(--border); margin: 0; min-width: 0; }
    .c-ident__rule > legend { padding: 0; font-weight: 600; color: var(--text-strong); }
    .c-ident__table { max-width: var(--content-detail); }
  `,
  template: `
    <header appPageHeader heading="Identification rules">
      <ng-container ngProjectAs="[pageMeta]">
        <span>
          A record finds its item by the first rule for which it has every identifier and at least one item matches. The rules of a class hold for its
          subclasses, unless a subclass has its own.
        </span>
      </ng-container>
    </header>
    <div
      appPageIntro
      decides="Which item of Cairn a record of a source is, so that two sources that see the same server update one item, not two."
      example="A server is found first by its serial number; a record with no serial number is found by its host name, among the items of the same organization."
    ></div>
    @if (loadError(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (rules(); as list) {
      <table appTable id="ident-rules" class="c-ident__table">
        <caption class="visually-hidden">
          Identification rules, by class and order
        </caption>
        <thead>
          <tr>
            <th scope="col">Class</th>
            <th scope="col" class="is-num">Order</th>
            <th scope="col">Must match</th>
            <th scope="col">Among</th>
          </tr>
        </thead>
        <tbody>
          @for (r of list; track r.class_code + r.priority) {
            <tr>
              <th scope="row">{{ r.class_label }}</th>
              <td class="is-num">{{ r.priority }}</td>
              <td>{{ kinds(r.kinds) }}</td>
              <td>
                {{ r.scope === 'global' ? 'All items' : 'Items of the same organization' }}
              </td>
            </tr>
          }
        </tbody>
      </table>

      @if (admin()) {
        <section appSection id="change-rules">
          <h2>Change the rules of a class</h2>
          <form appForm (submit)="save($event)" novalidate aria-label="Rules of a class">
            @if (failure(); as m) {
              <p appMessage kind="error" role="alert">{{ m }}</p>
            }
            <div appField label="Class" for="ir-class">
              <select id="ir-class" appControl #cl (change)="pick(cl.value)">
                <option value="" [selected]="!classCode()">Choose a class</option>
                @for (c of classes(); track c.code) {
                  <option [value]="c.code" [selected]="c.code === classCode()">{{ indent(c.depth) }}{{ c.label }}</option>
                }
              </select>
            </div>
            @if (classCode()) {
              @for (d of drafts(); track $index; let i = $index) {
                <fieldset class="c-ident__rule">
                  <legend>Rule {{ i + 1 }}</legend>
                  <div appField>
                    <label class="c-field__label" [for]="'ir-kinds-' + i">Must match</label>
                    <input [id]="'ir-kinds-' + i" #kd [value]="d.kinds" (input)="editDraft(i, { kinds: kd.value })" [attr.aria-describedby]="'h-ir-' + i" />
                    <p class="c-field__hint" [id]="'h-ir-' + i">Identifier kinds, separated by commas; name means class and name. Known: {{ known() }}</p>
                  </div>
                  <div appField>
                    <label class="c-field__label" [for]="'ir-scope-' + i">Among</label>
                    <select
                      [id]="'ir-scope-' + i"
                      #sc
                      (change)="
                        editDraft(i, {
                          scope: sc.value === 'global' ? 'global' : 'organization',
                        })
                      "
                    >
                      <option value="global" [selected]="d.scope === 'global'">All items</option>
                      <option value="organization" [selected]="d.scope === 'organization'">Items of the same organization</option>
                    </select>
                  </div>
                  <p>
                    <button type="button" class="link" (click)="removeDraft(i)">Remove rule {{ i + 1 }}</button>
                  </p>
                </fieldset>
              }
              @if (drafts().length === 0) {
                <p class="muted">No rules of its own: the rules of the class above hold.</p>
              }
              <p>
                <button type="button" (click)="addDraft()">Add a rule</button>
              </p>
              <app-change-fields prefix="ir" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
              <div appFormActions>
                <button type="submit" class="primary" [disabled]="saving()">Save the rules</button>
              </div>
              @if (saved()) {
                <p appMessage kind="success" role="status">The rules are saved.</p>
              }
            }
          </form>
        </section>
      }
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class IdentificationRules {
  private readonly recon = inject(ReconApi);
  private readonly api = inject(ApiService);
  private readonly auth = inject(Auth);
  private readonly writer = inject(Author);
  protected readonly admin = computed(() => mayChangeSources(this.auth));
  protected readonly rules = signal<IdentRule[] | null>(null);
  protected readonly kindList = signal<IdentifierKind[]>([]);
  protected readonly labels = computed(() => new Map(this.kindList().map((k) => [k.code, k.label])));
  protected readonly known = computed(() => ['name', ...this.kindList().map((k) => k.code)].join(', '));
  protected readonly classes = signal<{ code: string; label: string; depth: number }[]>([]);
  protected readonly classCode = signal('');
  protected readonly drafts = signal<RuleDraft[]>([]);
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

  protected kinds(kinds: string[]): string {
    return kindsText(kinds, this.labels());
  }

  protected indent(depth: number): string {
    return '  '.repeat(depth);
  }

  private async load(): Promise<void> {
    try {
      const [rules, kinds] = await Promise.all([this.recon.identificationRules(), this.api.identifierKinds()]);
      this.kindList.set(kinds);
      this.rules.set(rules);
      if (this.admin()) {
        const classes = await this.api.classes();
        // The root class `ci` holds the default rules: it is offered first.
        const root = classes.find((c) => c.parent === null);
        this.classes.set([
          ...(root ? [{ code: root.code, label: root.label, depth: 0 }] : []),
          ...classOptions(classes).map((c) => ({ ...c, depth: c.depth + 1 })),
        ]);
      }
    } catch (e) {
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The identification rules'));
    }
  }

  protected pick(code: string): void {
    this.classCode.set(code);
    this.saved.set(false);
    this.failure.set(null);
    this.drafts.set((this.rules() ?? []).filter((r) => r.class_code === code).map((r) => ({ kinds: r.kinds.join(', '), scope: r.scope })));
  }

  protected editDraft(i: number, change: Partial<RuleDraft>): void {
    this.drafts.update((list) => list.map((d, j) => (j === i ? { ...d, ...change } : d)));
  }

  protected addDraft(): void {
    this.drafts.update((list) => [...list, { kinds: '', scope: 'organization' }]);
  }

  protected removeDraft(i: number): void {
    this.drafts.update((list) => list.filter((_, j) => j !== i));
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    this.failure.set(null);
    this.saved.set(false);
    const rules = this.drafts().map((d) => ({
      kinds: d.kinds
        .split(',')
        .map((k) => k.trim())
        .filter((k) => k),
      scope: d.scope,
    }));
    const empty = rules.findIndex((r) => r.kinds.length === 0);
    if (empty >= 0) {
      this.failure.set(`Rule ${empty + 1}: give at least one identifier kind.`);
      return;
    }
    this.writer.remember(this.author());
    this.saving.set(true);
    try {
      this.rules.set(
        await this.recon.setIdentificationRules(this.classCode(), rules, {
          actor: this.author(),
          reason: this.reason(),
          ticket: this.ticket(),
        }),
      );
      this.saved.set(true);
    } catch (e) {
      this.failure.set(failure(e, 'The rules'));
    } finally {
      this.saving.set(false);
    }
  }
}

/** Records that wait for a person (`/sync-review`): link one to an item, create a new item, or ignore it. */
@Component({
  selector: 'app-sync-review',
  imports: [RouterLink, DatePipe, Loading, Message, PageHeader, Table, TableScroll],
  host: { class: 'c-page--list' },
  styles: `
    .c-review__candidates { margin: 0; padding: 0; list-style: none; display: grid; gap: var(--space-1); }
    .c-review__candidates li { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-1) var(--space-2); }
    .c-review__candidates label { display: inline-flex; align-items: center; gap: var(--space-2); }
    .c-review__candidates input { min-width: 0; margin: 0; }
    .c-review__actions { display: flex; flex-wrap: wrap; gap: var(--space-2); margin-top: var(--space-1); }
    @media print { .c-review__actions { display: none; } }
  `,
  template: `
    <header appPageHeader heading="Records to review">
      <ng-container ngProjectAs="[pageMeta]">
        <span>The next run of the source follows your decision.</span>
      </ng-container>
    </header>
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (records(); as list) {
      @if (failure(); as m) {
        <p appMessage kind="error" role="alert">{{ m }}</p>
      }
      @if (list.length === 0) {
        <p class="muted">No records wait for a decision.</p>
      } @else {
        <div appTableScroll label="Records that wait for a decision">
          <table appTable id="review">
            <caption class="visually-hidden">
              Records that wait for a decision, oldest first
            </caption>
            <thead>
              <tr>
                <th scope="col">Record</th>
                <th scope="col">Why</th>
                <th scope="col">Items found</th>
                <th scope="col">Decision</th>
              </tr>
            </thead>
            <tbody>
              @for (r of list; track r.id) {
                <tr>
                  <th scope="row" class="is-wrap">
                    <span class="c-table__primary">{{ r.name ?? r.key }}</span>
                    <div class="muted">{{ r.source_label }} · {{ r.record_type }} {{ r.key }}</div>
                    <div class="muted">
                      Seen
                      {{ r.last_seen_at | date: 'yyyy-MM-dd HH:mm' : 'UTC' }} UTC
                    </div>
                  </th>
                  <td class="is-wrap">
                    {{ state(r.status) }}
                    @if (r.message) {
                      <div class="muted">{{ r.message }}</div>
                    }
                  </td>
                  <td>
                    @if (r.candidates.length === 0) {
                      —
                    } @else {
                      <ul class="c-review__candidates">
                        @for (c of r.candidates; track c.id) {
                          <li>
                            <label class="check">
                              <input type="radio" [name]="'pick-' + r.id" [value]="c.id" [checked]="picked()[r.id] === c.id" (change)="pick(r.id, c.id)" />
                              <span class="visually-hidden">Link to </span>{{ c.name }}
                            </label>
                            <a [routerLink]="['/cis', c.id]">{{ c.class_label }}</a>
                          </li>
                        }
                      </ul>
                    }
                  </td>
                  <td>
                    @if (r.decision) {
                      <div>{{ decisionText(r) }}</div>
                    }
                    <div class="c-review__actions">
                      @if (r.candidates.length > 0) {
                        <button type="button" [disabled]="busy() || !picked()[r.id]" (click)="decide(r, 'link')">
                          Link<span class="visually-hidden"> {{ r.key }}</span>
                        </button>
                      }
                      <button type="button" [disabled]="busy()" (click)="decide(r, 'create')">
                        New item<span class="visually-hidden"> for {{ r.key }}</span>
                      </button>
                      <button type="button" [disabled]="busy()" (click)="decide(r, 'ignore')">
                        Ignore<span class="visually-hidden"> {{ r.key }}</span>
                      </button>
                    </div>
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        @if (more()) {
          <p class="muted">Only the oldest {{ list.length }} are shown.</p>
        }
      }
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class SyncReview {
  private readonly recon = inject(ReconApi);
  private readonly writer = inject(Author);
  protected readonly records = signal<ReviewRecord[] | null>(null);
  protected readonly more = signal(false);
  protected readonly picked = signal<Record<number, string>>({});
  protected readonly error = signal<string | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly state = reviewStateText;

  constructor() {
    void this.load();
  }

  private async load(): Promise<void> {
    try {
      const page = await this.recon.review({ limit: 100 });
      this.records.set(page.items);
      this.more.set(page.more);
    } catch (e) {
      this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The records to review'));
    }
  }

  protected pick(record: number, item: string): void {
    this.picked.update((p) => ({ ...p, [record]: item }));
  }

  protected decisionText(r: ReviewRecord): string {
    const who = r.decided_by ? ` by ${r.decided_by}` : '';
    const what = {
      link: `Link to ${r.item?.name ?? 'an item'}`,
      create: 'New item',
      ignore: 'Ignore',
    }[r.decision ?? 'ignore'];
    return `${what}${who}`;
  }

  protected async decide(r: ReviewRecord, decision: 'link' | 'create' | 'ignore'): Promise<void> {
    this.failure.set(null);
    this.busy.set(true);
    try {
      const ci_id: ItemRef['id'] | null = decision === 'link' ? (this.picked()[r.id] ?? null) : null;
      const saved = await this.recon.decide(r.id, { decision, ci_id }, { actor: this.writer.name() });
      this.records.update((list) => (list ?? []).map((x) => (x.id === saved.id ? saved : x)));
    } catch (e) {
      this.failure.set(failure(e, 'The decision'));
    } finally {
      this.busy.set(false);
    }
  }
}
