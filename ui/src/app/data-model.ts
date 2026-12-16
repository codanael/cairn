import { DatePipe } from '@angular/common';
import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { toSignal } from '@angular/core/rxjs-interop';
import { MetaAttribute, MetaClass, MetaRelRule, MetaRelType, Metamodel, MetamodelChange } from './api';
import { ApiError, ApiService } from './api.service';
import { Author } from './author';
import { MetamodelApi } from './metamodel-api';
import { ChangeFields } from './change-fields';
import { AttributeForm, ClassForm, RelTypeForm, RuleForm } from './data-model-forms';
import { LifecycleRules } from './lifecycle-rules';
import { MODEL_TABS, ModelTab, ancestors, childrenOf, describeMetaChange, impactLabel, inheritedAttributes, isClassTab, modelTabToShow, rulesOf, typeLabel } from './data-model-logic';
import { saveErrorText } from './edit';
import { errorText } from './format';
import { Rights } from './rights';
import { Facts } from './ui/facts';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Section } from './ui/section';
import { Table, TableScroll } from './ui/table';
import { Dialog } from './ui/dialog';
import { Tabs } from './ui/tabs';

/** The form open on the page, if any: only one at a time. */
type Editing =
  | { kind: 'none' }
  | { kind: 'subclass' }
  | { kind: 'class' }
  | { kind: 'attribute'; attribute: MetaAttribute | null }
  | { kind: 'rule'; rule: MetaRelRule | null }
  | { kind: 'rel-type'; relType: MetaRelType | null }
  | { kind: 'rel-attribute'; relType: MetaRelType; attribute: MetaAttribute | null }
  | { kind: 'delete-rule'; rule: MetaRelRule }
  | { kind: 'delete-class' };

/**
 * The data model (`/data-model?tab=&class=`), in five tabs (UX plan step U17): Classes (the class tree left, the chosen
 * class right), Attributes and Relationship rules (of the chosen class, with the tree), Relationship types, and Recent
 * changes. Each "Add" button is in its tab. Old links keep working: `?class=` opens Classes, and an old fragment
 * (`#rel-types`, `#changes`) opens its tab. Administrators change the data model here; others read it.
 */
@Component({
  selector: 'app-data-model',
  imports: [Dialog, Tabs, DatePipe, RouterLink, ChangeFields, ClassForm, AttributeForm, RuleForm, RelTypeForm, LifecycleRules, Facts, Loading, Message, PageHeader, Section, Table, TableScroll],
  host: { class: 'c-page--detail' },
  styles: `
    .c-model { display: grid; grid-template-columns: minmax(200px, 248px) minmax(0, 1fr); gap: var(--space-10); align-items: start; }
    .c-model__tree { position: sticky; top: calc(var(--topbar-height) + var(--space-4)); max-height: calc(100vh - var(--topbar-height) - var(--space-8)); overflow-y: auto; padding-right: var(--space-2); }
    .c-model__tree h2 { margin-top: 0; }
    .c-model__class { min-width: 0; }
    .c-model__class > h2:first-child { margin-top: 0; font-size: 20px; line-height: 28px; border-bottom: 0; }
    .c-model__class > .c-section { margin-top: var(--space-8); }
    .c-model + .c-section { margin-top: var(--space-10); }
    /* No scroll region: the table follows its heading (#rel-types + table). Its cells wrap, so it fits the page. */
    .c-model__types th, .c-model__types td, .c-model__rules td { white-space: normal; vertical-align: top; padding-top: 6px; padding-bottom: 6px; }
    .c-model__sub { margin: var(--space-6) 0 var(--space-2); }
    .c-class-tree { list-style: none; margin: 0; padding: 0; }
    .c-class-tree li { display: flex; align-items: center; }
    .c-class-tree a { display: flex; align-items: center; min-height: 28px; padding: 0 var(--space-2) 0 4px; border-radius: var(--radius-md); color: var(--text); text-decoration: none; }
    .c-class-tree a:hover { background: var(--bg-hover-subtle); color: var(--text-strong); }
    .c-class-tree a:focus-visible { outline-offset: calc(-1 * var(--stroke-2)); }
    .c-class-tree a[aria-current] { background: var(--accent-soft); color: var(--text-strong); font-weight: 600; }
    app-class-form, app-attribute-form, app-rule-form, app-rel-type-form { display: block; margin: var(--space-4) 0 var(--space-6); }
    .c-model-intro { margin: 0 0 var(--space-4); max-width: var(--content-prose); }
    @media (max-width: 1023px) {
      .c-model { grid-template-columns: minmax(0, 1fr); gap: var(--space-6); }
      .c-model__tree { position: static; max-height: none; }
    }
    @media print { .c-model { display: block; } .c-model__tree { display: none; } }
  `,
  template: `
    <header appPageHeader heading="Data model">
      <ng-container ngProjectAs="[pageMeta]">
        <span>The classes of items, their attributes, and the relationships allowed between them. A class gets the attributes and the relationships of the classes above it.</span>
      </ng-container>
    </header>
    @if (!rights.isAdmin()) {
      <p class="c-model-intro muted">Only an administrator can change the data model.</p>
    }
    @if (failure(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (model(); as m) {
      @if (done(); as message) {
        <p appMessage kind="success" role="status">{{ message }}</p>
      }
      <nav appTabs label="Parts of the data model" [tabs]="tabs" [current]="shownTab()"></nav>
      @if (classTab()) {
      <div class="c-model">
        <nav aria-label="Classes" class="c-model__tree">
          <h2>Classes</h2>
          <ul class="c-class-tree">
            @for (c of m.classes; track c.code) {
              <li>
                <a [routerLink]="[]" [queryParams]="{ class: c.code }" queryParamsHandling="merge" [style.padding-left.px]="4 + c.depth * 16" [attr.aria-current]="c.code === selected()?.code ? 'page' : null">{{ c.label }}</a>
                @if (c.deprecated) {
                  <span class="muted">&nbsp;(deprecated)</span>
                }
              </li>
            }
          </ul>
        </nav>

        @if (selected(); as c) {
          <section class="c-model__class" aria-labelledby="class-title">
            <h2 id="class-title">{{ c.label }}</h2>
            @switch (shownTab()) {
              @case ('attributes') {
            <section appSection id="attributes">
              <h2>Attributes</h2>
              @if (c.attributes.length === 0) {
                <p class="muted">This class defines no attributes of its own.</p>
              } @else {
                <div appTableScroll [label]="'Attributes of ' + c.label">
                  <table appTable>
                    <caption class="visually-hidden">Attributes of {{ c.label }}</caption>
                    <thead>
                      <tr>
                        <th scope="col">Label</th>
                        <th scope="col">Code</th>
                        <th scope="col">Type</th>
                        <th scope="col">Required</th>
                        <th scope="col">Help text</th>
                        @if (rights.isAdmin()) {
                          <th scope="col"><span class="visually-hidden">Actions</span></th>
                        }
                      </tr>
                    </thead>
                    <tbody>
                      @for (a of c.attributes; track a.code) {
                        <tr>
                          <th scope="row" class="c-table__primary">{{ a.label }}</th>
                          <td>{{ a.code }}</td>
                          <td class="is-wrap">{{ typeText(a) }}</td>
                          <td>{{ a.is_required ? 'Yes' : 'No' }}</td>
                          <td class="is-wrap">{{ a.help_text ?? '' }}</td>
                          @if (rights.isAdmin()) {
                            <td>
                              <button type="button" class="link" [attr.aria-label]="'Change ' + a.label" (click)="open({ kind: 'attribute', attribute: a })">Change</button>
                            </td>
                          }
                        </tr>
                      }
                    </tbody>
                  </table>
                </div>
              }
              @if (rights.isAdmin() && editing().kind === 'none') {
                <div class="actions">
                  <button type="button" (click)="open({ kind: 'attribute', attribute: null })">Add an attribute</button>
                </div>
              }
              @if (editing(); as e) {
                @if (e.kind === 'attribute') {
                  <app-attribute-form [classCode]="c.code" [existing]="e.attribute" [model]="m" (saved)="afterSave('The attribute is saved.')" (cancelled)="close()" />
                }
              }
              @if (inherited().length > 0) {
                <h3 class="c-model__sub">From the classes above</h3>
                <div appTableScroll [label]="'Attributes ' + c.label + ' gets from the classes above it'">
                  <table appTable>
                    <caption class="visually-hidden">Attributes {{ c.label }} gets from the classes above it</caption>
                    <thead>
                      <tr>
                        <th scope="col">Label</th>
                        <th scope="col">Code</th>
                        <th scope="col">Type</th>
                        <th scope="col">Required</th>
                        <th scope="col">From</th>
                      </tr>
                    </thead>
                    <tbody>
                      @for (i of inherited(); track i.attribute.code) {
                        <tr>
                          <th scope="row">{{ i.attribute.label }}</th>
                          <td>{{ i.attribute.code }}</td>
                          <td class="is-wrap">{{ typeText(i.attribute) }}</td>
                          <td>{{ i.attribute.is_required ? 'Yes' : 'No' }}</td>
                          <td><a [routerLink]="[]" [queryParams]="{ class: i.from.code }" queryParamsHandling="merge">{{ i.from.label }}</a></td>
                        </tr>
                      }
                    </tbody>
                  </table>
                </div>
              }
            </section>

              }
              @case ('rules') {
            <section appSection id="rules">
              <h2>Relationship rules</h2>
              @if (rules().length === 0) {
                <p class="muted">No relationship is allowed for this class.</p>
              } @else {
                <div appTableScroll [label]="'Relationships allowed for ' + c.label">
                  <table appTable class="c-model__rules">
                    <caption class="visually-hidden">Relationships allowed for {{ c.label }}</caption>
                    <thead>
                      <tr>
                        <th scope="col">From</th>
                        <th scope="col">Relationship</th>
                        <th scope="col">To</th>
                        <th scope="col" class="is-num">Most targets</th>
                        <th scope="col">Impact</th>
                        @if (rights.isAdmin()) {
                          <th scope="col"><span class="visually-hidden">Actions</span></th>
                        }
                      </tr>
                    </thead>
                    <tbody>
                      @for (r of rules(); track ruleKey(r)) {
                        <tr>
                          <td>{{ classLabel(r.source_class) }}</td>
                          <td>{{ relLabel(r.rel_type) }}</td>
                          <td>{{ classLabel(r.target_class) }}</td>
                          <td class="is-num">{{ r.max_targets ?? 'No limit' }}</td>
                          <td>{{ impactText(r.impact_flows) }}</td>
                          @if (rights.isAdmin()) {
                            <td>
                              <button type="button" class="link" [attr.aria-label]="'Change the rule ' + ruleText(r)" (click)="open({ kind: 'rule', rule: r })">Change</button>
                              <button type="button" class="link" [attr.aria-label]="'Delete the rule ' + ruleText(r)" (click)="open({ kind: 'delete-rule', rule: r })">Delete</button>
                            </td>
                          }
                        </tr>
                      }
                    </tbody>
                  </table>
                </div>
              }
              @if (rights.isAdmin() && editing().kind === 'none') {
                <div class="actions">
                  <button type="button" (click)="open({ kind: 'rule', rule: null })">Add a rule</button>
                </div>
              }
              @if (editing(); as e) {
                @if (e.kind === 'rule') {
                  <app-rule-form [model]="m" [existing]="e.rule" [from]="c.code" (saved)="afterSave('The rule is saved.')" (cancelled)="close()" />
                }
                @if (e.kind === 'delete-rule') {
                  <dialog appDialog label="Delete the rule" (cancelled)="close()">
                    <form class="confirm edit" (submit)="deleteRule($event, e.rule)" aria-label="Delete the rule">
                      <p>Delete the rule {{ ruleText(e.rule) }}? A rule that live relationships need cannot be deleted.</p>
                      @if (deleteError(); as message) {
                        <p appMessage kind="error" role="alert">{{ message }}</p>
                      }
                      <app-change-fields prefix="dr" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
                      <div class="actions">
                        <button type="submit" class="danger" [disabled]="busy()">Delete</button>
                        <button type="button" (click)="close()">Cancel</button>
                      </div>
                    </form>
                  </dialog>
                }
              }
            </section>

              }
              @default {
            <dl appFacts>
              <dt>Code</dt>
              <dd>{{ c.code }}</dd>
              <dt>Under</dt>
              <dd>
                @for (a of line(); track a.code; let last = $last) {
                  <a [routerLink]="[]" [queryParams]="{ class: a.code }" queryParamsHandling="merge">{{ a.label }}</a>{{ last ? '' : ' > ' }}
                } @empty {
                  Nothing: the root class
                }
              </dd>
              <dt>Kind</dt>
              <dd>{{ c.is_abstract ? 'Abstract: groups other classes, has no items of its own' : 'Holds items' }}</dd>
              @if (c.deprecated) {
                <dt>Deprecated</dt>
                <dd>No new items in this class and the classes under it</dd>
              }
              <dt>Items</dt>
              <dd>{{ c.items }}</dd>
              @if (c.description) {
                <dt>Description</dt>
                <dd>{{ c.description }}</dd>
              }
            </dl>
            @if (rights.isAdmin() && editing().kind === 'none') {
              <div class="actions">
                <button type="button" (click)="open({ kind: 'class' })">Change the class</button>
                <button type="button" (click)="open({ kind: 'subclass' })">Add a class under it</button>
                @if (c.items === 0 && children().length === 0 && c.parent) {
                  <button type="button" id="delete-class" class="danger" (click)="open({ kind: 'delete-class' })">Delete the class</button>
                }
              </div>
            }
            @switch (editing().kind) {
              @case ('class') {
                <app-class-form [existing]="c" (saved)="afterSave('The class is saved.')" (cancelled)="close()" />
              }
              @case ('subclass') {
                <app-class-form [parent]="c.code" (saved)="afterSave('The class is added.')" (cancelled)="close()" />
              }
              @case ('delete-class') {
                <dialog appDialog label="Delete the class" (cancelled)="close()">
                  <form class="confirm edit" (submit)="deleteClass($event, c)" aria-label="Delete the class">
                    <p>Delete the class {{ c.label }}, its attributes and its relationship rules? A class that was used cannot be deleted: deprecate it instead.</p>
                    @if (deleteError(); as message) {
                      <p appMessage kind="error" role="alert">{{ message }}</p>
                    }
                    <app-change-fields prefix="dc" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
                    <div class="actions">
                      <button type="submit" class="danger" [disabled]="busy()">Delete</button>
                      <button type="button" (click)="close()">Cancel</button>
                    </div>
                  </form>
                </dialog>
              }
            }

            <section appSection id="lifecycle">
              <app-lifecycle-rules [model]="m" [classCode]="c.code" [admin]="rights.isAdmin()" (saved)="afterRulesChange($event)" />
            </section>
              }
            }
          </section>
        }
      </div>
      }

      @if (shownTab() === 'types') {
      <section appSection id="relationship-types">
        <h2 id="rel-types">Relationship types</h2>
        <table appTable class="c-model__types">
          <caption class="visually-hidden">Relationship types</caption>
          <thead>
            <tr>
              <th scope="col">From the source</th>
              <th scope="col">From the target</th>
              <th scope="col">Code</th>
              <th scope="col">Impact</th>
              <th scope="col" class="is-num">Relationships</th>
              <th scope="col">Attributes</th>
              @if (rights.isAdmin()) {
                <th scope="col"><span class="visually-hidden">Actions</span></th>
              }
            </tr>
          </thead>
          <tbody>
            @for (t of m.rel_types; track t.code) {
              <tr>
                <th scope="row" class="c-table__primary">{{ t.forward_label }}</th>
                <td>{{ t.reverse_label }}</td>
                <td>{{ t.code }}</td>
                <td>{{ impactText(t.impact_flows) }}</td>
                <td class="is-num">{{ t.relationships }}</td>
                <td>
                  @for (a of t.attributes ?? []; track a.code) {
                    <div>
                      {{ a.label }} <span class="muted">· {{ typeText(a) }}{{ a.is_required ? ' · required' : '' }}</span>
                      @if (rights.isAdmin() && editing().kind === 'none') {
                        <button type="button" class="link" [attr.aria-label]="'Change the attribute ' + a.label + ' of ' + t.forward_label" (click)="open({ kind: 'rel-attribute', relType: t, attribute: a })">Change</button>
                      }
                    </div>
                  }
                </td>
                @if (rights.isAdmin()) {
                  <td>
                    <button type="button" class="link" [attr.aria-label]="'Change ' + t.forward_label" (click)="open({ kind: 'rel-type', relType: t })">Change</button>
                    <button type="button" class="link" [attr.aria-label]="'New attribute of ' + t.forward_label" (click)="open({ kind: 'rel-attribute', relType: t, attribute: null })">New attribute</button>
                  </td>
                }
              </tr>
            }
          </tbody>
        </table>
        @if (rights.isAdmin() && editing().kind === 'none') {
          <div class="actions">
            <button type="button" (click)="open({ kind: 'rel-type', relType: null })">Add a relationship type</button>
          </div>
        }
        @if (editing(); as e) {
          @if (e.kind === 'rel-type') {
            <app-rel-type-form [existing]="e.relType" (saved)="afterSave('The relationship type is saved.')" (cancelled)="close()" />
          }
          @if (e.kind === 'rel-attribute') {
            <h3>{{ e.attribute ? e.attribute.label : 'New attribute' }} · {{ e.relType.forward_label }}</h3>
            <app-attribute-form [relType]="e.relType.code" [existing]="e.attribute" [model]="m" (saved)="afterSave('The attribute is saved.')" (cancelled)="close()" />
          }
        }
      </section>
      }

      @if (shownTab() === 'changes') {
      <section appSection id="changes">
        <h2>Recent changes</h2>
        @if (history().length === 0) {
          <p class="muted">The data model has not been changed here yet.</p>
        } @else {
          <div appTableScroll label="Recent changes of the data model">
            <table appTable>
              <caption class="visually-hidden">Recent changes of the data model, newest first</caption>
              <thead>
                <tr>
                  <th scope="col">When</th>
                  <th scope="col">Change</th>
                  <th scope="col">By</th>
                  <th scope="col">Reason</th>
                </tr>
              </thead>
              <tbody>
                @for (h of history(); track h.id) {
                  <tr>
                    <td>{{ h.at | date: 'yyyy-MM-dd HH:mm:ss' }}</td>
                    <td class="is-wrap">
                      @for (line of describe(h); track $index; let first = $first) {
                        <div [class.change-head]="first">{{ line }}</div>
                      }
                    </td>
                    <td>{{ h.change_set?.actor ?? 'Changed in the database' }}</td>
                    <td class="is-wrap">{{ h.change_set?.reason ?? '—' }}</td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
        }
      </section>
      }
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class DataModel {
  /** `?class=`: the class shown; the root class when missing or unknown. */
  readonly class = input<string>();
  /** `?tab=`: the part shown (UX plan step U17); an old fragment link (`#rel-types`) opens its tab; else Classes. */
  readonly tab = input<string>();

  private readonly api = inject(ApiService);

  private readonly meta = inject(MetamodelApi);
  private readonly writer = inject(Author);
  private readonly router = inject(Router);
  private readonly title = inject(Title);
  protected readonly rights = inject(Rights);
  private readonly fragment = toSignal(inject(ActivatedRoute).fragment);

  protected readonly tabs = MODEL_TABS;
  protected readonly shownTab = computed<ModelTab>(() => modelTabToShow(this.tab(), this.fragment()));
  protected readonly classTab = computed(() => isClassTab(this.shownTab()));

  protected readonly model = signal<Metamodel | null>(null);
  protected readonly history = signal<MetamodelChange[]>([]);
  protected readonly failure = signal<string | null>(null);
  protected readonly editing = signal<Editing>({ kind: 'none' });
  protected readonly done = signal<string | null>(null);
  protected readonly deleteError = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');

  protected readonly selected = computed<MetaClass | null>(() => {
    const m = this.model();
    if (!m) {
      return null;
    }
    return m.classes.find((c) => c.code === this.class()) ?? m.classes.find((c) => c.parent === null) ?? null;
  });
  protected readonly line = computed(() => {
    const m = this.model();
    const c = this.selected();
    return m && c ? ancestors(m, c.code) : [];
  });
  protected readonly inherited = computed(() => {
    const m = this.model();
    const c = this.selected();
    return m && c ? inheritedAttributes(m, c.code) : [];
  });
  protected readonly children = computed(() => {
    const m = this.model();
    const c = this.selected();
    return m && c ? childrenOf(m, c.code) : [];
  });
  protected readonly rules = computed(() => {
    const m = this.model();
    const c = this.selected();
    return m && c ? rulesOf(m, c.code) : [];
  });
  protected readonly describe = describeMetaChange;
  protected readonly impactText = impactLabel;

  /** The label of each lookup list, by code. */
  private readonly listLabels = signal<Map<string, string>>(new Map());

  constructor() {
    void this.load();
    effect(() => {
      this.shownTab();
      const c = this.selected();
      this.title.setTitle(c ? `${c.label} · Data model · Cairn` : 'Data model · Cairn');
      untracked(() => this.close());
    });
  }

  protected typeText(a: MetaAttribute): string {
    if (a.data_type === 'enum') {
      return `${typeLabel(a.data_type)}: ${(a.enum_values ?? []).join(', ')}`;
    }
    if (a.data_type === 'lookup' && a.lookup_list) {
      return `${typeLabel(a.data_type)} (${this.listLabels().get(a.lookup_list) ?? a.lookup_list})`;
    }
    if (a.data_type === 'ci_ref' && a.ref_class) {
      return `${typeLabel(a.data_type)} (${this.classLabel(a.ref_class)})`;
    }
    return typeLabel(a.data_type);
  }

  protected classLabel(code: string): string {
    return this.model()?.classes.find((c) => c.code === code)?.label ?? code;
  }

  protected relLabel(code: string): string {
    return this.model()?.rel_types.find((t) => t.code === code)?.forward_label ?? code;
  }

  protected ruleKey(r: MetaRelRule): string {
    return `${r.rel_type}|${r.source_class}|${r.target_class}`;
  }

  protected ruleText(r: MetaRelRule): string {
    return `${this.classLabel(r.source_class)} ${this.relLabel(r.rel_type)} ${this.classLabel(r.target_class)}`;
  }

  protected open(editing: Editing): void {
    this.done.set(null);
    this.deleteError.set(null);
    this.editing.set(editing);
  }

  protected close(): void {
    this.editing.set({ kind: 'none' });
    this.deleteError.set(null);
  }

  /** After a change: read the data model again, and the user's rights (a new class has rights of its own). */
  protected async afterSave(message: string): Promise<void> {
    this.close();
    this.reason.set('');
    this.ticket.set('');
    await this.load();
    this.rights.reload();
    this.done.set(message);
  }

  /** After a change of the lifecycle rules: their section reads them again; the history changes too. */
  protected async afterRulesChange(message: string): Promise<void> {
    this.close();
    await this.load();
    this.done.set(message);
  }

  protected async deleteClass(event: Event, c: MetaClass): Promise<void> {
    event.preventDefault();
    await this.remove('The class', () => this.meta.deleteClass(c.code, this.change()));
    if (this.editing().kind === 'none') {
      await this.router.navigate([], { queryParams: { class: c.parent } });
    }
  }

  protected async deleteRule(event: Event, rule: MetaRelRule): Promise<void> {
    event.preventDefault();
    await this.remove('The rule', () => this.meta.deleteRelRule(rule, this.change()));
  }

  private change() {
    this.writer.remember(this.author());
    return { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
  }

  private async remove(what: string, write: () => Promise<void>): Promise<void> {
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.deleteError.set(null);
    try {
      await write();
      await this.afterSave(`${what} is deleted.`);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.deleteError.set(saveErrorText(status, e instanceof ApiError ? e.message : '', what).replace('could not be saved', 'could not be deleted'));
    } finally {
      this.busy.set(false);
    }
  }

  private async load(): Promise<void> {
    // The labels of the lists, for the attributes of type lookup; without them the code is shown.
    this.api.lookupLists().then(
      (lists) => this.listLabels.set(new Map(lists.map((l) => [l.code, l.label]))),
      () => undefined,
    );
    try {
      this.model.set(await this.meta.metamodel());
    } catch (e) {
      this.failure.set(errorText(e instanceof ApiError ? e.status : null, 'The data model'));
      return;
    }
    try {
      this.history.set(await this.meta.metamodelHistory());
    } catch {
      this.history.set([]);
    }
  }
}
