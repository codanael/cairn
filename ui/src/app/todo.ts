import { DatePipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { HomeTodo, Run, Source } from './api';
import { ApiError } from './api.service';
import { errorText } from './format';
import { HomeApi } from './home-api';
import { needText, receivedTotal } from './run-text';
import { NEEDS_ACTION, TodoRow, nothingToDo, todoRows } from './todo-rows';
import { Chart } from './ui/chart';
import { Empty } from './ui/empty';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Section } from './ui/section';
import { Table, TableScroll } from './ui/table';

// "To do" of Data care (UX plan step U15): the page `/todo` and the blocks of Home that show the same things. The
// counts come from one read (`GET /home/todo`), as the person: each is the number of the page of today that lists the
// same things, and each row links there. Nothing is decided here. Loaded on first use.

function failure(e: unknown, what: string): string {
  return errorText(e instanceof ApiError ? e.status : null, what);
}

function n(value: number): string {
  return value.toLocaleString('en');
}

const MORE_STYLE = `.c-todo-more { margin: var(--space-3) 0 0; }`;

/** The runs shown on Home and on To do: the newest that need a person. */
export const RUN_ROWS = 10;

/**
 * The "To do" counts as a row of numbers (Home of Data care): each number is a link to the page that lists the same
 * things. When nothing waits, one sentence says so.
 */
@Component({
  selector: 'app-todo-counts',
  imports: [RouterLink, Chart, Empty, Loading, Message],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: MORE_STYLE,
  template: `
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (todo(); as t) {
      @if (nothing()) {
        <div appEmpty>
          <p class="c-empty__text">Nothing waits for you in the data you may change: no run to approve or failed, no record to review or to link, no possible duplicate and no data quality error.</p>
          <a routerLink="/todo">Open To do</a>
        </div>
      } @else {
        <div appChart>
          <div class="c-tiles" id="home-todo-tiles">
            @for (r of rows(); track r.kind) {
              <div class="c-tile" [attr.data-tile]="r.kind">
                <p class="c-tile__label" [id]="'home-todo-' + r.kind">{{ r.label }}</p>
                <p class="number c-tile__value">
                  <a [routerLink]="r.route" [queryParams]="r.query" [attr.aria-describedby]="'home-todo-' + r.kind">{{ count(r.count) }}</a>
                </p>
              </div>
            }
          </div>
        </div>
        <p class="c-todo-more"><a routerLink="/todo">All of To do</a></p>
      }
    } @else {
      <p appLoading>Loading what waits for you…</p>
    }
  `,
})
export class TodoCounts {
  private readonly home = inject(HomeApi);
  protected readonly todo = signal<HomeTodo | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly rows = computed<TodoRow[]>(() => {
    const t = this.todo();
    return t ? todoRows(t) : [];
  });
  protected readonly nothing = computed(() => {
    const t = this.todo();
    return t !== null && nothingToDo(t);
  });
  protected readonly count = n;

  constructor() {
    this.home.todo().then(
      (t) => this.todo.set(t),
      (e: unknown) => this.error.set(failure(e, 'What waits for you')),
    );
  }
}

/**
 * "Runs that need you": the newest runs waiting for approval (held by the safety stop or not) or failed and the newest
 * of their source, each a link to its page, with its records and why. The filter "Needs action" of Sync runs.
 */
@Component({
  selector: 'app-runs-to-do',
  imports: [RouterLink, DatePipe, Empty, Loading, Message],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: `
    ${MORE_STYLE}
    .c-todo-runs { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--space-2); max-width: 80ch; }
    .c-todo-runs a { font-weight: 600; }
    .c-todo-runs p { margin: 2px 0 0; color: var(--text-muted); }
  `,
  template: `
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (runs(); as list) {
      @if (list.length === 0) {
        <div appEmpty>
          <p class="c-empty__text">No run needs you: none waits for approval, and no source's last run failed.</p>
          <a routerLink="/sync-runs" [queryParams]="{ state: 'all' }">Open the sync runs</a>
        </div>
      } @else {
        <ul class="c-todo-runs" [attr.id]="listId()">
          @for (r of list; track r.id) {
            <li>
              <a [routerLink]="['/sync-runs', r.id]">Run {{ r.id }} of {{ r.source_label }}</a> · {{ records(r) }} · {{ why(r) }}
              <p>
                Started {{ r.started_at | date: 'yyyy-MM-dd HH:mm' : 'UTC' }} UTC
                @if (r.stop_reason) {
                  · {{ r.stop_reason }}
                } @else if (r.state === 'failed' && r.message) {
                  · {{ r.message }}
                }
              </p>
            </li>
          }
        </ul>
        <p class="c-todo-more"><a routerLink="/sync-runs" [queryParams]="{ state: needsAction }">{{ more() ? 'All runs that need action' : 'Open them in Sync runs' }}</a></p>
      }
    } @else {
      <p appLoading>Loading the runs that need you…</p>
    }
  `,
})
export class RunsToDo {
  private readonly home = inject(HomeApi);
  /** The id of the list. */
  readonly listId = input('runs-to-do');
  protected readonly runs = signal<Run[] | null>(null);
  protected readonly more = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly needsAction = NEEDS_ACTION;

  constructor() {
    this.home.runsToDo(RUN_ROWS).then(
      (page) => {
        this.runs.set(page.items);
        this.more.set(page.more);
      },
      (e: unknown) => this.error.set(failure(e, 'The runs that need you')),
    );
  }

  protected records(r: Run): string {
    const total = r.counts?.['records'] ?? receivedTotal(r.received);
    return total === 1 ? '1 record' : `${n(total)} records`;
  }

  protected why(r: Run): string {
    return needText(r) ?? '';
  }
}

/** "Sources with no recent successful run": the sources the daily check found silent, each a link to its page. */
@Component({
  selector: 'app-silent-sources',
  imports: [RouterLink, DatePipe, Empty, Loading, Message],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: `.c-todo-silent { margin: 0; padding-left: var(--space-5); max-width: 80ch; }`,
  template: `
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (silent(); as list) {
      @if (list.length === 0) {
        <div appEmpty>
          <p class="c-empty__text">Every source that is on had a successful run recently.</p>
          <a routerLink="/sources">Open the sources</a>
        </div>
      } @else {
        <ul class="c-todo-silent" [attr.id]="listId()">
          @for (s of list; track s.code) {
            <li>
              <a [routerLink]="['/sources', s.code]">{{ s.label }}</a>: no successful run since
              {{ s.silent_since | date: 'yyyy-MM-dd HH:mm' : 'UTC' }} UTC
            </li>
          }
        </ul>
      }
    } @else {
      <p appLoading>Loading the sources…</p>
    }
  `,
})
export class SilentSources {
  private readonly home = inject(HomeApi);
  /** The id of the list. */
  readonly listId = input('silent-sources');
  protected readonly silent = signal<Source[] | null>(null);
  protected readonly error = signal<string | null>(null);

  constructor() {
    this.home.sources().then(
      (list) => this.silent.set(list.filter((s) => s.kind !== 'manual' && s.silent_since)),
      (e: unknown) => this.error.set(failure(e, 'The sources')),
    );
  }
}

/**
 * The page "To do" (`/todo`, UX plan section 5.6): one row per kind of work with its count, each a link to the page
 * of today that lists the same things; then the runs that need the person and the silent sources. Nothing is decided
 * here.
 */
@Component({
  selector: 'app-todo',
  imports: [RouterLink, Loading, Message, PageHeader, Section, Table, TableScroll, RunsToDo, SilentSources],
  host: { class: 'c-page--detail' },
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <header appPageHeader heading="To do">
      <ng-container ngProjectAs="[pageMeta]">
        <span>What waits for a person in the data you may change. Each row opens the page where you do it.</span>
      </ng-container>
    </header>

    <section appSection id="todo-counts">
      <h2>What waits</h2>
      @if (error(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      } @else if (rows(); as list) {
        <div appTableScroll label="What waits">
          <table appTable id="todo-table">
            <caption class="visually-hidden">What waits for a person, by kind, with the page that lists it</caption>
            <thead>
              <tr>
                <th scope="col">Work</th>
                <th scope="col" class="number">Count</th>
                <th scope="col">Details</th>
              </tr>
            </thead>
            <tbody>
              @for (r of list; track r.kind) {
                <tr [attr.data-kind]="r.kind">
                  <th scope="row"><a [routerLink]="r.route" [queryParams]="r.query">{{ r.label }}</a></th>
                  <td class="number">{{ count(r.count) }}</td>
                  <td class="is-wrap">{{ r.detail }}</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      } @else {
        <p appLoading>Loading what waits…</p>
      }
    </section>

    <section appSection id="todo-runs">
      <h2>Runs that need you</h2>
      <app-runs-to-do listId="todo-run-list" />
    </section>

    <section appSection id="todo-silent">
      <h2>Sources with no recent successful run</h2>
      <app-silent-sources listId="todo-silent-list" />
    </section>
  `,
})
export class Todo {
  private readonly home = inject(HomeApi);
  protected readonly rows = signal<TodoRow[] | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly count = n;

  constructor() {
    this.home.todo().then(
      (t) => this.rows.set(todoRows(t)),
      (e: unknown) => this.error.set(failure(e, 'What waits for you')),
    );
  }
}
