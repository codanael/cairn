import { DatePipe } from '@angular/common';
import { Component, effect, inject, input, signal, untracked } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { RouterLink } from '@angular/router';
import { Ci, CiRelationship, Version } from './api';
import { ApiError, ApiService } from './api.service';
import {
  RelationshipGroup,
  attributeList,
  describeChange,
  errorText,
  groupRelationships,
  words,
} from './format';

type Section<T> = { state: 'loading' } | { state: 'error'; message: string } | { state: 'ready'; value: T };

@Component({
  selector: 'app-ci-detail',
  imports: [DatePipe, RouterLink],
  template: `
    <p><a routerLink="/">← All configuration items</a></p>

    @if (failure(); as message) {
      <h1>Configuration item</h1>
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (ci(); as c) {
      <h1>{{ c.name }}</h1>
      <dl class="facts">
        <dt>Class</dt>
        <dd>{{ classLabel(c.class) }}</dd>
        <dt>Lifecycle</dt>
        <dd>{{ words(c.lifecycle) }}</dd>
        <dt>Created</dt>
        <dd>{{ c.created_at | date: 'yyyy-MM-dd HH:mm' }}</dd>
        <dt>Last update</dt>
        <dd>{{ c.updated_at | date: 'yyyy-MM-dd HH:mm' }}</dd>
        @if (c.deleted_at) {
          <dt>Deleted</dt>
          <dd>{{ c.deleted_at | date: 'yyyy-MM-dd HH:mm' }}</dd>
        }
      </dl>

      <h2>Attributes</h2>
      @if (attributes().length === 0) {
        <p class="muted">No attributes are recorded.</p>
      } @else {
        <dl class="facts">
          @for (a of attributes(); track a.key) {
            <dt>{{ a.key }}</dt>
            <dd>{{ a.value }}</dd>
          }
        </dl>
      }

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
                  </li>
                }
              </ul>
            </section>
          }
        }
      }

      <h2>History</h2>
      @switch (history().state) {
        @case ('loading') {
          <p class="message" role="status">Loading…</p>
        }
        @case ('error') {
          <p class="message error" role="alert">{{ sectionError(history()) }}</p>
        }
        @default {
          @if (versions().length === 0) {
            <p class="muted">No history is recorded.</p>
          } @else {
            <table>
              <caption class="visually-hidden">
                History of this item, newest first
              </caption>
              <thead>
                <tr>
                  <th scope="col">When</th>
                  <th scope="col">What changed</th>
                  <th scope="col">By</th>
                  <th scope="col">Reason</th>
                </tr>
              </thead>
              <tbody>
                @for (v of versions(); track v.kind + v.entity_id + v.version) {
                  <tr>
                    <td>{{ v.at | date: 'yyyy-MM-dd HH:mm:ss' }}</td>
                    <td>
                      @for (line of describe(v); track $index) {
                        <div [class.change-head]="$first">{{ line }}</div>
                      }
                    </td>
                    <td>{{ v.change_set.actor }}</td>
                    <td>
                      {{ v.change_set.reason ?? '—' }}
                      @if (v.change_set.ticket_ref) {
                        <span class="muted"> ({{ v.change_set.ticket_ref }})</span>
                      }
                    </td>
                  </tr>
                }
              </tbody>
            </table>
          }
        }
      }
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class CiDetail {
  /** The `:id` of the route. */
  readonly id = input.required<string>();

  private readonly api = inject(ApiService);
  private readonly title = inject(Title);

  protected readonly ci = signal<Ci | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly relationships = signal<Section<CiRelationship[]>>({ state: 'loading' });
  protected readonly history = signal<Section<Version[]>>({ state: 'loading' });
  protected readonly groups = signal<RelationshipGroup[]>([]);
  protected readonly versions = signal<Version[]>([]);
  protected readonly attributes = signal<{ key: string; value: string }[]>([]);
  protected readonly words = words;
  private labels = new Map<string, string>();
  private latest = 0;

  constructor() {
    this.api.classes().then(
      (classes) => (this.labels = new Map(classes.map((c) => [c.code, c.label]))),
      () => undefined,
    );
    effect(() => {
      const id = this.id();
      untracked(() => void this.load(id));
    });
  }

  protected classLabel(code: string): string {
    return this.labels.get(code) ?? words(code);
  }

  protected describe(v: Version): string[] {
    return describeChange(v);
  }

  protected sectionError(section: Section<unknown>): string {
    return section.state === 'error' ? section.message : '';
  }

  private async load(id: string): Promise<void> {
    const ticket = ++this.latest;
    const current = () => ticket === this.latest;
    this.ci.set(null);
    this.failure.set(null);
    this.relationships.set({ state: 'loading' });
    this.history.set({ state: 'loading' });
    this.title.setTitle('Configuration item · Cairn');

    const failed = (e: unknown, what: string) => errorText(e instanceof ApiError ? e.status : null, what);

    this.api.relationships(id).then(
      (rels) => {
        if (current()) {
          this.groups.set(groupRelationships(rels));
          this.relationships.set({ state: 'ready', value: rels });
        }
      },
      (e: unknown) => current() && this.relationships.set({ state: 'error', message: failed(e, 'The relationships') }),
    );
    this.api.history(id).then(
      (versions) => {
        if (current()) {
          this.versions.set([...versions].reverse());
          this.history.set({ state: 'ready', value: versions });
        }
      },
      (e: unknown) => current() && this.history.set({ state: 'error', message: failed(e, 'The history') }),
    );
    try {
      const ci = await this.api.getCi(id);
      if (current()) {
        this.ci.set(ci);
        this.attributes.set(attributeList(ci.attrs));
        this.title.setTitle(`${ci.name} · Cairn`);
      }
    } catch (e) {
      if (current()) {
        this.failure.set(failed(e, e instanceof ApiError && e.status === 404 ? 'This configuration item' : 'The configuration item'));
      }
    }
  }
}
