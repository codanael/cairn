import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, input } from '@angular/core';
import { eolStatusOf, eolStatusText } from '../format';
import { Icon, IconNode } from './icon';
import { circleAlert } from './icons/circle-alert';
import { eyeOff } from './icons/eye-off';
import { info } from './icons/info';
import { lock } from './icons/lock';
import { triangleAlert } from './icons/triangle-alert';

/*
 * The status marks of the design system (docs/design-system/components/StatusPill, Criticality, EndOfSupport,
 * OrgTag, HiddenItem). The word always carries the meaning: colour, bars and icons only repeat it. Each mark is on a
 * native `span` (or `a` for a pill that leads to its details), so it sits in the text of a cell or a fact.
 */

export type PillKind = 'error' | 'warning' | 'info';
const PILL_ICONS: Record<PillKind, IconNode> = { error: circleAlert, warning: triangleAlert, info };

/**
 * A state that needs someone to act (a CVE match, a failed sync), in one to four words. Never for a normal state:
 * no "Active", "Synced" or "OK". When nothing needs action, show nothing.
 *
 * `<span appPill>Matches a CVE</span>`, `<a appPill kind="warning" routerLink="…">Sync failed</a>`
 * A `<button appPill>` opens a panel to act at once ("No owner" opens the quick edit of the owner).
 */
@Component({
  selector: 'span[appPill], a[appPill], button[appPill]',
  imports: [Icon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-pill', '[class.c-pill--warning]': "kind() === 'warning'", '[class.c-pill--info]': "kind() === 'info'" },
  template: `<app-icon [icon]="icon()" /><ng-content />`,
  styles: `
    .c-pill { display: inline-flex; align-items: center; gap: var(--space-1); height: 20px; padding: 0 6px; border: var(--stroke-1) solid var(--error-border); border-radius: var(--radius-md); background: var(--error-bg); color: var(--error-text); font-size: 12px; line-height: 16px; font-weight: 600; white-space: nowrap; vertical-align: middle; }
    .c-pill > app-icon { display: flex; color: var(--error-fill); }
    .c-pill .c-icon { width: 12px; height: 12px; }
    .c-pill--warning { border-color: var(--warning-border); background: var(--warning-bg); color: var(--warning-text); }
    .c-pill--warning > app-icon { color: var(--warning-fill); }
    .c-pill--info { border-color: var(--info-border); background: var(--info-bg); color: var(--info-text); }
    .c-pill--info > app-icon { color: var(--info-fill); }
    a.c-pill { cursor: pointer; text-decoration: none; }
    a.c-pill:hover { text-decoration: underline; }
    @media print { .c-pill { print-color-adjust: exact; -webkit-print-color-adjust: exact; } }
  `,
})
export class Pill {
  readonly kind = input<PillKind>('error');
  protected readonly icon = computed(() => PILL_ICONS[this.kind()]);
}

const LEVELS: Readonly<Record<string, { level: number; word: string }>> = {
  low: { level: 1, word: 'Low' },
  medium: { level: 2, word: 'Medium' },
  high: { level: 3, word: 'High' },
  critical: { level: 4, word: 'Critical' },
};

/**
 * Business criticality: the word (Low, Medium, High, Critical) and a meter of four bars, as many filled as the level.
 * Only High and Critical have colour. Without a criticality: "Not set".
 *
 * `<span [appCrit]="ci.criticality"></span>`
 */
@Component({
  selector: 'span[appCrit]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-crit', '[class.c-crit--none]': '!known()', '[attr.data-level]': 'known()?.level ?? 0' },
  template: `<span class="c-crit__meter" aria-hidden="true"><i></i><i></i><i></i><i></i></span><span class="c-crit__label">{{ known()?.word ?? 'Not set' }}</span>`,
  styles: `
    .c-crit { display: inline-flex; align-items: center; gap: 6px; white-space: nowrap; }
    .c-crit__meter { display: inline-flex; align-items: flex-end; gap: 2px; height: 12px; }
    .c-crit__meter > i { width: 4px; border-radius: 1px; background: var(--crit-track); }
    .c-crit__meter > i:nth-child(1) { height: 6px; }
    .c-crit__meter > i:nth-child(2) { height: 8px; }
    .c-crit__meter > i:nth-child(3) { height: 10px; }
    .c-crit__meter > i:nth-child(4) { height: 12px; }
    .c-crit[data-level='1'] i:nth-child(-n + 1) { background: var(--crit-low); }
    .c-crit[data-level='2'] i:nth-child(-n + 2) { background: var(--crit-medium); }
    .c-crit[data-level='3'] i:nth-child(-n + 3) { background: var(--crit-high); }
    .c-crit[data-level='4'] i:nth-child(-n + 4) { background: var(--crit-critical); }
    .c-crit[data-level='4'] .c-crit__label { font-weight: 600; color: var(--text-strong); }
    .c-crit--none .c-crit__label { color: var(--text-muted); }
  `,
})
export class Crit {
  /** The code of the criticality: low, medium, high or critical. */
  readonly criticality = input.required<string | null | undefined>({ alias: 'appCrit' });
  protected readonly known = computed(() => LEVELS[this.criticality() ?? ''] ?? null);
}

/**
 * The end of support of a product, as plain text and its date: "Supported (2028-06-30)", "Ends soon (…)",
 * "Ended (…)", "Not known". Only "Ended" is in the error colour: someone must act. No pill, no icon, no green.
 *
 * `<span [appEos]="ci.eol_status" [date]="ci.end_of_support"></span>`
 */
@Component({
  selector: 'span[appEos]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-eos', '[class.c-eos--ended]': "status() === 'ended'", '[class.c-eos--unknown]': "status() === 'unknown'" },
  template: `<span class="c-eos__state">{{ words() }}</span>@if (date(); as day) {<time class="c-eos__date" [attr.datetime]="day"> ({{ day }})</time>}`,
  styles: `
    .c-eos { white-space: nowrap; }
    .c-eos__date { color: var(--text-muted); font-weight: 400; font-variant-numeric: tabular-nums; }
    .c-eos--ended .c-eos__state { color: var(--error-text); font-weight: 600; }
    .c-eos--unknown .c-eos__state { color: var(--text-muted); }
  `,
})
export class Eos {
  readonly eolStatus = input.required<string | null | undefined>({ alias: 'appEos' });
  /** The end of support, YYYY-MM-DD. */
  readonly date = input<string | null | undefined>(null);
  protected readonly status = computed(() => eolStatusOf(this.eolStatus()) ?? 'unknown');
  protected readonly words = computed(() => eolStatusText(this.status()));
}

/**
 * The organization an item belongs to, in one neutral style for all (no colour per organization); cut at 24
 * characters, the full name in the tooltip. Shared IT infrastructure adds a lock and "(read only)" for screen
 * readers. Show it only where the person sees items of several organizations.
 *
 * `<span [appOrg]="ci.organization_name"></span>`
 */
@Component({
  selector: 'span[appOrg]',
  imports: [Icon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-org', '[attr.title]': 'name()' },
  template: `@if (shared()) {<app-icon [icon]="lockIcon" />}{{ name() }}@if (shared()) {<span class="u-sr-only"> (read only)</span>}`,
  styles: `
    .c-org { display: inline-block; height: 20px; max-width: 24ch; padding: 0 6px; border: var(--stroke-1) solid var(--border); border-radius: var(--radius-md); color: var(--text); font-size: 12px; line-height: 18px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; vertical-align: middle; }
    .c-org > app-icon { display: inline-flex; margin-right: var(--space-1); vertical-align: -2px; color: var(--text-muted); }
    .c-org .c-icon { width: 12px; height: 12px; }
  `,
})
export class OrgTag {
  readonly name = input.required<string>({ alias: 'appOrg' });
  /** Shared IT infrastructure, which the person may only read. */
  readonly shared = input(false);
  protected readonly lockIcon = lock;
}

/**
 * Stands for items of another organization that the person may not see, so counts stay true without showing a
 * name: "Hidden item" or "3 hidden items". Not a link and not focusable.
 *
 * `<span [appHiddenItem]="3"></span>`
 */
@Component({
  selector: 'span[appHiddenItem]',
  imports: [Icon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-hidden-item' },
  template: `<app-icon [icon]="eyeOffIcon" />{{ count() === 1 ? 'Hidden item' : count() + ' hidden items' }}`,
  styles: `
    .c-hidden-item { display: inline-flex; align-items: center; gap: var(--space-2); padding: 2px var(--space-2); border: var(--stroke-1) dashed var(--border-control); border-radius: var(--radius-md); background: var(--bg-sunken); color: var(--text-muted); font-size: 13px; }
    .c-hidden-item > app-icon { display: flex; }
  `,
})
export class HiddenItem {
  readonly count = input<number, number | string | undefined>(1, { alias: 'appHiddenItem', transform: (v) => Number(v) || 1 });
  protected readonly eyeOffIcon = eyeOff;
}
