import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { Breadcrumb, Crumb } from './breadcrumb';
import { PageHeader } from './page-header';

@Component({
  imports: [Breadcrumb, PageHeader],
  template: `
    <main>
      <header appPageHeader [heading]="heading()">
        @if (crumbs().length > 0) {
          <nav appBreadcrumb [crumbs]="crumbs()"></nav>
        }
        <ng-container ngProjectAs="[pageMeta]">
          @if (meta()) {
            <span class="meta">Server</span>
          }
        </ng-container>
        <ng-container ngProjectAs="[pageActions]">
          @if (actions()) {
            <a href="#" class="first">Import</a>
            <a href="#" class="c-btn c-btn--primary">New item</a>
          }
        </ng-container>
      </header>
    </main>
  `,
})
class Host {
  readonly heading = signal('Configuration items');
  readonly crumbs = signal<Crumb[]>([]);
  readonly meta = signal(false);
  readonly actions = signal(true);
}

function render() {
  TestBed.configureTestingModule({ providers: [provideRouter([])] });
  const fixture = TestBed.createComponent(Host);
  fixture.detectChanges();
  const el = fixture.nativeElement as HTMLElement;
  return { host: fixture.componentInstance, el, header: el.querySelector('header') as HTMLElement, detect: () => fixture.detectChanges() };
}

describe('Page header', () => {
  it('is a header inside main (not a second banner) with one h1 that holds only the title', () => {
    const { el, header } = render();
    expect(header.closest('main')).not.toBeNull();
    expect(header.classList).toContain('c-page-header');
    expect(el.querySelectorAll('h1').length).toBe(1);
    expect(header.querySelector('h1')?.textContent).toBe('Configuration items');
    expect(header.querySelector('h1')?.children.length).toBe(0);
  });

  it('puts the actions on the title row, in the order of the page', () => {
    const { header } = render();
    const actions = header.querySelector('.c-page-header__row .c-page-header__actions') as HTMLElement;
    expect(Array.from(actions.querySelectorAll('a')).map((a) => a.textContent)).toEqual(['Import', 'New item']);
  });

  it('leaves the meta line and the actions empty when the page has none, so they take no room', () => {
    const { host, header, detect } = render();
    const meta = header.querySelector('.c-page-header__meta') as HTMLElement;
    expect(meta.children.length).toBe(0);
    expect(meta.textContent).toBe('');
    host.meta.set(true);
    host.actions.set(false);
    detect();
    expect(meta.querySelector('.meta')?.textContent).toBe('Server');
    expect(header.querySelector('.c-page-header__actions')?.children.length).toBe(0);
  });

  it('follows a new title', () => {
    const { host, header, detect } = render();
    host.heading.set('demo-esx-01');
    detect();
    expect(header.querySelector('h1')?.textContent).toBe('demo-esx-01');
  });

  it('shows a breadcrumb above the title: links up, then the current page, not a link', () => {
    const { host, header, detect } = render();
    host.crumbs.set([{ label: 'Organizations', link: '/organizations' }, { label: 'Retail', link: '/organizations/r' }, { label: 'Shop team' }]);
    detect();
    const nav = header.querySelector('nav.c-breadcrumb') as HTMLElement;
    expect(nav.getAttribute('aria-label')).toBe('Breadcrumb');
    expect(nav.compareDocumentPosition(header.querySelector('h1') as Node) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const items = Array.from(nav.querySelectorAll('li'));
    expect(items.map((li) => li.textContent?.trim())).toEqual(['Organizations', 'Retail', 'Shop team']);
    expect(items[0].querySelector('a')?.getAttribute('href')).toBe('/organizations');
    const current = items[2].querySelector('[aria-current=page]') as HTMLElement;
    expect(current.tagName).toBe('SPAN');
    expect(current.getAttribute('title')).toBe('Shop team');
    expect(items[2].querySelector('a')).toBeNull();
  });
});
