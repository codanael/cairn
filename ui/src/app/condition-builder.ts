import { NgTemplateOutlet } from '@angular/common';
import { Component, DestroyRef, computed, effect, inject, input, output } from '@angular/core';
import { FilterField, LinkCount } from './api';
import { ContactPicker } from './contact-picker';
import { Choice, FilterData, GroupContext, MAX_INNER_GROUPS } from './filter-data';
import { words } from './format';
import { Field, FieldError } from './ui/field';
import {
  FieldNode,
  GroupNode,
  LinkNode,
  LinkOption,
  MAX_LINK_DEPTH,
  Match,
  Node,
  daysOf,
  daysValue,
  needsValue,
  newContact,
  newField,
  newGroup,
  newLink,
  opLabel,
  pickerOps,
  startValue,
} from './search-query';

/**
 * The condition builder of the filter engine (ADR 0052): the conditions of a group, with groups, linked items and
 * contacts inside, as the search screen shows them. The editor of a data quality rule uses it too.
 *
 * The parent owns the tree of nodes (`root`, see `search-query.ts`). The builder changes it in place and says so with
 * `changed`; the parent then gives a new `version`, so that the builder (and the parent's sentence) follow the change.
 * The data comes from the `FilterData` of the page (`providers: [FilterData]` on the page). The id of each control is
 * `<prefix>-<key of the node>-<part>`: the first control of a condition is `<prefix>-<key>-first`, so a page can put the
 * focus on a condition with an error.
 */
@Component({
  selector: 'app-condition-builder',
  imports: [NgTemplateOutlet, ContactPicker, Field, FieldError],
  styles: `
    fieldset { border: none; padding: 0; margin: 0 0 var(--space-3); min-width: 0; }
    legend { font-weight: 600; color: var(--text-strong); padding: 0; margin-bottom: var(--space-1); }
    .nested { border-left: var(--stroke-2) solid var(--border); padding-left: var(--space-3); }
    .line { display: flex; flex-wrap: wrap; gap: var(--space-3); align-items: flex-end; }
    .line .field label, .line .field .label, .line .field legend { font-weight: 600; font-size: 13px; color: var(--text-strong); }
    .line input, .line select, .line textarea { min-width: 10rem; }
    .line .c-choices { display: flex; flex-wrap: wrap; gap: var(--space-1) var(--space-4); margin: 0; }
    .line label.c-check { align-self: center; font-weight: 400; }
    .line label.c-check input { min-width: 0; }
    .picker { max-width: 25rem; }
    .add { display: flex; flex-wrap: wrap; gap: var(--space-2); margin-top: var(--space-2); }
  `,
  template: `
    <ng-container *ngTemplateOutlet="groupBody; context: { $implicit: root(), place: '' }" />

    <!-- The conditions of a group (the top one, a group, or the item at the other end of a link). -->
    <ng-template #groupBody let-group let-place="place" let-own="own">
      @let ctx = context(group.key);
      @if (own || group.items.length > 1 || group.match !== 'all') {
        <div class="line">
          <div appField>
            <label [for]="prefix() + '-' + group.key + '-match'">Match</label>
            <select [id]="prefix() + '-' + group.key + '-match'" #match (change)="onMatch(group, match.value)">
              <option value="all" [selected]="group.match === 'all'">All of these conditions</option>
              <option value="any" [selected]="group.match === 'any'">Any of these conditions</option>
              <option value="none" [selected]="group.match === 'none'">None of these conditions</option>
            </select>
          </div>
        </div>
      }
      @for (node of group.items; track node.key; let i = $index) {
        @let label = (place === '' ? '' : place + '.') + (i + 1);
        @switch (node.kind) {
          @case ('field') {
            <fieldset>
              <legend>Condition {{ label }}</legend>
              <ng-container *ngTemplateOutlet="fieldLine; context: { $implicit: node, group: group, ctx: ctx }" />
            </fieldset>
          }
          @case ('contact') {
            <fieldset>
              <legend>Contact {{ label }}</legend>
              <div class="line">
                <div appField>
                  <label [for]="prefix() + '-' + node.key + '-first'">Role</label>
                  <select [id]="prefix() + '-' + node.key + '-first'" #role (change)="onRole(node, role.value)" [attr.aria-invalid]="nodeError(node.key) ? true : null" [attr.aria-describedby]="prefix() + '-' + node.key + '-err'">
                    <option value="" [selected]="!node.role">Choose a role</option>
                    @for (r of roles(); track r.code) {
                      <option [value]="r.code" [selected]="r.code === node.role">{{ r.label }}</option>
                    }
                    @if (node.role && !knownRole(node.role)) {
                      <option [value]="node.role" selected>{{ words(node.role) }}</option>
                    }
                  </select>
                </div>
                <div appField>
                  <span class="label">Person or team: {{ node.party ? partyName(node.party) : 'anyone' }}</span>
                  @if (node.party) {
                    <button type="button" (click)="onParty(node, null)">Any person or team</button>
                  }
                </div>
                @if (node.party) {
                  <label class="check c-check">
                    <input type="checkbox" #members [checked]="node.members" (change)="onMembers(node, members.checked)" />
                    Also the members of the team
                  </label>
                }
                <button type="button" (click)="remove(group, node)">Remove</button>
              </div>
              <div class="picker">
                <app-contact-picker [label]="'Choose a person or a team'" [prefix]="prefix() + '-' + node.key + '-party'" [value]="node.party" (valueChange)="onParty(node, $event)" />
              </div>
              <ng-container *ngTemplateOutlet="errorLine; context: { $implicit: node }" />
            </fieldset>
          }
          @case ('group') {
            <fieldset class="nested">
              <legend>Group {{ label }}</legend>
              <ng-container *ngTemplateOutlet="groupBody; context: { $implicit: node, place: label, own: true }" />
              <p class="add"><button type="button" (click)="remove(group, node)">Remove the group</button></p>
            </fieldset>
          }
          @case ('link') {
            <fieldset class="nested">
              <legend>Linked item {{ label }}</legend>
              <div class="line">
                <div appField>
                  <label [for]="prefix() + '-' + node.key + '-first'">Link</label>
                  <select [id]="prefix() + '-' + node.key + '-first'" #rel (change)="onLink(node, rel.value)" [attr.aria-invalid]="nodeError(node.key) ? true : null" [attr.aria-describedby]="prefix() + '-' + node.key + '-err'">
                    <option value="" [selected]="!node.rel">Choose a link</option>
                    @for (o of ctx.options; track linkId(o)) {
                      <option [value]="linkId(o)" [selected]="linkId(o) === linkId(node)">{{ linkLabel(o) }}</option>
                    }
                    @if (node.rel && !knownLink(ctx, node)) {
                      <option [value]="linkId(node)" selected>{{ words(node.rel) }}</option>
                    }
                  </select>
                </div>
                <div appField>
                  <label [for]="prefix() + '-' + node.key + '-count'">How many</label>
                  <select [id]="prefix() + '-' + node.key + '-count'" #count (change)="onCountOp(node, count.value)">
                    @for (c of countChoices; track c.code) {
                      <option [value]="c.code" [selected]="c.code === countOp(node.count)">{{ c.label }}</option>
                    }
                  </select>
                </div>
                @if (node.count && countOp(node.count) !== 'none') {
                  <div appField>
                    <label [for]="prefix() + '-' + node.key + '-number'">Number of links</label>
                    <input [id]="prefix() + '-' + node.key + '-number'" type="number" min="0" step="1" #n [value]="node.count.value" (input)="onCountValue(node, n.value)" />
                  </div>
                }
                <button type="button" (click)="remove(group, node)">Remove</button>
              </div>
              <ng-container *ngTemplateOutlet="errorLine; context: { $implicit: node }" />
              <p class="muted">Conditions on the linked item:</p>
              <ng-container *ngTemplateOutlet="groupBody; context: { $implicit: node.inner, place: label }" />
            </fieldset>
          }
        }
      }
      <p class="add">
        <button type="button" [id]="prefix() + '-' + group.key + '-add'" (click)="addField(group)">Add a condition</button>
        @if (ctx.groups < maxInnerGroups) {
          <button type="button" (click)="add(group, newGroup('any', [newField()]))">Add a group</button>
        }
        @if (ctx.links < maxLinks) {
          <button type="button" (click)="add(group, newLink())">Add a linked item</button>
        }
        <button type="button" (click)="add(group, newContact())">Add a contact</button>
      </p>
    </ng-template>

    <!-- One field test: field, test and value; the value control fits the kind of the field. -->
    <ng-template #fieldLine let-node let-group="group" let-ctx="ctx">
      @let f = fieldOf(node);
      @let id = prefix() + '-' + node.key;
      <div class="line">
        <div appField>
          <label [for]="id + '-first'">Field</label>
          <select [id]="id + '-first'" #field (change)="onField(node, field.value)" [attr.aria-invalid]="nodeError(node.key) && !node.field ? true : null" [attr.aria-describedby]="id + '-err'">
            <option value="" [selected]="!node.field">Choose a field</option>
            @for (x of fields(ctx.fieldClass); track x.field) {
              <option [value]="x.field" [selected]="x.field === node.field">{{ x.label }}</option>
            }
            @if (node.field && !f) {
              <option [value]="node.field" selected>{{ node.field }}</option>
            }
          </select>
        </div>
        @if (node.field) {
          <div appField>
            <label [for]="id + '-op'">Test</label>
            <select [id]="id + '-op'" #op (change)="onOp(node, op.value)">
              @if (!node.op) {
                <option value="" selected>Choose a test</option>
              }
              @for (o of ops(f, node); track o) {
                <option [value]="o" [selected]="o === node.op">{{ opLabel(o, f?.kind ?? '') }}</option>
              }
            </select>
          </div>
        }
        @if (node.op && needsValue(node.op)) {
          @let choices = choicesOf(f);
          @let type = inputType(f);
          @let invalid = nodeError(node.key) ? true : null;
          @switch (valueShape(node.op)) {
            @case ('days') {
              <div appField>
                <label [for]="id + '-value'">Days</label>
                <input [id]="id + '-value'" type="number" min="0" step="1" #d [value]="daysOf(node.value)" (input)="setValue(node, daysValue(d.value))" [attr.aria-invalid]="invalid" [attr.aria-describedby]="id + '-err'" />
              </div>
            }
            @case ('pair') {
              <div appField>
                <label [for]="id + '-value'">From</label>
                <input [id]="id + '-value'" [type]="type" #a [value]="str(pair(node)[0])" (input)="setPair(node, 0, convert(f, a.value))" [attr.aria-invalid]="invalid" [attr.aria-describedby]="id + '-err'" />
              </div>
              <div appField>
                <label [for]="id + '-value2'">To</label>
                <input [id]="id + '-value2'" [type]="type" #b [value]="str(pair(node)[1])" (input)="setPair(node, 1, convert(f, b.value))" [attr.aria-invalid]="invalid" [attr.aria-describedby]="id + '-err'" />
              </div>
            }
            @case ('list') {
              @if (choices) {
                <fieldset class="choices c-choices">
                  <legend>Values</legend>
                  @for (c of choices; track c.code) {
                    <label class="check c-check">
                      <input type="checkbox" #pick [checked]="picked(node, c.code)" (change)="onPick(node, c.code, pick.checked)" />
                      {{ c.label }}
                    </label>
                  }
                </fieldset>
              } @else {
                <div appField>
                  <label [for]="id + '-value'">Values, one per line</label>
                  <textarea [id]="id + '-value'" rows="3" #lines [value]="linesOf(node.value)" (input)="setValue(node, valuesOf(f, lines.value))" [attr.aria-invalid]="invalid" [attr.aria-describedby]="id + '-err'"></textarea>
                </div>
              }
            }
            @default {
              <div appField>
                <label [for]="id + '-value'">Value</label>
                @if (f?.kind === 'bool') {
                  <select [id]="id + '-value'" #yes (change)="setValue(node, yes.value === 'true')">
                    <option value="true" [selected]="node.value !== false">Yes</option>
                    <option value="false" [selected]="node.value === false">No</option>
                  </select>
                } @else if (choices) {
                  <select [id]="id + '-value'" #one (change)="setValue(node, one.value || null)" [attr.aria-invalid]="invalid" [attr.aria-describedby]="id + '-err'">
                    <option value="" [selected]="!node.value">Choose a value</option>
                    @for (c of choices; track c.code) {
                      <option [value]="c.code" [selected]="c.code === node.value">{{ c.label }}</option>
                    }
                  </select>
                } @else {
                  <input [id]="id + '-value'" [type]="type" #v [value]="str(node.value)" (input)="setValue(node, convert(f, v.value))" [attr.aria-invalid]="invalid" [attr.aria-describedby]="id + '-err'" />
                }
              </div>
              @if (node.field === 'organization') {
                <label class="check c-check">
                  <input type="checkbox" #sub [checked]="node.subtree" (change)="onSubtree(node, sub.checked)" />
                  Also the organizations below it
                </label>
              }
            }
          }
        }
        <button type="button" (click)="remove(group, node)">Remove</button>
      </div>
      <ng-container *ngTemplateOutlet="errorLine; context: { $implicit: node }" />
    </ng-template>

    <ng-template #errorLine let-node>
      @if (nodeError(node.key); as e) {
        <p appFieldError [id]="prefix() + '-' + node.key + '-err'">{{ e }}</p>
      }
    </ng-template>

  `,
})
export class ConditionBuilder {
  protected readonly data = inject(FilterData);

  /** The top group of the conditions. Changed in place. */
  readonly root = input.required<GroupNode>();
  /** The class of the items the conditions are about ('' for every class). */
  readonly cls = input('');
  /** Raised by the parent after each change of the tree, so the builder reads it again. */
  readonly version = input(0);
  /** What is wrong with each condition, by the key of its node. */
  readonly errors = input<ReadonlyMap<number, string>>(new Map());
  /** The start of the ids of the controls. */
  readonly prefix = input('s');
  /** The tree changed. */
  readonly changed = output<void>();
  /** A node was removed: its error, if any, can go. */
  readonly removed = output<number>();

  protected readonly words = words;
  protected readonly opLabel = opLabel;
  protected readonly needsValue = needsValue;
  protected readonly daysOf = daysOf;
  protected readonly daysValue = daysValue;
  protected readonly newGroup = newGroup;
  protected readonly newField = newField;
  protected readonly newLink = newLink;
  protected readonly newContact = newContact;
  protected readonly maxLinks = MAX_LINK_DEPTH;
  protected readonly maxInnerGroups = MAX_INNER_GROUPS;
  protected readonly countChoices: Choice[] = [
    { code: 'some', label: 'At least one' },
    { code: 'none', label: 'None' },
    { code: 'ge', label: 'At least' },
    { code: 'le', label: 'At most' },
    { code: 'eq', label: 'Exactly' },
    { code: 'gt', label: 'More than' },
    { code: 'lt', label: 'Fewer than' },
    { code: 'ne', label: 'Not exactly' },
  ];
  private focusTimer: ReturnType<typeof setTimeout> | undefined;

  /** The context of every group, by the key of the group. */
  private readonly contexts = computed(() => {
    this.version();
    return this.data.contexts(this.root(), this.cls());
  });

  /** The class whose fields each field test uses, by the key of the test. */
  private readonly fieldClassOf = computed(() => {
    this.version();
    return this.data.fieldClasses(this.root(), this.contexts());
  });

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.focusTimer));
    // The fields of every class a group uses, and the names of the people and teams the conditions name.
    effect(() => {
      for (const ctx of this.contexts().values()) {
        this.data.loadFields(ctx.fieldClass);
      }
    });
    effect(() => {
      this.version();
      this.data.loadParties(this.root());
    });
  }

  private change(): void {
    this.changed.emit();
  }

  protected context(key: number): GroupContext {
    return this.data.context(this.contexts(), key, this.cls());
  }

  // --- Data for the controls -----------------------------------------------------------------------------------------

  protected roles() {
    return this.data.roles();
  }

  protected fields(classCode: string): FilterField[] {
    return this.data.fields(classCode);
  }

  protected fieldOf(node: FieldNode): FilterField | undefined {
    return this.data.fields(this.fieldClassOf().get(node.key) ?? '').find((f) => f.field === node.field);
  }

  protected partyName(id: string): string {
    return this.data.partyName(id);
  }

  protected knownRole(code: string): boolean {
    return this.data.knownRole(code);
  }

  protected ops(field: FilterField | undefined, node: FieldNode): string[] {
    const ops = field ? pickerOps(field) : [];
    return node.op && !ops.includes(node.op) ? [...ops, node.op] : ops;
  }

  protected choicesOf(field: FilterField | undefined): Choice[] | null {
    return this.data.choicesOf(field);
  }

  protected inputType(field: FilterField | undefined): string {
    switch (field?.kind) {
      case 'number':
        return 'number';
      case 'date':
      case 'timestamp':
        return 'date';
      default:
        return 'text';
    }
  }

  protected valueShape(op: string): 'days' | 'pair' | 'list' | 'one' {
    return op === 'older_than' || op === 'within_next' ? 'days' : op === 'between' ? 'pair' : op === 'in' ? 'list' : 'one';
  }

  protected convert(field: FilterField | undefined, text: string): unknown {
    if (field?.kind === 'number') {
      return text.trim() === '' ? null : Number(text);
    }
    return text;
  }

  protected str(value: unknown): string {
    return value === null || value === undefined ? '' : String(value);
  }

  protected pair(node: FieldNode): unknown[] {
    return Array.isArray(node.value) && node.value.length === 2 ? node.value : [null, null];
  }

  protected linesOf(value: unknown): string {
    return Array.isArray(value) ? value.map((v) => this.str(v)).join('\n') : '';
  }

  protected valuesOf(field: FilterField | undefined, text: string): unknown[] {
    return text
      .split('\n')
      .map((l) => l.trim())
      .filter((l) => l !== '')
      .map((l) => this.convert(field, l));
  }

  protected picked(node: FieldNode, code: string): boolean {
    return Array.isArray(node.value) && node.value.includes(code);
  }

  protected linkId(o: { rel: string; direction: 'in' | 'out' | null }): string {
    return `${o.rel}/${o.direction ?? ''}`;
  }

  protected linkLabel(o: LinkOption): string {
    return `${o.label} (${o.others.map((c) => this.data.classLabel(c)).join(', ')})`;
  }

  protected knownLink(ctx: GroupContext, node: LinkNode): boolean {
    return ctx.options.some((o) => this.linkId(o) === this.linkId(node));
  }

  protected countOp(count: LinkCount | null): string {
    if (!count) {
      return 'some';
    }
    return count.op === 'eq' && count.value === 0 ? 'none' : count.op;
  }

  protected nodeError(key: number): string | null {
    return this.errors().get(key) ?? null;
  }

  // --- Changes ---------------------------------------------------------------------------------------------------------

  protected onMatch(group: GroupNode, value: string): void {
    group.match = (['all', 'any', 'none'].includes(value) ? value : 'all') as Match;
    this.change();
  }

  protected addField(group: GroupNode): void {
    this.add(group, newField());
  }

  protected add(group: GroupNode, node: Node): void {
    group.items.push(node);
    this.change();
    const first = node.kind === 'group' ? node.items[0] : node;
    this.focus(`${this.prefix()}-${first.key}-first`);
  }

  protected remove(group: GroupNode, node: Node): void {
    group.items = group.items.filter((n) => n !== node);
    this.removed.emit(node.key);
    this.change();
    this.focus(`${this.prefix()}-${group.key}-add`);
  }

  /** Focus a control once the page shows the change (the change detection runs first: it was scheduled before). */
  private focus(id: string): void {
    clearTimeout(this.focusTimer);
    this.focusTimer = setTimeout(() => document.getElementById(id)?.focus());
  }

  protected onField(node: FieldNode, value: string): void {
    node.field = value;
    const field = this.data.fields(this.fieldClassOf().get(node.key) ?? '').find((f) => f.field === value);
    node.op = field ? (pickerOps(field)[0] ?? '') : '';
    node.value = startValue(field, node.op);
    node.subtree = false;
    this.change();
  }

  protected onOp(node: FieldNode, op: string): void {
    const before = this.valueShape(node.op);
    node.op = op;
    if (this.valueShape(op) !== before || !needsValue(op)) {
      node.value = startValue(this.fieldOf(node), op);
    }
    this.change();
  }

  protected setValue(node: FieldNode, value: unknown): void {
    node.value = value;
    this.change();
  }

  protected setPair(node: FieldNode, i: number, value: unknown): void {
    const pair = [...this.pair(node)];
    pair[i] = value;
    node.value = pair;
    this.change();
  }

  protected onPick(node: FieldNode, code: string, checked: boolean): void {
    const list = Array.isArray(node.value) ? node.value.filter((v) => v !== code) : [];
    node.value = checked ? [...list, code] : list;
    this.change();
  }

  protected onSubtree(node: FieldNode, checked: boolean): void {
    node.subtree = checked;
    this.change();
  }

  protected onRole(node: Node, value: string): void {
    if (node.kind === 'contact') {
      node.role = value;
      this.change();
    }
  }

  protected onParty(node: Node, id: string | null): void {
    if (node.kind === 'contact') {
      node.party = id;
      if (!id) {
        node.members = false;
      }
      this.change();
    }
  }

  protected onMembers(node: Node, checked: boolean): void {
    if (node.kind === 'contact') {
      node.members = checked;
      this.change();
    }
  }

  protected onLink(node: LinkNode, value: string): void {
    const [rel, direction] = value.split('/');
    node.rel = rel ?? '';
    node.direction = direction === 'in' || direction === 'out' ? direction : null;
    this.change();
  }

  protected onCountOp(node: LinkNode, op: string): void {
    if (op === 'some') {
      node.count = null;
    } else if (op === 'none') {
      node.count = { op: 'eq', value: 0 };
    } else {
      node.count = { op: op as LinkCount['op'], value: node.count && node.count.value > 0 ? node.count.value : 1 };
    }
    this.change();
  }

  protected onCountValue(node: LinkNode, text: string): void {
    if (node.count) {
      node.count = { op: node.count.op, value: text.trim() === '' ? Number.NaN : Number(text) };
      this.change();
    }
  }
}
