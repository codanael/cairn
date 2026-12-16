import { ChangeDetectionStrategy, Component, DestroyRef, OnInit, ViewEncapsulation, computed, inject, input, signal } from '@angular/core';
import { NavigationStart, Router } from '@angular/router';
import { ApiService } from '../api.service';
import { Auth } from '../auth';
import { FindApi } from '../find-api';
import { FindTarget, cveId, cvePrefix, findActions, findPages, matches, typedWords } from '../find-pages';
import { words as classWords } from '../format';
import { debounced, whenDrawn } from './later';

/** The groups of suggestions, in their order (UX plan step U8, idea 7). */
export type GroupKey = 'items' | 'cves' | 'parties' | 'pages' | 'actions';

/** One suggestion: an item, a vulnerability, a person or a team, a page or an action. */
export interface Suggestion {
  /** Unique in the list. */
  readonly key: string;
  readonly name: string;
  /** Short words after the name: the class of an item, "Person" or "Team", the group of a page. */
  readonly detail: string;
  /** The address it opens; null for "Print this page". */
  readonly url: string | null;
  /** Its name is the words typed: alone, it opens on Enter. */
  readonly exact: boolean;
  /** For the count of the live region. */
  readonly noun: 'item' | 'vulnerability' | 'person' | 'team' | 'page' | 'action';
}

interface Group {
  readonly key: GroupKey;
  readonly label: string;
  readonly options: readonly Suggestion[];
}

/** One option as drawn: its suggestion and its place in the list (for the keys and `aria-activedescendant`). */
interface Drawn {
  readonly s: Suggestion;
  readonly index: number;
}

/** The most items shown under the field. */
export const MAX_SUGGESTIONS = 6;
/** The most suggestions of each other group. */
const MAX_CVES = 5;
const MAX_PARTIES = 3;
const MAX_PAGES = 5;
const MAX_ACTIONS = 3;
/** The wait after the last key before the suggestions are asked for, in milliseconds. */
const WAIT_MS = 200;

const LABELS: Record<GroupKey, string> = {
  items: 'Items',
  cves: 'Vulnerabilities',
  parties: 'People and teams',
  pages: 'Pages',
  actions: 'Actions',
};

const PLURAL: Record<Suggestion['noun'], string> = {
  item: 'items',
  vulnerability: 'vulnerabilities',
  person: 'people',
  team: 'teams',
  page: 'pages',
  action: 'actions',
};

/** What the live region says: the count of each kind found, and the suggestion Enter opens. */
export function sayFound(groups: readonly Group[], exact: Suggestion | undefined): string {
  const counts = new Map<Suggestion['noun'], number>();
  for (const s of groups.flatMap((g) => g.options)) {
    counts.set(s.noun, (counts.get(s.noun) ?? 0) + 1);
  }
  if (counts.size === 0) {
    return 'No suggestion for these words';
  }
  const parts = Array.from(counts, ([noun, n]) => `${n} ${n === 1 ? noun : PLURAL[noun]}`);
  const found = `${parts.join(', ')} found`;
  return exact ? `${found}. Enter opens ${exact.name}` : found;
}

/** The one suggestion whose name is the words typed, if there is exactly one. */
export function exactOne(groups: readonly Group[]): Suggestion | undefined {
  const exact = groups.flatMap((g) => g.options).filter((s) => s.exact);
  return exact.length === 1 ? exact[0] : undefined;
}

function same(a: string, b: string): boolean {
  return a.trim().toLowerCase() === b.trim().toLowerCase();
}

function fromTarget(t: FindTarget, noun: 'page' | 'action', text: string): Suggestion {
  return { key: `${noun}:${t.url ?? t.label}`, name: t.label, detail: t.detail, url: t.url, exact: same(t.label, text), noun };
}

let next = 0;

/**
 * Suggestions under "Find an item" (WAI-ARIA APG, combobox with a grouped listbox popup), in groups: items found by
 * their name (the item list API), vulnerabilities (a CVE id), people and teams (their list APIs), and the pages and
 * actions the person may open (`find-pages.ts`). The top bar draws the field; this component is loaded in a `@defer`
 * block on the first click or key in it, so it stays out of the first download. It then turns the field into a
 * combobox.
 *
 * Keyboard: Down and Up move in the list across the groups (the focus stays in the field), Enter opens the chosen
 * suggestion, or, with none chosen, the one suggestion whose name is the words typed. Escape closes the list. Any
 * other Enter is left to the top bar: it opens the CVE page for a CVE id, else the item list searched everywhere.
 *
 * `@defer (on interaction(find)) { <app-combobox [input]="find" /> }`
 */
@Component({
  selector: 'app-combobox',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  // The focus stays in the field (the list is never focused): a press on the list must not take it away.
  host: { '(mousedown)': '$event.preventDefault()', '(click)': 'pick($event)' },
  template: `
    <div class="c-combobox__list" role="listbox" [id]="listId" aria-label="Suggestions" [hidden]="!open()">
      @for (g of drawn(); track g.key) {
        <div role="group" class="c-combobox__group" [attr.aria-labelledby]="listId + '-' + g.key">
          <div role="presentation" class="c-combobox__label" [id]="listId + '-' + g.key">{{ g.label }}</div>
          @for (o of g.options; track o.s.key) {
            <div class="c-combobox__option" role="option" [id]="listId + '-' + o.index" [attr.aria-selected]="o.index === active()" [attr.data-index]="o.index">
              <span class="c-combobox__name">{{ o.s.name }}</span>
              @if (o.s.detail) {
                <span class="u-sr-only">, </span><span class="c-combobox__class">{{ o.s.detail }}</span>
              }
              @if (o.s === exact()) {
                <kbd class="c-combobox__enter" aria-hidden="true">Enter</kbd>
              }
            </div>
          }
        </div>
      }
    </div>
    <!-- The counts of the suggestions, read out by a screen reader (no role=status: the shell keeps none on the page). -->
    <div class="u-sr-only" aria-live="polite">{{ said() }}</div>
  `,
  styles: `
    app-combobox { position: absolute; top: calc(100% + 4px); left: 0; right: 0; z-index: var(--z-dropdown); }
    .c-combobox__list { margin: 0; padding: var(--space-1); max-height: min(420px, 70vh); overflow-y: auto; background: var(--bg-raised); border: var(--stroke-1) solid var(--border); border-radius: var(--radius-lg); box-shadow: var(--shadow-1); }
    .c-combobox__list[hidden] { display: none; }
    .c-combobox__group + .c-combobox__group { margin-top: var(--space-1); padding-top: var(--space-1); border-top: var(--stroke-1) solid var(--border); }
    .c-combobox__label { padding: 4px var(--space-2) 2px; color: var(--text-muted); font-size: 12px; font-weight: 600; }
    .c-combobox__option { display: flex; align-items: baseline; gap: var(--space-2); min-height: var(--control-md); padding: 6px var(--space-2); border-radius: var(--radius-md); color: var(--text); cursor: pointer; }
    .c-combobox__option:hover { background: var(--bg-hover); }
    .c-combobox__option[aria-selected='true'] { background: var(--accent-soft); color: var(--text-strong); box-shadow: inset var(--stroke-2) 0 0 var(--accent); }
    .c-combobox__name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .c-combobox__class { margin-left: auto; flex: none; color: var(--text-muted); font-size: 12px; }
    .c-combobox__enter { flex: none; padding: 0 4px; border: var(--stroke-1) solid var(--border); border-radius: var(--radius-sm); color: var(--text-muted); font: inherit; font-size: 11px; }
    .c-combobox__class + .c-combobox__enter { margin-left: 0; }
    .c-combobox__name + .c-combobox__enter { margin-left: auto; }
    @media print { app-combobox { display: none; } }
  `,
})
export class Combobox implements OnInit {
  /** The text field of "Find an item". */
  readonly input = input.required<HTMLInputElement>();

  protected readonly listId = `c-combobox-${++next}`;
  /** The groups of the last answer, without the empty ones. */
  private readonly groups = signal<readonly Group[]>([]);
  /** The words of the last answer. */
  private answered = '';
  protected readonly options = computed(() => this.groups().flatMap((g) => g.options));
  protected readonly drawn = computed(() => {
    let index = 0;
    return this.groups().map((g) => ({ key: g.key, label: g.label, options: g.options.map((s): Drawn => ({ s, index: index++ })) }));
  });
  protected readonly exact = computed(() => exactOne(this.groups()));
  protected readonly active = signal(-1);
  protected readonly open = signal(false);
  /** What the live region says about the last answer; empty once the list closes. */
  protected readonly said = signal('');

  private readonly api = inject(ApiService);
  private readonly findApi = inject(FindApi);
  private readonly auth = inject(Auth);
  private readonly router = inject(Router);
  private readonly destroyRef = inject(DestroyRef);
  private readonly typing = debounced(WAIT_MS);
  /** The number of the last request: an older answer that comes late is dropped. */
  private asked = 0;

  ngOnInit(): void {
    const field = this.input();
    field.setAttribute('role', 'combobox');
    field.setAttribute('aria-autocomplete', 'list');
    field.setAttribute('aria-controls', this.listId);
    field.setAttribute('aria-expanded', 'false');
    const onInput = () => this.schedule();
    // Capture: at the field, this runs before the Enter of the top bar, which then does not open the item list.
    const onKey = (e: KeyboardEvent) => this.key(e);
    const onBlur = () => this.close();
    field.addEventListener('input', onInput);
    field.addEventListener('keydown', onKey, true);
    field.addEventListener('blur', onBlur);
    const sub = this.router.events.subscribe((e) => {
      if (e instanceof NavigationStart) {
        this.forget();
        this.close();
      }
    });
    this.destroyRef.onDestroy(() => {
      sub.unsubscribe();
      field.removeEventListener('input', onInput);
      field.removeEventListener('keydown', onKey, true);
      field.removeEventListener('blur', onBlur);
      for (const name of ['role', 'aria-autocomplete', 'aria-controls', 'aria-expanded', 'aria-activedescendant']) {
        field.removeAttribute(name);
      }
    });
    // The key that loaded this component may have typed a letter already.
    if (field.value.trim()) {
      this.schedule();
    }
  }

  private key(e: KeyboardEvent): void {
    const count = this.options().length;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      if (count === 0) {
        return;
      }
      e.preventDefault();
      if (!this.open()) {
        this.show(true);
        this.move(e.key === 'ArrowDown' ? 0 : count - 1);
        return;
      }
      const at = this.active();
      this.move(e.key === 'ArrowDown' ? (at + 1) % count : at <= 0 ? count - 1 : at - 1);
    } else if (e.key === 'Enter' && this.open()) {
      // The chosen suggestion; else the one whose name is the words typed, if the list is for these words.
      const chosen = this.active() >= 0 ? this.options()[this.active()] : this.answered === this.input().value.trim() ? this.exact() : undefined;
      if (chosen) {
        e.preventDefault();
        e.stopImmediatePropagation();
        this.choose(chosen);
      }
    } else if (e.key === 'Escape') {
      // An answer still on its way must not open the list again.
      this.forget();
      if (this.open()) {
        e.preventDefault();
        e.stopPropagation();
        this.close();
      }
    }
  }

  /** A click on a suggestion opens it. */
  protected pick(e: Event): void {
    const option = (e.target as Element).closest<HTMLElement>('[role="option"]');
    const s = option ? this.options()[Number(option.dataset['index'])] : undefined;
    if (s) {
      this.choose(s);
    }
  }

  private choose(s: Suggestion): void {
    const field = this.input();
    field.value = '';
    this.groups.set([]);
    this.answered = '';
    this.close();
    if (s.url === null) {
      // "Print this page": once the list is gone.
      setTimeout(() => field.ownerDocument.defaultView?.print());
      return;
    }
    void this.router.navigateByUrl(s.url);
  }

  private schedule(): void {
    this.typing.cancel();
    const words = this.input().value.trim();
    if (!words) {
      this.forget();
      this.groups.set([]);
      this.answered = '';
      this.close();
      return;
    }
    this.typing.run(() => void this.lookUp(words));
  }

  /** Each group is asked for at once; a group that fails is left out (Enter still opens the item list). */
  private async lookUp(words: string): Promise<void> {
    const ticket = ++this.asked;
    const [items, cves, people, teams] = await Promise.all([
      this.items(words),
      this.cves(words),
      this.parties(words, 'person'),
      this.parties(words, 'team'),
    ]);
    // A late answer, or one for words that are no longer in the field (Enter opened the item list meanwhile).
    if (ticket !== this.asked || this.input().value.trim() !== words) {
      return;
    }
    const typed = typedWords(words);
    // A page or an action needs two letters: one would match half of them.
    const many = words.length >= 2;
    const pages = many ? findPages(this.auth).filter((t) => matches(t, typed)).slice(0, MAX_PAGES) : [];
    const actions = many ? findActions(this.auth).filter((t) => matches(t, typed)).slice(0, MAX_ACTIONS) : [];
    const all: Group[] = [
      { key: 'items', label: LABELS.items, options: items },
      { key: 'cves', label: LABELS.cves, options: cves },
      { key: 'parties', label: LABELS.parties, options: [...people, ...teams] },
      { key: 'pages', label: LABELS.pages, options: pages.map((t) => fromTarget(t, 'page', words)) },
      { key: 'actions', label: LABELS.actions, options: actions.map((t) => fromTarget(t, 'action', words)) },
    ];
    const groups = all.filter((g) => g.options.length > 0);
    this.groups.set(groups);
    this.answered = words;
    this.active.set(-1);
    this.input().removeAttribute('aria-activedescendant');
    const focused = this.input().ownerDocument.activeElement === this.input();
    this.show(groups.length > 0 && focused);
    if (focused) {
      this.said.set(sayFound(groups, this.exact()));
    }
  }

  private async items(words: string): Promise<Suggestion[]> {
    try {
      const page = await this.api.listCis({ q: words, limit: MAX_SUGGESTIONS });
      return page.items.map((ci) => ({ key: `ci:${ci.id}`, name: ci.name, detail: classWords(ci.class), url: `/cis/${ci.id}`, exact: same(ci.name, words), noun: 'item' }));
    } catch {
      return [];
    }
  }

  /** A CVE id is offered at once (its page says when no feed knows it); the start of one asks the vulnerabilities. */
  private async cves(words: string): Promise<Suggestion[]> {
    const id = cveId(words);
    const found: Suggestion[] = [];
    if (id) {
      found.push({ key: `cve:${id}`, name: id, detail: '', url: `/vulnerabilities/${id}`, exact: true, noun: 'vulnerability' });
    }
    if (cvePrefix(words)) {
      try {
        for (const v of await this.findApi.cves(words, MAX_CVES)) {
          if (v.code !== id && found.length < MAX_CVES) {
            found.push({ key: `cve:${v.code}`, name: v.code, detail: v.severity ? classWords(v.severity) : '', url: `/vulnerabilities/${v.code}`, exact: false, noun: 'vulnerability' });
          }
        }
      } catch {
        // The CVE id itself is still offered.
      }
    }
    return found;
  }

  private async parties(words: string, noun: 'person' | 'team'): Promise<Suggestion[]> {
    if (cvePrefix(words)) {
      return []; // a CVE id is not a name
    }
    try {
      const query = { q: words, limit: MAX_PARTIES };
      const page = noun === 'person' ? await this.api.listPeople(query) : await this.api.listTeams(query);
      const base = noun === 'person' ? '/people/' : '/teams/';
      return page.items.map((p) => ({ key: `${noun}:${p.id}`, name: p.name, detail: noun === 'person' ? 'Person' : 'Team', url: base + p.id, exact: same(p.name, words), noun }));
    } catch {
      return [];
    }
  }

  /** Drops the request waiting for the end of typing and any answer still on its way. */
  private forget(): void {
    this.typing.cancel();
    this.asked++;
  }

  private move(index: number): void {
    this.active.set(index);
    const id = `${this.listId}-${index}`;
    this.input().setAttribute('aria-activedescendant', id);
    // Once drawn: keep the chosen option in view.
    whenDrawn(() => this.input().ownerDocument.getElementById(id)?.scrollIntoView?.({ block: 'nearest' }));
  }

  private show(on: boolean): void {
    this.open.set(on);
    this.input().setAttribute('aria-expanded', String(on));
  }

  private close(): void {
    this.said.set('');
    this.active.set(-1);
    this.input().removeAttribute('aria-activedescendant');
    this.show(false);
  }
}
