# Multi select

Pick several values (organizations, classes, teams) shown as chips inside the field.

**Markup.** A Combobox whose control also holds `span.c-chip`s (`.c-chip__label` + `button.c-chip__remove[aria-label="Remove Retail Banking"]`), and whose listbox has `aria-multiselectable="true"`. Picking an option toggles it and keeps the list open.

**Keyboard.** As Combobox; Enter toggles the active option; Backspace in the empty input removes the last chip; chips' remove buttons are in the tab order.

**Many values.** After 5 chips show "+ 7 more" as a chip that expands the list. The organization scope uses this with "All my organizations" first.

**In Cairn today.** `ui/src/app/ui/multi-select.ts` builds the tick-box form of the organization scope (design board `Topbar-menus.dc.html`): a `fieldset` with its `legend`, "All …" first (ticked when every value is, half ticked when some are), then one native tick box per value. The chip form above is not built yet.
