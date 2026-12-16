import { Component, Injectable, effect, inject, input, output, signal, untracked } from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { RouterLink } from '@angular/router';
import { ApiLink, ApiLinks, ApiMap, Graph } from './api';
import { apiMap } from './api/sdk/apiMap.gen';
import { ciApis } from './api/sdk/ciApis.gen';
import { ApiError, ApiService, Change, unwrap } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { CiGraph, GraphFetch } from './ci-graph';
import { saveErrorText } from './edit';
import { errorText, words } from './format';
import { RelAdd } from './rel-add';
import { Rights } from './rights';
import { Dialog } from './ui/dialog';
import { focusWhenDrawn } from './ui/later';

// The "APIs" section of the item page (roadmap 8.10, ADR 0051): on a component, the APIs it provides and consumes,
// with add and remove; on an application, the APIs that its components provide and consume; on an API, its providers,
// where it runs (the instances of its providers and what they run on), its consumers (with the attributes of each
// link) and its other major versions; on an application, a component or an API, the API map: the graph of `provides`
// and `consumes` around it.
// The item page loads this file on first use (`@defer`), so the first download does not grow.

/** The calls of the section. Only this section uses them; writes go through ApiService, as everywhere. */
@Injectable({ providedIn: 'root' })
export class ApisApi {
  private readonly api = inject(ApiService);

  links(ciId: string): Promise<ApiLinks> {
    return unwrap(() => ciApis({ path: { ci_id: ciId } }));
  }

  map(ciId: string, depth: number, maxNodes: number): Promise<ApiMap> {
    return unwrap(() => apiMap({ path: { ci_id: ciId }, query: { depth, max_nodes: maxNodes } }));
  }

  unlink(relId: string, change: Change): Promise<void> {
    return this.api.deleteRelationship(relId, change);
  }
}

/** The API map in the shape of the graph the drawing reads: the column of a node is its `impact_depth`. */
export function mapAsGraph(map: ApiMap): Graph {
  return {
    ci_id: map.ci_id,
    direction: 'impact',
    max_depth: map.max_depth,
    max_nodes: map.max_nodes,
    total: map.total,
    hidden: 0,
    truncated: map.truncated,
    nodes: map.nodes.map((n) => ({ key: n.id, id: n.id, name: n.name, class: n.class, hidden: false, impact_depth: n.layer, dependency_depth: null })),
    edges: map.edges.map((e) => ({ from: e.from, to: e.to, rel_type: e.rel_type, ...(e.attrs ? { attrs: e.attrs } : {}) })),
  };
}

/** "payments-api v2 · version 2", and its lifecycle when it is not active. */
export function apiName(l: { name: string; version_major?: number | null; lifecycle: string }): string {
  const version = l.version_major !== null && l.version_major !== undefined ? ` · version ${l.version_major}` : '';
  const state = l.lifecycle === 'active' ? '' : ` (${words(l.lifecycle).toLowerCase()})`;
  return `${l.name}${version}${state}`;
}

/** The criticality of a consumer: its label, or "Blocking (not set)". */
export function criticalityText(l: ApiLink): string {
  return l.criticality_label ?? 'Blocking (not set)';
}

@Component({
  selector: 'app-ci-apis',
  imports: [Dialog, NgTemplateOutlet, RouterLink, CiGraph, RelAdd, ChangeFields],
  template: `
    <section aria-labelledby="apis-title">
      <h2 id="apis-title">APIs</h2>
      @if (isComponent() || isApi() || isApplication()) {
        @if (loadError(); as message) {
          <p class="message error" role="alert">{{ message }}</p>
        } @else if (data(); as d) {
          @if (isApplication()) {
            <h3 id="apis-app-provides-title">Provides</h3>
            @if (d.provides.length === 0) {
              <p class="muted" id="apis-app-provides-none">No component of this application provides an API.</p>
            } @else {
              <table id="apis-app-provides" aria-labelledby="apis-app-provides-title">
                <thead>
                  <tr>
                    <th scope="col">API</th>
                    <th scope="col">Through</th>
                    <th scope="col">Organization</th>
                    <th scope="col"><span class="visually-hidden">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  @for (l of d.provides; track l.relationship_id) {
                    <tr>
                      <th scope="row"><a [routerLink]="['/cis', l.id]">{{ name(l) }}</a></th>
                      <td>
                        @if (l.via_id) {
                          <a [routerLink]="['/cis', l.via_id]">{{ l.via_name }}</a>
                        } @else {
                          This application
                        }
                      </td>
                      <td>{{ l.organization_name ?? '—' }}</td>
                      <td>
                        @if (!l.via_id) {
                          <ng-container *ngTemplateOutlet="remove; context: { $implicit: l, what: 'provides ' + l.name }" />
                        }
                      </td>
                    </tr>
                  }
                </tbody>
              </table>
            }
            <h3 id="apis-app-consumes-title">Consumes</h3>
            @if (d.consumes.length === 0) {
              <p class="muted" id="apis-app-consumes-none">No component of this application consumes an API.</p>
            } @else {
              <table id="apis-app-consumes" aria-labelledby="apis-app-consumes-title">
                <thead>
                  <tr>
                    <th scope="col">API</th>
                    <th scope="col">Through</th>
                    <th scope="col">Criticality</th>
                    <th scope="col"><span class="visually-hidden">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  @for (l of d.consumes; track l.relationship_id) {
                    <tr>
                      <th scope="row"><a [routerLink]="['/cis', l.id]">{{ name(l) }}</a></th>
                      <td>
                        @if (l.via_id) {
                          <a [routerLink]="['/cis', l.via_id]">{{ l.via_name }}</a>
                        } @else {
                          This application
                        }
                      </td>
                      <td>{{ criticality(l) }}</td>
                      <td>
                        @if (!l.via_id) {
                          <ng-container *ngTemplateOutlet="remove; context: { $implicit: l, what: 'consumes ' + l.name }" />
                        }
                      </td>
                    </tr>
                  }
                </tbody>
              </table>
            }
            <p class="muted">
              The links of a component are changed on the page of the component. Link an API to the application itself
              only when its components are not in Cairn, for example for bought software.
            </p>
            @if (canLink()) {
              <app-rel-add
                [ciId]="ciId()"
                [classCode]="classCode()"
                [labels]="labels()"
                [existing]="existing()"
                prefix="api"
                [only]="apiTypes"
                heading="Add an API this application provides or consumes"
                (added)="afterChange()"
              />
            }
          } @else if (isComponent()) {
            <h3 id="apis-provides-title">Provides</h3>
            @if (d.provides.length === 0) {
              <p class="muted" id="apis-provides-none">This component provides no API.</p>
            } @else {
              <table id="apis-provides" aria-labelledby="apis-provides-title">
                <thead>
                  <tr>
                    <th scope="col">API</th>
                    <th scope="col">Organization</th>
                    <th scope="col"><span class="visually-hidden">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  @for (l of d.provides; track l.relationship_id) {
                    <tr>
                      <th scope="row"><a [routerLink]="['/cis', l.id]">{{ name(l) }}</a></th>
                      <td>{{ l.organization_name ?? '—' }}</td>
                      <td>
                        <ng-container *ngTemplateOutlet="remove; context: { $implicit: l, what: 'provides ' + l.name }" />
                      </td>
                    </tr>
                  }
                </tbody>
              </table>
            }
            <h3 id="apis-consumes-title">Consumes</h3>
            @if (d.consumes.length === 0) {
              <p class="muted" id="apis-consumes-none">This component consumes no API.</p>
            } @else {
              <table id="apis-consumes" aria-labelledby="apis-consumes-title">
                <thead>
                  <tr>
                    <th scope="col">API</th>
                    <th scope="col">Criticality</th>
                    <th scope="col">Protocol</th>
                    <th scope="col">Authentication</th>
                    <th scope="col">Since version</th>
                    <th scope="col">Notes</th>
                    <th scope="col"><span class="visually-hidden">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  @for (l of d.consumes; track l.relationship_id) {
                    <tr>
                      <th scope="row"><a [routerLink]="['/cis', l.id]">{{ name(l) }}</a></th>
                      <td>{{ criticality(l) }}</td>
                      <td>{{ l.protocol ?? '—' }}</td>
                      <td>{{ l.auth ?? '—' }}</td>
                      <td>{{ l.since_version ?? '—' }}</td>
                      <td>{{ l.notes ?? '—' }}</td>
                      <td>
                        <ng-container *ngTemplateOutlet="remove; context: { $implicit: l, what: 'consumes ' + l.name }" />
                      </td>
                    </tr>
                  }
                </tbody>
              </table>
            }
            @if (canLink()) {
              <app-rel-add
                [ciId]="ciId()"
                [classCode]="classCode()"
                [labels]="labels()"
                [existing]="existing()"
                prefix="api"
                [only]="apiTypes"
                heading="Add an API it provides or consumes"
                (added)="afterChange()"
              />
            }
          } @else {
            <h3 id="apis-providers-title">Providers</h3>
            @if (d.providers.length === 0) {
              <p class="message" id="apis-providers-none">
                No component or application is recorded as providing this API. Add the one that exposes it.
              </p>
            } @else {
              <ul id="apis-providers" aria-labelledby="apis-providers-title">
                @for (l of d.providers; track l.relationship_id) {
                  <li>
                    <a [routerLink]="['/cis', l.id]">{{ l.name }}</a>
                    @if (l.class !== 'component') {
                      <span class="muted"> · {{ labels().get(l.class) ?? l.class }}</span>
                    }
                    @if (l.organization_id && l.organization_id !== organizationId()) {
                      <span class="muted"> · {{ l.organization_name ?? 'Another organization' }}</span>
                    }
                  </li>
                }
              </ul>
            }
            @if (canLink()) {
              <app-rel-add
                [ciId]="ciId()"
                [classCode]="classCode()"
                [labels]="labels()"
                [existing]="existing()"
                prefix="apip"
                [only]="providerTypes"
                heading="Add a provider"
                (added)="afterChange()"
              />
            }
            <h3 id="apis-runs-title">Where it runs</h3>
            @if (d.runs_at.length === 0) {
              <p class="muted" id="apis-runs-none">
                No instance of a provider is recorded. Link an instance or a workload to the provider with "is an
                instance of".
              </p>
            } @else {
              <table id="apis-runs" aria-labelledby="apis-runs-title">
                <thead>
                  <tr>
                    <th scope="col">Instance</th>
                    <th scope="col">Environment</th>
                    <th scope="col">Runs on</th>
                    <th scope="col">Provider</th>
                  </tr>
                </thead>
                <tbody>
                  @for (r of d.runs_at; track r.provider_id + r.id) {
                    <tr>
                      <th scope="row">
                        <a [routerLink]="['/cis', r.id]">{{ r.name }}</a>
                        @if (r.lifecycle !== 'active') {
                          <span class="muted"> ({{ state(r.lifecycle) }})</span>
                        }
                      </th>
                      <td>{{ r.environment ?? '—' }}</td>
                      <td>
                        @for (h of r.runs_on; track h.id; let last = $last) {
                          <a [routerLink]="['/cis', h.id]">{{ h.name }}</a>@if (!last) {, }
                        } @empty {
                          —
                        }
                      </td>
                      <td><a [routerLink]="['/cis', r.provider_id]">{{ r.provider_name }}</a></td>
                    </tr>
                  }
                </tbody>
              </table>
            }
            <h3 id="apis-consumers-title">Consumers</h3>
            @if (d.consumers.length === 0) {
              <p class="muted" id="apis-consumers-none">No component you may see is recorded as consuming this API.</p>
            } @else {
              <table id="apis-consumers" aria-labelledby="apis-consumers-title">
                <thead>
                  <tr>
                    <th scope="col">Component</th>
                    <th scope="col">Criticality</th>
                    <th scope="col">Protocol</th>
                    <th scope="col">Authentication</th>
                    <th scope="col">Since version</th>
                    <th scope="col">Notes</th>
                    <th scope="col"><span class="visually-hidden">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  @for (l of d.consumers; track l.relationship_id) {
                    <tr>
                      <th scope="row">
                        <a [routerLink]="['/cis', l.id]">{{ l.name }}</a>
                        @if (l.organization_id && l.organization_id !== organizationId()) {
                          <div class="muted">{{ l.organization_name ?? 'Another organization' }}</div>
                        }
                      </th>
                      <td>{{ criticality(l) }}</td>
                      <td>{{ l.protocol ?? '—' }}</td>
                      <td>{{ l.auth ?? '—' }}</td>
                      <td>{{ l.since_version ?? '—' }}</td>
                      <td>{{ l.notes ?? '—' }}</td>
                      <td>
                        <ng-container *ngTemplateOutlet="remove; context: { $implicit: l, what: l.name + ' consumes this API' }" />
                      </td>
                    </tr>
                  }
                </tbody>
              </table>
            }
            <h3 id="apis-versions-title">Other versions</h3>
            @if (d.versions.length === 0) {
              <p class="muted" id="apis-versions-none">No other version of this API is recorded. Versions share an API code.</p>
            } @else {
              <ul id="apis-versions" aria-labelledby="apis-versions-title">
                @for (v of d.versions; track v.id) {
                  <li><a [routerLink]="['/cis', v.id]">{{ name(v) }}</a></li>
                }
              </ul>
            }
          }
          @if (unlinking() === null && unlinkError(); as message) {
            <p class="message error" role="alert">{{ message }}</p>
          }
        } @else {
          <p class="message" role="status">Loading…</p>
        }
      }

      <h3 id="api-map-title">API map</h3>
      <p class="muted">
        The components and APIs linked to this item by "provides" and "consumes", from left to right as a call goes: a
        provider, its API, then its consumers. A dashed arrow is an optional consumer.
      </p>
      @if (showMap()) {
        <app-ci-graph [ciId]="ciId()" [rootName]="ciName()" direction="impact" [apiMap]="true" [reader]="readMap" />
        <p><button type="button" class="link" (click)="showMap.set(false)">Hide the API map</button></p>
      } @else {
        <p><button type="button" id="api-map-show" (click)="showMap.set(true)">Show the API map</button></p>
      }
    </section>

    <ng-template #remove let-l let-what="what">
      @if (canLink()) {
        @if (unlinking() === l.relationship_id) {
          <dialog appDialog [labelledby]="'api-unlink-' + l.relationship_id" (cancelled)="unlinking.set(null)">
            <form class="edit confirm" (submit)="unlink($event, l)" novalidate [attr.aria-labelledby]="'api-unlink-' + l.relationship_id">
              <h4 [id]="'api-unlink-' + l.relationship_id" tabindex="-1">Remove "{{ what }}"?</h4>
              @if (unlinkError(); as message) {
                <p class="message error" role="alert">{{ message }}</p>
              }
              <app-change-fields prefix="au" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
              <div class="actions">
                <button type="submit" class="danger" [disabled]="busy()">Remove</button>
                <button type="button" (click)="unlinking.set(null)">Cancel</button>
              </div>
            </form>
          </dialog>
        } @else {
          <button type="button" class="link" [id]="'api-remove-' + l.relationship_id" [attr.aria-label]="'Remove: ' + what" (click)="askUnlink(l.relationship_id)">Remove</button>
        }
      }
    </ng-template>
  `,
})
export class CiApisPanel {
  private readonly api = inject(ApisApi);
  private readonly rights = inject(Rights);
  private readonly writer = inject(Author);

  readonly ciId = input.required<string>();
  readonly ciName = input('');
  readonly classCode = input.required<string>();
  readonly isComponent = input(false);
  readonly isApi = input(false);
  readonly isApplication = input(false);
  /** The owner organization of the item: an item of another organization says whose it is. */
  readonly organizationId = input<string | null | undefined>(null);
  /** The labels of the classes, by code. */
  readonly labels = input<Map<string, string>>(new Map());
  /** The item is live and the user may link it. */
  readonly mayLink = input(false);
  /** Emitted after a link was added or removed, so the page shows its relationships again. */
  readonly changed = output();

  protected readonly apiTypes = ['provides', 'consumes'];
  protected readonly providerTypes = ['provides'];
  protected readonly data = signal<ApiLinks | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly showMap = signal(false);
  protected readonly unlinking = signal<string | null>(null);
  protected readonly unlinkError = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly name = apiName;
  protected readonly criticality = criticalityText;
  protected readonly state = (lifecycle: string): string => words(lifecycle).toLowerCase();
  protected readonly readMap: GraphFetch = (id, depth, maxNodes) => this.api.map(id, depth, maxNodes).then(mapAsGraph);
  /** The number of the last query asked: an answer for another item is dropped. */
  private asked = 0;

  constructor() {
    effect(() => {
      const id = this.ciId();
      const wanted = this.isComponent() || this.isApi() || this.isApplication();
      untracked(() => {
        this.data.set(null);
        this.loadError.set(null);
        this.showMap.set(false);
        this.unlinking.set(null);
        if (wanted) {
          void this.load(id);
        }
      });
    });
  }

  protected canLink(): boolean {
    return this.mayLink() && this.rights.can('link');
  }

  /** The links of this item, so the add form does not offer them again. */
  protected existing(): { rel_type: string; ci: { id: string } }[] {
    const d = this.data();
    return d
      ? [
          ...d.provides.filter((l) => !l.via_id).map((l) => ({ rel_type: 'provides', ci: { id: l.id } })),
          ...d.consumes.filter((l) => !l.via_id).map((l) => ({ rel_type: 'consumes', ci: { id: l.id } })),
          ...d.providers.map((l) => ({ rel_type: 'provides', ci: { id: l.id } })),
        ]
      : [];
  }

  protected askUnlink(id: string): void {
    this.unlinking.set(id);
    this.unlinkError.set(null);
    focusWhenDrawn(`api-unlink-${id}`);
  }

  protected async unlink(event: Event, l: ApiLink): Promise<void> {
    event.preventDefault();
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.writer.remember(this.author());
    try {
      await this.api.unlink(l.relationship_id, { actor: this.author(), reason: this.reason(), ticket: this.ticket() });
      this.unlinking.set(null);
      this.reason.set('');
      this.ticket.set('');
      this.afterChange();
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.unlinkError.set(saveErrorText(status, e instanceof ApiError ? e.message : '', 'The removal'));
    } finally {
      this.busy.set(false);
    }
  }

  protected afterChange(): void {
    void this.load(this.ciId());
    this.changed.emit();
  }

  private async load(id: string): Promise<void> {
    const asked = ++this.asked;
    try {
      const found = await this.api.links(id);
      if (asked !== this.asked) return;
      this.data.set(found);
    } catch (e) {
      if (asked !== this.asked) return;
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The APIs of this item'));
    }
  }
}
