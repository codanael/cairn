import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Icon, IconNode } from './icon';
import { building2 as buildingTwo } from './icons/building-2';
import { search } from './icons/search';
import { x } from './icons/x';

@Component({
  imports: [Icon],
  template: `<button type="button" aria-label="Close"><app-icon [icon]="icon()" [size]="size()" /></button>`,
})
class Host {
  readonly icon = signal<IconNode>(search);
  readonly size = signal<'sm' | 'md' | 'lg'>('md');
}

function render(): { host: Host; el: HTMLElement; detect: () => void } {
  const fixture = TestBed.createComponent(Host);
  fixture.detectChanges();
  return { host: fixture.componentInstance, el: fixture.nativeElement as HTMLElement, detect: () => fixture.detectChanges() };
}

describe('Icon', () => {
  it('draws the inner elements of the icon in an SVG that takes the text colour', () => {
    const { el } = render();
    const svg = el.querySelector('svg')!;
    expect(svg.namespaceURI).toBe('http://www.w3.org/2000/svg');
    expect(svg.getAttribute('viewBox')).toBe('0 0 24 24');
    expect(svg.getAttribute('stroke')).toBe('currentColor');
    expect(svg.getAttribute('stroke-width')).toBe('2');
    expect(svg.getAttribute('fill')).toBe('none');
    expect(svg.classList).toContain('c-icon');
    const children = Array.from(svg.children);
    expect(children.map((c) => c.tagName)).toEqual(['circle', 'path']);
    expect(children.every((c) => c.namespaceURI === 'http://www.w3.org/2000/svg')).toBe(true);
    expect(children[0].getAttribute('r')).toBe('8');
    expect(children[1].getAttribute('d')).toBe('m21 21-4.3-4.3');
  });

  it('is hidden from screen readers: the control around it carries the name', () => {
    const { el } = render();
    const svg = el.querySelector('svg')!;
    expect(svg.getAttribute('aria-hidden')).toBe('true');
    expect(svg.getAttribute('focusable')).toBe('false');
    expect(el.querySelector('button')!.getAttribute('aria-label')).toBe('Close');
    expect(el.textContent!.trim()).toBe('');
  });

  it('changes icon and size', () => {
    const { host, el, detect } = render();
    host.icon.set(x);
    host.size.set('sm');
    detect();
    const svg = el.querySelector('svg')!;
    expect(Array.from(svg.children).map((c) => c.getAttribute('d'))).toEqual(['M18 6 6 18', 'm6 6 12 12']);
    expect(svg.classList).toContain('c-icon--sm');
    host.icon.set(buildingTwo);
    host.size.set('lg');
    detect();
    expect(svg.children.length).toBe(7);
    expect(svg.classList).toContain('c-icon--lg');
    expect(svg.classList).not.toContain('c-icon--sm');
  });

  it('draws only SVG shapes', () => {
    const { host, el, detect } = render();
    host.icon.set([['script' as 'path', { src: 'x.js' }], ['path', { d: 'M1 1h2' }]]);
    detect();
    const svg = el.querySelector('svg')!;
    expect(Array.from(svg.children).map((c) => c.tagName)).toEqual(['path']);
  });
});
