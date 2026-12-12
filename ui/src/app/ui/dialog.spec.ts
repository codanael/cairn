import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Dialog } from './dialog';
import { Drawer } from './drawer';

// The test document has no modal dialogs: count the calls of showModal and close, and make them set `open` as a
// browser does.
const calls: string[] = [];
const proto = HTMLDialogElement.prototype as unknown as Record<string, unknown>;
const saved = { showModal: proto['showModal'], close: proto['close'] };

beforeEach(() => {
  calls.length = 0;
  proto['showModal'] = function (this: HTMLDialogElement) {
    calls.push('showModal');
    this.setAttribute('open', '');
  };
  proto['close'] = function (this: HTMLDialogElement) {
    calls.push('close');
    this.removeAttribute('open');
  };
});

afterEach(() => {
  proto['showModal'] = saved.showModal;
  proto['close'] = saved.close;
  document.body.innerHTML = '';
});

@Component({
  imports: [Dialog, Drawer],
  template: `
    <button type="button" id="open" (click)="open.set(true)">Delete</button>
    <button type="button" id="side" (click)="side.set(true)">Where does this value come from</button>
    @if (open()) {
      <dialog appDialog labelledby="t" (cancelled)="cancelled = cancelled + 1; open.set(false)">
        <form class="confirm" aria-labelledby="t">
          <h2 id="t" tabindex="-1">Delete web-01?</h2>
          <input id="reason" />
          <button type="submit" id="go">Delete</button>
          <button type="button" id="cancel" (click)="open.set(false)">Cancel</button>
        </form>
      </dialog>
    }
    @if (side()) {
      <dialog appDrawer heading="CPU count" sub="Where this value comes from" (cancelled)="side.set(false)"><p>16</p></dialog>
    }
  `,
})
class Host {
  readonly open = signal(false);
  readonly side = signal(false);
  cancelled = 0;
}

async function render() {
  const fixture = TestBed.createComponent(Host);
  document.body.appendChild(fixture.nativeElement);
  fixture.detectChanges();
  await fixture.whenStable();
  return { fixture, host: fixture.componentInstance, el: fixture.nativeElement as HTMLElement };
}

async function openDialog(fixture: Awaited<ReturnType<typeof render>>['fixture'], el: HTMLElement, id = 'open') {
  const opener = el.querySelector<HTMLButtonElement>('#' + id)!;
  opener.focus();
  opener.click();
  fixture.detectChanges();
  await fixture.whenStable();
  return opener;
}

const wait = () => new Promise((resolve) => setTimeout(resolve));

describe('Dialog', () => {
  it('opens as a modal dialog around the form of the page, named by its title', async () => {
    const { fixture, el } = await render();
    await openDialog(fixture, el);
    const dialog = el.querySelector('dialog') as HTMLDialogElement;
    expect(calls).toEqual(['showModal']);
    expect(dialog.classList).toContain('c-dialog');
    expect(dialog.getAttribute('aria-labelledby')).toBe('t');
    // The form of the page is inside, as it was: tests and people find it by the same names.
    expect(dialog.querySelector('form.confirm[aria-labelledby="t"]')).not.toBeNull();
    // The focus is inside.
    expect(dialog.contains(document.activeElement)).toBe(true);
  });

  it('cancels on Escape: the page takes it away, and the focus goes back to the opener', async () => {
    const { fixture, host, el } = await render();
    const opener = await openDialog(fixture, el);
    const dialog = el.querySelector('dialog') as HTMLDialogElement;
    const cancel = new Event('cancel', { cancelable: true });
    dialog.dispatchEvent(cancel);
    expect(cancel.defaultPrevented).toBe(true); // the page closes it, not the browser
    fixture.detectChanges();
    expect(host.cancelled).toBe(1);
    expect(el.querySelector('dialog')).toBeNull();
    expect(calls).toEqual(['showModal', 'close']);
    await wait();
    expect(document.activeElement).toBe(opener);
  });

  it('follows the browser when it closes the dialog by itself', async () => {
    const { fixture, host, el } = await render();
    await openDialog(fixture, el);
    el.querySelector('dialog')!.dispatchEvent(new Event('close'));
    fixture.detectChanges();
    expect(host.cancelled).toBe(1);
    expect(el.querySelector('dialog')).toBeNull();
  });

  it('keeps Tab and Shift+Tab inside', async () => {
    const { fixture, el } = await render();
    await openDialog(fixture, el);
    const dialog = el.querySelector('dialog') as HTMLDialogElement;
    const reason = el.querySelector<HTMLElement>('#reason')!;
    const cancel = el.querySelector<HTMLElement>('#cancel')!;
    const tab = (shiftKey: boolean) => {
      const event = new KeyboardEvent('keydown', { key: 'Tab', shiftKey, bubbles: true, cancelable: true });
      document.activeElement!.dispatchEvent(event);
      return event.defaultPrevented;
    };
    cancel.focus();
    expect(tab(false)).toBe(true);
    expect(document.activeElement).toBe(reason); // from the last stop to the first
    expect(tab(true)).toBe(true);
    expect(document.activeElement).toBe(cancel); // and back
    // From the title (focused by the page), Shift+Tab goes to the last stop too, never out of the dialog.
    el.querySelector<HTMLElement>('#t')!.focus();
    expect(tab(true)).toBe(true);
    expect(document.activeElement).toBe(cancel);
    // Between two stops the browser moves on its own.
    reason.focus();
    expect(tab(false)).toBe(false);
    expect(dialog.contains(document.activeElement)).toBe(true);
  });

  it('gives the focus back to a button the page draws again with the same id', async () => {
    const { fixture, host, el } = await render();
    const opener = await openDialog(fixture, el);
    opener.remove(); // the page hides its button while the dialog is open…
    host.open.set(false);
    fixture.detectChanges();
    const again = document.createElement('button');
    again.id = 'open'; // …and draws it again
    el.appendChild(again);
    await wait();
    expect(document.activeElement).toBe(again);
  });

  it('opens on its title, and without modal dialogs (an older browser, a test document) it still opens', async () => {
    proto['showModal'] = undefined;
    proto['close'] = undefined;
    const { fixture, host, el } = await render();
    const opener = await openDialog(fixture, el);
    const dialog = el.querySelector('dialog') as HTMLDialogElement;
    expect(dialog.hasAttribute('open')).toBe(true);
    expect(document.activeElement?.id).toBe('t'); // the question is read first
    host.open.set(false);
    fixture.detectChanges();
    expect(el.querySelector('dialog')).toBeNull();
    await wait();
    expect(document.activeElement).toBe(opener);
  });

  it('leaves the focus where the page put it', async () => {
    const { fixture, host, el } = await render();
    await openDialog(fixture, el);
    host.open.set(false);
    fixture.detectChanges();
    el.querySelector<HTMLElement>('#side')!.focus();
    await wait();
    expect(document.activeElement?.id).toBe('side');
  });
});

describe('Drawer', () => {
  it('opens from the side with its title, and the close button cancels', async () => {
    const { fixture, el } = await render();
    const opener = await openDialog(fixture, el, 'side');
    const drawer = el.querySelector('dialog') as HTMLDialogElement;
    expect(drawer.classList).toContain('c-drawer');
    const title = drawer.querySelector('h2')!;
    expect(title.textContent).toBe('CPU count');
    expect(drawer.getAttribute('aria-labelledby')).toBe(title.id);
    expect(document.getElementById(drawer.getAttribute('aria-describedby')!)?.textContent).toBe('Where this value comes from');
    expect(drawer.querySelector('.c-drawer__body')?.textContent).toBe('16');
    drawer.querySelector<HTMLButtonElement>('button[aria-label="Close"]')!.click();
    fixture.detectChanges();
    expect(el.querySelector('dialog')).toBeNull();
    await wait();
    expect(document.activeElement).toBe(opener);
  });
});
