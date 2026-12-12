import { Injectable, computed, signal } from '@angular/core';

/** Light, dark, or the one of the operating system. */
export type Theme = 'light' | 'dark' | 'system';
/** Table rows of 32 px (compact, the default) or 40 px. */
export type Density = 'compact' | 'comfortable';

/**
 * The theme choice of the Display menu. Dark is offered only once every page reads well in it (docs/ui-design.md,
 * "Dark theme"); until then the page stays light.
 */
export const THEME_CHOICE = true;

/** The localStorage key of the display choices of this browser. */
export const PREFS_KEY = 'cairn.prefs';

const THEMES: readonly Theme[] = ['light', 'dark', 'system'];
const DENSITIES: readonly Density[] = ['compact', 'comfortable'];

interface Saved {
  theme: Theme;
  density: Density;
  closedGroups: readonly string[];
  /** The "/" key puts the focus on "Find an item". Off by default: a key of one character must not move the focus
   * unless the person asked for it (WCAG 2.1.4). Written only once the person turned it on. */
  slashKey?: boolean;
  /** "All pages" in the navigation: absent until the person uses the switch once. */
  allPages?: boolean;
}

const DEFAULTS: Saved = { theme: 'light', density: 'compact', closedGroups: [] };

/**
 * The display choices of the person in this browser: theme, table density, the navigation groups they closed and
 * the "All pages" switch of the navigation.
 * They are read once from localStorage. They are written only when the person changes a value, never on reading
 * or on a default: Cairn keeps nothing in the browser by itself (docs/ui-design.md, "Cairn rules").
 */
@Injectable({ providedIn: 'root' })
export class Prefs {
  private readonly saved = read();
  private readonly themeValue = signal<Theme>(this.saved.theme);
  private readonly densityValue = signal<Density>(this.saved.density);
  private readonly closedValue = signal<readonly string[]>(this.saved.closedGroups);
  private readonly slashValue = signal(this.saved.slashKey === true);
  private readonly allPagesValue = signal<boolean | undefined>(this.saved.allPages);

  readonly theme = this.themeValue.asReadonly();
  readonly density = this.densityValue.asReadonly();
  /** The navigation groups the person closed (all groups are open by default). */
  readonly closedGroups = this.closedValue.asReadonly();
  /** The "/" key goes to "Find an item" (a choice of the Display menu). */
  readonly slashKey = this.slashValue.asReadonly();
  /** The navigation shows all pages, not only the pages of the person's profile (off by default, ADR 0064). */
  readonly allPages = computed(() => this.allPagesValue() ?? false);

  setTheme(theme: Theme): void {
    if (theme !== this.themeValue()) {
      this.themeValue.set(theme);
      this.write();
    }
  }

  setDensity(density: Density): void {
    if (density !== this.densityValue()) {
      this.densityValue.set(density);
      this.write();
    }
  }

  setSlashKey(on: boolean): void {
    if (on !== this.slashValue()) {
      this.slashValue.set(on);
      this.write();
    }
  }

  isGroupOpen(group: string): boolean {
    return !this.closedValue().includes(group);
  }

  setGroupOpen(group: string, open: boolean): void {
    if (open === this.isGroupOpen(group)) {
      return;
    }
    const closed = this.closedValue();
    this.closedValue.set(open ? closed.filter((g) => g !== group) : [...closed, group]);
    this.write();
  }

  setAllPages(on: boolean): void {
    if (on !== this.allPages()) {
      this.allPagesValue.set(on);
      this.write();
    }
  }

  private write(): void {
    const value: Saved = { theme: this.themeValue(), density: this.densityValue(), closedGroups: this.closedValue() };
    if (this.slashValue()) {
      value.slashKey = true;
    }
    const allPages = this.allPagesValue();
    if (allPages !== undefined) {
      value.allPages = allPages;
    }
    try {
      localStorage.setItem(PREFS_KEY, JSON.stringify(value));
    } catch {
      // Storage may be off or full: the choice then lasts until the page is reloaded.
    }
  }
}

/** The value of `data-theme` on `<html>`: "System" follows the operating system (ADR 0061). */
export function themeAttribute(theme: Theme, systemIsDark: boolean): 'light' | 'dark' {
  if (theme === 'system') {
    return systemIsDark ? 'dark' : 'light';
  }
  return theme;
}

function read(): Saved {
  let raw: string | null;
  try {
    raw = localStorage.getItem(PREFS_KEY);
  } catch {
    return DEFAULTS;
  }
  if (!raw) {
    return DEFAULTS;
  }
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return DEFAULTS;
  }
  if (typeof data !== 'object' || data === null) {
    return DEFAULTS;
  }
  const { theme, density, closedGroups, slashKey, allPages } = data as Record<string, unknown>;
  return {
    slashKey: slashKey === true,
    ...(typeof allPages === 'boolean' ? { allPages } : {}),
    theme: THEMES.includes(theme as Theme) ? (theme as Theme) : DEFAULTS.theme,
    density: DENSITIES.includes(density as Density) ? (density as Density) : DEFAULTS.density,
    closedGroups: Array.isArray(closedGroups) ? closedGroups.filter((g): g is string => typeof g === 'string') : [],
  };
}
