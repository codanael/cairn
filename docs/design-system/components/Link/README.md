# Link

Links go to another page or item; they are always underlined and in `text-link`.

**Markup.** Plain `<a>`; `.c-link` gives a `<button>` the same look for in-page actions such as "Show 12 more relationships".

**External links** (vendor advisory, NVD) end with the `external-link` icon (`.c-link__icon`) and a visually hidden "(opens another site)". They open in the same tab unless the person chooses otherwise.

**States.** Hover: `text-link-hover` and a 2 px underline. Focus: `focus-ring`. Visited links keep the same colour (a work tool, not a reading list).

**Don't.** Links that look like buttons for page actions, or buttons styled as links for navigation. "Click here" or "More": the text names the destination ("Vendor advisory for CVE-2026-21410").
