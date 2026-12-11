import { Component, DestroyRef, computed, effect, inject, signal, untracked } from '@angular/core';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Condition, QualityRule, QualityRuleIn, QualityRulePatch, SearchQuery } from './api';
import { ApiError } from './api.service';
import { Author } from './author';
import { ConditionBuilder } from './condition-builder';
import { FilterData, clearUnknown } from './filter-data';
import { errorText } from './format';
import { QualityApi } from './quality-api';
import { CODE_PATTERN, TestFinds, codeOf, errorsQuery, scopeQuery, wouldBeText } from './quality-rule';
import { SearchApi } from './search-api';
import {
  GroupNode,
  Places,
  SearchState,
  conditionWords,
  emptyState,
  fromQuery,
  linkOptions,
  missing,
  newGroup,
  placeError,
  sentence,
  toQuery,
} from './search-query';

// The editor of a data quality rule (roadmap 6.4, design section 3.3): the items the rule checks and when an item is
// wrong, built with the condition builder of the search screen, with a live count of the items that would be errors
// (two searches as the user). Administrators only: a download of its own, loaded on first use.

/** Wait this long after the last change before counting again. */
const COUNT_DELAY_MS = 600;

type Severity = QualityRule['severity'];

/** A plain message for a refused save: the words of the server for a refused value, else the usual text. */
function refusal(e: unknown, what: string): string {
  if (e instanceof ApiError && (e.status === 409 || e.status === 422) && e.message) {
    return `${e.message.charAt(0).toUpperCase()}${e.message.slice(1)}.`;
  }
  if (e instanceof ApiError && e.status === 403) {
    return 'Only an administrator may change the data quality rules.';
  }
  return errorText(e instanceof ApiError ? e.status : null, what);
}

/** The keys of the groups of a form: an error placed there is about the whole filter. */
function groupKeys(group: GroupNode, out = new Set<number>()): Set<number> {
  out.add(group.key);
  for (const node of group.items) {
    if (node.kind === 'group') {
      groupKeys(node, out);
    } else if (node.kind === 'link') {
      groupKeys(node.inner, out);
    }
  }
  return out;
}

/** The keys of every node of a form, at any depth. */
function nodeKeys(group: GroupNode, out = new Set<number>()): Set<number> {
  out.add(group.key);
  for (const node of group.items) {
    if (node.kind === 'group') {
      nodeKeys(node, out);
    } else if (node.kind === 'link') {
      out.add(node.key);
      nodeKeys(node.inner, out);
    } else {
      out.add(node.key);
    }
  }
  return out;
}

@Component({
  selector: 'app-quality-rule-editor',
  imports: [RouterLink, ConditionBuilder],
  providers: [FilterData],
  styles: `
    form.rule { display: flex; flex-direction: column; gap: 0.75rem; max-width: 60rem; }
    .field { display: flex; flex-direction: column; gap: 0.25rem; max-width: 36rem; }
    .field label { font-weight: 600; }
    fieldset { border: none; padding: 0; margin: 0; min-width: 0; }
    fieldset.part > legend { font-size: 1.15rem; font-weight: 600; padding: 0; margin-bottom: 0.5rem; }
    fieldset.part { border-top: 1px solid var(--line); padding-top: 0.75rem; }
    legend { font-weight: 600; padding: 0; }
    label.check { display: flex; gap: 0.4rem; align-items: center; }
    .choices { display: flex; flex-direction: column; gap: 0.25rem; margin-bottom: 0.5rem; }
    .sentence { margin: 0.5rem 0; }
  `,
  template: `
    <h1>{{ code() ? 'Edit the data quality rule' : 'New data quality rule' }}</h1>
    @if (loadError(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (ready()) {
      <form class="rule" aria-label="The data quality rule" (submit)="$event.preventDefault(); save()">
        <div class="field">
          <label for="q-name">Name</label>
          <input id="q-name" maxlength="200" #nameBox [value]="name()" (input)="onName(nameBox.value)" [attr.aria-invalid]="fieldErrors()['name'] ? true : null" aria-describedby="q-name-err" />
          @if (fieldErrors()['name']; as e) {
            <p class="field-error" id="q-name-err">{{ e }}</p>
          }
        </div>
        @if (!code()) {
          <div class="field">
            <label for="q-code">Code</label>
            <input id="q-code" maxlength="80" #codeBox [value]="newCode()" (input)="onCode(codeBox.value)" [attr.aria-invalid]="fieldErrors()['code'] ? true : null" aria-describedby="q-code-hint q-code-err" />
            <p class="muted" id="q-code-hint">Lower case letters, digits and dashes. It is part of the address of the rule and never changes.</p>
            @if (fieldErrors()['code']; as e) {
              <p class="field-error" id="q-code-err">{{ e }}</p>
            }
          </div>
        }
        <div class="field">
          <label for="q-description">How to fix an item</label>
          <textarea id="q-description" maxlength="2000" rows="3" #descBox [value]="description()" (input)="description.set(descBox.value)"></textarea>
        </div>
        <div class="field">
          <label for="q-category">Category</label>
          <input id="q-category" maxlength="50" list="q-categories" #catBox [value]="category()" (input)="category.set(catBox.value)" [attr.aria-invalid]="fieldErrors()['category'] ? true : null" aria-describedby="q-category-err" />
          <datalist id="q-categories">
            @for (c of categories(); track c) {
              <option [value]="c"></option>
            }
          </datalist>
          @if (fieldErrors()['category']; as e) {
            <p class="field-error" id="q-category-err">{{ e }}</p>
          }
        </div>
        <div class="field">
          <label for="q-severity">Severity</label>
          <select id="q-severity" #sev (change)="severity.set(severityOf(sev.value))">
            <option value="low" [selected]="severity() === 'low'">Low</option>
            <option value="medium" [selected]="severity() === 'medium'">Medium</option>
            <option value="high" [selected]="severity() === 'high'">High</option>
          </select>
        </div>
        <label class="check">
          <input type="checkbox" id="q-enabled" #on [checked]="enabled()" (change)="enabled.set(on.checked)" />
          The rule runs every night
        </label>

        <fieldset class="part">
          <legend>Items checked</legend>
          <div class="field">
            <label for="qs-class">Class</label>
            <select id="qs-class" #cls (change)="onClass(cls.value)" [attr.aria-invalid]="classError() ? true : null" aria-describedby="qs-class-err">
              <option value="" [selected]="!form().cls">All classes</option>
              @for (c of data.classChoices(); track c.code) {
                <option [value]="c.code" [selected]="c.code === form().cls" [style.padding-left.em]="c.depth * 1.5">{{ c.label }}</option>
              }
            </select>
            @if (classError(); as e) {
              <p class="field-error" id="qs-class-err">{{ e }}</p>
            }
          </div>
          <label class="check">
            <input type="checkbox" #obsolete [checked]="form().includeObsolete" (change)="onObsolete(obsolete.checked)" />
            Include retired and disposed items
          </label>
          <fieldset>
            <legend>Conditions on the items checked</legend>
            <app-condition-builder prefix="qs" [root]="form().root" [cls]="form().cls" [version]="rev()" [errors]="nodeErrors()" (changed)="changed()" (removed)="dropError($event)" />
          </fieldset>
          <p class="sentence" id="q-scope-words">{{ scopeWords() }}</p>
        </fieldset>

        <fieldset class="part">
          <legend>Wrong when</legend>
          <div class="choices" role="radiogroup" aria-label="When is an item wrong">
            <label class="check"><input type="radio" name="q-finds" value="errors" [checked]="finds() === 'errors'" (change)="setFinds('errors')" />The item matches the conditions below</label>
            <label class="check"><input type="radio" name="q-finds" value="valid" [checked]="finds() === 'valid'" (change)="setFinds('valid')" />The item does not match the conditions below</label>
          </div>
          <fieldset>
            <legend>Conditions of the test</legend>
            <app-condition-builder prefix="qt" [root]="test()" [cls]="form().cls" [version]="rev()" [errors]="nodeErrors()" (changed)="changed()" (removed)="dropError($event)" />
          </fieldset>
          <p class="sentence" id="q-test-words">{{ testWords() }}</p>
        </fieldset>

        <p id="q-count" aria-live="polite">{{ countLine() }}</p>
        @if (formError(); as e) {
          <p class="message error" role="alert">{{ e }}</p>
        }
        <p class="actions">
          <button type="submit" class="primary" [disabled]="saving()">{{ saving() ? 'Saving…' : 'Save' }}</button>
          <a [routerLink]="code() ? ['/quality/rules', code()] : ['/quality']">Cancel</a>
        </p>
      </form>

      @if (code()) {
        <h2>Delete the rule</h2>
        <p>Its errors and its counts of every day go too. To keep the counts, turn the rule off instead.</p>
        @if (!confirmDelete()) {
          <p><button type="button" (click)="confirmDelete.set(true)">Delete this rule</button></p>
        } @else {
          <p role="alert">
            Delete "{{ name() }}"?
            <button type="button" (click)="remove()">Delete</button>
            <button type="button" (click)="confirmDelete.set(false)">Keep it</button>
          </p>
        }
      }
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class QualityRuleEditor {
  protected readonly data = inject(FilterData);
  private readonly quality = inject(QualityApi);
  private readonly searchApi = inject(SearchApi);
  private readonly author = inject(Author);
  private readonly router = inject(Router);

  /** The code of the rule being changed; null for a new rule. */
  protected readonly code = signal<string | null>(null);
  protected readonly ready = signal(false);
  protected readonly loadError = signal<string | null>(null);
  protected readonly name = signal('');
  protected readonly newCode = signal('');
  /** The code follows the name until the user types one. */
  private codeTyped = false;
  protected readonly description = signal('');
  protected readonly category = signal('');
  protected readonly severity = signal<Severity>('medium');
  protected readonly enabled = signal(true);
  protected readonly finds = signal<TestFinds>('valid');
  protected readonly categories = signal<string[]>([]);

  /** The items checked (class, retired items, conditions) and the conditions of the test. Changed in place. */
  private scope: SearchState = emptyState();
  private testRoot: GroupNode = newGroup();
  protected readonly rev = signal(0);
  private rowVersion: number | null = null;
  /** The scope and the test as read, to send only what changed (a changed scope or test drops the errors found). */
  private before = { scope: '', test: '', finds: '' };

  protected readonly fieldErrors = signal<Record<string, string>>({});
  protected readonly classError = signal<string | null>(null);
  protected readonly nodeErrors = signal<Map<number, string>>(new Map());
  protected readonly formError = signal<string | null>(null);
  protected readonly saving = signal(false);
  protected readonly confirmDelete = signal(false);
  protected readonly countLine = signal('');
  private countTimer: ReturnType<typeof setTimeout> | undefined;
  private counted = 0;

  protected readonly scopeWords = computed(() => {
    this.rev();
    const root = this.scope.root;
    return sentence(this.scope, this.data.names(root, this.data.contexts(root, this.scope.cls)));
  });

  protected readonly testWords = computed(() => {
    this.rev();
    const root = this.testRoot;
    const what = conditionWords(root, this.data.names(root, this.data.contexts(root, this.scope.cls)));
    if (!what) {
      return 'Add a condition: an item is wrong when it matches it, or when it does not.';
    }
    return this.finds() === 'errors' ? `An item is wrong when it matches: ${what}.` : `An item is wrong when it does not match: ${what}.`;
  });

  constructor() {
    const route = inject(ActivatedRoute);
    inject(DestroyRef).onDestroy(() => clearTimeout(this.countTimer));
    const code = route.snapshot.paramMap.get('code');
    void this.quality.rules(null).then(
      (list) => this.categories.set([...new Set(list.items.map((r) => r.category))].sort()),
      () => undefined,
    );
    if (code) {
      this.code.set(code);
      this.quality.rule(code).then(
        (r) => this.read(r),
        (e) => this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The data quality rule')),
      );
    } else {
      this.category.set('other');
      this.ready.set(true);
    }
    // The fields of the class of the rule, and a new count after each change.
    effect(() => {
      this.rev();
      this.finds();
      untracked(() => {
        this.data.loadFields(this.scope.cls || this.data.rootClass());
        this.countLater();
      });
    });
  }

  /** The form of a rule as read. */
  private read(r: QualityRule): void {
    this.name.set(r.name);
    this.description.set(r.description ?? '');
    this.category.set(r.category);
    this.severity.set(r.severity);
    this.enabled.set(r.enabled);
    this.finds.set(r.test_finds);
    this.rowVersion = r.row_version;
    this.scope = fromQuery(r.scope as SearchQuery);
    this.testRoot = fromQuery({ v: 1, where: r.test as Condition }).root;
    this.before = { scope: JSON.stringify(this.scopeOut()), test: JSON.stringify(this.testOut()), finds: r.test_finds };
    this.ready.set(true);
    this.changed();
  }

  protected form(): SearchState {
    this.rev();
    return this.scope;
  }

  protected test(): GroupNode {
    this.rev();
    return this.testRoot;
  }

  protected changed(): void {
    this.rev.update((n) => n + 1);
  }

  protected dropError(key: number): void {
    this.nodeErrors.update((all) => {
      const next = new Map(all);
      next.delete(key);
      return next;
    });
  }

  protected severityOf(value: string): Severity {
    return value === 'low' || value === 'high' ? value : 'medium';
  }

  protected onName(value: string): void {
    this.name.set(value);
    if (!this.codeTyped) {
      this.newCode.set(codeOf(value));
    }
  }

  protected onCode(value: string): void {
    this.codeTyped = true;
    this.newCode.set(value.trim());
  }

  protected setFinds(value: TestFinds): void {
    this.finds.set(value);
  }

  protected onObsolete(checked: boolean): void {
    this.scope.includeObsolete = checked;
    this.changed();
  }

  /** A new class: the conditions on fields and links it does not have start again, in the scope and in the test. */
  protected async onClass(value: string): Promise<void> {
    this.scope.cls = value;
    this.classError.set(null);
    this.changed();
    const code = value || this.data.rootClass();
    try {
      const fields = await this.data.fieldsNow(code);
      if (this.scope.cls !== value) {
        return;
      }
      const mm = this.data.metamodel();
      const links = mm ? linkOptions(mm, [code]) : null;
      clearUnknown(this.scope.root, fields, links);
      clearUnknown(this.testRoot, fields, links);
      this.changed();
    } catch {
      // the fields cannot be read now: the check before the save says what is wrong
    }
  }

  // --- The rule as the server takes it ---------------------------------------------------------------------------------

  private scopeOut(places?: Places): SearchQuery {
    return toQuery({ ...this.scope, columns: null, sort: null }, places);
  }

  /** The test: the conditions of the test, or null when there is none. */
  private testOut(places?: Places): Condition | null {
    return toQuery({ ...emptyState(), root: this.testRoot }, places).where ?? null;
  }

  // --- The live count ------------------------------------------------------------------------------------------------

  private countLater(): void {
    clearTimeout(this.countTimer);
    const ticket = ++this.counted;
    this.countTimer = setTimeout(() => void this.count(ticket), COUNT_DELAY_MS);
  }

  /** "12 of 340 items would be errors", as the user may read them: two searches with a page of one item. */
  private async count(ticket: number): Promise<void> {
    if (!this.ready()) {
      return;
    }
    const test = this.testOut();
    if (!test || missing(this.scope).size > 0 || missing({ ...emptyState(), root: this.testRoot }).size > 0) {
      this.countLine.set('Complete the conditions to see how many items would be errors.');
      return;
    }
    const scope = scopeQuery(this.scopeOut());
    try {
      const [checked, errors] = await Promise.all([
        this.searchApi.search(scope, 1, 0),
        this.searchApi.search(errorsQuery(scope, test, this.finds()), 1, 0),
      ]);
      if (ticket === this.counted) {
        this.countLine.set(`${wouldBeText(errors.total, checked.total)} Among the items you can see, now.`);
      }
    } catch (e) {
      if (ticket === this.counted) {
        this.countLine.set(
          e instanceof ApiError && e.status === 422
            ? 'The rule cannot run as it is: save it to see what is wrong.'
            : 'The items could not be counted.',
        );
      }
    }
  }

  // --- Save and delete -----------------------------------------------------------------------------------------------

  protected async save(): Promise<void> {
    if (this.saving()) {
      return;
    }
    this.formError.set(null);
    this.classError.set(null);
    const fields: Record<string, string> = {};
    const name = this.name().trim();
    const category = this.category().trim();
    if (!name) {
      fields['name'] = 'Give the rule a name.';
    }
    if (!this.code() && !CODE_PATTERN.test(this.newCode())) {
      fields['code'] = 'Use lower case letters, digits and dashes, such as server-without-owner.';
    }
    if (!category) {
      fields['category'] = 'Give a category, such as ownership or location.';
    }
    this.fieldErrors.set(fields);
    const gaps = new Map([...missing(this.scope), ...missing({ ...emptyState(), root: this.testRoot })]);
    this.nodeErrors.set(gaps);
    const scopePlaces: Places = new Map();
    const testPlaces: Places = new Map();
    const scope = scopeQuery(this.scopeOut(scopePlaces));
    const test = this.testOut(testPlaces);
    if (Object.keys(fields).length > 0 || gaps.size > 0) {
      this.formError.set('Some fields are not complete. See the messages under them.');
      this.focusFirst(fields, gaps);
      return;
    }
    if (!test) {
      this.formError.set('Add at least one condition to the test.');
      document.getElementById(`qt-${this.testRoot.key}-add`)?.focus();
      return;
    }
    this.saving.set(true);
    try {
      if (!(await this.checked(scope, test, scopePlaces, testPlaces))) {
        return;
      }
      const change = { actor: this.author.name() };
      const code = this.code();
      let saved: QualityRule;
      if (code) {
        const patch: QualityRulePatch = {
          name,
          description: this.description().trim() || null,
          category,
          severity: this.severity(),
          enabled: this.enabled(),
          row_version: this.rowVersion,
        };
        if (JSON.stringify(scope) !== this.before.scope) {
          patch.scope = scope;
        }
        if (JSON.stringify(test) !== this.before.test) {
          patch.test = test;
        }
        if (this.finds() !== this.before.finds) {
          patch.test_finds = this.finds();
        }
        saved = await this.quality.update(code, patch, change);
      } else {
        const body: QualityRuleIn = {
          code: this.newCode(),
          name,
          description: this.description().trim() || null,
          category,
          severity: this.severity(),
          enabled: this.enabled(),
          scope,
          test,
          test_finds: this.finds(),
        };
        saved = await this.quality.create(body, change);
      }
      await this.router.navigate(['/quality/rules', saved.code]);
    } catch (e) {
      this.formError.set(refusal(e, 'The rule'));
    } finally {
      this.saving.set(false);
    }
  }

  /** Ask the engine about the scope and the test, and put its messages on the conditions. False when one is wrong. */
  private async checked(scope: SearchQuery, test: Condition, scopePlaces: Places, testPlaces: Places): Promise<boolean> {
    let scopeCheck;
    let testCheck;
    try {
      [scopeCheck, testCheck] = await Promise.all([
        this.searchApi.check(scope),
        this.searchApi.check({ v: 1, ...(scope.class ? { class: scope.class } : {}), where: test }),
      ]);
    } catch (e) {
      this.formError.set(refusal(e, 'The rule could not be checked'));
      return false;
    }
    if (scopeCheck.valid && testCheck.valid) {
      return true;
    }
    const nodes = new Map<number, string>();
    const groups = new Set([...groupKeys(this.scope.root), ...groupKeys(this.testRoot)]);
    const general: string[] = [];
    const place = (errors: string[], places: Places, part: string) => {
      for (const e of errors) {
        const placed = placeError(e, places);
        if (placed.key !== null && !groups.has(placed.key)) {
          nodes.set(placed.key, placed.message);
        } else if (placed.top === 'class') {
          this.classError.set(placed.message);
        } else {
          general.push(`${part}: ${placed.message}`);
        }
      }
    };
    place(scopeCheck.errors, scopePlaces, 'Items checked');
    place(testCheck.errors.filter((e) => !e.startsWith('class')), testPlaces, 'Wrong when');
    this.nodeErrors.set(nodes);
    this.formError.set(general[0] ?? 'The rule cannot run as it is. See the messages on the form.');
    const first = nodes.keys().next().value;
    if (first !== undefined) {
      document.getElementById(`${this.inScope(first) ? 'qs' : 'qt'}-${first}-first`)?.focus();
    }
    return false;
  }

  /** True when the node is a condition of the items checked (not of the test). */
  private inScope(key: number): boolean {
    return nodeKeys(this.scope.root).has(key);
  }

  private focusFirst(fields: Record<string, string>, gaps: Map<number, string>): void {
    const first = Object.keys(fields)[0];
    if (first) {
      document.getElementById(`q-${first}`)?.focus();
      return;
    }
    const key = gaps.keys().next().value;
    if (key !== undefined) {
      document.getElementById(`${this.inScope(key) ? 'qs' : 'qt'}-${key}-first`)?.focus();
    }
  }

  protected async remove(): Promise<void> {
    const code = this.code();
    if (!code) {
      return;
    }
    this.formError.set(null);
    try {
      await this.quality.remove(code, { actor: this.author.name() });
      await this.router.navigate(['/quality']);
    } catch (e) {
      this.confirmDelete.set(false);
      this.formError.set(refusal(e, 'The rule'));
    }
  }
}
