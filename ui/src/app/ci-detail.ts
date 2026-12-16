import { DatePipe } from '@angular/common';
import { ApplicationRef, Component, DestroyRef, Injector, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { Title } from '@angular/platform-browser';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { AttributeDefinition, ChangeSet, Ci, CiRelationship, ContactVersion, RestoreResult, Version } from './api';
import { ApiError, ApiService } from './api.service';
import { Rights } from './rights';
import { Auth } from './auth';
import { CiHistory } from './ci-history';
import { CiMore } from './ci-more';
import { CiOverview } from './ci-overview';
import { CiKeyFacts } from './ci-key-facts';
import { CiPills } from './ci-pills';
import { CiQuickEdit, type QuickField } from './ci-quick-edit';
import { ItemTab, NO_SOFTWARE_CLASSES, itemTabs, tabHolds, tabLabel, tabToShow } from './ci-tabs';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { saveErrorText } from './edit';
import { CiContacts } from './ci-contacts';
import { CiImpact } from './ci-impact';
import { CiSourcesPanel } from './ci-sources';
import { CiSoftwarePanel } from './ci-software';
import { CiVulnerabilitiesPanel } from './ci-vulnerabilities';
import { CiFixesPanel } from './ci-fixes';
import { CiQualityPanel } from './ci-quality';
import { AppComponentsPanel } from './app-components';
import { RecordLinksPanel } from './record-links';
import { CiApisPanel } from './ci-apis';
import { RelAdd } from './rel-add';
import { CiDeletePreview } from './delete-preview';
import { RelEdit } from './rel-attributes';
import { GroupMembers } from './group-members';
import { RackUnits } from './rack-units';
import { SubnetAddressList } from './subnet-addresses';
import { Markdown } from './markdown';
import { DetailLayout } from './ui/detail-layout';
import { Facts } from './ui/facts';
import { PageHeader } from './ui/page-header';
import { PrintLine } from './ui/print-line';
import { Section } from './ui/section';
import { SectionNav } from './ui/section-nav';
import { Crit, OrgTag, Pill } from './ui/status';
import { Dialog } from './ui/dialog';
import { Tabs } from './ui/tabs';
import { Icon } from './ui/icon';
import { info } from './ui/icons/info';
import { ValueOrigin } from './value-origin';
import {
  AttributeRow,
  RelationshipGroup,
  attributeRows,
  describeChange,
  describeContactChange,
  eolText,
  errorText,
  groupRelationships,
  modelText,
  relAttributeText,
  words,
} from './format';
import { focusWhenDrawn, whenSettled } from './ui/later';

/** One line of the history table: a version of the item, of a relationship, or of a contact. */
export interface HistoryRow {
  key: string;
  at: string;
  lines: string[];
  change_set: ChangeSet;
}

export type Loadable<T> = { state: 'loading' } | { state: 'error'; message: string } | { state: 'ready'; value: T };

/** The attributes the Overview shows before "Show … more attributes"; the other tabs show them all. */
export const OVERVIEW_ATTRIBUTES = 6;

/**
 * Is class `code` the class `ancestor` or under it? Follows the parents of the class tree of the metamodel (`parents`:
 * code to parent code), so a subclass an administrator adds under `subnet` gets the same tables (ADR 0026). A class
 * not in the tree is only itself.
 */
export function classUnder(parents: ReadonlyMap<string, string | null>, code: string, ancestor: string): boolean {
  let current: string | null | undefined = code;
  for (let steps = 0; current && steps <= parents.size; steps++) {
    if (current === ancestor) {
      return true;
    }
    current = parents.get(current);
  }
  return false;
}

@Component({
  selector: 'app-ci-detail',
  host: { class: 'c-page--detail' },
  imports: [DatePipe, RouterLink, Crit, Dialog, Icon, CiMore, Tabs, CiPills, CiKeyFacts, CiQuickEdit, CiOverview, CiHistory, ValueOrigin, DetailLayout, Facts, OrgTag, PageHeader, Pill, PrintLine, Section, SectionNav, RelAdd, RelEdit, ChangeFields, CiContacts, Markdown, CiImpact, CiSourcesPanel, CiSoftwarePanel, CiVulnerabilitiesPanel, CiFixesPanel, CiQualityPanel, AppComponentsPanel, RecordLinksPanel, CiApisPanel, CiDeletePreview, SubnetAddressList, RackUnits, GroupMembers],
  template: `
    <p class="c-back"><a routerLink="/">← All configuration items</a></p>

    @if (failure(); as message) {
      <header appPageHeader heading="Configuration item"></header>
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (ci(); as c) {
      <p appPrintLine></p>
      <header appPageHeader [heading]="c.name">
        <ng-container ngProjectAs="[pageMeta]">
          <span>{{ classLabel(c.class) }}</span>
          @if (c.organization_name) {
            <span [appOrg]="c.organization_name"></span>
          }
          <span [appCrit]="c.criticality"></span>
          @if (!c.deleted_at && c.eol_status === 'ended') {
            <span appPill>Support ended</span>
          }
        </ng-container>
        <ng-container ngProjectAs="[pageActions]">
          <!-- One primary action, Edit; the others in "More" (UX plan, idea 5), Delete last after a line. The menu is a
               chunk of its own, loaded at once: it keeps the first download small. -->
          @defer (on immediate) {
            <app-ci-more
              [ciId]="c.id"
              [mayCopy]="!c.deleted_at && rights.can('create', c.class)"
              [mayTemplate]="!c.deleted_at && rights.canWriteOrg(c.organization_id) && rights.can('create', c.class)"
              [mayDelete]="!c.deleted_at && rights.canWriteOrg(c.organization_id) && !confirmDelete() && rights.can('delete', c.class)"
              (print)="print()"
              (remove)="askDelete()"
            />
          }
          @if (mayEdit(c)) {
            <a class="c-btn c-btn--primary" [routerLink]="['/cis', c.id, 'edit']">Edit</a>
          }
          @if (c.deleted_at && !confirmRestore() && mayRestore(c)) {
            <button type="button" id="restore-ci" (click)="askRestore()">Restore</button>
          }
        </ng-container>
        <!-- A chunk of its own: the pills read the vulnerabilities and the contacts. -->
        @defer (on immediate) {
          <app-ci-pills [ciId]="c.id" [deleted]="!!c.deleted_at" [reload]="reloads()" [mayEdit]="mayEdit(c)" (exposures)="exposures.set($event)" (editOwner)="openQuick('owner', true)" />
        }
      </header>
      @if (restored(); as r) {
        <div class="message" role="status" id="restore-result">
          <p>The item is restored.</p>
          @if (r.relationships_not_restored.length > 0) {
            <p>These relationships stay deleted for now; each can be restored later, once the reason is gone:</p>
            <ul>
              @for (n of r.relationships_not_restored; track n.id) {
                <li>{{ relTypeText(n.rel_type, n.direction) }} <a [routerLink]="['/cis', n.ci.id]">{{ n.ci.name }}</a>: {{ n.reason }}</li>
              }
            </ul>
          }
        </div>
      }
      @if (c.deleted_at && confirmRestore() && mayRestore(c)) {
        <dialog appDialog labelledby="restore-title" (cancelled)="cancelRestore()">
          <form class="edit confirm" (submit)="restore($event, c)" novalidate aria-labelledby="restore-title">
            <h2 id="restore-title" tabindex="-1">Restore {{ c.name }}?</h2>
            <p>The item comes back with the relationships deleted with it, when the rules still allow them.</p>
            @if (restoreError(); as message) {
              <p class="message error" role="alert">{{ message }}</p>
            }
            <app-change-fields prefix="rs" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
            <div class="actions">
              <button type="submit" class="primary" [disabled]="busy()">Restore</button>
              <button type="button" (click)="cancelRestore()">Cancel</button>
            </div>
          </form>
        </dialog>
      }
      @if (!c.deleted_at && rights.canWriteOrg(c.organization_id) && rights.can('delete', c.class)) {
        @if (confirmDelete()) {
          <dialog appDialog labelledby="del-title" (cancelled)="cancelDelete()">
            <form class="edit confirm" (submit)="remove($event, c)" novalidate aria-labelledby="del-title">
              <h2 id="del-title" tabindex="-1">Delete {{ c.name }}?</h2>
              <p>The item and its relationships are no longer shown. Their history is kept.</p>
              <!-- A chunk of its own: what the delete does, read when the user asks to delete. -->
              @defer (on immediate) {
                <app-ci-delete-preview [ciId]="c.id" />
              }
              @if (deleteError(); as message) {
                <p class="message error" role="alert">{{ message }}</p>
              }
              <app-change-fields prefix="d" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
              <div class="actions">
                <button type="submit" class="danger" [disabled]="busy()">Delete</button>
                <button type="button" (click)="cancelDelete()">Cancel</button>
              </div>
            </form>
          </dialog>
        }
      }
      @if (quick(); as f) {
        <!-- A chunk of its own, read when the person asks for a quick edit (UX plan U12). -->
        @defer (on immediate) {
          <app-ci-quick-edit [ci]="c" [field]="f" (saved)="quickSaved(c.id, $event)" (changed)="refresh(c.id)" (closed)="quick.set(null)" />
        }
      }
      <nav appTabs label="Views of this item" [tabs]="tabs()" [current]="shownTab()"></nav>
      @if (shownTab() !== 'all') {
        <!-- Ctrl+P prints the tab shown; "Print" of More prints every section. -->
        <p class="c-print-only" id="print-tab-note">This is the tab {{ tabLabel(shownTab()) }}. To print the whole item, use More &gt; Print.</p>
      }
      @if (shownTab() === 'all') {
        <nav appSectionNav [root]="main"></nav>
      }
      <div appDetailLayout>
        @if (shownTab() === 'overview' || shownTab() === 'all') {
        <aside class="c-detail__side" aria-label="Key facts">
          <!-- A chunk of its own: the facts a person changes most, with their quick edit, and the contacts they read. -->
          @defer (on immediate) {
            <app-ci-key-facts [ci]="c" [mayEdit]="mayEdit(c)" [reload]="reloads()" (edit)="openQuick($event)" />
          }
          <dl appFacts [stack]="true">
            @if (c.organization_id) {
              <dt>Organization</dt>
              <dd>
                <a [routerLink]="['/organizations', c.organization_id]">{{ c.organization_name ?? 'Unknown organization' }}</a>
              </dd>
            }
            @if (c.location_path?.length) {
              <dt>Location</dt>
              <dd class="location-path">
                @for (p of c.location_path; track p.id) {
                  @if (!$first) {
                    <span aria-hidden="true"> &gt; </span>
                  }
                  <a [routerLink]="['/cis', p.id]">{{ p.name }}</a>
                }
              </dd>
            }
            @for (m of [{ label: 'Product model', ref: c.product_model }, { label: 'Operating system', ref: c.os_model }]; track m.label) {
              @if (m.ref; as ref) {
                <dt>{{ m.label }}</dt>
                <dd>
                  {{ modelText(ref) }}
                  <span class="muted">
                    · <a routerLink="/" [queryParams]="{ product_model: ref.id }">items with this model</a>
                  </span>
                </dd>
              }
            }
            @if (c.product_model || c.os_model) {
              <dt>End of support</dt>
              <dd id="eol-status" [class.eol-ended]="c.eol_status === 'ended'">{{ eolText(c.eol_status, c.end_of_support) }}</dd>
            }
            <dt>Created</dt>
            <dd>{{ c.created_at | date: 'yyyy-MM-dd HH:mm' }}</dd>
            <dt>Last update</dt>
            <dd>{{ c.updated_at | date: 'yyyy-MM-dd HH:mm' }}</dd>
            @if (c.deleted_at) {
              <dt>Deleted</dt>
              <dd>{{ c.deleted_at | date: 'yyyy-MM-dd HH:mm' }}</dd>
            }
          </dl>
        </aside>
        }
        <div class="c-detail__main" #main>
          @if (holds('attributes')) {
          <section appSection id="attributes">
            <h2>Attributes</h2>
            @if (attributes().length === 0) {
              <p class="muted">No attributes are recorded.</p>
            } @else {
              <dl class="facts">
                @for (a of shownAttributes(); track a.key) {
                  <dt>{{ a.label }}</dt>
                  <dd>
                    @switch (a.kind) {
                      @case ('link') {
                        <a [href]="a.href" rel="noreferrer">{{ a.value }}</a>
                      }
                      @case ('markdown') {
                        <app-markdown [text]="a.value" />
                      }
                      @default {
                        {{ a.value }}
                      }
                    }
                    @if (fromSources().has('attr:' + a.key)) {
                    <button
                      type="button"
                      class="c-facts__origin"
                      [id]="'origin-' + a.key"
                      [attr.aria-label]="'Where does the value of ' + a.label + ' come from'"
                      (click)="origin.set(a)"
                    ><app-icon [icon]="infoIcon" size="sm" /></button>
                    }
                  </dd>
                }
              </dl>
              @if (attributes().length > shownAttributes().length) {
                <button type="button" class="link" id="more-attributes" (click)="allAttributes.set(true)">
                  Show {{ attributes().length - shownAttributes().length }} more attributes
                </button>
              }
            }
            @if (origin(); as o) {
              <!-- A chunk of its own, read when the user asks where a value comes from. -->
              @defer (on immediate) {
                <app-value-origin [ciId]="c.id" [ci]="c" [field]="'attr:' + o.key" [label]="o.label" (closed)="origin.set(null)" />
              }
            }
          </section>
          }
          @if (holds('ci-identifiers')) {
          <section appSection id="ci-identifiers">
            <h2>Identifiers</h2>
            @if (!c.identifiers?.length) {
              <p class="muted">No identifiers are recorded.</p>
            } @else {
              <table id="identifiers">
                <caption class="visually-hidden">Identifiers of {{ c.name }}</caption>
                <thead>
                  <tr>
                    <th scope="col">Kind</th>
                    <th scope="col">Value</th>
                    <th scope="col">Source</th>
                  </tr>
                </thead>
                <tbody>
                  @for (i of c.identifiers ?? []; track i.id) {
                    <tr>
                      <th scope="row">{{ i.kind_label }}</th>
                      <td>{{ i.value }}</td>
                      <td>{{ i.source ?? '—' }}</td>
                    </tr>
                  }
                </tbody>
              </table>
            }
          </section>
          }
          @if (holds('relationships')) {
          <section appSection id="relationships">
            <h2>Relationships</h2>
            @switch (relationships().state) {
              @case ('loading') {
                <p class="message" role="status">Loading…</p>
              }
              @case ('error') {
                <p class="message error" role="alert">{{ sectionError(relationships()) }}</p>
              }
              @default {
                @if (groups().length === 0) {
                  <p class="muted">This item has no relationships.</p>
                }
                @for (g of groups(); track g.direction + g.label) {
                  <section class="group" [attr.aria-label]="g.label">
                    <h3>{{ g.label }}</h3>
                    <ul>
                      @for (r of g.items; track r.id) {
                        <li>
                          <a [routerLink]="['/cis', r.ci.id]">{{ r.ci.name }}</a>
                          <span class="muted"> · {{ classLabel(r.ci.class) }}</span>
                          @if (relText(r); as text) {
                            <span class="rel-attrs"> · {{ text }}</span>
                          }
                          @if (!c.deleted_at && rights.canWriteOrg(c.organization_id) && (rights.can('link', c.class) || rights.can('link', r.ci.class))) {
                            @if (changingRel() === r.id) {
                              <!-- Loaded on first use, in its own download (ADR 0023): it keeps the first download small. -->
                              @defer (on immediate) {
                                <app-rel-edit [rel]="r" [defs]="relDefs(r)" [title]="g.label + ' ' + r.ci.name" (saved)="afterRelChange(r.id)" (cancelled)="cancelRelChange(r.id)" />
                              }
                            } @else if (unlinking() === r.id) {
                              <dialog appDialog [labelledby]="'unlink-' + r.id" (cancelled)="cancelUnlink(r.id)">
                                <form class="edit confirm" (submit)="unlink($event, r)" novalidate [attr.aria-labelledby]="'unlink-' + r.id">
                                  <h3 [id]="'unlink-' + r.id" tabindex="-1">Remove "{{ g.label }} {{ r.ci.name }}"?</h3>
                                  @if (unlinkError(); as message) {
                                    <p class="message error" role="alert">{{ message }}</p>
                                  }
                                  <app-change-fields prefix="u" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
                                  <div class="actions">
                                    <button type="submit" class="danger" [disabled]="busy()">Remove</button>
                                    <button type="button" (click)="cancelUnlink(r.id)">Cancel</button>
                                  </div>
                                </form>
                              </dialog>
                            } @else {
                              @if (relDefs(r).length > 0) {
                                <button
                                  type="button"
                                  class="link"
                                  [id]="'change-' + r.id"
                                  (click)="askRelChange(r.id)"
                                  [attr.aria-label]="'Change ' + g.label + ' ' + r.ci.name"
                                >
                                  Change
                                </button>
                              }
                              <button
                                type="button"
                                class="link"
                                [id]="'remove-' + r.id"
                                (click)="askUnlink(r.id)"
                                [attr.aria-label]="'Remove ' + g.label + ' ' + r.ci.name"
                              >
                                Remove
                              </button>
                            }
                          }
                        </li>
                      }
                    </ul>
                  </section>
                }
              }
            }

            @if (!c.deleted_at && rights.can('link') && rights.canWriteOrg(c.organization_id)) {
              <!-- A chunk of its own: only the users who may link items need it. -->
              @defer (on immediate) {
                <app-rel-add [ciId]="c.id" [classCode]="c.class" [labels]="labelMap()" [existing]="currentRels()" (added)="refresh(c.id)" />
              }
            }
          </section>
          }

          <!-- Chunks of their own: only the pages of racks, subnets and groups need them. -->
          @if (holds('units') && isUnder(c.class, 'rack')) {
            <section appSection id="units">
              @defer (on immediate) {
                <app-rack-units [name]="c.name" [height]="rackHeight(c)" [rels]="currentRels()" />
              }
            </section>
          }
          @if (holds('addresses') && isUnder(c.class, 'subnet')) {
            <section appSection id="addresses">
              @defer (on immediate) {
                <app-subnet-addresses [ciId]="c.id" [rels]="currentRels()" />
              }
            </section>
          }
          @if (holds('members') && isUnder(c.class, 'ci_group')) {
            <section appSection id="members">
              @defer (on immediate) {
                <app-group-members [name]="c.name" [rels]="currentRels()" [labels]="labelMap()" />
              }
            </section>
          }

          @if (holds('contacts')) {
          <section appSection id="contacts">
            <!-- A chunk of its own, like the panels below. -->
            @defer (on immediate) {
              <app-ci-contacts
                [ciId]="c.id"
                [canWrite]="mayEdit(c)"
                [reload]="reloads()"
                (changed)="refresh(c.id)"
              />
            }
          </section>
          }

          @if (shownTab() === 'overview') {
            <!-- A chunk of its own: the short lists of the Overview, from what the page read already. -->
            @defer (on immediate) {
              <app-ci-overview [ciId]="c.deleted_at ? null : c.id" [isService]="isService()" [relationships]="relationships()" [groups]="groups()" [history]="history()" [versions]="versions()" [labels]="labelMap()" />
            }
          }

          @if (holds('impact') && !c.deleted_at) {
            <section appSection id="impact">
              <!-- A chunk of its own: the graph is only needed on this page. -->
              @defer (on immediate) {
                <app-ci-impact [ciId]="c.id" [ciName]="c.name" [view]="view()" [labels]="labelMap()" [isService]="isService()" />
              }
            </section>
          }

          @if (holds('sources')) {
          <section appSection id="sources">
            <!-- A chunk of its own: what the sources say is only needed on this page. -->
            @defer (on immediate) {
              <app-ci-sources [ciId]="c.id" [ci]="c" [canChange]="!c.deleted_at" (changed)="refresh(c.id)" />
            }
          </section>
          }

          @if (holds('software')) {
          <section appSection id="software">
            <!-- A chunk of its own: the software lists are only needed on this page. -->
            @defer (on immediate) {
              <app-ci-software
                [ciId]="c.id"
                [canWrite]="mayEdit(c)"
              />
            }
          </section>
          }

          @if (holds('ci-vulnerabilities')) {
          <section appSection id="ci-vulnerabilities">
            <!-- A chunk of its own, like the software lists. -->
            @defer (on immediate) {
              <app-ci-vulnerabilities [ciId]="c.id" />
            }
          </section>
          }

          @if (holds('ci-fixes')) {
          <section appSection id="ci-fixes">
            <!-- A chunk of its own, like the vulnerabilities. -->
            @defer (on immediate) {
              <app-ci-fixes [ciId]="c.id" />
            }
          </section>
          }

          @if (holds('quality')) {
          <section appSection id="quality">
            <!-- A chunk of its own: shown only when the item breaks a data quality rule. -->
            @defer (on immediate) {
              <app-ci-quality [ciId]="c.id" />
            }
          </section>
          }

          @if (holds('ci-components') && isUnder(c.class, 'application')) {
            <section appSection id="ci-components">
              <!-- A chunk of its own: only the page of an application needs it. -->
              @defer (on immediate) {
                <app-app-components [ciId]="c.id" [organizationId]="c.organization_id" [labels]="labelMap()" />
              }
            </section>
          }

          @if (holds('apis') && hasApis(c.class)) {
            <section appSection id="apis">
              <!-- A chunk of its own: only the pages of applications, components and APIs need it. -->
              @defer (on immediate) {
                <app-ci-apis
                  [ciId]="c.id"
                  [ciName]="c.name"
                  [classCode]="c.class"
                  [isComponent]="isUnder(c.class, 'component')"
                  [isApi]="isUnder(c.class, 'api')"
                  [isApplication]="isUnder(c.class, 'application')"
                  [organizationId]="c.organization_id"
                  [labels]="labelMap()"
                  [mayLink]="!c.deleted_at && rights.canWriteOrg(c.organization_id)"
                  (changed)="refresh(c.id)"
                />
              }
            </section>
          }

          @if (holds('linked-records') && hasRecordLinks(c.class)) {
            <section appSection id="linked-records">
              <!-- A chunk of its own: only the pages of applications, components, instances and workloads need it. -->
              @defer (on immediate) {
                <app-record-links [ciId]="c.id" [isApplication]="isUnder(c.class, 'application')" />
              }
            </section>
          }

          @if (holds('history')) {
          <section appSection id="history">
            <!-- A chunk of its own, like the panels above: the Activity tab and "All sections" show it. -->
            @defer (on immediate) {
              <app-ci-history [ciId]="c.id" [history]="history()" [versions]="versions()" />
            }
          </section>
          }
        </div>
      </div>
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class CiDetail {
  /** The `:id` of the route. */
  readonly id = input.required<string>();
  /** The `view` query parameter: `dependencies` shows what the item needs, else its impact (see CiImpact). */
  readonly view = input<string | undefined>(undefined);
  /** The `tab` query parameter: the tab shown (see ci-tabs.ts). */
  readonly tab = input<string | undefined>(undefined);

  private readonly api = inject(ApiService);
  private readonly title = inject(Title);
  private readonly router = inject(Router);
  private readonly writer = inject(Author);
  private readonly auth = inject(Auth);
  private readonly appRef = inject(ApplicationRef);
  protected readonly rights = inject(Rights);
  /** The fragment of the address: an old link to a section (`#contacts`) opens its tab and scrolls to it. */
  private readonly fragment = toSignal(inject(ActivatedRoute).fragment, { initialValue: null });

  /** The tab shown: from the address, else Overview ("All sections" with sign-in off). */
  protected readonly shownTab = computed<ItemTab>(() => tabToShow({ tab: this.tab(), fragment: this.fragment(), view: this.view() }, this.auth.mode() === 'open'));
  /** True once the item is read; a change of the item read again does not scroll to the fragment again. */
  private readonly loaded = computed(() => this.ci() !== null);
  /** The open exposures of the item, once the pills read them: the count of the Security tab. */
  protected readonly exposures = signal(0);
  /** Goes up after each change of the item, so the pills are read again. */
  protected readonly reloads = signal(0);
  /** The Overview shows the first attributes until the person asks for the others. */
  protected readonly allAttributes = signal(false);
  protected readonly shownAttributes = computed(() =>
    this.shownTab() === 'overview' && !this.allAttributes() ? this.attributes().slice(0, OVERVIEW_ATTRIBUTES) : this.attributes(),
  );
  protected readonly tabs = computed(() => {
    const c = this.ci();
    return itemTabs(
      {
        relations: this.currentRels().length,
        exposures: this.exposures(),
        holdsSoftware: !c || !NO_SOFTWARE_CLASSES.some((k) => this.isUnder(c.class, k)),
        writer: !!c && this.mayEdit(c),
        hasSources: !!c?.identifiers?.length,
      },
      this.shownTab(),
    );
  });

  protected readonly ci = signal<Ci | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly relationships = signal<Loadable<CiRelationship[]>>({ state: 'loading' });
  protected readonly history = signal<Loadable<HistoryRow[]>>({ state: 'loading' });
  protected readonly groups = signal<RelationshipGroup[]>([]);
  protected readonly versions = signal<HistoryRow[]>([]);
  protected readonly attributes = signal<AttributeRow[]>([]);
  /** The attributes of the class of the item, once read: labels and types of the attribute list. */
  private attrDefs: AttributeDefinition[] = [];
  protected readonly words = words;
  protected readonly tabLabel = tabLabel;
  protected readonly eolText = eolText;
  protected readonly modelText = modelText;
  protected readonly labelMap = signal(new Map<string, string>());
  /** The parent of each class (class tree of the metamodel), to show the tables of a class and of its subclasses. */
  private readonly classParents = signal(new Map<string, string | null>());
  /** Is a class the business service or under it? The impact lists their items first (UX plan U13). */
  protected readonly isService = computed(() => {
    const parents = this.classParents();
    return (code: string) => classUnder(parents, code, 'business_service');
  });
  protected readonly confirmDelete = signal(false);
  protected readonly confirmRestore = signal(false);
  protected readonly restoreError = signal<string | null>(null);
  /** The answer of the last restore, shown until another item is opened. */
  protected readonly restored = signal<RestoreResult | null>(null);
  protected readonly deleteError = signal<string | null>(null);
  protected readonly unlinking = signal<string | null>(null);
  /** The attribute whose sources the side panel shows ("Where does this value come from"), if any. */
  protected readonly origin = signal<AttributeRow | null>(null);
  /** The fields a source claims (or that are set by hand over a source): they have "Where does this value come from". */
  protected readonly fromSources = signal<ReadonlySet<string>>(new Set());
  /** The field of the quick edit open, if any (UX plan U12). */
  protected readonly quick = signal<QuickField | null>(null);
  /** Was the quick edit of the owner opened from the pill "No owner"? The pill goes once an owner is set. */
  private quickFromPill = false;
  private readonly injector = inject(Injector);
  /** Is the page still shown? A dynamic import that ends later must not use the injector of a destroyed page. */
  private alive = true;
  protected readonly infoIcon = info;
  protected readonly unlinkError = signal<string | null>(null);
  /** The relationship whose attributes are being changed, if any. */
  protected readonly changingRel = signal<string | null>(null);
  /** The attributes of each relationship type this item may have (ADR 0025), by type code. */
  private readonly relAttributes = signal(new Map<string, AttributeDefinition[]>());
  /** The words of each relationship type read from this item, by `type|direction`. */
  private readonly relLabels = signal(new Map<string, string>());
  protected readonly busy = signal(false);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly currentRels = signal<CiRelationship[]>([]);
  private latest = 0;

  constructor() {
    inject(DestroyRef).onDestroy(() => (this.alive = false));
    this.api.classes().then(
      (classes) => {
        this.labelMap.set(new Map(classes.map((c) => [c.code, c.label])));
        this.classParents.set(new Map(classes.map((c) => [c.code, c.parent])));
      },
      () => undefined,
    );
    effect(() => {
      const id = this.id();
      untracked(() => void this.load(id));
    });
    // A link to a section (`#contacts`, a pill): once the item and the tab are complete (the sections above have
    // their data, so the place does not move), the section comes into view.
    effect(() => {
      const fragment = this.fragment();
      const shown = this.loaded();
      this.shownTab();
      if (fragment && shown) {
        untracked(() => void this.scrollTo(fragment));
      }
    });
  }

  /** May the person change the item: Edit, the quick edits, the forms of the contacts and the software. */
  protected mayEdit(c: Ci): boolean {
    return !c.deleted_at && this.rights.can('update', c.class) && this.rights.canWriteOrg(c.organization_id);
  }

  /** Opens the quick edit of one field; `fromPill` when the pill "No owner" opened it. */
  protected openQuick(field: QuickField, fromPill = false): void {
    this.quickFromPill = fromPill;
    this.quick.set(field);
  }

  /**
   * A quick edit is saved: the panel closes (the focus goes back to its button) and the page shows the change. The
   * item the server returned is shown at once, so a second quick edit sends its new version. The pill "No owner"
   * goes once the owner is set: the focus goes to the button "Change the owner" of the key facts.
   */
  protected quickSaved(id: string, updated: Ci | null): void {
    this.quick.set(null);
    if (updated) {
      this.ci.set(updated);
      this.attributes.set(attributeRows(updated.attrs, this.attrDefs));
    }
    if (this.quickFromPill) {
      this.quickFromPill = false;
      focusWhenDrawn('quick-owner');
    }
    this.refresh(id);
  }

  /** Does the tab shown draw this section? */
  protected holds(section: string): boolean {
    return tabHolds(this.shownTab(), section);
  }

  protected isUnder(code: string, ancestor: string): boolean {
    return classUnder(this.classParents(), code, ancestor);
  }

  /** The classes whose page has the "APIs" section and the API map (ADR 0051). */
  protected hasApis(code: string): boolean {
    return ['application', 'component', 'api'].some((c) => this.isUnder(code, c));
  }

  /** The classes whose page lists the linked records of the delivery tools (ADR 0050). */
  protected hasRecordLinks(code: string): boolean {
    return ['application', 'component', 'application_instance', 'openshift_workload'].some((c) => this.isUnder(code, c));
  }

  protected classLabel(code: string): string {
    return this.labelMap().get(code) ?? words(code);
  }

  /** The height of a rack in units, when it is a whole number (ADR 0026). */
  protected rackHeight(c: Ci): number | null {
    const h = c.attrs?.['height_u'];
    return typeof h === 'number' && Number.isInteger(h) && h > 0 ? h : null;
  }

  protected sectionError(section: Loadable<unknown>): string {
    return section.state === 'error' ? section.message : '';
  }

  /**
   * Print the whole item: the tab "All sections" (the browser can also save it as a PDF file). From another tab, the
   * page goes to "All sections" first, so the back button comes back to the tab.
   */
  protected async print(): Promise<void> {
    if (this.shownTab() !== 'all') {
      await this.router.navigate([], { queryParams: { tab: 'all' }, queryParamsHandling: 'merge' });
    }
    // Every section, with its data: the chunks of the sections and their API calls are done.
    await whenSettled(this.appRef);
    window.print();
  }

  /** Brings the section `id` into view once the page is complete, if the address still asks for it. */
  private async scrollTo(id: string): Promise<void> {
    await whenSettled(this.appRef);
    if (this.fragment() === id) {
      document.getElementById(id)?.scrollIntoView();
    }
  }

  protected askDelete(): void {
    this.confirmDelete.set(true);
    focusSoon('del-title');
  }

  protected cancelDelete(): void {
    this.confirmDelete.set(false);
    this.deleteError.set(null);
    // Delete is in the "More" menu, closed now: the focus goes back to its button.
    focusWhenDrawn(() => document.querySelector<HTMLElement>('#ci-more .c-menu__trigger'));
  }

  /** Restoring needs the right to delete items of the class, and write access to its organization (ADR 0027). */
  protected mayRestore(c: Ci): boolean {
    return this.rights.canWriteOrg(c.organization_id) && this.rights.can('delete', c.class);
  }

  protected askRestore(): void {
    this.confirmRestore.set(true);
    this.restoreError.set(null);
    focusSoon('restore-title');
  }

  protected cancelRestore(): void {
    this.confirmRestore.set(false);
    this.restoreError.set(null);
    focusSoon('restore-ci');
  }

  /** `runs_on`, `outgoing` → `runs on`; the other way → `hosts` (the words of the relationship list). */
  protected relTypeText(relType: string, direction: string): string {
    return this.relLabels().get(`${relType}|${direction}`) ?? words(relType).toLowerCase();
  }

  protected async restore(event: Event, c: Ci): Promise<void> {
    event.preventDefault();
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.restoreError.set(null);
    try {
      const result = await this.api.restoreCi(c.id, this.change());
      this.confirmRestore.set(false);
      this.reason.set('');
      this.ticket.set('');
      this.restored.set(result);
      this.refresh(c.id);
    } catch (e) {
      this.restoreError.set(restoreErrorText(e instanceof ApiError ? e.status : null, e instanceof ApiError ? e.message : ''));
    } finally {
      this.busy.set(false);
    }
  }

  protected relDefs(r: CiRelationship): AttributeDefinition[] {
    return this.relAttributes().get(r.rel_type) ?? [];
  }

  protected relText(r: CiRelationship): string {
    return relAttributeText(r.attrs, this.relDefs(r));
  }

  protected askRelChange(id: string): void {
    this.unlinking.set(null);
    this.changingRel.set(id);
  }

  protected cancelRelChange(id: string): void {
    this.changingRel.set(null);
    focusSoon(`change-${id}`);
  }

  protected afterRelChange(id: string): void {
    this.changingRel.set(null);
    this.refresh(this.id());
    focusSoon(`change-${id}`);
  }

  protected askUnlink(id: string): void {
    this.changingRel.set(null);
    this.unlinking.set(id);
    this.unlinkError.set(null);
    focusSoon(`unlink-${id}`);
  }

  protected cancelUnlink(id: string): void {
    this.unlinking.set(null);
    this.unlinkError.set(null);
    focusSoon(`remove-${id}`);
  }

  private change() {
    this.writer.remember(this.author());
    return { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
  }

  protected async remove(event: Event, c: Ci): Promise<void> {
    event.preventDefault();
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    try {
      await this.api.deleteCi(c.id, this.change());
      await this.router.navigate(['/']);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.deleteError.set(saveErrorText(status, e instanceof ApiError ? e.message : '', 'The deletion'));
    } finally {
      this.busy.set(false);
    }
  }

  protected async unlink(event: Event, r: CiRelationship): Promise<void> {
    event.preventDefault();
    const id = this.id();
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.unlinkError.set(null);
    try {
      await this.api.deleteRelationship(r.id, this.change());
      this.unlinking.set(null);
      this.reason.set('');
      this.ticket.set('');
      this.refresh(id);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.unlinkError.set(saveErrorText(status, e instanceof ApiError ? e.message : '', 'The removal'));
    } finally {
      this.busy.set(false);
    }
  }

  /** Load the relationships and the history again, after a change. */
  protected refresh(id: string): void {
    const ticket = this.latest;
    this.reloads.update((n) => n + 1);
    this.loadSections(id, ticket);
    // A relationship added or removed may change the location of the item.
    this.api.getCi(id).then(
      (ci) => {
        if (ticket === this.latest) {
          this.ci.set(ci);
          // An unlock of a field (the Sources section) may change an attribute.
          this.attributes.set(attributeRows(ci.attrs, this.attrDefs));
        }
      },
      () => undefined, // the item stays as it was read
    );
  }

  private async load(id: string): Promise<void> {
    const ticket = ++this.latest;
    const current = () => ticket === this.latest;
    this.ci.set(null);
    this.attrDefs = [];
    this.failure.set(null);
    this.confirmDelete.set(false);
    this.deleteError.set(null);
    this.confirmRestore.set(false);
    this.restoreError.set(null);
    this.restored.set(null);
    this.unlinking.set(null);
    this.unlinkError.set(null);
    this.origin.set(null);
    this.quick.set(null);
    this.fromSources.set(new Set());
    this.allAttributes.set(false);
    this.exposures.set(0);
    this.changingRel.set(null);
    this.relationships.set({ state: 'loading' });
    this.history.set({ state: 'loading' });
    this.title.setTitle('Configuration item · Cairn');

    const failed = (e: unknown, what: string) => errorText(e instanceof ApiError ? e.status : null, what);
    this.loadSections(id, ticket);

    try {
      const ci = await this.api.getCi(id);
      if (current()) {
        this.ci.set(ci);
        this.attributes.set(attributeRows(ci.attrs, []));
        // The labels and types of the attributes: links and Markdown. Without them, codes and plain text.
        this.api.attributes(ci.class).then(
          (defs) => {
            if (current()) {
              this.attrDefs = defs;
              this.attributes.set(attributeRows(ci.attrs, defs));
            }
          },
          () => undefined,
        );
        // The attributes of the relationship types: labels and list values. Without them, codes and stored values.
        this.api.relationshipRules(ci.class).then(
          (rules) => {
            if (current()) {
              this.relAttributes.set(new Map(rules.map((r) => [r.rel_type, r.attributes ?? []])));
              this.relLabels.set(new Map(rules.map((r) => [`${r.rel_type}|${r.direction}`, r.label])));
            }
          },
          () => undefined,
        );
        this.title.setTitle(`${ci.name} · Cairn`);
      }
    } catch (e) {
      if (current()) {
        this.failure.set(failed(e, e instanceof ApiError && e.status === 404 ? 'This configuration item' : 'The configuration item'));
      }
    }
  }

  private loadSections(id: string, ticket: number): void {
    const current = () => ticket === this.latest;
    const failed = (e: unknown, what: string) => errorText(e instanceof ApiError ? e.status : null, what);
    // In the chunk of the side panel: the first download does not grow. A read that fails shows no link.
    // The page may be gone, or show another item, when the chunk arrives: then nothing is read.
    import('./value-origin')
      .then((m) => (this.alive && current() ? m.sourceFields(this.injector, id) : null))
      .then((fields) => fields && this.alive && current() && this.fromSources.set(fields))
      .catch(() => undefined);
    this.api.relationships(id).then(
      (rels) => {
        if (current()) {
          this.groups.set(groupRelationships(rels));
          this.currentRels.set(rels);
          this.relationships.set({ state: 'ready', value: rels });
        }
      },
      (e: unknown) => current() && this.relationships.set({ state: 'error', message: failed(e, 'The relationships') }),
    );
    Promise.all([this.api.history(id), this.api.contactHistory(id)]).then(
      ([versions, contacts]) => {
        if (current()) {
          const rows = historyRows(versions, contacts);
          this.versions.set([...rows].reverse());
          this.history.set({ state: 'ready', value: rows });
        }
      },
      (e: unknown) => current() && this.history.set({ state: 'error', message: failed(e, 'The history') }),
    );
  }
}

/** The versions of the item, its relationships and its contacts, oldest first. */
function historyRows(versions: Version[], contacts: ContactVersion[]): HistoryRow[] {
  const rows: HistoryRow[] = [
    ...versions.map((v) => ({ key: `${v.kind}:${v.entity_id}:${v.version}`, at: v.at, lines: describeChange(v), change_set: v.change_set })),
    ...contacts.map((v) => ({ key: `contact:${v.contact_id}:${v.version}`, at: v.at, lines: describeContactChange(v), change_set: v.change_set })),
  ];
  return rows.sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
}

/** Why a restore failed, in words: a value another item holds now, or a rule, or the rights (ADR 0027). */
export function restoreErrorText(status: number | null, detail: string): string {
  if (status === 409 && !detail.includes('already')) {
    return 'The item is not deleted any more. Open it again to see it.';
  }
  return saveErrorText(status, detail, 'The item').replace('could not be saved', 'could not be restored');
}

/** Move the focus to an element once the view has drawn it. */
function focusSoon(id: string): void {
  focusWhenDrawn(id);
}
