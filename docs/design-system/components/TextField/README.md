# Text field and text area

Free text: names, hostnames, versions, notes.

**Markup.** `input.c-input` / `textarea.c-textarea` inside a `c-field`. `.c-input--mono` for identifiers (hostname, IP, version, serial). `.c-input--sm` in toolbars. Leading icon: wrap in `span.c-input-wrap` with a `c-icon--start` icon before the input.

**States.** Hover `border-control-hover`; focus `focus-ring` outside the edge; `aria-invalid="true"`: 2 px `error-fill` edge plus the error text; `readonly`: `bg-sunken` (value can be selected and copied); `disabled`: `bg-sunken` and `text-disabled`, only when another choice on the form enables it.

**Text area.** Grows by dragging (vertical only). With a limit, show `p.c-counter` "48 of 500 characters", linked by `aria-describedby`.

**Placeholders** show a format example ("par1-vm-0000"), never the label or an instruction.
