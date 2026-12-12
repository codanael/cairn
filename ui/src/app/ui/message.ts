import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, input } from '@angular/core';
import { Icon, IconNode } from './icon';
import { circleAlert } from './icons/circle-alert';
import { circleCheck } from './icons/circle-check';
import { info } from './icons/info';
import { triangleAlert } from './icons/triangle-alert';

/** The kinds of inline message: the colour and the icon only repeat what the words say. */
export type MessageKind = 'info' | 'warning' | 'error' | 'success';

const ICONS: Record<MessageKind, IconNode> = { info, warning: triangleAlert, error: circleAlert, success: circleCheck };

/**
 * A message inside the content, next to what it is about (docs/design-system/components/InlineMessage). The page
 * keeps its element and its role: `role="alert"` for an error that comes after an action or a load,
 * `role="status"` for the result of an action. An optional short title says what happened; the content says why
 * or what to do.
 *
 * `<p appMessage kind="error" role="alert">{{ message }}</p>`
 */
@Component({
  selector: 'p[appMessage], div[appMessage]',
  imports: [Icon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: {
    class: 'c-message',
    '[class.c-message--warning]': "kind() === 'warning'",
    '[class.c-message--error]': "kind() === 'error'",
    '[class.c-message--success]': "kind() === 'success'",
  },
  template: `
    <app-icon [icon]="icon()" size="lg" />
    <span class="c-message__text">
      @if (heading(); as title) {
        <strong class="c-message__title">{{ title }}</strong>
      }
      <ng-content />
    </span>
  `,
  styles: `
    .c-message { display: grid; grid-template-columns: var(--icon-lg) minmax(0, 1fr); gap: var(--space-3); align-items: start; margin: var(--space-2) 0; padding: var(--space-3) var(--space-4); border: var(--stroke-1) solid var(--info-border); border-radius: var(--radius-md); background: var(--info-bg); color: var(--text); }
    .c-message > app-icon { display: flex; color: var(--info-fill); }
    .c-message__text { min-width: 0; overflow-wrap: anywhere; }
    .c-message__title { display: block; font-weight: 600; color: var(--info-text); }
    .c-message--error { border-color: var(--error-border); background: var(--error-bg); }
    .c-message--error > app-icon { color: var(--error-fill); }
    .c-message--error .c-message__title { color: var(--error-text); }
    .c-message--warning { border-color: var(--warning-border); background: var(--warning-bg); }
    .c-message--warning > app-icon { color: var(--warning-fill); }
    .c-message--warning .c-message__title { color: var(--warning-text); }
    .c-message--success { border-color: var(--success-border); background: var(--success-bg); }
    .c-message--success > app-icon { color: var(--success-fill); }
    .c-message--success .c-message__title { color: var(--success-text); }
    @media print { .c-message { print-color-adjust: exact; -webkit-print-color-adjust: exact; } }
  `,
})
export class Message {
  readonly kind = input<MessageKind>('info');
  /** A short sentence that says what happened, above the content. */
  readonly heading = input<string | null>(null);

  protected readonly icon = computed(() => ICONS[this.kind()]);
}
