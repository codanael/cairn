import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { Breadcrumb } from './breadcrumb';
import { Tree, TreeToggle } from './tree';

@Component({
  imports: [Breadcrumb, Tree, TreeToggle],
  template: `
    <ul appTree role="tree" aria-label="Places">
      <li role="treeitem" aria-level="1" aria-selected="true" [attr.aria-expanded]="open()" tabindex="0">
        <div class="c-tree__row" [style.--level]="0">
          <span aria-hidden="true" [appTreeToggle]="true" [open]="open()"></span><a href="#">Lyon</a>
        </div>
      </li>
      <li role="treeitem" aria-level="2" aria-selected="false" tabindex="-1">
        <div class="c-tree__row" [style.--level]="1"><span aria-hidden="true" [appTreeToggle]="false"></span><a href="#">Room 1</a></div>
      </li>
    </ul>
    <nav appBreadcrumb label="Belongs to" [crumbs]="[{ label: 'Group', link: '/g' }, { label: 'IT' }]"></nav>
  `,
})
class Host {
  readonly open = signal(true);
}

function render() {
  TestBed.configureTestingModule({ providers: [provideRouter([])] });
  const fixture = TestBed.createComponent(Host);
  fixture.detectChanges();
  return { fixture, el: fixture.nativeElement as HTMLElement };
}

describe('Tree', () => {
  it('keeps the roles and names of the page, and draws a chevron only on a branch', () => {
    const { el } = render();
    const tree = el.querySelector('[role=tree]') as HTMLElement;
    expect(tree.classList).toContain('c-tree');
    expect(tree.getAttribute('aria-label')).toBe('Places');
    const toggles = Array.from(el.querySelectorAll('.c-tree__toggle'));
    expect(toggles.map((t) => t.getAttribute('aria-hidden'))).toEqual(['true', 'true']);
    expect(toggles[0].querySelector('svg')).not.toBeNull();
    expect(toggles[1].querySelector('svg')).toBeNull();
    expect(toggles[1].classList).toContain('c-tree__toggle--leaf');
    // The name of an item is its words: the chevron adds none.
    expect(el.querySelector('[role=treeitem]')?.textContent?.trim()).toBe('Lyon');
  });

  it('turns the chevron of an open branch', () => {
    const { fixture, el } = render();
    const toggle = el.querySelector('.c-tree__toggle') as HTMLElement;
    expect(toggle.classList).toContain('c-tree__toggle--open');
    fixture.componentInstance.open.set(false);
    fixture.detectChanges();
    expect(toggle.classList).not.toContain('c-tree__toggle--open');
  });

  it('indents a row by its level', () => {
    const { el } = render();
    const rows = Array.from(el.querySelectorAll<HTMLElement>('.c-tree__row'));
    expect(rows.map((r) => r.style.getPropertyValue('--level'))).toEqual(['0', '1']);
  });
});

describe('Breadcrumb name', () => {
  it('takes the name the page gives, the last step not a link', () => {
    const { el } = render();
    const nav = el.querySelector('nav') as HTMLElement;
    expect(nav.getAttribute('aria-label')).toBe('Belongs to');
    expect(nav.querySelectorAll('a').length).toBe(1);
    expect(nav.querySelector('[aria-current=page]')?.textContent).toBe('IT');
  });
});
