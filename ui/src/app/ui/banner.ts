import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, input } from '@angular/core';
import { Icon, IconNode } from './icon';
import { calendar } from './icons/calendar';
import { circleAlert } from './icons/circle-alert';
import { info } from './icons/info';
import { triangleAlert } from './icons/triangle-alert';

/** The kinds of banner. `past` is the page that shows the data as it was on a past date. */
export type BannerKind = 'info' | 'past' | 'warning' | 'error';

const ICONS: Record<BannerKind, IconNode> = { info, past: calendar, warning: triangleAlert, error: circleAlert };

/**
 * A state of the whole page (docs/design-system/components/Banner): the data as it was on a past date, a failed sync
 * that makes the data stale. A full-width strip: an icon, the words (a `strong` lead sentence, then the detail) and
 * at most one action (`[bannerAction]`). One banner at a time. It cannot be closed while the state holds. The page
 * gives it a role only when it appears after an action (`role="alert"` for an error).
 *
 * `<div appBanner kind="past"><strong>The CMDB as it was on …</strong><button bannerAction …>Back to today</button></div>`
 */
@Component({
  selector: 'div[appBanner]',
  imports: [Icon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: {
    class: 'c-banner',
    '[class.c-banner--warning]': "kind() === 'warning' || kind() === 'past'",
    '[class.c-banner--error]': "kind() === 'error'",
  },
  template: `
    <app-icon [icon]="icon()" />
    <p class="c-banner__text"><ng-content /></p>
    <ng-content select="[bannerAction]" />
  `,
  styles: `
    .c-banner { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2) var(--space-3); min-height: 40px; margin: var(--space-2) 0; padding: var(--space-2) var(--space-4); border: var(--stroke-1) solid var(--info-border); border-radius: var(--radius-md); background: var(--info-bg); color: var(--text); }
    .c-banner > app-icon { display: flex; color: var(--info-fill); }
    .c-banner__text { flex: 1 1 320px; margin: 0; min-width: 0; overflow-wrap: anywhere; }
    .c-banner__text strong { color: var(--info-text); }
    .c-banner--warning { background: var(--warning-bg); border-color: var(--warning-border); }
    .c-banner--warning > app-icon { color: var(--warning-fill); }
    .c-banner--warning .c-banner__text strong { color: var(--warning-text); }
    .c-banner--error { background: var(--error-bg); border-color: var(--error-border); }
    .c-banner--error > app-icon { color: var(--error-fill); }
    .c-banner--error .c-banner__text strong { color: var(--error-text); }
    @media print { .c-banner { print-color-adjust: exact; -webkit-print-color-adjust: exact; } }
  `,
})
export class Banner {
  readonly kind = input<BannerKind>('info');
  protected readonly icon = computed(() => ICONS[this.kind()]);
}
