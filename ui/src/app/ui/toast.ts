import { ChangeDetectionStrategy, Component, Injectable, ViewEncapsulation, inject, signal } from '@angular/core';
import { Icon } from './icon';
import { circleCheck } from './icons/circle-check';
import { x } from './icons/x';

/** One toast: its number and its words. */
export interface Toast {
  readonly id: number;
  readonly text: string;
}

/** How long a toast stays, unless the pointer or the focus is on it. */
export const TOAST_MS = 6000;
/** At most this many toasts at a time: a new one pushes the oldest out. */
export const TOAST_MAX = 3;

/**
 * Toasts (docs/design-system/components/Toast): a short confirmation that an action finished, for NEW flows only.
 * A finished action of the pages that exist keeps its inline `role="status"` message (docs/ui-design.md). Never for
 * an error, nor for something people must act on.
 *
 * `inject(Toasts).show('1,204 rows imported.')`, with `<div appToastRegion></div>` once on the page.
 */
@Injectable({ providedIn: 'root' })
export class Toasts {
  private readonly list = signal<readonly Toast[]>([]);
  private last = 0;
  private readonly timers = new Map<number, ReturnType<typeof setTimeout>>();
  readonly toasts = this.list.asReadonly();

  show(text: string): number {
    const id = ++this.last;
    const kept = this.list().slice(-(TOAST_MAX - 1));
    for (const old of this.list()) {
      if (!kept.includes(old)) this.stop(old.id);
    }
    this.list.set([...kept, { id, text }]);
    this.start(id);
    return id;
  }

  dismiss(id: number): void {
    this.stop(id);
    this.list.update((all) => all.filter((t) => t.id !== id));
  }

  /** The pointer or the focus is on the toast: it stays. */
  hold(id: number): void {
    this.stop(id);
  }

  /** The pointer or the focus left: the time starts again. */
  release(id: number): void {
    if (this.list().some((t) => t.id === id)) this.start(id);
  }

  private start(id: number): void {
    this.stop(id);
    this.timers.set(id, setTimeout(() => this.dismiss(id), TOAST_MS));
  }

  private stop(id: number): void {
    clearTimeout(this.timers.get(id));
    this.timers.delete(id);
  }
}

/**
 * The region of the toasts, bottom right. It is a polite live region without `role="status"`: the pages keep their
 * own `role="status"` message for a finished action, and a page has only one.
 */
@Component({
  selector: 'div[appToastRegion]',
  imports: [Icon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-toast-region', 'aria-live': 'polite', 'aria-relevant': 'additions' },
  template: `
    @for (t of toasts.toasts(); track t.id) {
      <div class="c-toast" (mouseenter)="toasts.hold(t.id)" (mouseleave)="toasts.release(t.id)" (focusin)="toasts.hold(t.id)" (focusout)="toasts.release(t.id)">
        <app-icon [icon]="circleCheck" />
        <p class="c-toast__text">{{ t.text }}</p>
        <button type="button" class="c-toast__close" aria-label="Dismiss" (click)="toasts.dismiss(t.id)"><app-icon [icon]="x" size="sm" /></button>
      </div>
    }
  `,
  styles: `
    .c-toast-region { position: fixed; right: var(--space-6); bottom: var(--space-6); z-index: var(--z-toast); display: grid; gap: var(--space-2); justify-items: end; pointer-events: none; }
    .c-toast { display: flex; align-items: center; gap: var(--space-3); min-width: 280px; max-width: 440px; padding: var(--space-3) var(--space-2) var(--space-3) var(--space-4); background: var(--bg-inverse); color: var(--text-inverse); border-radius: var(--radius-lg); box-shadow: var(--shadow-1); pointer-events: auto; }
    .c-toast__text { flex: 1; margin: 0; }
    .c-toast__close { display: inline-grid; place-items: center; width: 28px; height: 28px; padding: 0; border: 0; background: none; color: var(--text-inverse); }
    .c-toast__close:hover { background: none; color: var(--text-inverse); text-decoration: underline; }
    @media (prefers-reduced-motion: no-preference) { .c-toast { animation: c-toast-in var(--duration-slow) var(--ease-standard); } }
    @keyframes c-toast-in { from { transform: translateY(8px); opacity: 0; } }
    @media print { .c-toast-region { display: none !important; } }
  `,
})
export class ToastRegion {
  protected readonly toasts = inject(Toasts);
  protected readonly circleCheck = circleCheck;
  protected readonly x = x;
}
