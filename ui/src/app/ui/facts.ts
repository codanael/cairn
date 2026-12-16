import { ChangeDetectionStrategy, Component, ViewEncapsulation, input } from '@angular/core';

/**
 * Label and value pairs (docs/design-system/components/FactList): the facts of an item. The page keeps its own `dl`,
 * `dt` and `dd`; the class `facts` stays, as pages and tests find the facts by it. `stack` puts each label above
 * its value, for a narrow side column. A missing value reads "Not set" (`c-facts__empty`), never a dash.
 * `c-facts__origin` and `c-facts__action` are small icon buttons after a value (where it comes from, change it).
 *
 * `<dl appFacts><dt>Class</dt><dd>Server</dd></dl>`
 */
@Component({
  // On the native element, so it keeps its list semantics.
  selector: 'dl[appFacts]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'facts c-facts', '[class.c-facts--stack]': 'stack()' },
  template: '<ng-content />',
  styles: `
    .c-facts { display: grid; grid-template-columns: minmax(96px, var(--facts-label)) minmax(0, 1fr); gap: var(--space-2) var(--space-4); margin: var(--space-2) 0; }
    .c-facts > dt { font-weight: 400; color: var(--text-muted); overflow-wrap: anywhere; }
    .c-facts > dd { margin: 0; color: var(--text); overflow-wrap: anywhere; }
    .c-facts--stack { grid-template-columns: minmax(0, 1fr); gap: 0; }
    .c-facts--stack > dt { font-size: 13px; line-height: 18px; }
    .c-facts--stack > dd + dt { margin-top: var(--space-3); }
    .c-facts__empty { color: var(--text-muted); }
    .c-facts__origin, .c-facts__action { display: inline-grid; place-items: center; width: 24px; height: 24px; margin: -2px 0 -2px var(--space-1); padding: 0; border: 0; border-radius: var(--radius-sm); background: none; color: var(--text-muted); vertical-align: middle; cursor: pointer; }
    .c-facts__origin:hover, .c-facts__action:hover { background: var(--bg-hover); color: var(--text-strong); }
    @media print { .c-facts { break-inside: avoid; } }
  `,
})
export class Facts {
  readonly stack = input(false);
}
