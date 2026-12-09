import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { App } from './app';
import { Auth } from './auth';

@Component({ template: '<h1>Old page</h1><label>Name <input /></label>' })
class OldPage {}

@Component({ template: '<h1>New page</h1>' })
class NewPage {}

/** A route that loads on first use, with a download the test ends when it wants. */
function lazyRoute() {
  let done: (c: typeof NewPage) => void = () => undefined;
  const download = new Promise<typeof NewPage>((resolve) => (done = resolve));
  return { loadComponent: () => download, finish: () => done(NewPage) };
}

function setUp(lazy: ReturnType<typeof lazyRoute>) {
  const auth = { mode: signal('open'), status: signal('ready'), user: signal(null), displayName: signal(''), canWrite: signal(true) };
  TestBed.configureTestingModule({
    providers: [
      provideRouter([
        { path: '', component: OldPage },
        { path: 'new', loadComponent: lazy.loadComponent },
        { path: 'forbidden', loadComponent: lazy.loadComponent, canActivate: [() => false] },
      ]),
      { provide: Auth, useValue: auth },
    ],
  });
}

async function flush(): Promise<void> {
  for (let i = 0; i < 50; i++) {
    await Promise.resolve();
  }
}

describe('a page that loads on first use', () => {
  it('hides the page being left at once while it downloads, with a status, then shows the new page', async () => {
    const lazy = lazyRoute();
    setUp(lazy);
    const fixture = TestBed.createComponent(App);
    const router = TestBed.inject(Router);
    await router.navigateByUrl('/');
    await fixture.whenStable();
    const root = fixture.nativeElement as HTMLElement;
    const page = root.querySelector('main > div') as HTMLElement;
    expect(page.textContent).toContain('Old page');
    expect(page.hidden).toBe(false);

    const opened = router.navigateByUrl('/new');
    await flush();
    // Hidden before any change detection: the next key press cannot reach the old page.
    expect(page.hidden).toBe(true);
    expect(page.textContent).toContain('Old page');
    fixture.detectChanges();
    expect(root.querySelector('main [role="status"]')?.textContent).toContain('Loading the page');

    lazy.finish();
    expect(await opened).toBe(true);
    await fixture.whenStable();
    expect(page.hidden).toBe(false);
    expect(page.textContent).toContain('New page');
    expect(root.querySelector('main [role="status"]')).toBeNull();
  });

  it('shows the page again when a guard stops the navigation', async () => {
    const lazy = lazyRoute();
    setUp(lazy);
    const fixture = TestBed.createComponent(App);
    const router = TestBed.inject(Router);
    await router.navigateByUrl('/');
    await fixture.whenStable();
    expect(await router.navigateByUrl('/forbidden')).toBe(false);
    await fixture.whenStable();
    const page = (fixture.nativeElement as HTMLElement).querySelector('main > div') as HTMLElement;
    expect(page.hidden).toBe(false);
    expect(page.textContent).toContain('Old page');
  });
});
