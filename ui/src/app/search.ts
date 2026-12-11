import { NgTemplateOutlet } from '@angular/common';
import { Component, DestroyRef, computed, effect, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { CiClass, ContactRole, FilterField, LinkCount, Metamodel, SearchPage, SearchQuery } from './api';
import { ApiError, ApiService } from './api.service';
import { PartyApi } from './party-api';
import { ContactPicker } from './contact-picker';
import { classOptions, eolStatusText, errorText, modelText, words } from './format';
import { OrganizationChoice, organizationChoices } from './party';
import { SaveSearch } from './save-search';
import { ExportOptions, SearchApi, saveFile } from './search-api';
import {
  DEFAULT_COLUMNS,
  DEFAULT_SORT,
  FieldNode,
  GroupNode,
  LinkNode,
  LinkOption,
  MAX_ADDRESS_LENGTH,
  MAX_LINK_DEPTH,
  Match,
  Names,
  Node,
  Places,
  QUERY_PARAM,
  SearchState,
  commonClass,
  daysOf,
  daysValue,
  emptyState,
  fromAddress,
  fromQuery,
  linkOptions,
  missing,
  needsValue,
  newContact,
  newField,
  newGroup,
  newLink,
  nextSort,
  opLabel,
  pickerOps,
  placeError,
  sentence,
  startValue,
  toAddress,
  toQuery,
} from './search-query';

const PAGE_SIZE = 50;
/** The engine pages up to an offset of 10,000. */
const MAX_OFFSET = 10_000;
/** Groups inside groups: the engine takes 5 levels, the top group and the links count too. */
const MAX_INNER_GROUPS = 3;

/** What a group of conditions knows: the class of its fields, the classes of its items and how they can be linked. */
interface GroupContext {
  fieldClass: string;
  options: LinkOption[];
  links: number;
  groups: number;
}

interface Choice {
  code: string;
  label: string;
}

@Component({
  selector: 'app-search',
  imports: [NgTemplateOutlet, RouterLink, ContactPicker, SaveSearch],
  styles: `
    fieldset { border: none; padding: 0; margin: 0 0 0.75rem; min-width: 0; }
    legend { font-weight: 600; padding: 0; margin-bottom: 0.25rem; }
    .nested { border-left: 2px solid var(--line); padding-left: 0.75rem; }
    .line { display: flex; flex-wrap: wrap; gap: 0.75rem; align-items: flex-end; }
    .line .field { display: flex; flex-direction: column; gap: 0.25rem; }
    .line .field label, .line .field legend { font-weight: 600; font-size: 0.9rem; }
    .line input, .line select, .line textarea { min-width: 10rem; }
    .line .choices { flex-direction: row; flex-wrap: wrap; gap: 0.25rem 1rem; margin: 0; }
    .line label.check { display: flex; gap: 0.4rem; align-items: center; font-weight: 400; }
    .line label.check input { min-width: 0; }
    .picker { max-width: 25rem; }
    .add { display: flex; flex-wrap: wrap; gap: 0.5rem; margin-top: 0.5rem; }
    .sentence { margin: 0.75rem 0; }
    th button.link { font: inherit; font-weight: 600; padding: 0; }
    .columns ol { margin: 0.25rem 0 0.5rem; padding-left: 1.5rem; }
    .columns li { display: flex; gap: 0.5rem; align-items: center; margin: 0.2rem 0; }
    .export { margin: 0.5rem 0; }
    .export form { margin-top: 0.5rem; }
  `,
  template: `
    <h1>Search</h1>
    <form role="search" aria-label="Search configuration items" (submit)="$event.preventDefault(); submit()">
      <div class="filters">
        <div class="field">
          <label for="s-class">Class</label>
          <select id="s-class" #cls (change)="onClass(cls.value)" [attr.aria-invalid]="topError('class') ? true : null" aria-describedby="s-class-err">
            <option value="" [selected]="!form().cls">All classes</option>
            @for (c of classChoices(); track c.code) {
              <option [value]="c.code" [selected]="c.code === form().cls" [style.padding-left.em]="c.depth * 1.5">{{ c.label }}</option>
            }
          </select>
          @if (topError('class'); as e) {
            <p class="field-error" id="s-class-err">{{ e }}</p>
          }
        </div>
        <div class="field">
          <label for="s-text">Find in names, attributes and identifiers</label>
          <input id="s-text" type="search" maxlength="200" #find [value]="form().text" (input)="onText(find.value)" [attr.aria-invalid]="topError('text') ? true : null" aria-describedby="s-text-err" />
          @if (topError('text'); as e) {
            <p class="field-error" id="s-text-err">{{ e }}</p>
          }
        </div>
        <label class="check">
          <input type="checkbox" #obsolete [checked]="form().includeObsolete" (change)="onObsolete(obsolete.checked)" />
          Include retired and disposed items
        </label>
      </div>

      <fieldset>
        <legend>Conditions</legend>
        <ng-container *ngTemplateOutlet="groupBody; context: { $implicit: form().root, place: '' }" />
      </fieldset>

      <p class="sentence" aria-live="polite" id="s-sentence">{{ readBack() }}</p>
      @if (formError(); as e) {
        <p class="message error" role="alert">{{ e }}</p>
      }
      <p class="actions">
        <button type="submit" class="primary">Search</button>
        <button type="button" (click)="startAgain()">Start again</button>
      </p>
    </form>

    <!-- The conditions of a group (the top one, a group, or the item at the other end of a link). -->
    <ng-template #groupBody let-group let-place="place" let-own="own">
      @let ctx = context(group.key);
      @if (own || group.items.length > 1 || group.match !== 'all') {
        <div class="line">
          <div class="field">
            <label [for]="'s-' + group.key + '-match'">Match</label>
            <select [id]="'s-' + group.key + '-match'" #match (change)="onMatch(group, match.value)">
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
                <div class="field">
                  <label [for]="'s-' + node.key + '-first'">Role</label>
                  <select [id]="'s-' + node.key + '-first'" #role (change)="onRole(node, role.value)" [attr.aria-invalid]="nodeError(node.key) ? true : null" [attr.aria-describedby]="'s-' + node.key + '-err'">
                    <option value="" [selected]="!node.role">Choose a role</option>
                    @for (r of roles(); track r.code) {
                      <option [value]="r.code" [selected]="r.code === node.role">{{ r.label }}</option>
                    }
                    @if (node.role && !knownRole(node.role)) {
                      <option [value]="node.role" selected>{{ words(node.role) }}</option>
                    }
                  </select>
                </div>
                <div class="field">
                  <span class="label">Person or team: {{ node.party ? partyName(node.party) : 'anyone' }}</span>
                  @if (node.party) {
                    <button type="button" (click)="onParty(node, null)">Any person or team</button>
                  }
                </div>
                @if (node.party) {
                  <label class="check">
                    <input type="checkbox" #members [checked]="node.members" (change)="onMembers(node, members.checked)" />
                    Also the members of the team
                  </label>
                }
                <button type="button" (click)="remove(group, node)">Remove</button>
              </div>
              <div class="picker">
                <app-contact-picker [label]="'Choose a person or a team'" [prefix]="'s-' + node.key + '-party'" [value]="node.party" (valueChange)="onParty(node, $event)" />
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
                <div class="field">
                  <label [for]="'s-' + node.key + '-first'">Link</label>
                  <select [id]="'s-' + node.key + '-first'" #rel (change)="onLink(node, rel.value)" [attr.aria-invalid]="nodeError(node.key) ? true : null" [attr.aria-describedby]="'s-' + node.key + '-err'">
                    <option value="" [selected]="!node.rel">Choose a link</option>
                    @for (o of ctx.options; track linkId(o)) {
                      <option [value]="linkId(o)" [selected]="linkId(o) === linkId(node)">{{ linkLabel(o) }}</option>
                    }
                    @if (node.rel && !knownLink(ctx, node)) {
                      <option [value]="linkId(node)" selected>{{ words(node.rel) }}</option>
                    }
                  </select>
                </div>
                <div class="field">
                  <label [for]="'s-' + node.key + '-count'">How many</label>
                  <select [id]="'s-' + node.key + '-count'" #count (change)="onCountOp(node, count.value)">
                    @for (c of countChoices; track c.code) {
                      <option [value]="c.code" [selected]="c.code === countOp(node.count)">{{ c.label }}</option>
                    }
                  </select>
                </div>
                @if (node.count && countOp(node.count) !== 'none') {
                  <div class="field">
                    <label [for]="'s-' + node.key + '-number'">Number of links</label>
                    <input [id]="'s-' + node.key + '-number'" type="number" min="0" step="1" #n [value]="node.count.value" (input)="onCountValue(node, n.value)" />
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
        <button type="button" [id]="'s-' + group.key + '-add'" (click)="addField(group)">Add a condition</button>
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
      @let id = 's-' + node.key;
      <div class="line">
        <div class="field">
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
          <div class="field">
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
              <div class="field">
                <label [for]="id + '-value'">Days</label>
                <input [id]="id + '-value'" type="number" min="0" step="1" #d [value]="daysOf(node.value)" (input)="setValue(node, daysValue(d.value))" [attr.aria-invalid]="invalid" [attr.aria-describedby]="id + '-err'" />
              </div>
            }
            @case ('pair') {
              <div class="field">
                <label [for]="id + '-value'">From</label>
                <input [id]="id + '-value'" [type]="type" #a [value]="str(pair(node)[0])" (input)="setPair(node, 0, convert(f, a.value))" [attr.aria-invalid]="invalid" [attr.aria-describedby]="id + '-err'" />
              </div>
              <div class="field">
                <label [for]="id + '-value2'">To</label>
                <input [id]="id + '-value2'" [type]="type" #b [value]="str(pair(node)[1])" (input)="setPair(node, 1, convert(f, b.value))" [attr.aria-invalid]="invalid" [attr.aria-describedby]="id + '-err'" />
              </div>
            }
            @case ('list') {
              @if (choices) {
                <fieldset class="choices field">
                  <legend>Values</legend>
                  @for (c of choices; track c.code) {
                    <label class="check">
                      <input type="checkbox" #pick [checked]="picked(node, c.code)" (change)="onPick(node, c.code, pick.checked)" />
                      {{ c.label }}
                    </label>
                  }
                </fieldset>
              } @else {
                <div class="field">
                  <label [for]="id + '-value'">Values, one per line</label>
                  <textarea [id]="id + '-value'" rows="3" #lines [value]="linesOf(node.value)" (input)="setValue(node, valuesOf(f, lines.value))" [attr.aria-invalid]="invalid" [attr.aria-describedby]="id + '-err'"></textarea>
                </div>
              }
            }
            @default {
              <div class="field">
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
                <label class="check">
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
        <p class="field-error" [id]="'s-' + node.key + '-err'">{{ e }}</p>
      }
    </ng-template>

    <section aria-labelledby="s-results">
      <h2 id="s-results">Results</h2>
      <div class="columns">
        <button type="button" (click)="showColumns.set(!showColumns())" [attr.aria-expanded]="showColumns()" aria-controls="s-columns">Choose columns</button>
        @if (showColumns()) {
          <div id="s-columns">
            <ol aria-label="Columns">
              @for (c of shownColumns(); track c; let i = $index, last = $last) {
                <li>
                  <span>{{ columnLabel(c) }}</span>
                  <button type="button" class="link" [disabled]="i === 0" (click)="moveColumn(i, -1)" [attr.aria-label]="'Move ' + columnLabel(c) + ' up'">Move up</button>
                  <button type="button" class="link" [disabled]="last" (click)="moveColumn(i, 1)" [attr.aria-label]="'Move ' + columnLabel(c) + ' down'">Move down</button>
                  <button type="button" class="link" [disabled]="shownColumns().length === 1" (click)="removeColumn(i)" [attr.aria-label]="'Remove the column ' + columnLabel(c)">Remove</button>
                </li>
              }
            </ol>
            <div class="line">
              <div class="field">
                <label for="s-add-column">Add a column</label>
                <select id="s-add-column" #more>
                  @for (x of columnChoices(); track x.field) {
                    <option [value]="x.field">{{ x.label }}</option>
                  }
                </select>
              </div>
              <button type="button" (click)="addColumn(more.value)">Add</button>
            </div>
          </div>
        }
        @if (topError('columns') || topError('sort'); as e) {
          <p class="field-error">{{ e }}</p>
        }
      </div>
      <div class="export">
        <button type="button" (click)="showExport.set(!showExport())" [attr.aria-expanded]="showExport()" aria-controls="s-export">Export</button>
        @if (showExport()) {
          <form id="s-export" aria-label="Export the items" (submit)="$event.preventDefault(); download()">
            <p class="muted">The file holds the items of the search you ran, up to 100,000, with its columns and order.</p>
            <div class="line">
              <fieldset class="field">
                <legend>Format</legend>
                <div class="choices">
                  @for (f of formats; track f.code) {
                    <label class="check"><input type="radio" name="s-format" [value]="f.code" [checked]="exportFormat() === f.code" (change)="exportFormat.set(f.code)" />{{ f.label }}</label>
                  }
                </div>
              </fieldset>
              @if (exportFormat() === 'csv') {
                <fieldset class="field">
                  <legend>Separator</legend>
                  <div class="choices">
                    @for (x of separators; track x.code) {
                      <label class="check"><input type="radio" name="s-separator" [value]="x.code" [checked]="exportSeparator() === x.code" (change)="exportSeparator.set(x.code)" />{{ x.label }}</label>
                    }
                  </div>
                </fieldset>
              }
              <fieldset class="field">
                <legend>Column names</legend>
                <div class="choices">
                  @for (h of headerChoices; track h.code) {
                    <label class="check"><input type="radio" name="s-headers" [value]="h.code" [checked]="exportHeaders() === h.code" (change)="exportHeaders.set(h.code)" />{{ h.label }}</label>
                  }
                </div>
              </fieldset>
              <button type="submit" [disabled]="exporting()">{{ exporting() ? 'Preparing the file…' : 'Download' }}</button>
            </div>
            @if (exportError(); as e) {
              <p class="message error" role="alert">{{ e }}</p>
            } @else if (exported(); as name) {
              <p class="message" role="status">Downloaded {{ name }}.</p>
            }
          </form>
        }
      </div>
      <app-save-search [query]="applied()" />
      @if (tooLong()) {
        <p class="message" role="status">This search is too long to keep in the address of the page. Save this search to share it.</p>
      }
      @if (error(); as message) {
        <p class="message error" role="alert">{{ message }}</p>
      } @else if (page(); as p) {
        <p class="count" aria-live="polite">
          @if (p.total === 0) {
            No items match.
          } @else {
            Showing {{ p.offset + 1 }}–{{ p.offset + p.items.length }} of {{ p.total }}
          }
        </p>
        @if (p.items.length > 0) {
          <table>
            <caption class="visually-hidden">
              Items that match
            </caption>
            <thead>
              <tr>
                @for (c of p.columns; track c) {
                  <th scope="col" [attr.aria-sort]="ariaSort(c)">
                    @if (sortable(c)) {
                      <button type="button" class="link" (click)="sortBy(c)">{{ columnLabel(c) }}</button>
                    } @else {
                      {{ columnLabel(c) }}
                    }
                  </th>
                }
              </tr>
            </thead>
            <tbody>
              @for (item of p.items; track item.id) {
                <tr>
                  @for (c of p.columns; track c; let first = $first) {
                    @if (first) {
                      <th scope="row">
                        <a [routerLink]="['/cis', item.id]">{{ cell(c, item.cells[c]) || 'Open the item' }}</a>
                      </th>
                    } @else {
                      <td [class.eol-ended]="c === 'eol_status' && item.cells[c] === 'ended'">{{ cell(c, item.cells[c]) || '—' }}</td>
                    }
                  }
                </tr>
              }
            </tbody>
          </table>
        }
        <nav class="paging" aria-label="Pages">
          @if (p.offset > 0) {
            <a [routerLink]="[]" [queryParams]="{ offset: previous(p) }" queryParamsHandling="merge" rel="prev">Previous</a>
          } @else {
            <span class="disabled">Previous</span>
          }
          @if (p.offset + p.items.length < p.total && p.offset + p.limit <= maxOffset) {
            <a [routerLink]="[]" [queryParams]="{ offset: p.offset + p.limit }" queryParamsHandling="merge" rel="next">Next</a>
          } @else {
            <span class="disabled">Next</span>
          }
        </nav>
        @if (p.offset + p.items.length < p.total && p.offset + p.limit > maxOffset) {
          <p class="muted">Add a condition to see the other items.</p>
        }
      } @else {
        <p class="message" role="status">Loading…</p>
      }
    </section>
  `,
})
export class Search {
  private readonly api = inject(ApiService);
  private readonly party = inject(PartyApi);
  private readonly searchApi = inject(SearchApi);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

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
  protected readonly maxOffset = MAX_OFFSET;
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

  /** The form. Mutated in place by the handlers; `rev` tells the computed values and the template that it changed. */
  private state: SearchState = emptyState();
  private readonly rev = signal(0);

  private readonly classes = signal<CiClass[]>([]);
  private readonly metamodel = signal<Metamodel | null>(null);
  private readonly fieldLists = signal<Record<string, FilterField[]>>({});
  private readonly asked = new Set<string>();
  protected readonly roles = signal<ContactRole[]>([]);
  private readonly orgs = signal<OrganizationChoice[]>([]);
  private readonly parties = signal<Record<string, string>>({});
  private readonly partiesAsked = new Set<string>();

  /** The query of the address, as last searched. */
  protected readonly applied = signal<SearchQuery>({ v: 1 });
  protected readonly page = signal<SearchPage | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly tooLong = signal(false);
  protected readonly formError = signal<string | null>(null);
  private readonly nodeErrors = signal<Map<number, string>>(new Map());
  private readonly topErrors = signal<Record<string, string>>({});
  protected readonly showColumns = signal(false);
  protected readonly showExport = signal(false);
  protected readonly formats: { code: ExportFormat; label: string }[] = [
    { code: 'csv', label: 'CSV' },
    { code: 'xlsx', label: 'Excel' },
  ];
  protected readonly separators: { code: ExportSeparator; label: string }[] = [
    { code: 'comma', label: 'Comma' },
    { code: 'semicolon', label: 'Semicolon (Excel in French)' },
  ];
  protected readonly headerChoices: { code: ExportHeaders; label: string }[] = [
    { code: 'codes', label: 'Codes, to import the file again' },
    { code: 'labels', label: 'Labels' },
  ];
  protected readonly exportFormat = signal<ExportFormat>('csv');
  protected readonly exportSeparator = signal<ExportSeparator>('comma');
  protected readonly exportHeaders = signal<ExportHeaders>('codes');
  protected readonly exporting = signal(false);
  protected readonly exportError = signal<string | null>(null);
  protected readonly exported = signal<string | null>(null);
  private latest = 0;
  /** The last search asked with the button: the check of an older one is not followed when it comes back late. */
  private submitted = 0;
  /** The address this page itself is going to: reaching it keeps the form as it is. Read once, then cleared. */
  private own: string | null = null;
  private focusTimer: ReturnType<typeof setTimeout> | undefined;

  protected readonly classChoices = computed(() => classOptions(this.classes()));
  private readonly rootClass = computed(() => this.classes().find((c) => c.parent === null)?.code ?? 'ci');

  /** The context of every group of the form, by the key of the group. */
  private readonly contexts = computed(() => {
    this.rev();
    const mm = this.metamodel();
    const root = this.rootClass();
    const out = new Map<number, GroupContext>();
    const options = (classes: string[]) => (mm ? linkOptions(mm, classes) : []);
    const walk = (group: GroupNode, ctx: GroupContext): void => {
      out.set(group.key, ctx);
      for (const node of group.items) {
        if (node.kind === 'group') {
          walk(node, { ...ctx, groups: ctx.groups + 1 });
        } else if (node.kind === 'link') {
          const option = this.optionOf(ctx, node);
          const others = option?.others ?? [root];
          const fieldClass = mm ? commonClass(mm, others) : root;
          walk(node.inner, { fieldClass, options: options(others), links: ctx.links + 1, groups: ctx.groups });
        }
      }
    };
    const cls = this.state.cls || root;
    walk(this.state.root, { fieldClass: cls, options: options([cls]), links: 0, groups: 0 });
    return out;
  });

  /** The class whose fields each field test uses, by the key of the test. */
  private readonly fieldClassOf = computed(() => {
    const contexts = this.contexts();
    const out = new Map<number, string>();
    const walk = (group: GroupNode): void => {
      const ctx = contexts.get(group.key);
      for (const node of group.items) {
        if (node.kind === 'field' && ctx) {
          out.set(node.key, ctx.fieldClass);
        } else if (node.kind === 'group') {
          walk(node);
        } else if (node.kind === 'link') {
          walk(node.inner);
        }
      }
    };
    walk(this.state.root);
    return out;
  });

  protected readonly readBack = computed(() => {
    this.rev();
    const contexts = this.contexts();
    const fieldClassOf = this.fieldClassOf();
    const linkOf = new Map<number, LinkOption | undefined>();
    const walk = (group: GroupNode): void => {
      const ctx = contexts.get(group.key);
      for (const node of group.items) {
        if (node.kind === 'link') {
          linkOf.set(node.key, ctx ? this.optionOf(ctx, node) : undefined);
          walk(node.inner);
        } else if (node.kind === 'group') {
          walk(node);
        }
      }
    };
    walk(this.state.root);
    const names: Names = {
      classLabel: (code) => this.classLabel(code),
      field: (node) => this.fields(fieldClassOf.get(node.key) ?? '').find((f) => f.field === node.field),
      link: (node) => linkOf.get(node.key),
      role: (code) => this.roles().find((r) => r.code === code)?.label ?? words(code),
      party: (id) => this.partyName(id),
      organization: (id) => this.orgs().find((o) => o.id === id)?.label.trim() ?? 'an organization',
    };
    return sentence(this.state, names);
  });

  /** The columns of the form: those it names, or the default ones. */
  protected readonly shownColumns = computed(() => {
    this.rev();
    return this.state.columns ?? [...DEFAULT_COLUMNS];
  });

  /** The fields that can be added as a column: those of the class of the query that are not shown yet. */
  protected readonly columnChoices = computed(() => {
    const shown = new Set(this.shownColumns());
    return this.fields(this.state.cls || this.rootClass()).filter((f) => !shown.has(f.field));
  });

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.focusTimer));
    this.api.classes().then(
      (list) => this.classes.set(list),
      () => undefined,
    );
    this.searchApi.metamodel().then(
      (mm) => this.metamodel.set(mm),
      () => undefined,
    );
    this.api.contactRoles().then(
      (list) => this.roles.set(list.filter((r) => r.active)),
      () => undefined,
    );
    void organizationChoices(this.api).then((list) => this.orgs.set(list));
    // The fields of every class a group of the form uses, and the names of the people and teams it names.
    effect(() => {
      for (const ctx of this.contexts().values()) {
        this.loadFields(ctx.fieldClass);
      }
      this.loadFields(this.state.cls || this.rootClass());
    });
    effect(() => {
      this.rev();
      this.loadParties(this.state.root);
    });
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      const offset = Number(params.get('offset') ?? 0);
      this.fromAddress(params.get(QUERY_PARAM), Number.isInteger(offset) && offset > 0 ? Math.min(offset, MAX_OFFSET) : 0);
    });
  }

  /** The form, for the template (it reads `rev`, so the template follows the changes). */
  protected form(): SearchState {
    this.rev();
    return this.state;
  }

  private changed(): void {
    this.rev.update((n) => n + 1);
  }

  protected context(key: number): GroupContext {
    return this.contexts().get(key) ?? { fieldClass: this.state.cls || this.rootClass(), options: [], links: MAX_LINK_DEPTH, groups: MAX_INNER_GROUPS };
  }

  private optionOf(ctx: GroupContext, node: LinkNode): LinkOption | undefined {
    const match = (o: LinkOption) => o.rel === node.rel && o.direction === node.direction;
    const mm = this.metamodel();
    return ctx.options.find(match) ?? (mm ? linkOptions(mm, [this.rootClass()]).find(match) : undefined);
  }

  // --- Data for the controls -----------------------------------------------------------------------------------------

  protected fields(classCode: string): FilterField[] {
    return this.fieldLists()[classCode] ?? [];
  }

  protected fieldOf(node: FieldNode): FilterField | undefined {
    return this.fields(this.fieldClassOf().get(node.key) ?? '').find((f) => f.field === node.field);
  }

  private loadFields(classCode: string): void {
    if (!classCode || this.asked.has(classCode)) {
      return;
    }
    this.asked.add(classCode);
    this.searchApi.fields(classCode).then(
      (list) => this.fieldLists.update((all) => ({ ...all, [classCode]: list })),
      () => this.asked.delete(classCode),
    );
  }

  private loadParties(group: GroupNode): void {
    for (const node of group.items) {
      if (node.kind === 'group') {
        this.loadParties(node);
      } else if (node.kind === 'link') {
        this.loadParties(node.inner);
      } else if (node.kind === 'contact' && node.party && !this.partiesAsked.has(node.party)) {
        const id = node.party;
        this.partiesAsked.add(id);
        this.party
          .getTeam(id)
          .then(
            (t) => t.name,
            () => this.party.getPerson(id).then((p) => p.name),
          )
          .then(
            (name) => this.parties.update((all) => ({ ...all, [id]: name })),
            () => undefined,
          );
      }
    }
  }

  protected partyName(id: string): string {
    return this.parties()[id] ?? 'the person or team chosen';
  }

  protected classLabel(code: string): string {
    return this.classes().find((c) => c.code === code)?.label ?? words(code);
  }

  protected knownRole(code: string): boolean {
    return this.roles().some((r) => r.code === code);
  }

  protected ops(field: FilterField | undefined, node: FieldNode): string[] {
    const ops = field ? pickerOps(field) : [];
    return node.op && !ops.includes(node.op) ? [...ops, node.op] : ops;
  }

  /** The choices of a value: the values of a list, the classes, or the organizations. Null for a typed value. */
  protected choicesOf(field: FilterField | undefined): Choice[] | null {
    if (!field) {
      return null;
    }
    if (field.values) {
      return field.values;
    }
    if (field.kind === 'class') {
      return this.classChoices().map((c) => ({ code: c.code, label: c.label }));
    }
    if (field.kind === 'org') {
      return this.orgs().map((o) => ({ code: o.id, label: o.label }));
    }
    return null;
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
    return `${o.label} (${o.others.map((c) => this.classLabel(c)).join(', ')})`;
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
    return this.nodeErrors().get(key) ?? null;
  }

  protected topError(name: string): string | null {
    return this.topErrors()[name] ?? null;
  }

  // --- Changes of the form -------------------------------------------------------------------------------------------

  protected onClass(value: string): void {
    this.state.cls = value;
    this.changed();
    void this.dropWhatNoLongerApplies(value);
  }

  /**
   * After a change of the class: the conditions on a field or a link the class does not have start again, and the
   * columns and sort keys it does not have go. The conditions on linked items keep their own fields.
   */
  private async dropWhatNoLongerApplies(cls: string): Promise<void> {
    const code = cls || this.rootClass();
    let list: FilterField[];
    try {
      list = this.fieldLists()[code] ?? (await this.searchApi.fields(code));
    } catch {
      return;
    }
    if (this.state.cls !== cls) {
      return; // the class changed again meanwhile
    }
    this.fieldLists.update((all) => ({ ...all, [code]: list }));
    const known = new Set(list.map((f) => f.field));
    const mm = this.metamodel();
    const links = mm ? linkOptions(mm, [code]) : null;
    const clear = (group: GroupNode): void => {
      for (const node of group.items) {
        if (node.kind === 'field' && node.field && !known.has(node.field)) {
          node.field = '';
          node.op = '';
          node.value = null;
          node.subtree = false;
        } else if (node.kind === 'group') {
          clear(node);
        } else if (node.kind === 'link' && node.rel && links && !links.some((o) => o.rel === node.rel && o.direction === node.direction)) {
          node.rel = '';
          node.direction = null;
        }
      }
    };
    clear(this.state.root);
    const columns = this.state.columns?.filter((c) => known.has(c)) ?? null;
    this.state.columns = columns && columns.length > 0 ? columns : null;
    const sort = this.state.sort?.filter((s) => known.has(s.field)) ?? null;
    this.state.sort = sort && sort.length > 0 ? sort : null;
    this.changed();
  }

  protected onText(value: string): void {
    this.state.text = value;
    this.changed();
  }

  protected onObsolete(checked: boolean): void {
    this.state.includeObsolete = checked;
    this.changed();
  }

  protected onMatch(group: GroupNode, value: string): void {
    group.match = (['all', 'any', 'none'].includes(value) ? value : 'all') as Match;
    this.changed();
  }

  protected addField(group: GroupNode): void {
    this.add(group, newField());
  }

  protected add(group: GroupNode, node: Node): void {
    group.items.push(node);
    this.changed();
    const first = node.kind === 'group' ? node.items[0] : node;
    this.focus(`s-${first.key}-first`);
  }

  protected remove(group: GroupNode, node: Node): void {
    group.items = group.items.filter((n) => n !== node);
    this.nodeErrors.update((all) => {
      const next = new Map(all);
      next.delete(node.key);
      return next;
    });
    this.changed();
    this.focus(`s-${group.key}-add`);
  }

  /** Focus a control once the page shows the change (the change detection runs first: it was scheduled before). */
  private focus(id: string): void {
    clearTimeout(this.focusTimer);
    this.focusTimer = setTimeout(() => document.getElementById(id)?.focus());
  }

  protected onField(node: FieldNode, value: string): void {
    node.field = value;
    this.changed();
    const field = this.fieldOf(node);
    node.op = field ? (pickerOps(field)[0] ?? '') : '';
    node.value = startValue(field, node.op);
    node.subtree = false;
    this.changed();
  }

  protected onOp(node: FieldNode, op: string): void {
    const before = this.valueShape(node.op);
    node.op = op;
    if (this.valueShape(op) !== before || !needsValue(op)) {
      node.value = startValue(this.fieldOf(node), op);
    }
    this.changed();
  }

  protected setValue(node: FieldNode, value: unknown): void {
    node.value = value;
    this.changed();
  }

  protected setPair(node: FieldNode, i: number, value: unknown): void {
    const pair = [...this.pair(node)];
    pair[i] = value;
    node.value = pair;
    this.changed();
  }

  protected onPick(node: FieldNode, code: string, checked: boolean): void {
    const list = Array.isArray(node.value) ? node.value.filter((v) => v !== code) : [];
    node.value = checked ? [...list, code] : list;
    this.changed();
  }

  protected onSubtree(node: FieldNode, checked: boolean): void {
    node.subtree = checked;
    this.changed();
  }

  protected onRole(node: Node, value: string): void {
    if (node.kind === 'contact') {
      node.role = value;
      this.changed();
    }
  }

  protected onParty(node: Node, id: string | null): void {
    if (node.kind === 'contact') {
      node.party = id;
      if (!id) {
        node.members = false;
      }
      this.changed();
    }
  }

  protected onMembers(node: Node, checked: boolean): void {
    if (node.kind === 'contact') {
      node.members = checked;
      this.changed();
    }
  }

  protected onLink(node: LinkNode, value: string): void {
    const [rel, direction] = value.split('/');
    node.rel = rel ?? '';
    node.direction = direction === 'in' || direction === 'out' ? direction : null;
    this.changed();
  }

  protected onCountOp(node: LinkNode, op: string): void {
    if (op === 'some') {
      node.count = null;
    } else if (op === 'none') {
      node.count = { op: 'eq', value: 0 };
    } else {
      node.count = { op: op as LinkCount['op'], value: node.count && node.count.value > 0 ? node.count.value : 1 };
    }
    this.changed();
  }

  protected onCountValue(node: LinkNode, text: string): void {
    if (node.count) {
      node.count = { op: node.count.op, value: text.trim() === '' ? Number.NaN : Number(text) };
      this.changed();
    }
  }

  // --- Columns and sort: they change the search at once ------------------------------------------------------------

  protected columnLabel(code: string): string {
    const known = this.fields(this.state.cls || this.rootClass()).find((f) => f.field === code);
    if (known) {
      return known.label;
    }
    const [head, rest] = code.split(':');
    return words(rest ?? head);
  }

  protected sortable(code: string): boolean {
    return this.fields(this.state.cls || this.rootClass()).find((f) => f.field === code)?.sortable ?? false;
  }

  protected ariaSort(code: string): string | null {
    const first = (this.applied().sort ?? DEFAULT_SORT)[0];
    if (first?.field !== code) {
      return null;
    }
    return (first.dir ?? 'asc') === 'asc' ? 'ascending' : 'descending';
  }

  protected sortBy(code: string): void {
    this.state.sort = nextSort(this.applied().sort ?? null, code);
    this.applyView();
  }

  protected moveColumn(i: number, by: number): void {
    const list = [...this.shownColumns()];
    const [c] = list.splice(i, 1);
    list.splice(i + by, 0, c);
    this.state.columns = list;
    this.applyView();
  }

  protected removeColumn(i: number): void {
    const list = [...this.shownColumns()];
    list.splice(i, 1);
    this.state.columns = list;
    this.applyView();
  }

  protected addColumn(code: string): void {
    if (code) {
      this.state.columns = [...this.shownColumns(), code];
      this.applyView();
    }
  }

  /** The search as it was last run, with the columns and the sort of the form. */
  private applyView(): void {
    this.changed();
    const view = toQuery({ ...emptyState(), columns: this.state.columns, sort: this.state.sort });
    const query: SearchQuery = { ...this.applied() };
    delete query.columns;
    delete query.sort;
    if (view.columns) {
      query.columns = view.columns;
    }
    if (view.sort) {
      query.sort = view.sort;
    }
    void this.go(query);
  }

  // --- Export -----------------------------------------------------------------------------------------------------

  /** Download the search that was run (the query of the address), with the options of the panel. */
  protected async download(): Promise<void> {
    if (this.exporting()) {
      return;
    }
    this.exporting.set(true);
    this.exportError.set(null);
    this.exported.set(null);
    const format = this.exportFormat();
    try {
      const file = await this.searchApi.exportFile(this.applied(), {
        format,
        headers: this.exportHeaders(),
        ...(format === 'csv' ? { separator: this.exportSeparator() } : {}),
      });
      saveFile(file.blob, file.name);
      this.exported.set(file.name);
    } catch (e) {
      this.exportError.set(
        e instanceof ApiError && e.status === 429 ? 'Other exports are running. Try again in a moment.' : refusal(e, 'The file'),
      );
    } finally {
      this.exporting.set(false);
    }
  }

  // --- Search -----------------------------------------------------------------------------------------------------

  protected async submit(): Promise<void> {
    const ticket = ++this.submitted;
    const places: Places = new Map();
    const query = toQuery(this.state, places);
    this.formError.set(null);
    this.topErrors.set({});
    const gaps = missing(this.state);
    this.nodeErrors.set(gaps);
    if (gaps.size > 0) {
      this.formError.set('Some conditions are not complete. See the messages under them.');
      this.focusError(gaps.keys().next().value);
      return;
    }
    try {
      const check = await this.searchApi.check(query);
      if (ticket !== this.submitted) {
        return; // a newer search was asked, or the address changed
      }
      if (!check.valid) {
        const nodes = new Map<number, string>();
        const top: Record<string, string> = {};
        const groups = groupKeys(this.state.root);
        for (const e of check.errors) {
          const placed = placeError(e, places);
          if (placed.key !== null && !groups.has(placed.key)) {
            nodes.set(placed.key, placed.message);
          } else if (placed.top) {
            top[placed.top] = placed.message;
          } else {
            this.formError.set(placed.message);
          }
        }
        this.nodeErrors.set(nodes);
        this.topErrors.set(top);
        if (!this.formError()) {
          this.formError.set('The search cannot run. See the messages on the form.');
        }
        const first = nodes.keys().next().value;
        if (first !== undefined) {
          this.focusError(first);
        } else if (top['class'] || top['text']) {
          this.focus(top['class'] ? 's-class' : 's-text');
        }
        return;
      }
    } catch (e) {
      if (ticket === this.submitted) {
        this.formError.set(refusal(e, 'The search could not be checked'));
      }
      return;
    }
    await this.go(query);
  }

  private focusError(key: number | undefined): void {
    if (key !== undefined) {
      this.focus(`s-${key}-first`);
    }
  }

  protected startAgain(): void {
    this.submitted++;
    this.state = emptyState();
    this.nodeErrors.set(new Map());
    this.topErrors.set({});
    this.formError.set(null);
    this.changed();
    void this.go({ v: 1 });
  }

  /** Keep the query in the address and search; a query too long for an address is searched without it. */
  private async go(query: SearchQuery): Promise<void> {
    const text = toAddress(query);
    const empty = text === toAddress({ v: 1 });
    if (text.length > MAX_ADDRESS_LENGTH) {
      this.tooLong.set(true);
      this.applied.set(query);
      // `merge` keeps the other parameters of the address, such as `saved` (the saved search whose filter is edited).
      await this.router.navigate([], { relativeTo: this.route, queryParams: { [QUERY_PARAM]: null, offset: null }, queryParamsHandling: 'merge' });
      void this.run(query, 0);
      return;
    }
    this.tooLong.set(false);
    const current = this.route.snapshot.queryParamMap;
    if ((current.get(QUERY_PARAM) || toAddress({ v: 1 })) === text && !current.get('offset')) {
      this.applied.set(query);
      void this.run(query, 0); // the same address: the router does not navigate, so search again here
      return;
    }
    this.own = text;
    await this.router.navigate([], { relativeTo: this.route, queryParams: { [QUERY_PARAM]: empty ? null : text, offset: null }, queryParamsHandling: 'merge' });
  }

  /** A new address: read its query into the form when it differs, and search. */
  private fromAddress(param: string | null, offset: number): void {
    const own = this.own;
    this.own = null;
    let query: SearchQuery;
    try {
      query = fromAddress(param) ?? (this.tooLong() ? this.applied() : { v: 1 });
    } catch (e) {
      this.latest++; // an answer still on its way must not replace this message
      this.submitted++;
      this.tooLong.set(false);
      this.page.set(null);
      this.error.set(e instanceof Error ? e.message : 'The search in the address of the page is not valid.');
      return;
    }
    if (param) {
      this.tooLong.set(false);
    }
    // A query from outside (a reload, a link, the back and forward buttons) fills the form. The query this page put in
    // the address (after a search, or a change of the columns or the sort) and another page of the same search leave
    // the conditions being built as they are.
    const text = toAddress(query);
    if (text !== own && text !== toAddress(this.applied()) && text !== toAddress(toQuery(this.state))) {
      this.submitted++;
      this.state = fromQuery(query);
      this.nodeErrors.set(new Map());
      this.topErrors.set({});
      this.formError.set(null);
      this.changed();
    }
    this.applied.set(query);
    void this.run(query, offset);
  }

  private async run(query: SearchQuery, offset: number): Promise<void> {
    const ticket = ++this.latest;
    try {
      const page = await this.searchApi.search(query, PAGE_SIZE, offset);
      if (ticket === this.latest) {
        this.page.set(page);
        this.error.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.page.set(null);
        this.error.set(refusal(e, 'The search'));
      }
    }
  }

  protected previous(p: SearchPage): number {
    return Math.max(0, p.offset - p.limit);
  }

  /** A cell as text: names for codes, the name of an organization or a model, lists joined. */
  protected cell(column: string, value: unknown): string {
    if (value === null || value === undefined) {
      return '';
    }
    if (column === 'class' && typeof value === 'string') {
      return this.classLabel(value);
    }
    if (column === 'eol_status' && typeof value === 'string') {
      return eolStatusText(value);
    }
    const choice = this.fields(this.state.cls || this.rootClass())
      .find((f) => f.field === column)
      ?.values?.find((v) => v.code === value);
    if (choice) {
      return choice.label;
    }
    if (Array.isArray(value)) {
      return value.map((v) => this.cell('', v)).join(', ');
    }
    if (typeof value === 'boolean') {
      return value ? 'Yes' : 'No';
    }
    if (typeof value === 'object') {
      const o = value as Record<string, unknown>;
      if (typeof o['manufacturer'] === 'string' && typeof o['name'] === 'string' && typeof o['version'] === 'string') {
        return modelText({ manufacturer: o['manufacturer'], name: o['name'], version: o['version'] });
      }
      return typeof o['name'] === 'string' ? o['name'] : JSON.stringify(value);
    }
    return String(value);
  }
}

/** The keys of the groups of a form, the conditions of linked items included: an error there is about the whole form. */
function groupKeys(group: GroupNode, out = new Set<number>()): Set<number> {
  out.add(group.key);
  for (const node of group.items) {
    if (node.kind === 'group') {
      groupKeys(node, out);
    } else if (node.kind === 'link') {
      groupKeys(node.inner, out);
    }
  }
  return out;
}

type ExportFormat = NonNullable<ExportOptions['format']>;
type ExportSeparator = NonNullable<ExportOptions['separator']>;
type ExportHeaders = NonNullable<ExportOptions['headers']>;

/** The words of a refused call: the message of the engine (a 422 or a 503 names what to change), or a plain error. */
function refusal(e: unknown, what: string): string {
  if (e instanceof ApiError && (e.status === 422 || e.status === 503)) {
    if (e.message) {
      return placeError(e.message, new Map()).message;
    }
    const body = e.body as { detail?: { msg?: string }[] } | null;
    const first = Array.isArray(body?.detail) ? body.detail[0]?.msg : undefined;
    return first ? `The search is not valid: ${first.replace(/^Value error, /, '')}.` : 'The search is not valid.';
  }
  return errorText(e instanceof ApiError ? e.status : null, what);
}
