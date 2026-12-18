import { Inline, TextParts } from './markdown';

// Mentions in notes (ADR 0075): the rule of a name, and the parts of a text. Only the notes (a lazy chunk) use it.

/**
 * A mention in a text: `@` at the start or after a character that is not a letter, a digit, `_`, `.`, `@`, `/` or `-`,
 * then a name of letters, digits, `.`, `_` and `-` that starts with a letter or a digit and ends with a letter, a
 * digit or `_` (at most 200 characters). Group 1 is the name. The same rule as `collab.mention_names` of migration
 * 0087: keep the two the same.
 */
export const MENTION = /(?:^|[^A-Za-z0-9_.@/-])@([A-Za-z0-9](?:[A-Za-z0-9._-]{0,198}[A-Za-z0-9_])?)/g;

/** The people a text may link to, by user name in lower case: their person id. */
export type Mentions = ReadonlyMap<string, string>;

/**
 * A text part, with each `@username` of `mentions` as a mention part; the other names stay text. The part is
 * `source.slice(from, from + text.length)`: the names are found in the whole `source` (the line before the inline
 * Markdown is read: the server reads the raw text the same way), and only a name that lies all inside the part
 * becomes a mention. So `_x_@ana` (`@` after `_`: no mention) and `**x**@ana` (after `*`: a mention) follow the server.
 * A name inside code, bold, italic or a link stays text, though the server tells the person.
 */
export function mentionParts(text: string, mentions: Mentions | null | undefined, from = 0, source = text): Inline[] {
  if (!mentions || mentions.size === 0 || !text.includes('@')) {
    return [{ kind: 'text', text }];
  }
  const parts: Inline[] = [];
  let at = 0;
  for (const m of source.matchAll(MENTION)) {
    const name = m[1];
    const person = mentions.get(name.toLowerCase());
    const start = m.index + m[0].length - name.length - 1 - from;
    if (!person || start < 0 || start + name.length + 1 > text.length) {
      continue;
    }
    if (start > at) {
      parts.push({ kind: 'text', text: text.slice(at, start) });
    }
    parts.push({ kind: 'mention', text: `@${name}`, person });
    at = start + name.length + 1;
  }
  if (at < text.length) {
    parts.push({ kind: 'text', text: text.slice(at) });
  }
  return parts;
}

/** The `textParts` of a note for `app-markdown`: its resolved mentions become links. */
export function mentionsIn(mentions: Mentions): TextParts {
  return (text, from, source) => mentionParts(text, mentions, from, source);
}
