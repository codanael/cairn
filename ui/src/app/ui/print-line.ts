import { formatDate } from '@angular/common';
import { ChangeDetectionStrategy, Component, ElementRef, ViewEncapsulation, computed, effect, inject, signal } from '@angular/core';
import { Auth } from '../auth';
import { Author } from '../author';

/**
 * The line on top of a printed page: "Printed from Cairn on 2026-12-12 10:30 by Ada Lovelace" (the person signed in,
 * or the name they write changes with; no name when there is none). It shows only on paper. The words are drawn by
 * the style (`content`), so on screen they are not text of the page: a search for a name does not find them. The
 * time is the time of the print (the event `beforeprint`).
 *
 * `<p appPrintLine></p>`
 */
@Component({
  selector: 'p[appPrintLine]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-print-line', '(window:beforeprint)': 'stamp()' },
  template: '',
  styles: `
    .c-print-line { display: none; }
    @media print {
      .c-print-line { display: block; margin: 0 0 var(--space-3); color: var(--text-muted); font-size: 12px; line-height: 16px; }
      .c-print-line::before { content: attr(data-line); }
    }
  `,
})
export class PrintLine {
  private readonly auth = inject(Auth);
  private readonly author = inject(Author);
  private readonly el = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  private readonly at = signal(new Date());
  /** The words of the line. */
  readonly line = computed(() => printLineText(this.at(), this.auth.displayName() || this.author.name()));

  constructor() {
    effect(() => this.el.setAttribute('data-line', this.line()));
  }

  /** The time of the print. The attribute is set at once: the browser lays the page out before any change detection. */
  stamp(): void {
    this.at.set(new Date());
    this.el.setAttribute('data-line', this.line());
  }
}

/** "Printed from Cairn on 2026-12-12 10:30 by Ada", without "by" when there is no name. */
export function printLineText(at: Date, who: string): string {
  const name = who.trim();
  return `Printed from Cairn on ${formatDate(at, 'yyyy-MM-dd HH:mm', 'en-US')}${name ? ` by ${name}` : ''}`;
}
