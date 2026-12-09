# Tabs

Switch between views of the same item or page without leaving it: Overview, Relationships, Impact, Software, Contacts, History.

**Markup.** `.c-tabs[role="tablist"]` > `button.c-tab[role="tab"][aria-controls][aria-selected]`; panels are `.c-tabpanel[role="tabpanel"][aria-labelledby][tabindex="0"]`, hidden with `hidden`. A count goes in `.c-tab__count`. Each panel starts with `h2.c-tabpanel__print-title` (shown only in print). `.c-tabs--sm` inside a section.

**As in-page views.** When each view has its own URL (`/items/42/history`), use links with `aria-current="page"` instead of `role="tab"`; the look is the same.

**Keyboard.** Tab enters the selected tab; Left and Right move and select; Home and End jump; Tab again goes into the panel.

**Long labels.** The list scrolls sideways when labels do not fit; it never wraps to two rows.

**Print.** All panels print, each after a page break, with its title.
