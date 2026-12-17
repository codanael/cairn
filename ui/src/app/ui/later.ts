import { ApplicationRef, DestroyRef, inject } from '@angular/core';
import { firstValueFrom } from 'rxjs';

// The only file of the app that starts a timer: eslint.config.js forbids `setTimeout` and the like everywhere else.
// A bare timer often hides a timing problem, and the next change copies it. Pick the name below that says why you wait.

/** Runs `run` once the page shows the latest changes: Angular has drawn the new state. */
export function whenDrawn(run: () => void): void {
  setTimeout(run);
}

/**
 * Waits until the page is complete: no API call under way (api.service.ts tells Angular of each), no `@defer` chunk
 * loading, nothing left to draw. Use it before something that needs the whole page (print, scroll to a section).
 * Angular can be stable for a moment between two steps (a chunk loaded, its part not yet drawn): the page waits
 * until it is still stable once drawn.
 */
export async function whenSettled(app: ApplicationRef): Promise<void> {
  do {
    await app.whenStable();
    await new Promise<void>((resolve) => setTimeout(resolve));
  } while (!(await firstValueFrom(app.isStable)));
}

/** Once the page is drawn, moves the focus to the element with this id, or to what `find` returns. No element, no move. */
export function focusWhenDrawn(target: string | (() => HTMLElement | null | undefined)): void {
  whenDrawn(() => (typeof target === 'string' ? document.getElementById(target) : target())?.focus());
}

/** Runs `run` after `ms`, for a delay the person sees (a toast that goes away). Returns a function that cancels it. */
export function after(ms: number, run: () => void): () => void {
  const id = setTimeout(run, ms);
  return () => clearTimeout(id);
}

/** Runs `run` every `ms`, for a count the page asks again (the bell). Returns a function that stops it. */
export function every(ms: number, run: () => void): () => void {
  const id = setInterval(run, ms);
  return () => clearInterval(id);
}

/** Waits `ms`: the gap between two polls of a long task. */
export function pause(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Runs the last call only, `ms` after the calls stop (typing in a search box). Use `debounced()` to make one. */
export class Debounce {
  private timer: ReturnType<typeof setTimeout> | undefined;

  constructor(private readonly ms: number) {}

  /** Cancels the call that waits, and plans this one. */
  run(call: () => void): void {
    this.cancel();
    this.timer = setTimeout(call, this.ms);
  }

  cancel(): void {
    clearTimeout(this.timer);
    this.timer = undefined;
  }
}

/** A `Debounce` that is cancelled when its component is destroyed. Call it in a field initializer or a constructor. */
export function debounced(ms: number): Debounce {
  const debounce = new Debounce(ms);
  inject(DestroyRef).onDestroy(() => debounce.cancel());
  return debounce;
}
