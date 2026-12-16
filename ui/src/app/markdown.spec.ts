import { TestBed } from '@angular/core/testing';
import { AttributeDefinition } from './api';
import { MARKDOWN_MAX, isWebAddress, parseField } from './edit';
import { Markdown, parseInline, parseMarkdown, safeHref } from './markdown';

/** Render a Markdown value and return its element. */
function render(text: string): HTMLElement {
  const fixture = TestBed.createComponent(Markdown);
  fixture.componentRef.setInput('text', text);
  fixture.detectChanges();
  return fixture.nativeElement as HTMLElement;
}

/** Every element below `el` (the host itself left out). */
function elements(el: HTMLElement): Element[] {
  return Array.from(el.querySelectorAll('*'));
}

/** The attack texts of the XSS cases: none may become markup, a handler or a script link. */
const ATTACKS = [
  '<script>alert(1)</script>',
  '<img src=x onerror=alert(1)>',
  '<a href="javascript:alert(1)">click</a>',
  '[click](javascript:alert(1))',
  '[click](JAVASCRIPT:alert(1))',
  '[click]( javascript:alert(1))',
  '[click](java\tscript:alert(1))',
  '[click](data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==)',
  '[click](vbscript:msgbox(1))',
  '[click](//evil.example/x)',
  '[click](/relative/path)',
  '<javascript:alert(1)>',
  '**<svg onload=alert(1)>**',
  '`<iframe src="javascript:alert(1)">`',
  '- <b onmouseover=alert(1)>item</b>',
  '> <style>body{display:none}</style>',
  '# <h1>title</h1>',
  '```\n<script>alert(1)</script>\n```',
  '[x](https://example.org" onclick="alert(1))',
];

describe('Markdown of attribute values', () => {
  it('keeps only http, https and mailto links', () => {
    expect(safeHref('https://wiki.example.org/a?b=1#c')).toBe('https://wiki.example.org/a?b=1#c');
    expect(safeHref(' http://10.0.0.5:8080/ ')).toBe('http://10.0.0.5:8080/');
    expect(safeHref('mailto:ops@example.org')).toBe('mailto:ops@example.org');
    for (const bad of ['javascript:alert(1)', 'JavaScript:alert(1)', 'data:text/html,x', 'vbscript:x', '//evil.example', '/path', 'https://a b', 'https://user@evil.example', 'java\nscript:x']) {
      expect(safeHref(bad)).toBeNull();
    }
  });

  it('refuses an address with a Unicode space, a control or an invisible format character, whatever the locale', () => {
    const bad = ['\u0001', '\u001f', '\u007f', '\u0085', '\u009f', '\u00a0', '\u1680', '\u180e', '\u2000', '\u200b', '\u200f', '\u2028', '\u202e', '\u202f', '\u205f', '\u2066', '\u206f', '\u3000', '\ufeff', ' '];
    for (const c of bad) {
      expect(safeHref(`https://x${c}y/`), c.codePointAt(0)!.toString(16)).toBeNull();
    }
    expect(safeHref('https://x\u202Emoc.evil/')).toBeNull();
    expect(safeHref('https://x\u200B')).toBeNull();
    expect(safeHref('https://xn--caf-dma.example/é')).toBe('https://xn--caf-dma.example/é');
  });

  it('reads paragraphs, headings, lists, quotes, code blocks and inline marks', () => {
    const blocks = parseMarkdown('# Runbook\n\nRestart **the service**, then *check* `systemctl`.\nSee [wiki](https://wiki.example.org).\n\n- one\n- two\n\n1. first\n2. second\n\n> note\n\n```\nsudo reboot\n```');
    expect(blocks.map((b) => b.kind)).toEqual(['heading', 'paragraph', 'list', 'list', 'quote', 'code']);
    expect(parseInline('a **b** *c* _d_ `e` [f](https://g.example)')).toEqual([
      { kind: 'text', text: 'a ' },
      { kind: 'strong', text: 'b' },
      { kind: 'text', text: ' ' },
      { kind: 'em', text: 'c' },
      { kind: 'text', text: ' ' },
      { kind: 'em', text: 'd' },
      { kind: 'text', text: ' ' },
      { kind: 'code', text: 'e' },
      { kind: 'text', text: ' ' },
      { kind: 'link', text: 'f', href: 'https://g.example' },
    ]);
    expect(parseInline('snake_case_name')).toEqual([{ kind: 'text', text: 'snake_case_name' }]);
  });

  it('renders the blocks as elements, links with their address', () => {
    const el = render('# Runbook\n\nSee [the wiki](https://wiki.example.org/x) or <mailto:ops@example.org>.\n\n- one\n- two');
    expect(el.querySelector('p.md-heading strong')?.textContent).toBe('Runbook');
    const links = Array.from(el.querySelectorAll('a'));
    expect(links.map((a) => a.getAttribute('href'))).toEqual(['https://wiki.example.org/x', 'mailto:ops@example.org']);
    expect(links[0].textContent).toBe('the wiki');
    expect(links[0].getAttribute('rel')).toBe('noreferrer');
    expect(el.querySelectorAll('ul li').length).toBe(2);
  });

  for (const attack of ATTACKS) {
    it(`shows ${JSON.stringify(attack)} as text, never as markup or a script link`, () => {
      const el = render(attack);
      const tags = elements(el).map((e) => e.tagName.toLowerCase());
      for (const tag of ['script', 'img', 'iframe', 'svg', 'style', 'h1', 'b', 'object', 'embed']) {
        expect(tags).not.toContain(tag);
      }
      for (const e of elements(el)) {
        for (const attr of Array.from(e.attributes)) {
          expect(attr.name.startsWith('on')).toBe(false);
          expect(attr.name === 'style' || attr.name === 'src').toBe(false);
        }
      }
      for (const a of Array.from(el.querySelectorAll('a'))) {
        expect(a.getAttribute('href') ?? '').toMatch(/^(https?:\/\/|mailto:)/i);
      }
      expect(el.innerHTML).not.toMatch(/<(script|img|iframe|svg|style)\b/i);
      // What was typed is still shown, as text.
      expect((el.textContent ?? '').trim().length).toBeGreaterThan(0);
    });
  }

  it('keeps the text of a refused link visible', () => {
    const el = render('[click](javascript:alert(1))');
    expect(el.querySelector('a')).toBeNull();
    expect(el.textContent).toContain('[click](javascript:alert(1))');
    expect(render('<script>alert(1)</script>').textContent).toContain('<script>alert(1)</script>');
  });
});

describe('Markdown: long and hostile texts', () => {
  const ms = (run: () => void): number => {
    const start = performance.now();
    run();
    return performance.now() - start;
  };

  for (const ch of ['[', '*', '_', '`', '<', '[x](']) {
    it(`renders 50,000 x ${JSON.stringify(ch)} fast (no quadratic scan)`, () => {
      const text = 'x ' + ch.repeat(Math.ceil(50000 / ch.length)); // 'x ': a paragraph, not a code fence
      expect(ms(() => parseInline(text))).toBeLessThan(1000);
      let el: HTMLElement | null = null;
      expect(ms(() => (el = render(text)))).toBeLessThan(2000);
      expect((el as HTMLElement | null)?.textContent?.length).toBeGreaterThanOrEqual(50000);
    });
  }

  it('still reads links and emphasis inside a long text', () => {
    const parts = parseInline('['.repeat(5000) + ' [wiki](https://wiki.example.org) and **bold**');
    expect(parts).toContainEqual({ kind: 'link', text: 'wiki', href: 'https://wiki.example.org' });
    expect(parts).toContainEqual({ kind: 'strong', text: 'bold' });
  });

  it('refuses a Markdown value over 20,000 characters in the form, as the database does', () => {
    const def: AttributeDefinition = { code: 'n', label: 'Notes', data_type: 'markdown', enum_values: null, ref_class: null, is_required: false };
    expect(MARKDOWN_MAX).toBe(20000);
    expect(parseField(def, 'a'.repeat(20000))).toEqual({ ok: true, value: 'a'.repeat(20000) });
    expect(parseField(def, 'a'.repeat(20001))).toEqual({ ok: false, error: 'Notes is too long: at most 20,000 characters, now 20,001.' });
  });
});

describe('web addresses: the same white space as the database', () => {
  it('refuses every white space of JavaScript and the C1 controls, anywhere', () => {
    for (const space of [' ', '\t', '\n', '\u000b', '\u00a0', '\u1680', '\u2000', '\u200a', '\u2028', '\u2029', '\u202f', '\u205f', '\u3000', '\ufeff', '\u0085']) {
      expect(isWebAddress(`https://a${space}b.example/`)).toBe(false);
      expect(isWebAddress(`https://a.example/x${space}y`)).toBe(false);
    }
    expect(isWebAddress('https://a.example/x\u200by')).toBe(true); // zero width space: not white space in \s either
    expect(isWebAddress('HTTPS://Example.org/caf\u00e9?q=1#top')).toBe(true);
  });
});
