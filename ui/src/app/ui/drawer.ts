import { ChangeDetectionStrategy, Component, ViewEncapsulation, inject, input } from '@angular/core';
import { Modal } from './dialog';
import { Icon } from './icon';
import { x } from './icons/x';

let next = 0;

/**
 * A side panel from the right (docs/design-system/components/Drawer) for a side task that keeps the page in view:
 * where a value comes from. It is a native `<dialog>` opened with `showModal()`, like `ui/dialog.ts`: the focus goes
 * in and stays in, Escape and the close button emit `cancelled`, a click on the backdrop does nothing, and the focus
 * goes back to the control that opened it when the page takes the panel away.
 *
 * ```
 * @if (open()) {
 *   <dialog appDrawer heading="CPU count" sub="Where this value comes from" (cancelled)="open.set(false)">…</dialog>
 * }
 * ```
 */
@Component({
  selector: 'dialog[appDrawer]',
  imports: [Icon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  hostDirectives: [{ directive: Modal, outputs: ['cancelled'] }],
  host: { class: 'c-drawer', '[attr.aria-labelledby]': 'titleId', '[attr.aria-describedby]': "sub() ? titleId + '-sub' : null" },
  template: `
    <div class="c-drawer__head">
      <div>
        <h2 [id]="titleId" tabindex="-1">{{ heading() }}</h2>
        @if (sub()) {
          <p class="c-drawer__sub" [id]="titleId + '-sub'">{{ sub() }}</p>
        }
      </div>
      <button type="button" class="c-drawer__close" aria-label="Close" (click)="modal.cancel()"><app-icon [icon]="x" /></button>
    </div>
    <div class="c-drawer__body"><ng-content /></div>
  `,
  styles: `
    .c-drawer { position: fixed; inset: 0 0 0 auto; width: min(var(--drawer-width), 100vw); max-width: 100vw; height: 100vh; max-height: 100vh; margin: 0 0 0 auto; padding: 0; border: 0; border-left: var(--stroke-1) solid var(--border); background: var(--bg-raised); color: var(--text); box-shadow: var(--shadow-2); }
    .c-drawer::backdrop { background: var(--bg-backdrop); }
    html:has(.c-drawer[open]) { overflow: hidden; }
    .c-drawer[open] { display: flex; flex-direction: column; }
    .c-drawer__head { display: flex; align-items: flex-start; gap: var(--space-3); padding: var(--space-4) var(--space-6); border-bottom: var(--stroke-1) solid var(--border); }
    .c-drawer__head > div { flex: 1; min-width: 0; }
    .c-drawer__head h2 { margin: 0; padding: 0; border: 0; font-size: 16px; line-height: 24px; overflow-wrap: anywhere; }
    .c-drawer__sub { margin: 0; font-size: 13px; color: var(--text-muted); }
    .c-drawer__close { display: inline-grid; place-items: center; width: var(--control-md); height: var(--control-md); padding: 0; border: 0; background: none; color: var(--text-muted); }
    .c-drawer__close:hover { background: var(--bg-hover); color: var(--text-strong); }
    .c-drawer__body { flex: 1; overflow-y: auto; padding: var(--space-5) var(--space-6); display: grid; gap: var(--space-5); align-content: start; }
    @media (prefers-reduced-motion: no-preference) { .c-drawer[open] { animation: c-drawer-in var(--duration-slow) var(--ease-standard); } }
    @keyframes c-drawer-in { from { transform: translateX(32px); opacity: 0; } }
    @media print { .c-drawer { display: none !important; } }
  `,
})
export class Drawer {
  /** The title, in the `h2` of the panel. */
  readonly heading = input.required<string>();
  /** A short line under the title. */
  readonly sub = input('');
  protected readonly modal = inject(Modal);
  protected readonly titleId = `c-drawer-${++next}`;
  protected readonly x = x;
}
