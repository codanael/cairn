import { ChangeDetectionStrategy, Component, ElementRef, ViewEncapsulation, afterNextRender, inject, output, viewChild } from '@angular/core';
import { Router } from '@angular/router';
import { Density, Prefs, THEME_CHOICE, Theme } from './prefs';

/** The styles of the inside of both panels (the panel itself is styled by the top bar). */
const PANEL_STYLES = `
    .c-topbar__panel-body { display: grid; gap: var(--space-3); }
    .c-topbar__panel-body > label:first-child { font-weight: 600; font-size: 13px; color: var(--text-muted); }
    .c-topbar__set { display: grid; gap: var(--space-1); min-width: 0; margin: 0; padding: 0; border: 0; }
    .c-topbar__set legend { padding: 0; margin-bottom: var(--space-1); font-weight: 600; font-size: 13px; color: var(--text-muted); }
    .c-topbar__panel .c-topbar__choice { display: flex; align-items: center; gap: var(--space-2); font-weight: 400; font-size: 14px; color: var(--text); }
    .c-topbar__choice input { min-width: 0; margin: 0; }
    .c-topbar__row { display: flex; gap: var(--space-2); margin-top: calc(-1 * var(--space-2)); }
    .c-topbar__row input { flex: 1; min-width: 0; }
    .c-topbar__hint { margin: 0; color: var(--text-muted); font-size: 13px; }
`;

/** The address of Search at the end of a past day (`YYYY-MM-DD`, ADR 0057); null for no date or a bad one. */
export function pastDateUrl(day: string): string | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) {
    return null;
  }
  // The address parameter `query` of the Search page (search-query.ts, QUERY_PARAM), not imported: this panel
  // would then hold the whole query code.
  return `/search?query=${encodeURIComponent(JSON.stringify({ v: 1, at: day }))}`;
}

/** Today as `YYYY-MM-DD` in local time: the last day the past-date field takes. */
function today(): string {
  const d = new Date();
  const two = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;
}

/**
 * The inside of the past-date panel of the top bar (design decision Q5): a day, then Search opens with the items as
 * they were at the end of that day. Loaded in a `@defer` block when the panel opens; the field takes the focus.
 */
@Component({
  selector: 'app-past-date-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <label for="c-past-day">Day in the past</label>
    <div class="c-topbar__row">
      <input #day id="c-past-day" type="date" [max]="maxDay" (keydown.enter)="go(day)" />
      <button type="button" class="primary" (click)="go(day)">Open</button>
    </div>
    <p class="c-topbar__hint">Opens the items as they were at the end of that day.</p>
  `,
  encapsulation: ViewEncapsulation.None,
  styles: PANEL_STYLES,
  host: { class: 'c-topbar__panel-body' },
})
export class PastDatePanel {
  /** The page at the date opens: the panel may close. */
  readonly done = output();
  protected readonly maxDay = today();
  private readonly router = inject(Router);
  private readonly day = viewChild.required<ElementRef<HTMLInputElement>>('day');

  constructor() {
    afterNextRender(() => this.day().nativeElement.focus());
  }

  protected go(field: HTMLInputElement): void {
    const url = pastDateUrl(field.value);
    if (url) {
      this.done.emit();
      void this.router.navigateByUrl(url);
    }
  }
}

/**
 * The inside of the Display menu of the top bar: theme, table rows and the "/" key. Each choice is kept by Prefs
 * only when the person changes it. Loaded in a `@defer` block when the menu opens.
 */
@Component({
  selector: 'app-display-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (themeChoice) {
      <fieldset class="c-topbar__set">
        <legend>Theme</legend>
        @for (t of themes; track t.value) {
          <label class="c-topbar__choice"><input type="radio" name="c-theme" [checked]="prefs.theme() === t.value" (change)="prefs.setTheme(t.value)" />{{ t.label }}</label>
        }
      </fieldset>
    }
    <fieldset class="c-topbar__set">
      <legend>Table rows</legend>
      @for (d of densities; track d.value) {
        <label class="c-topbar__choice"><input type="radio" name="c-rows" [checked]="prefs.density() === d.value" (change)="prefs.setDensity(d.value)" />{{ d.label }}</label>
      }
    </fieldset>
    <label class="c-topbar__choice"><input #slashBox type="checkbox" [checked]="prefs.slashKey()" (change)="prefs.setSlashKey(slashBox.checked)" />The <kbd>/</kbd> key goes to “Find an item”</label>
  `,
  encapsulation: ViewEncapsulation.None,
  styles: PANEL_STYLES,
  host: { class: 'c-topbar__panel-body' },
})
export class DisplayPanel {
  protected readonly prefs = inject(Prefs);
  protected readonly themeChoice = THEME_CHOICE;
  protected readonly themes: readonly { value: Theme; label: string }[] = [
    { value: 'light', label: 'Light' },
    { value: 'dark', label: 'Dark' },
    { value: 'system', label: 'System' },
  ];
  protected readonly densities: readonly { value: Density; label: string }[] = [
    { value: 'compact', label: 'Compact rows' },
    { value: 'comfortable', label: 'Comfortable rows' },
  ];
}
