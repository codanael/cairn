# Dialog

Stops the page for a decision that needs attention: confirm a delete, a bulk change, a form too small for its own page.

**Markup.** `dialog.c-dialog` (`.c-dialog--md` for 640 px) opened with `showModal()` > `.c-dialog__head` (`h2` as the question, close button) + `.c-dialog__body` + `.c-dialog__foot` (Cancel, then the action). `aria-labelledby` the title, `aria-describedby` the consequence.

**Confirm delete.** Title is a question naming the item: "Delete billing-db-prod-02?". The body says what happens and that it cannot be undone, then `.c-affected` lists what else goes (relationships, contacts) with each item's class and link, and a `c-hidden-item` count for items the person cannot see. The confirm button repeats the verb: "Delete item". For more than 50 affected items, ask the person to type the item name.

**Focus.** Opens on Cancel (`autofocus`), stays inside the dialog, returns to the button that opened it. Escape and the close button cancel. Clicking the backdrop does nothing (no lost work).

**Don't.** Inline confirm blocks in the page. Dialogs on top of dialogs. "Are you sure?".
