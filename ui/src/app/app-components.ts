import { Component, Injectable, effect, inject, input, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { AppComponent, AppComponents, ComponentIdentifier, ComponentInstance } from './api';
import { appComponents } from './api/sdk/appComponents.gen';
import { ApiError, unwrap } from './api.service';
import { errorText, words } from './format';
import { Rights } from './rights';

// The "Components" section of the page of an application (roadmap 8.1, ADR 0049): the parts of the application that
// are built and deployed (a back end, a front end, a batch), with their keys in the delivery tools and their
// instances. The item page loads this file on first use (`@defer`), so the first download does not grow.

/** The read of the components of an application. Only this section uses it. */
@Injectable({ providedIn: 'root' })
export class ComponentsApi {
  components(ciId: string): Promise<AppComponents> {
    return unwrap(() => appComponents({ path: { ci_id: ciId } }));
  }
}

/** "Back end · Java · Maven"; the parts that are not recorded are left out; null when none is. */
export function componentFacts(c: AppComponent): string | null {
  const parts = [c.kind, c.language, c.build_tool].filter((p): p is string => !!p);
  return parts.length > 0 ? parts.join(' · ') : null;
}

/** "Git URL: https://git.example/pay/api.git". */
export function keyText(i: ComponentIdentifier): string {
  return `${i.kind_label}: ${i.value}`;
}

/** What follows the name of an instance: " · production", " · OpenShift workload", and its lifecycle when it is not active. */
export function instanceDetail(i: ComponentInstance, classLabel: (code: string) => string): string {
  const where = i.environment ? i.environment : classLabel(i.class);
  const state = i.lifecycle === 'active' ? '' : ` (${words(i.lifecycle).toLowerCase()})`;
  return ` · ${where}${state}`;
}

@Component({
  selector: 'app-app-components',
  imports: [RouterLink],
  template: `
    <section aria-labelledby="components-title">
      <h2 id="components-title">Components</h2>
      @if (loadError(); as message) {
        <p class="message error" role="alert">{{ message }}</p>
      } @else if (data(); as d) {
        @if (d.components.length === 0) {
          <p class="muted" id="components-none">
            No components are recorded. A component is a part of the application that is built and deployed, such as
            a back end, a front end or a batch.
          </p>
        } @else {
          <table id="components">
            <caption class="visually-hidden">Components of this application and their instances</caption>
            <thead>
              <tr>
                <th scope="col">Component</th>
                <th scope="col">Kind</th>
                <th scope="col">Keys</th>
                <th scope="col">Instances</th>
              </tr>
            </thead>
            <tbody>
              @for (c of d.components; track c.id) {
                <tr>
                  <th scope="row">
                    <a [routerLink]="['/cis', c.id]">{{ c.name }}</a>
                    @if (c.organization_id && c.organization_id !== organizationId()) {
                      <div class="muted">{{ c.organization_name ?? 'Another organization' }}</div>
                    }
                    @if (c.repository_path) {
                      <div class="muted">Folder {{ c.repository_path }}</div>
                    }
                  </th>
                  <td>{{ facts(c) ?? '—' }}</td>
                  <td>
                    @for (i of c.identifiers; track i.kind + i.value) {
                      <div>{{ key(i) }}</div>
                    } @empty {
                      —
                    }
                  </td>
                  <td>
                    @for (i of c.instances; track i.id) {
                      <div><a [routerLink]="['/cis', i.id]">{{ i.name }}</a>{{ detail(i) }}</div>
                    } @empty {
                      <span class="muted">No instance is recorded.</span>
                    }
                  </td>
                </tr>
              }
            </tbody>
          </table>
          @if (d.other_instances.length > 0) {
            <p id="components-other">Instances of this application that are not linked to one of its components:</p>
            <ul>
              @for (i of d.other_instances; track i.id) {
                <li><a [routerLink]="['/cis', i.id]">{{ i.name }}</a>{{ detail(i) }}</li>
              }
            </ul>
          }
        }
        @if (canCreate()) {
          <p class="muted">
            <a routerLink="/cis/new" [queryParams]="{ class: 'component' }">New component</a>. Then add it to this
            application with the relationship "contains · Component", and link each instance to it with "is an
            instance of".
          </p>
        }
      } @else {
        <p class="message" role="status">Loading…</p>
      }
    </section>
  `,
})
export class AppComponentsPanel {
  private readonly api = inject(ComponentsApi);
  private readonly rights = inject(Rights);

  readonly ciId = input.required<string>();
  /** The owner organization of the application: a component of another organization says whose it is. */
  readonly organizationId = input<string | null | undefined>(null);
  /** The labels of the classes, by code. */
  readonly labels = input<ReadonlyMap<string, string>>(new Map());

  protected readonly data = signal<AppComponents | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly facts = componentFacts;
  protected readonly key = keyText;
  /** The number of the last query asked: an answer for another item is dropped. */
  private asked = 0;

  constructor() {
    effect(() => {
      const id = this.ciId();
      untracked(() => {
        this.data.set(null);
        this.loadError.set(null);
        void this.load(id);
      });
    });
  }

  protected canCreate(): boolean {
    return this.rights.can('create', 'component');
  }

  protected detail(i: ComponentInstance): string {
    return instanceDetail(i, (code) => this.labels().get(code) ?? words(code));
  }

  private async load(id: string): Promise<void> {
    const asked = ++this.asked;
    try {
      const found = await this.api.components(id);
      if (asked !== this.asked) return;
      this.data.set(found);
    } catch (e) {
      if (asked !== this.asked) return;
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The components of this application'));
    }
  }
}
