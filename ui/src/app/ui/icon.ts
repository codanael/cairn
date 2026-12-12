import { ChangeDetectionStrategy, Component, ElementRef, Renderer2, effect, inject, input, viewChild } from '@angular/core';

/** The SVG elements a Lucide icon is made of. */
export type IconTag = 'path' | 'circle' | 'rect' | 'line' | 'polyline' | 'polygon' | 'ellipse';

/**
 * One icon: its inner SVG elements, in order, as Lucide draws them on a 24 x 24 grid. Each icon has its own file
 * in the icons folder (never one map of all icons: every icon would then be in the first download).
 */
export type IconNode = readonly (readonly [IconTag, Readonly<Record<string, string>>])[];

const TAGS: ReadonlySet<string> = new Set<IconTag>(['path', 'circle', 'rect', 'line', 'polyline', 'polygon', 'ellipse']);

/**
 * Draws one icon in the text colour, 16 px (14 px with size "sm", 20 px with "lg"). An icon never replaces a word:
 * it is hidden from screen readers, and the control around it carries the name (docs/design-system, Icons).
 *
 * `<app-icon [icon]="search" />` with `import { search } from './ui/icons/search';`
 */
@Component({
  selector: 'app-icon',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<svg
    #svg
    class="c-icon"
    [class.c-icon--sm]="size() === 'sm'"
    [class.c-icon--lg]="size() === 'lg'"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    stroke-width="2"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
    focusable="false"
  ></svg>`,
})
export class Icon {
  readonly icon = input.required<IconNode>();
  readonly size = input<'sm' | 'md' | 'lg'>('md');

  private readonly svg = viewChild.required<ElementRef<SVGSVGElement>>('svg');
  private readonly renderer = inject(Renderer2);

  constructor() {
    effect(() => {
      const svg = this.svg().nativeElement;
      for (const old of Array.from(svg.childNodes)) {
        this.renderer.removeChild(svg, old);
      }
      for (const [tag, attrs] of this.icon()) {
        if (!TAGS.has(tag)) {
          continue;
        }
        const el = this.renderer.createElement(tag, 'svg') as SVGElement;
        for (const [name, value] of Object.entries(attrs)) {
          this.renderer.setAttribute(el, name, value);
        }
        this.renderer.appendChild(svg, el);
      }
    });
  }
}
