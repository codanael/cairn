import { DatePipe } from '@angular/common';
import { Component, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Right, RightChange, RightsMatrix } from './api';
import { ApiError } from './api.service';
import { AccessApi } from './access-api';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { saveErrorText } from './edit';
import { errorText } from './format';
import { RightAction, Rights } from './rights';
import { FormActions } from './ui/form-actions';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Section } from './ui/section';
import { Table, TableScroll } from './ui/table';
import { Icon } from './ui/icon';
import { chevronDown } from './ui/icons/chevron-down';
import { chevronRight } from './ui/icons/chevron-right';

/** The stored rights, by `role|class|action`. */
type Draft = Map<string, boolean>;

function key(role: string, cls: string, action: string): string {
  return `${role}|${cls}|${action}`;
}

function draftOf(rules: Right[]): Draft {
  return new Map(rules.map((r) => [key(r.role, r.class, r.action), r.allowed]));
}

/** The right that counts for a role, class and action: its own, else the nearest parent's, else no. */
export function effectiveRight(draft: Draft, parents: Map<string, string | null>, role: string, cls: string | null, action: string): boolean {
  for (let c = cls; c !== null && c !== undefined; c = parents.get(c) ?? null) {
    const own = draft.get(key(role, c, action));
    if (own !== undefined) {
      return own;
    }
  }
  return false;
}

/** The classes a folded matrix shows: the top level (the root and the classes right under it), and the subclasses of the open branches. */
export function shownClasses<T extends { code: string; parent: string | null; depth: number }>(classes: readonly T[], open: ReadonlySet<string>): T[] {
  const byCode = new Map(classes.map((c) => [c.code, c]));
  const visible = (c: T): boolean => {
    if (c.depth <= 1) {
      return true;
    }
    const parent = c.parent === null ? undefined : byCode.get(c.parent);
    return parent !== undefined && open.has(parent.code) && visible(parent);
  };
  return classes.filter(visible);
}

/** The classes that have subclasses, by code. */
export function branches(classes: readonly { parent: string | null; depth: number }[]): Set<string> {
  return new Set(classes.filter((c) => c.parent !== null && c.depth >= 2).map((c) => c.parent as string));
}

/**
 * How many rights of `role` are set on the classes under `cls` (not on `cls` itself), so a folded branch can say that
 * a subclass has rights of its own (review of U17).
 */
export function ownRightsBelow(draft: ReadonlyMap<string, boolean>, parents: ReadonlyMap<string, string | null>, role: string, cls: string): number {
  let count = 0;
  for (const k of draft.keys()) {
    const [r, c] = k.split('|');
    if (r !== role) {
      continue;
    }
    for (let p = parents.get(c) ?? null; p !== null; p = parents.get(p) ?? null) {
      if (p === cls) {
        count++;
        break;
      }
    }
  }
  return count;
}

/** "1 own right below", "2 own rights below". */
export function ownRightsText(count: number): string {
  return count === 1 ? '1 own right below' : `${count} own rights below`;
}

/** A change of the history, in words: "No → Yes", "Inherited → No". */
export function changeText(change: RightChange): string {
  const word = (v: boolean | null) => (v === null ? 'Inherited' : v ? 'Yes' : 'No');
  return `${word(change.old_allowed)} → ${word(change.new_allowed)}`;
}

/**
 * The rights of every role on every class (`/rights`). Administrators change them here; others read them. The classes
 * are folded to the top level (UX plan step U17): a class with subclasses opens with its button; a folded class keeps
 * its rights, and saving saves them all. A cell that keeps the right of the class above is quiet.
 */
@Component({
  selector: 'app-rights-page',
  imports: [DatePipe, ChangeFields, FormActions, Icon, Loading, Message, PageHeader, RouterLink, Section, Table, TableScroll],
  host: { class: 'c-page--detail' },
  styles: `
    .c-rights { width: auto; min-width: min(100%, 640px); }
    .c-rights td { padding: 0 var(--space-2); }
    .c-rights select { min-width: 0; padding: 1px var(--space-1); line-height: 20px; }
    .c-rights__readers { margin: 0 0 var(--space-4); }
    .c-rights__change { display: grid; gap: var(--space-4); max-width: var(--content-form); margin-top: var(--space-8); }
    .c-rights__change app-change-fields { display: grid; gap: var(--space-4); }
    .c-rights__change > .c-message { margin: 0; }
    form + .c-section { margin-top: var(--space-10); }
    .c-rights__saved { margin: 0; color: var(--success-text); }
    .c-rights__tools { margin: 0 0 var(--space-4); max-width: var(--content-prose); color: var(--text-muted); }
    .c-rights__below { margin-left: var(--space-2); color: var(--text-muted); font-weight: normal; }
    .c-rights__fold { display: inline-flex; align-items: center; gap: var(--space-1); font-weight: inherit; color: var(--text); text-align: left; }
    /* A cell that keeps the right of the class above says so quietly; a right of its own stands out. */
    .c-rights select.c-rights__inherited { color: var(--text-muted); border-color: var(--border-subtle); }
  `,
  template: `
    <header appPageHeader heading="Rights">
      <ng-container ngProjectAs="[pageMeta]">
        <span>
          What each role may do on the items of each class. A right set on a class also counts for the classes under it, unless they have their own.
          Who may change the items of which organization is set on the <a routerLink="/access">Access by organization</a> page.
        </span>
      </ng-container>
    </header>
    @if (failure(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (matrix(); as m) {
      @if (readers().length > 0) {
        <p class="c-rights__readers">{{ readers() }}: read everything, change nothing.</p>
      }
      <p class="c-rights__tools">
        Classes are folded to the top level: open a class to see the classes under it.
        <button type="button" class="link" id="rights-open-all" (click)="openAll(!allOpen())">{{ allOpen() ? 'Fold all classes' : 'Open all classes' }}</button>
      </p>
      <form (submit)="save($event)" novalidate>
        @for (role of writers(); track role.code) {
          <section appSection [id]="'role-section-' + role.code">
            <h2 [id]="'role-' + role.code">{{ role.label }}</h2>
            <div appTableScroll [label]="'Rights of the role ' + role.label">
              <table appTable class="c-rights">
                <caption class="visually-hidden">
                  Rights of the role {{ role.label }}
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Class</th>
                    @for (a of m.actions; track a.code) {
                      <th scope="col">{{ a.label }}</th>
                    }
                  </tr>
                </thead>
                <tbody>
                  @for (c of shown(); track c.code) {
                    <tr>
                      <th scope="row" [style.padding-left.px]="12 + c.depth * 16">
                        @if (hasBranch(c.code)) {
                          <button
                            type="button"
                            class="link c-rights__fold"
                            [attr.aria-expanded]="isOpen(c.code)"
                            [attr.aria-label]="'Classes under ' + c.label + ', ' + role.label + (belowText(role.code, c.code) ? ', ' + belowText(role.code, c.code) : '')"
                            (click)="toggleBranch(c.code)"
                          >
                            <app-icon [icon]="isOpen(c.code) ? chevronDown : chevronRight" size="sm" />{{ c.label }}
                            @if (belowText(role.code, c.code); as below) {
                              <span class="c-rights__below t-small">{{ below }}</span>
                            }
                          </button>
                        } @else {
                          {{ c.label }}
                        }
                      </th>
                      @for (a of m.actions; track a.code) {
                        <td>
                          @if (rights.isAdmin()) {
                            <select
                              #cell
                              [class.c-rights__inherited]="own(role.code, c.code, a.code) === undefined"
                              [attr.aria-label]="role.label + ', ' + c.label + ', ' + a.label"
                              (change)="setCell(role.code, c.code, a.code, cell.value)"
                            >
                              <option value="" [selected]="own(role.code, c.code, a.code) === undefined">
                                Inherited: {{ inherited(role.code, c.code, a.code) ? 'yes' : 'no' }}
                              </option>
                              <option value="yes" [selected]="own(role.code, c.code, a.code) === true">Yes</option>
                              <option value="no" [selected]="own(role.code, c.code, a.code) === false">No</option>
                            </select>
                          } @else {
                            <span [class.muted]="own(role.code, c.code, a.code) === undefined">
                              {{ allowed(role.code, c.code, a.code) ? 'Yes' : 'No' }}
                            </span>
                          }
                        </td>
                      }
                    </tr>
                  }
                </tbody>
              </table>
            </div>
          </section>
        }
        @if (rights.isAdmin()) {
          <div class="c-rights__change">
            @if (saveError(); as message) {
              <p appMessage kind="error" role="alert">{{ message }}</p>
            }
            <app-change-fields prefix="r" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
          </div>
          <div appFormActions [sticky]="true">
            <button type="submit" class="primary" [disabled]="saving()">Save the rights</button>
            @if (saved()) {
              <p class="c-rights__saved" role="status">The rights are saved.</p>
            }
          </div>
        }
      </form>

      <section appSection id="changes">
        <h2>Recent changes</h2>
        @if (history().length === 0) {
          <p class="muted">The rights have not been changed yet.</p>
        } @else {
          <div appTableScroll label="Recent changes of rights">
            <table appTable>
              <caption class="visually-hidden">
                Recent changes of rights, newest first
              </caption>
              <thead>
                <tr>
                  <th scope="col">When</th>
                  <th scope="col">Role</th>
                  <th scope="col">Class</th>
                  <th scope="col">Action</th>
                  <th scope="col">Change</th>
                  <th scope="col">By</th>
                  <th scope="col">Reason</th>
                </tr>
              </thead>
              <tbody>
                @for (h of history(); track $index) {
                  <tr>
                    <td>{{ h.at | date: 'yyyy-MM-dd HH:mm:ss' }}</td>
                    <td>{{ roleLabel(h.role) }}</td>
                    <td>{{ classLabel(h.class) }}</td>
                    <td>{{ actionLabel(h.action) }}</td>
                    <td>{{ change(h) }}</td>
                    <td>{{ h.actor }}</td>
                    <td class="is-wrap">{{ h.reason ?? '—' }}</td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
        }
      </section>
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class RightsPage {
  private readonly access = inject(AccessApi);
  private readonly writer = inject(Author);
  protected readonly rights = inject(Rights);

  protected readonly matrix = signal<RightsMatrix | null>(null);
  protected readonly draft = signal<Draft>(new Map());
  protected readonly history = signal<RightChange[]>([]);
  protected readonly failure = signal<string | null>(null);
  protected readonly saveError = signal<string | null>(null);
  protected readonly saving = signal(false);
  protected readonly saved = signal(false);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly change = changeText;
  protected readonly chevronDown = chevronDown;
  protected readonly chevronRight = chevronRight;

  protected readonly writers = computed(() => (this.matrix()?.roles ?? []).filter((r) => r.can_write));
  protected readonly readers = computed(() =>
    (this.matrix()?.roles ?? [])
      .filter((r) => !r.can_write)
      .map((r) => r.label)
      .join(', '),
  );
  /** The classes whose subclasses show, the same in the table of every role. */
  protected readonly open = signal<ReadonlySet<string>>(new Set());
  private readonly withBranch = computed(() => branches(this.matrix()?.classes ?? []));
  protected readonly shown = computed(() => shownClasses(this.matrix()?.classes ?? [], this.open()));
  protected readonly allOpen = computed(() => [...this.withBranch()].every((c) => this.open().has(c)));
  private readonly parents = computed(() => new Map((this.matrix()?.classes ?? []).map((c) => [c.code, c.parent])));

  constructor() {
    void this.load();
  }

  protected hasBranch(code: string): boolean {
    return this.withBranch().has(code);
  }

  protected isOpen(code: string): boolean {
    return this.open().has(code);
  }

  protected toggleBranch(code: string): void {
    const next = new Set(this.open());
    if (!next.delete(code)) {
      next.add(code);
    }
    this.open.set(next);
  }

  protected openAll(open: boolean): void {
    this.open.set(open ? new Set(this.withBranch()) : new Set());
  }

  /** On a folded branch, how many rights of the role its subclasses have of their own; empty when open or none. */
  protected belowText(role: string, cls: string): string {
    if (this.isOpen(cls)) {
      return '';
    }
    const count = ownRightsBelow(this.draft(), this.parents(), role, cls);
    return count > 0 ? ownRightsText(count) : '';
  }

  protected own(role: string, cls: string, action: string): boolean | undefined {
    return this.draft().get(key(role, cls, action));
  }

  protected allowed(role: string, cls: string, action: string): boolean {
    return effectiveRight(this.draft(), this.parents(), role, cls, action);
  }

  protected inherited(role: string, cls: string, action: string): boolean {
    return effectiveRight(this.draft(), this.parents(), role, this.parents().get(cls) ?? null, action);
  }

  protected setCell(role: string, cls: string, action: RightAction, value: string): void {
    this.saved.set(false);
    this.draft.update((d) => {
      const next = new Map(d);
      const k = key(role, cls, action);
      if (value === '') {
        next.delete(k);
      } else {
        next.set(k, value === 'yes');
      }
      return next;
    });
  }

  protected roleLabel(code: string): string {
    return this.matrix()?.roles.find((r) => r.code === code)?.label ?? code;
  }

  protected classLabel(code: string): string {
    return this.matrix()?.classes.find((c) => c.code === code)?.label ?? code;
  }

  protected actionLabel(code: string): string {
    return this.matrix()?.actions.find((a) => a.code === code)?.label ?? code;
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    if (this.saving()) {
      return;
    }
    this.saving.set(true);
    this.saved.set(false);
    this.saveError.set(null);
    const rules: Right[] = Array.from(this.draft(), ([k, allowed]) => {
      const [role, cls, action] = k.split('|');
      return { role, class: cls, action: action as RightAction, allowed };
    });
    this.writer.remember(this.author());
    try {
      const version = this.matrix()?.version ?? 0;
      const matrix = await this.access.setRights(rules, version, { actor: this.author(), reason: this.reason(), ticket: this.ticket() });
      this.show(matrix);
      this.saved.set(true);
      this.reason.set('');
      this.ticket.set('');
      this.rights.reload();
      void this.loadHistory();
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.saveError.set(
        status === 409
          ? 'Someone else changed the rights since you opened this page. Your changes are not saved. Reload the page to see the new rights.'
          : saveErrorText(status, e instanceof ApiError ? e.message : '', 'The rights'),
      );
    } finally {
      this.saving.set(false);
    }
  }

  private show(matrix: RightsMatrix): void {
    this.matrix.set(matrix);
    this.draft.set(draftOf(matrix.rules));
  }

  private async load(): Promise<void> {
    try {
      this.show(await this.access.rights());
    } catch (e) {
      this.failure.set(errorText(e instanceof ApiError ? e.status : null, 'The rights'));
      return;
    }
    await this.loadHistory();
  }

  private async loadHistory(): Promise<void> {
    try {
      this.history.set(await this.access.rightsHistory());
    } catch {
      this.history.set([]);
    }
  }
}
