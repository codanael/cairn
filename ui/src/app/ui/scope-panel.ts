import { ChangeDetectionStrategy, Component, ElementRef, ViewEncapsulation, afterNextRender, computed, inject, linkedSignal, output } from '@angular/core';
import { Router } from '@angular/router';
import { OrgScope, SCOPE_PARAM, followsScope } from '../org-scope';
import { Icon } from './icon';
import { lock } from './icons/lock';
import { MultiOption, MultiSelect } from './multi-select';

/**
 * The inside of the organization scope of the top bar (UX plan step U18, design board `Topbar-menus.dc.html`): the
 * organizations the person reads, "All my organizations" first, the line that says the shared IT is always shown,
 * then "Show …" and "Cancel". Nothing changes until "Show …": then the page opens again with the new scope in its
 * address. Loaded in a `@defer` block when the panel opens; the first box takes the focus.
 */
@Component({
  selector: 'app-scope-panel',
  imports: [Icon, MultiSelect],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  template: `
    <app-multi-select label="Organizations shown" [options]="options()" [(value)]="picked" allLabel="All my organizations" [allHint]="hint()" />
    <p class="c-scope__shared"><app-icon [icon]="lockIcon" size="sm" />{{ sharedText() }}</p>
    <div class="c-scope__actions">
      <button type="button" class="primary" (click)="apply()">{{ applyText() }}</button>
      <button type="button" (click)="done.emit()">Cancel</button>
    </div>
  `,
  styles: `
    .c-scope__shared { display: flex; gap: var(--space-2); align-items: flex-start; margin: 0; color: var(--text-muted); font-size: 13px; }
    .c-scope__shared app-icon { display: flex; padding-top: 2px; }
    .c-scope__actions { display: flex; flex-wrap: wrap; gap: var(--space-2); }
  `,
  host: { class: 'c-topbar__panel-body c-scope' },
})
export class ScopePanel {
  /** The panel may close: the scope was applied, or the person cancelled. */
  readonly done = output();
  protected readonly scope = inject(OrgScope);
  private readonly router = inject(Router);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  protected readonly lockIcon = lock;
  protected readonly options = computed<MultiOption[]>(() => this.scope.choices().map((o) => ({ value: o.id, label: o.name })));
  /** The boxes ticked: the scope, or every organization when there is none. */
  protected readonly picked = linkedSignal<readonly string[]>(() => {
    const ids = this.scope.ids();
    const all = this.options().map((o) => o.value);
    return ids.length > 0 ? all.filter((id) => ids.includes(id)) : all;
  });
  protected readonly hint = computed(() => `${this.options().length} organizations you read`);
  protected readonly sharedText = computed(() => {
    const names = this.scope.shared().map((o) => o.name);
    return names.length > 0 ? `Shared IT is always shown: ${names.join(', ')}.` : 'Shared IT is always shown.';
  });
  /** None or every one ticked: no scope. */
  private readonly next = computed(() => {
    const picked = this.picked();
    return picked.length === 0 || picked.length === this.options().length ? [] : [...picked];
  });
  protected readonly applyText = computed(() => {
    const n = this.next().length;
    return n === 0 ? 'Show all organizations' : n === 1 ? 'Show 1 organization' : `Show ${n} organizations`;
  });

  constructor() {
    afterNextRender(() => this.host.querySelector<HTMLInputElement>('input')?.focus());
  }

  /** The page opens again with the new scope; on a page that follows it, its own organization filter is cleared. */
  protected apply(): void {
    const ids = this.next();
    this.scope.take(ids);
    const page = followsScope(this.router.url) ? { organization: null, sub: null, offset: null } : {};
    void this.router.navigate([], { queryParams: { [SCOPE_PARAM]: ids.join(',') || null, ...page }, queryParamsHandling: 'merge' });
    this.done.emit();
  }
}
