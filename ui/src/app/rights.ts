import { Injectable, computed, effect, inject, signal, untracked } from '@angular/core';
import { ClassRights } from './api';
import { ApiService } from './api.service';
import { Auth } from './auth';

export type RightAction = ClassRights['actions'][number];

type State = { state: 'none' } | { state: 'loading' } | { state: 'failed' } | { state: 'ready'; byClass: Map<string, Set<RightAction>> };

/**
 * What the signed-in user may do on each class (`GET /me/rights`), so screens show only the actions the API allows.
 * With sign-in off everything is allowed. The API still decides: a hidden button is a convenience, not a check.
 */
@Injectable({ providedIn: 'root' })
export class Rights {
  private readonly auth = inject(Auth);
  private readonly api = inject(ApiService);
  private readonly loaded = signal<State>({ state: 'none' });
  private latest = 0;

  /** True for an administrator, or for everyone with sign-in off: they may change the rights. */
  readonly isAdmin = computed(() => this.auth.mode() === 'open' || (this.auth.user()?.roles ?? []).includes('admin'));

  constructor() {
    effect(() => {
      const open = this.auth.mode() === 'open';
      const user = this.auth.user();
      untracked(() => void this.load(open ? null : (user?.roles ?? [])));
    });
  }

  /**
   * May the user do `action` on items of class `classCode`? Without a class: on at least one class. While the rights
   * load, no; if they cannot be read, the user's roles decide as before (writer roles).
   */
  can(action: RightAction, classCode?: string): boolean {
    if (this.auth.mode() === 'open') {
      return true;
    }
    const current = this.loaded();
    if (current.state === 'failed') {
      return this.auth.canWrite();
    }
    if (current.state !== 'ready') {
      return false;
    }
    if (classCode === undefined) {
      return Array.from(current.byClass.values()).some((actions) => actions.has(action));
    }
    return current.byClass.get(classCode)?.has(action) ?? false;
  }

  /** Read the rights again, after an administrator changed them. */
  reload(): void {
    const roles = this.auth.mode() === 'open' ? null : (this.auth.user()?.roles ?? []);
    void this.load(roles);
  }

  private async load(roles: string[] | null): Promise<void> {
    const ticket = ++this.latest;
    if (roles === null || roles.length === 0) {
      this.loaded.set({ state: 'none' });
      return;
    }
    this.loaded.set({ state: 'loading' });
    try {
      const rights = await this.api.myRights();
      if (ticket === this.latest) {
        this.loaded.set({ state: 'ready', byClass: new Map(rights.map((r) => [r.class, new Set(r.actions)])) });
      }
    } catch {
      if (ticket === this.latest) {
        this.loaded.set({ state: 'failed' });
      }
    }
  }
}
