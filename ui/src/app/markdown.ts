import { Component, computed, input } from '@angular/core';

/**
 * A small, safe Markdown reader for attribute values of type `markdown`. It never produces HTML: the text becomes a
 * list of blocks and inline parts, and the templates below bind them as text. So `<script>` or `<img onerror>` in a
 * value is shown as it is typed. Links keep only http, https and mailto addresses; any other link (javascript:,
 * data:, a relative path) is shown as plain text.
 *
 * Supported: paragraphs, headings (`#`), lists (`-`, `*`, `1.`), quotes (`>`), code blocks (```), and inline
 * `code`, **bold**, *italic* or _italic_, [links](https://...) and <https://...>.
 */

export type Inline =
  | { kind: 'text' | 'strong' | 'em' | 'code'; text: string }
  | { kind: 'link'; text: string; href: string };

export type Block =
  | { kind: 'paragraph' | 'heading' | 'quote'; parts: Inline[] }
  | { kind: 'list'; ordered: boolean; items: Inline[][] }
  | { kind: 'code'; text: string };

/**
 * The characters a link address never holds: the space, the control characters (U+0000-U+001F, U+007F-U+009F), and
 * the other Unicode spaces and the invisible format characters (zero-width ones, bidi marks such as U+202E, U+FEFF).
 * An invisible character can make an address look like another one. Written as code points, so the rule is the same
 * everywhere: the same list as `collab.url_ok` of migration 0079.
 */
// eslint-disable-next-line no-control-regex
export const NOT_IN_ADDRESS = /[ \u0000-\u001f\u007f-\u00a0\u1680\u180e\u2000-\u200f\u2028-\u202f\u205f-\u206f\u3000\ufeff]/;

/** The address itself when a link may point to it (http, https or mailto, no space, control or format character), else null. */
export function safeHref(url: string): string | null {
  const href = url.trim();
  if (NOT_IN_ADDRESS.test(href)) {
    return null;
  }
  return /^(https?:\/\/[^/?#@]+([/?#].*)?|mailto:[^@]+@.+)$/i.test(href) ? href : null;
}

// Every piece has a bound, so a text with many unclosed `[`, `*` or `` ` `` costs a few hundred steps per character at
// most, not a scan to the end of the text from each one.
const INLINE =
  /`([^`]{1,500})`|\*\*([^*]{1,500})\*\*|\*([^*\s][^*]{0,500})\*|(?<![A-Za-z0-9])_([^_\s][^_]{0,500})_(?![A-Za-z0-9])|\[([^[\]]{1,500})\]\(([^)]{0,2048})\)|<([^<>\s]{1,2048})>/g;

/** The inline parts of one line or paragraph. */
export function parseInline(text: string): Inline[] {
  const parts: Inline[] = [];
  const push = (part: Inline) => {
    const last = parts[parts.length - 1];
    if (part.kind === 'text' && last?.kind === 'text') {
      last.text += part.text;
    } else if (part.text !== '') {
      parts.push(part);
    }
  };
  let at = 0;
  for (const m of text.matchAll(INLINE)) {
    push({ kind: 'text', text: text.slice(at, m.index) });
    at = m.index + m[0].length;
    if (m[1] !== undefined) {
      push({ kind: 'code', text: m[1] });
    } else if (m[2] !== undefined) {
      push({ kind: 'strong', text: m[2] });
    } else if (m[3] !== undefined || m[4] !== undefined) {
      push({ kind: 'em', text: m[3] ?? m[4] });
    } else if (m[5] !== undefined) {
      const href = safeHref(m[6]);
      push(href ? { kind: 'link', text: m[5], href } : { kind: 'text', text: m[0] });
    } else {
      const href = safeHref(m[7]);
      push(href ? { kind: 'link', text: href, href } : { kind: 'text', text: m[0] });
    }
  }
  push({ kind: 'text', text: text.slice(at) });
  return parts;
}

const BULLET = /^\s*[-*+]\s+(.*)$/;
const NUMBER = /^\s*\d{1,9}[.)]\s+(.*)$/;

/** The blocks of a Markdown text. */
export function parseMarkdown(source: string): Block[] {
  const lines = source.replace(/\r\n?/g, '\n').split('\n');
  const blocks: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.trim() === '') {
      i++;
    } else if (/^\s*```/.test(line)) {
      const code: string[] = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) {
        code.push(lines[i++]);
      }
      i++; // the closing fence, if any
      blocks.push({ kind: 'code', text: code.join('\n') });
    } else if (/^\s*#{1,6}\s+/.test(line)) {
      blocks.push({ kind: 'heading', parts: parseInline(line.replace(/^\s*#{1,6}\s+/, '').replace(/\s+#+\s*$/, '')) });
      i++;
    } else if (BULLET.test(line) || NUMBER.test(line)) {
      const ordered = !BULLET.test(line);
      const pattern = ordered ? NUMBER : BULLET;
      const items: Inline[][] = [];
      while (i < lines.length && pattern.test(lines[i])) {
        items.push(parseInline((pattern.exec(lines[i]) ?? ['', ''])[1]));
        i++;
      }
      blocks.push({ kind: 'list', ordered, items });
    } else if (/^\s*>/.test(line)) {
      const quote: string[] = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) {
        quote.push(lines[i++].replace(/^\s*>\s?/, ''));
      }
      blocks.push({ kind: 'quote', parts: parseInline(quote.join(' ')) });
    } else {
      const text: string[] = [];
      while (
        i < lines.length &&
        lines[i].trim() !== '' &&
        !/^\s*(```|#{1,6}\s|>)/.test(lines[i]) &&
        !BULLET.test(lines[i]) &&
        !NUMBER.test(lines[i])
      ) {
        text.push(lines[i++].trim());
      }
      blocks.push({ kind: 'paragraph', parts: parseInline(text.join(' ')) });
    }
  }
  return blocks;
}

/** Inline parts, bound as text. */
@Component({
  selector: 'app-md-inline',
  template: `@for (p of parts(); track $index) {@switch (p.kind) {@case ('strong') {<strong>{{ p.text }}</strong>}@case ('em') {<em>{{ p.text }}</em>}@case ('code') {<code>{{ p.text }}</code>}@case ('link') {<a [href]="href(p)" rel="noreferrer">{{ p.text }}</a>}@default {{{ p.text }}}}}`,
})
export class MarkdownInline {
  readonly parts = input.required<Inline[]>();

  protected href(part: Inline): string | null {
    return part.kind === 'link' ? part.href : null;
  }
}

/** A Markdown value, shown without any HTML of its own. */
@Component({
  selector: 'app-markdown',
  imports: [MarkdownInline],
  host: { class: 'markdown' },
  template: `
    @for (b of blocks(); track $index) {
      @switch (b.kind) {
        @case ('heading') {
          <p class="md-heading"><strong><app-md-inline [parts]="b.parts" /></strong></p>
        }
        @case ('quote') {
          <blockquote><app-md-inline [parts]="b.parts" /></blockquote>
        }
        @case ('code') {
          <pre><code>{{ b.text }}</code></pre>
        }
        @case ('list') {
          @if (b.ordered) {
            <ol>
              @for (item of b.items; track $index) {
                <li><app-md-inline [parts]="item" /></li>
              }
            </ol>
          } @else {
            <ul>
              @for (item of b.items; track $index) {
                <li><app-md-inline [parts]="item" /></li>
              }
            </ul>
          }
        }
        @default {
          <p><app-md-inline [parts]="b.parts" /></p>
        }
      }
    }
  `,
})
export class Markdown {
  readonly text = input.required<string>();
  protected readonly blocks = computed(() => parseMarkdown(this.text()));
}
