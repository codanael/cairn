import { Injectable, Injector, computed, effect, inject, signal, untracked } from '@angular/core';
import { DefaultUrlSerializer, Router, RoutesRecognized, UrlTree } from '@angular/router';
import { MyOrganization } from './api';
import type { OrganizationChoice } from './party';
import { Rights } from './rights';

/**
 * The organization scope of the top bar (UX plan step U18, idea 13): the organizations a person who reads more than
 * one chose to look at. It is kept in the address, `?org=<id>,<id>`, and every internal address carries it: the
 * router's serializer adds it to each address that has no `org` (links, `router.navigate`, the address bar), so a
 * page needs no code to keep it. Shared organizations (`shared_read`, the shared IT infrastructure) are always shown:
 * the API adds them to the scope.
 *
 * Why not the key `organization`: it is the filter of a page (one organization, exactly that one) on the item list,
 * the vulnerabilities, the patches, data quality, people and teams; people and teams read it as "the people of this
 * organization". Carried to every page, it would set these filters. The filter of a page follows the scope instead: it
 * offers only the organizations of the scope (`withinScope`), and a new scope clears it (`SCOPED_PAGES`).
 */
export const SCOPE_PARAM = 'org';

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** The ids of a value of `?org=`, in lower case (an address may hold them in upper case), each once; bad ones left out. */
export function scopeOf(value: string | null | undefined): string[] {
  const ids = (value ?? '').split(',').map((v) => v.trim().toLowerCase());
  return [...new Set(ids.filter((v) => UUID.test(v)))];
}

/**
 * The pages whose lists follow the scope (they send it to the API): the item list, the vulnerabilities and the page of
 * a CVE, the patches and the page of an advisory, data quality and the page of a rule. A new scope clears their own
 * organization filter. Other pages do not follow it yet (docs/design-system/layout.md, "Organization scope").
 */
export const SCOPED_PAGES: readonly string[] = ['/', '/vulnerabilities', '/patches', '/quality'];

/** True when the page at this path follows the scope. */
export function followsScope(path: string): boolean {
  const bare = path.split(/[?#]/)[0] || '/';
  return SCOPED_PAGES.some((p) => bare === p || (p !== '/' && bare.startsWith(`${p}/`)));
}

/**
 * The choices of the organization filter of a page, within the scope: the organizations of the scope, those under
 * them, and the shared ones. All of them without a scope. `choices` is the tree, depth first (`organizationChoices`).
 */
export function withinScope(choices: readonly OrganizationChoice[], scope: readonly string[], shared: readonly string[]): OrganizationChoice[] {
  if (scope.length === 0) {
    return [...choices];
  }
  const chosen = new Set(scope);
  const always = new Set(shared);
  const out: OrganizationChoice[] = [];
  const path: { depth: number; inside: boolean }[] = [];
  for (const c of choices) {
    const depth = c.depth ?? 0;
    while (path.length > 0 && path[path.length - 1].depth >= depth) {
      path.pop();
    }
    const inside = chosen.has(c.id) || (path.length > 0 && path[path.length - 1].inside);
    path.push({ depth, inside });
    if (inside || always.has(c.id)) {
      out.push(c);
    }
  }
  return out;
}

/** The words of a filter that names an organization the list of choices does not hold. */
export const UNKNOWN_ORGANIZATION = 'Another organization (inactive or unknown)';

/**
 * The choices of the organization filter of a page: those within the scope (`withinScope`), and the filter of the
 * address when it is not one of them, so that a filter is never invisible. `all` holds the active organizations
 * (`organizationChoices`): one of them outside the scope reads "<name> (outside the organizations shown)"; an id that
 * is not there reads "Another organization (inactive or unknown)".
 */
export function scopedFilterChoices(
  all: readonly OrganizationChoice[],
  scope: readonly string[],
  shared: readonly string[],
  current: string | null | undefined,
): OrganizationChoice[] {
  const choices = withinScope(all, scope, shared);
  if (!current || choices.some((c) => c.id === current)) {
    return choices;
  }
  const known = all.find((c) => c.id === current);
  return [...choices, { id: current, label: known ? `${known.label.trim()} (outside the organizations shown)` : UNKNOWN_ORGANIZATION }];
}

/** The text of the button of the scope: "All organizations", one or two names, or "3 organizations". */
export function scopeLabel(ids: readonly string[], organizations: readonly Pick<MyOrganization, 'id' | 'name'>[]): string {
  if (ids.length === 0) {
    return 'All organizations';
  }
  const names = ids.map((id) => organizations.find((o) => o.id === id)?.name);
  if (ids.length <= 2 && names.every((n) => n)) {
    return names.join(', ');
  }
  return ids.length === 1 ? '1 organization' : `${ids.length} organizations`;
}

/** The scope of the person, as the address holds it. */
@Injectable({ providedIn: 'root' })
export class OrgScope {
  private readonly rights = inject(Rights);
  private readonly injector = inject(Injector);
  /** The organizations of the address, kept even while the control is not drawn. */
  private readonly chosen = signal<readonly string[]>([]);
  /** The organizations the person may choose: those they read, without the shared ones. */
  readonly choices = computed(() => this.rights.readOrganizations().filter((o) => !o.shared_read));
  /** The shared organizations, always shown. */
  readonly shared = computed(() => this.rights.readOrganizations().filter((o) => o.shared_read));
  readonly sharedIds = computed(() => this.shared().map((o) => o.id));
  /** The control is drawn only for a person who reads more than one organization (shared ones not counted). */
  readonly visible = computed(() => this.choices().length > 1);
  /**
   * The scope applies only when the person can see it and clear it: the control is drawn, or the organizations of the
   * person are still loading. With sign-in off, with one organization, or when they cannot be read, a link with `?org=`
   * narrows nothing, and the address drops it.
   */
  readonly applies = computed(() => this.visible() || this.rights.organizationsPending());
  /** The organizations chosen (lower-case ids); empty for all of them, and when the scope does not apply. */
  readonly ids = computed<readonly string[]>(() => (this.applies() ? this.chosen() : []));
  readonly label = computed(() => scopeLabel(this.ids(), this.choices()));

  /** The scope for an API call: the ids, or undefined for no scope. */
  query(): string[] | undefined {
    const ids = this.ids();
    return ids.length > 0 ? [...ids] : undefined;
  }

  /**
   * Follows the address: each navigation reads `org` before the page reads its own keys. When the organizations of the
   * person are read and the control is not drawn, the scope is dropped and the page opens again without it.
   */
  follow(router: Router): void {
    router.events.subscribe((e) => {
      if (e instanceof RoutesRecognized) {
        this.take(scopeOf(router.parseUrl(e.urlAfterRedirects).queryParams[SCOPE_PARAM]));
      }
    });
    effect(
      () => {
        if (this.applies() || this.chosen().length === 0) {
          return;
        }
        untracked(() => {
          this.chosen.set([]);
          // The state of the router, not router.url: the serializer already leaves `org` out of that one.
          if (SCOPE_PARAM in router.routerState.snapshot.root.queryParams) {
            void router.navigate([], { queryParams: { [SCOPE_PARAM]: null }, queryParamsHandling: 'merge', replaceUrl: true });
          }
        });
      },
      { injector: this.injector },
    );
  }

  /** Sets the scope; the next address carries it. */
  take(ids: readonly string[]): void {
    const now = this.chosen();
    if (ids.length !== now.length || ids.some((id, n) => id !== now[n])) {
      this.chosen.set([...ids]);
    }
  }
}

/**
 * The serializer of the router: every address without `org` gets the scope (UX plan step U18). An address that names
 * `org` keeps its own value; the control of the top bar sets the scope first, then opens the address with the new one.
 * When the scope does not apply (`OrgScope.applies`), every address drops `org`.
 */
@Injectable()
export class ScopedUrlSerializer extends DefaultUrlSerializer {
  private readonly scope = inject(OrgScope);

  override serialize(tree: UrlTree): string {
    if (!this.scope.applies() && SCOPE_PARAM in tree.queryParams) {
      const rest = Object.fromEntries(Object.entries(tree.queryParams).filter(([key]) => key !== SCOPE_PARAM));
      return super.serialize(new UrlTree(tree.root, rest, tree.fragment));
    }
    const ids = this.scope.ids();
    if (ids.length === 0 || SCOPE_PARAM in tree.queryParams) {
      return super.serialize(tree);
    }
    return super.serialize(new UrlTree(tree.root, { ...tree.queryParams, [SCOPE_PARAM]: ids.join(',') }, tree.fragment));
  }
}
