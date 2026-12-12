import { ChangeDetectionStrategy, Component, ViewEncapsulation, input } from '@angular/core';
import { Icon } from './icon';
import { chevronRight } from './icons/chevron-right';

/**
 * A tree view (docs/design-system/components/Tree): organizations, locations. The page keeps its own `ul role="tree"`
 * with its name, and one `li role="treeitem"` per visible node (aria-level, aria-expanded, roving tabindex): this adds
 * the style. Each item holds a `div.c-tree__row` with `--level` (0 for a root) for the indent, the toggle
 * (`span[appTreeToggle]`), the link and a quiet `c-tree__meta`. The focus ring is on the row. Above the tree,
 * `div.c-tree__tools` holds "Expand all" and "Collapse all".
 *
 * ```html
 * <ul appTree role="tree" aria-label="Locations">
 *   <li role="treeitem" aria-level="1" tabindex="0"><div class="c-tree__row" [style.--level]="0">
 *     <span [appTreeToggle]="true" [open]="true"></span><a …>Lyon</a><span class="c-tree__meta"> · Site</span>
 *   </div></li>
 * </ul>
 * ```
 */
@Component({
  selector: 'ul[appTree]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-tree' },
  template: '<ng-content />',
  styles: `
    .c-tree { list-style: none; margin: 0; padding: 0; border-top: var(--stroke-1) solid var(--border); }
    .c-tree [role='treeitem'] { border-bottom: var(--stroke-1) solid var(--border-subtle); }
    .c-tree [role='treeitem']:focus-visible { outline: none; }
    .c-tree__row { display: flex; flex-wrap: wrap; align-items: center; gap: 0 var(--space-1); min-height: var(--row-compact); padding: 2px var(--space-2) 2px calc(var(--level) * 20px + var(--space-1)); }
    .c-tree__row:hover { background: var(--bg-hover-subtle); }
    .c-tree [role='treeitem']:focus-visible > .c-tree__row { outline: var(--stroke-2) solid var(--focus-ring); outline-offset: calc(-1 * var(--stroke-2)); }
    .c-tree__toggle { display: inline-grid; place-items: center; width: 20px; height: 20px; flex: none; color: var(--text-muted); cursor: pointer; }
    .c-tree__toggle--leaf { cursor: default; }
    .c-tree__toggle .c-icon { transition: transform var(--duration-base) var(--ease-standard); }
    .c-tree__toggle--open .c-icon { transform: rotate(90deg); }
    .c-tree__meta { color: var(--text-muted); font-size: 13px; }
    .c-tree__tools { display: flex; flex-wrap: wrap; gap: var(--space-2); margin: 0 0 var(--space-3); }
    @media print {
      .c-tree__tools, .c-tree__toggle { display: none; }
      .c-tree [role='treeitem'] { break-inside: avoid; }
    }
  `,
})
export class Tree {}

/**
 * The toggle of a tree item: a chevron that points down when the branch is open. It is hidden from screen readers:
 * the item says whether it is open (aria-expanded), and the arrow keys open and close it. A leaf keeps the room
 * of the toggle, so the names line up.
 *
 * `<span [appTreeToggle]="row.hasChildren" [open]="row.expanded" (click)="toggle(row)"></span>`
 */
@Component({
  selector: 'span[appTreeToggle]',
  imports: [Icon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'c-tree__toggle', 'aria-hidden': 'true', '[class.c-tree__toggle--open]': 'branch() && open()', '[class.c-tree__toggle--leaf]': '!branch()' },
  template: `@if (branch()) {<app-icon [icon]="chevron" size="sm" />}`,
})
export class TreeToggle {
  /** The item has children. */
  readonly branch = input.required<boolean>({ alias: 'appTreeToggle' });
  readonly open = input(false);
  protected readonly chevron = chevronRight;
}
