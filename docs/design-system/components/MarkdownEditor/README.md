# Markdown editor

Long descriptions and notes with light formatting: a Write view (the text area) and a Preview view.

**Markup.** `.c-md` > `.c-md__bar` (`.c-tabs.c-tabs--sm` Write / Preview + `.c-md__help`, a one-line syntax reminder) + a Write panel with `textarea.c-textarea` (monospace) + a Preview panel `.c-md__preview.c-prose`.

**Rendering.** Supported: paragraphs, bold, italic, inline code, code blocks, lists, links, quotes, tables. No raw HTML, no images. Sanitize on the server; the preview uses the same renderer as the read view.

**Keyboard.** Tabs as in Tabs. In the text area, Tab moves focus out (it does not insert a tab character).

**Read view.** Descriptions show in `.c-prose` (max `content-prose`, 680 px).
