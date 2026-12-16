import { ChangeDetectionStrategy, Component, DestroyRef, Directive, ElementRef, ViewEncapsulation, afterNextRender, inject, input, output } from '@angular/core';
import { whenDrawn } from './later';

/** The elements Tab stops on, in a dialog or a side panel. */
const TABBABLE =
  'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** The elements of `root` that Tab stops on, in page order, without the hidden ones. */
export function tabbables(root: HTMLElement): HTMLElement[] {
  const all = Array.from(root.querySelectorAll<HTMLElement>(TABBABLE));
  const shown = all.filter((el) => el.getClientRects().length > 0);
  return shown.length > 0 ? shown : all; // a document without layout (unit tests) shows nothing: keep them all
}

/**
 * What a dialog and a side panel do on a native `<dialog>`, opened with `showModal()` (no Angular CDK):
 *
 * - it opens as soon as it is on the page, and the focus goes into it: on a control marked `autofocus`, else on the
 *   title when it has `tabindex="-1"`, else on the first control;
 * - the page under it does not scroll while it is open;
 * - Tab and Shift+Tab stay inside it;
 * - Escape (and the close button of a side panel) emits `cancelled`: the page then takes the dialog away, as with its
 *   Cancel button. A click on the backdrop does nothing, so no typed text is lost;
 * - when the page takes it away, the focus goes back to the control that opened it. When that control is no longer
 *   on the page, to the control with the same `id` (the page often draws the button again), and the page may move
 *   the focus itself first.
 *
 * The page keeps the dialog in an `@if`: the dialog is open while it is on the page.
 */
@Directive({
  selector: 'dialog[appModal]',
  host: { '(cancel)': 'onCancel($event)', '(close)': 'onClose()', '(keydown)': 'onKeydown($event)' },
})
export class Modal {
  /** Escape, or the close button: the page takes the dialog away. */
  readonly cancelled = output<void>();

  private readonly dialog = inject<ElementRef<HTMLDialogElement>>(ElementRef).nativeElement;
  /** The control that had the focus when the dialog came: the one that opened it. */
  private readonly opener = activeControl();
  private readonly openerId = this.opener?.id ?? '';
  private leaving = false;

  constructor() {
    afterNextRender(() => this.open());
    inject(DestroyRef).onDestroy(() => this.leave());
  }

  /** Ask the page to take the dialog away (the close button of a side panel). */
  cancel(): void {
    this.cancelled.emit();
  }

  protected onCancel(event: Event): void {
    event.preventDefault(); // the page closes it, so that its own state stays right
    this.cancelled.emit();
  }

  /** The browser closed the dialog by itself (a second Escape without a click in between): the page follows. */
  protected onClose(): void {
    if (!this.leaving) {
      this.cancelled.emit();
    }
  }

  protected onKeydown(event: KeyboardEvent): void {
    if (event.key !== 'Tab') {
      return;
    }
    const stops = tabbables(this.dialog);
    if (stops.length === 0) {
      event.preventDefault();
      return;
    }
    const first = stops[0];
    const last = stops[stops.length - 1];
    const active = this.dialog.ownerDocument.activeElement;
    const inside = !!active && this.dialog.contains(active);
    // Is there a stop before (Shift+Tab) or after (Tab) the focused element, inside the dialog?
    const before = inside && stops.some((s) => s !== active && !!(s.compareDocumentPosition(active) & Node.DOCUMENT_POSITION_FOLLOWING));
    const after = inside && stops.some((s) => s !== active && !!(s.compareDocumentPosition(active) & Node.DOCUMENT_POSITION_PRECEDING));
    if (event.shiftKey && !before) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && !after) {
      event.preventDefault();
      first.focus();
    }
  }

  private open(): void {
    const dialog = this.dialog;
    if (!dialog.isConnected || dialog.open) {
      return;
    }
    if (typeof dialog.showModal === 'function') {
      dialog.showModal();
    } else {
      dialog.setAttribute('open', ''); // a browser (or a test document) without modal dialogs
    }
    // The first focus: a control marked `autofocus`, else the title when it takes the focus (`tabindex="-1"`), so the
    // question is read first; else the first control. The page may have moved it in already, or move it later.
    const doc = dialog.ownerDocument;
    const titleId = dialog.getAttribute('aria-labelledby');
    const title = titleId ? doc.getElementById(titleId) : null;
    const first =
      dialog.querySelector<HTMLElement>('[autofocus]') ?? (title && dialog.contains(title) && title.hasAttribute('tabindex') ? title : null);
    if (first) {
      first.focus();
    } else if (!dialog.contains(doc.activeElement)) {
      tabbables(dialog)[0]?.focus();
    }
  }

  private leave(): void {
    this.leaving = true;
    const dialog = this.dialog;
    if (dialog.open && typeof dialog.close === 'function') {
      dialog.close();
    }
    const doc = dialog.ownerDocument;
    const opener = this.opener;
    const id = this.openerId;
    // After the page has drawn its new state: the button that opened the dialog may come back only then.
    whenDrawn(() => {
      const active = doc.activeElement;
      if (active && active !== doc.body && active.isConnected) {
        return; // the page moved the focus itself
      }
      const target = opener?.isConnected ? opener : id ? doc.getElementById(id) : null;
      target?.focus();
    });
  }
}

/** The focused control, or null when the focus is nowhere. */
function activeControl(): HTMLElement | null {
  const active = typeof document === 'undefined' ? null : document.activeElement;
  return active instanceof HTMLElement && active !== document.body ? active : null;
}

/**
 * A dialog (docs/design-system/components/Dialog) around a confirmation that stops the page: delete an item, remove
 * a relationship, deactivate. The page keeps its own `<form class="confirm">` with its title, fields and buttons
 * inside it, so the names that people and tests use stay the same; the dialog only takes it out of the flow of the
 * page. Name it with `labelledby` (the id of the title) or `label`.
 *
 * ```
 * @if (confirmDelete()) {
 *   <dialog appDialog labelledby="del-title" (cancelled)="cancelDelete()">
 *     <form class="confirm" aria-labelledby="del-title" …>…</form>
 *   </dialog>
 * }
 * ```
 */
@Component({
  selector: 'dialog[appDialog]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  hostDirectives: [{ directive: Modal, outputs: ['cancelled'] }],
  host: {
    class: 'c-dialog',
    '[class.c-dialog--md]': "size() === 'md'",
    '[attr.aria-labelledby]': 'labelledby() || null',
    '[attr.aria-label]': 'label() || null',
  },
  template: `<ng-content />`,
  styles: `
    .c-dialog { width: min(var(--dialog-sm), calc(100vw - 32px)); max-height: calc(100vh - 64px); padding: 0; border: var(--stroke-1) solid var(--border); border-radius: var(--radius-lg); background: var(--bg-raised); color: var(--text); box-shadow: var(--shadow-2); }
    .c-dialog--md { width: min(var(--dialog-md), calc(100vw - 32px)); }
    .c-dialog::backdrop { background: var(--bg-backdrop); }
    html:has(.c-dialog[open]) { overflow: hidden; }
    .c-dialog[open] { display: flex; flex-direction: column; }
    .c-dialog > * { flex: 1 1 auto; min-height: 0; margin: 0; padding: var(--space-5) var(--space-6); overflow-y: auto; border: 0; }
    .c-dialog > * > :is(h2, h3, h4):first-child { margin: 0 0 var(--space-3); padding: 0; border: 0; font-size: 16px; line-height: 24px; }
    .c-dialog .actions { display: flex; flex-wrap: wrap; gap: var(--space-2); margin: var(--space-4) calc(-1 * var(--space-6)) 0; padding: var(--space-4) var(--space-6) 0; border-top: var(--stroke-1) solid var(--border); }
    @media (prefers-reduced-motion: no-preference) { .c-dialog[open] { animation: c-dialog-in var(--duration-base) var(--ease-standard); } }
    @keyframes c-dialog-in { from { opacity: 0; transform: translateY(8px); } }
    @media print { .c-dialog { display: none !important; } }
  `,
})
export class Dialog {
  /** `md` (640 px) for a confirmation with fields; `sm` (440 px) for a question alone. */
  readonly size = input<'sm' | 'md'>('md');
  /** The id of the title. */
  readonly labelledby = input('');
  /** The name, when the dialog has no title of its own. */
  readonly label = input('');
}
