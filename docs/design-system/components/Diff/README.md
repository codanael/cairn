# Diff

Old and new versions of one long value side by side, for descriptions and notes in the history.

**Markup.** `.c-diff[role="group"][aria-label]` > two `.c-diff__col` (`.c-diff__head` with "Before" / "After" and time UTC, `.c-diff__body`). Removed words: `del` (struck through, `error-bg`); added words: `ins` (600 weight, `success-bg`); each starts with a visually hidden "removed:" or "added:".

**Rules.** Compare by words, not characters. Below 720 px stack the columns. Short values do not need a diff: the timeline's old → new is enough.
