# End of support

Whether the vendor still supports a product version, as plain text with the date.

**Markup.** `span.c-eos` (+ `--ended`, `--unknown`) > `span.c-eos__state` + `time.c-eos__date` (YYYY-MM-DD).

**Words.** "Supported" (end date more than 6 months away), "Ends soon" (within 6 months), "Ended" (date passed; the only one in `error-text`, 600), "Not known" (no date; no date shown).

**Don't.** Pills, icons or green for "Supported".
