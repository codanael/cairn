import { Injectable, computed, effect, inject, signal, untracked } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { Ci, ClassRights, MyOrganization, MyOrganizations } from './api';
import { ApiService } from './api.service';
import { Auth } from './auth';

export type RightAction = ClassRights['actions'][number];

type State = { state: 'none' } | { state: 'loading' } | { state: 'failed' } | { state: 'ready'; byClass: Map<string, Set<RightAction>> };
type Scope = { state: 'none' } | { state: 'loading' } | { state: 'failed' } | { state: 'ready'; mine: MyOrganizations };

/** True for a level that lets the user change the items of an organization. */
export function writes(level: MyOrganization['level'] | undefined): boolean {
  return level === 'write' || level === 'overseer';
}

/**
 * What the signed-in user may do on each class (`GET /me/rights`), so screens show only the actions the API allows.
 * With sign-in off everything is allowed. The API still decides: a hidden button is a convenience, not a check.
 */
@Injectable({ providedIn: 'root' })
export class Rights {
  private readonly auth = inject(Auth);
  private readonly api = inject(ApiService);
  private readonly loaded = signal<State>({ state: 'none' });
  private readonly scope = signal<Scope>({ state: 'none' });
  private latest = 0;
  private pending: Promise<void> = Promise.resolve();

  /** True for an administrator, or for everyone with sign-in off: they may change the rights. */
  readonly isAdmin = computed(() => this.auth.mode() === 'open' || (this.auth.user()?.roles ?? []).includes('admin'));

  /**
   * The organizations whose items the user may change (`GET /me/organizations`), or null when there is no limit: sign-in
   * off, an administrator, the check turned off, or the scope cannot be read (the API still decides).
   */
  readonly writableOrganizations = computed<MyOrganization[] | null>(() => {
    const current = this.scope();
    if (this.auth.mode() === 'open' || current.state !== 'ready' || current.mine.all) {
      return null;
    }
    return current.mine.organizations.filter((o) => writes(o.level));
  });

  /**
   * The active organizations the user reads (`GET /me/organizations`), shared ones included (`shared_read`); empty
   * with sign-in off, while they load, or when they cannot be read.
   */
  readonly readOrganizations = computed<readonly MyOrganization[]>(() => {
    const current = this.scope();
    return current.state === 'ready' ? current.mine.organizations : [];
  });

  /**
   * True while `GET /me/organizations` has not answered yet for a signed-in person with a role (the organization scope
   * of the address applies meanwhile, so the first page does not load twice).
   */
  readonly organizationsPending = computed(() => {
    const state = this.scope().state;
    const roles = this.roles();
    return state === 'loading' || (state === 'none' && roles !== null && roles.length > 0);
  });

  /** The organization a new item gets when the user does not choose: their only write grant. */
  readonly defaultOrganization = computed(() => {
    const current = this.scope();
    return current.state === 'ready' ? (current.mine.default_organization_id ?? null) : null;
  });

  constructor() {
    effect(() => {
      const open = this.auth.mode() === 'open';
      const user = this.auth.user();
      untracked(() => (this.pending = this.load(open ? null : (user?.roles ?? []))));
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

  /**
   * May the user change the items of organization `orgId`? Without an id: of at least one organization. While the
   * scope loads, no; if it cannot be read, yes (the API decides).
   */
  canWriteOrg(orgId?: string | null): boolean {
    if (this.auth.mode() === 'open') {
      return true;
    }
    const current = this.scope();
    if (current.state === 'failed') {
      return true;
    }
    if (current.state !== 'ready') {
      return false;
    }
    if (current.mine.all) {
      return true;
    }
    const writable = current.mine.organizations.filter((o) => writes(o.level));
    return orgId === undefined ? writable.length > 0 : writable.some((o) => o.id === orgId);
  }

  /** Read the rights again, after an administrator changed them. */
  reload(): void {
    this.pending = this.load(this.roles());
  }

  /** Resolves once the user's rights are read, or could not be read, so `can()` gives its final answer. */
  async settled(): Promise<void> {
    const roles = this.roles();
    if (roles !== null && roles.length > 0 && this.loaded().state === 'none') {
      this.reload(); // the effect has not run yet
    }
    while (this.loaded().state === 'loading' || this.scope().state === 'loading') {
      await this.pending;
    }
  }

  private roles(): string[] | null {
    return this.auth.mode() === 'open' ? null : (this.auth.user()?.roles ?? []);
  }

  private async load(roles: string[] | null): Promise<void> {
    const ticket = ++this.latest;
    if (roles === null || roles.length === 0) {
      this.loaded.set({ state: 'none' });
      this.scope.set({ state: 'none' });
      return;
    }
    this.loaded.set({ state: 'loading' });
    this.scope.set({ state: 'loading' });
    await Promise.all([this.loadClasses(ticket), this.loadScope(ticket)]);
  }

  private async loadScope(ticket: number): Promise<void> {
    try {
      const mine = await this.api.myOrganizations();
      if (ticket === this.latest) {
        this.scope.set({ state: 'ready', mine });
      }
    } catch {
      if (ticket === this.latest) {
        this.scope.set({ state: 'failed' });
      }
    }
  }

  private async loadClasses(ticket: number): Promise<void> {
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

/**
 * Guard of `/cis/:id/edit`: users who may not change items of the CI's class, or of its organization, go to the CI page
 * instead. When the CI cannot be read, the form opens and says why.
 */
export const mayUpdateCi: CanActivateFn = async (route) => {
  const rights = inject(Rights);
  const api = inject(ApiService);
  const router = inject(Router);
  const id = route.paramMap.get('id') ?? '';
  let ci: Ci;
  try {
    ci = await api.getCi(id);
  } catch {
    return true;
  }
  await rights.settled();
  return (rights.can('update', ci.class) && rights.canWriteOrg(ci.organization_id)) || router.createUrlTree(['/cis', id]);
};
