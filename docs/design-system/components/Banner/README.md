# Banner

A state of the whole page or app, full width under the top bar: viewing the CMDB as of a past date, a failed sync that makes data stale, planned maintenance.

**Markup.** `div.c-banner` (+ `--warning`, `--error`) > icon + `p.c-banner__text` (`strong` lead sentence, then detail) + one action button (`c-btn--sm`). `role="status"`, or `role="alert"` for errors that appear while the page is open.

**Rules.** One banner at a time (the most severe). Not dismissable when the state still holds ("as of" view); dismissable for announcements.
