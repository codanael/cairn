# UI overhaul, step 8: overlays

## Why

Step 8 of 9 of the UI overhaul
([ADR 0061](../../../docs/adr/0061-ui-overhaul-design-system-adopted.md)).
Today a confirmation ("Delete web-01?") opens inside the page, between
other content. People can miss it, and they can click elsewhere while it
waits. The design system asks for a dialog that stops the page, and for a
side panel for "Where does this value come from".

## What changes

- New shared components in `ui/src/app/ui/`, on the native `<dialog>`
  element (no Angular CDK), each with a style of at most 4 kB:
  - `dialog.ts`: `dialog[appDialog]`, opened with `showModal()`. The focus
    goes into it, on its title, and stays in it (Tab and Shift+Tab go
    round); the page under it does not scroll. Escape
    cancels, as the Cancel button does. A click on the backdrop does
    nothing, so typed text is not lost. When it closes, the focus goes
    back to the button that opened it (or to the button with the same
    `id`, when the page draws it again).
  - `drawer.ts`: `dialog[appDrawer]`, a side panel from the right with a
    title, a short line and a close button; it works like the dialog.
  - `menu.ts`: `app-menu` ("More actions") with `appMenuItem` actions:
    Down, Up, Home and End move, Escape closes and gives the focus back to
    the button, Tab closes.
  - `toast.ts`: `Toasts` and `div[appToastRegion]`, a polite live region
    without `role="status"`, for new flows only.
- The confirmations open in a dialog that holds the same
  `<form class="confirm">` as before, with the same title, fields and
  buttons: on the item page delete, restore, remove a relationship, remove
  a contact, remove an API link and unlock a field; deactivate an
  organization; change and remove an access grant; delete a product model,
  a manufacturer, a model rule, a list, a class and a relationship rule;
  remove a uniqueness rule. An error of the action shows in the dialog.
- The item page: each attribute has a small button named by the
  attribute ("Where does the value of CPU count come from"). It opens a side
  panel with the value on the item and every claim of the sources, the
  shown one first, and what to do to change it. The panel is its own
  chunk (`value-origin.ts`, `@defer`).
- First download ("Initial total" of `npm run build`): 466.82 kB before,
  476.30 kB after (aim: under 500 kB). The dialog is in it, as the item
  page uses it; the side panel is not.

No back end, no migration, no API change.

## Not as planned

- No "More actions" menu on a page yet. The pages with more than two
  secondary actions (item page, item list, organization) have tests that
  click each action as a visible button or link, so none moves. The menu
  is ready for a later page.
- No toast on a page yet: the finished actions keep their inline
  `role="status"` message, and no new flow came in this step.
- Left in the page: the last step of bulk delete and bulk change (a step
  of the task, with its step line, not a question on top of a page), the
  short "Keep it" questions of dashboards, saved searches, data quality
  rules, templates and sync runs (a sentence with two buttons, no form),
  and "Unlink" of the records of the delivery tools (a choice inside a
  table row).

## Out of scope

Top bar functions, the dark theme and the clean-up (step 9).
