import { TestBed } from '@angular/core/testing';
import { TOAST_MAX, TOAST_MS, ToastRegion, Toasts } from './toast';

afterEach(() => {
  vi.useRealTimers();
});

function render() {
  const fixture = TestBed.createComponent(ToastRegion);
  fixture.detectChanges();
  return { fixture, el: fixture.nativeElement as HTMLElement, toasts: TestBed.inject(Toasts) };
}

describe('Toasts', () => {
  it('speak in a polite live region that is not a status message', () => {
    const { el } = render();
    expect(el.getAttribute('aria-live')).toBe('polite');
    // The pages keep their own role="status" message for a finished action: one per page.
    expect(el.getAttribute('role')).toBeNull();
    expect(el.classList).toContain('c-toast-region');
  });

  it('show the words, go away after a while, and stay while the pointer is on them', () => {
    vi.useFakeTimers();
    const { fixture, el, toasts } = render();
    const id = toasts.show('1,204 rows imported.');
    fixture.detectChanges();
    expect(el.querySelector('.c-toast__text')?.textContent).toBe('1,204 rows imported.');
    toasts.hold(id);
    vi.advanceTimersByTime(TOAST_MS * 2);
    expect(toasts.toasts().length).toBe(1);
    toasts.release(id);
    vi.advanceTimersByTime(TOAST_MS);
    fixture.detectChanges();
    expect(el.querySelector('.c-toast')).toBeNull();
  });

  it('keep at most three, the newest last, and can be dismissed', () => {
    const { fixture, el, toasts } = render();
    for (const n of [1, 2, 3, 4]) toasts.show(`Done ${n}.`);
    fixture.detectChanges();
    const texts = () => Array.from(el.querySelectorAll('.c-toast__text')).map((p) => p.textContent);
    expect(texts()).toEqual(['Done 2.', 'Done 3.', 'Done 4.']);
    expect(TOAST_MAX).toBe(3);
    el.querySelector<HTMLButtonElement>('button[aria-label="Dismiss"]')!.click();
    fixture.detectChanges();
    expect(texts()).toEqual(['Done 3.', 'Done 4.']);
  });
});
