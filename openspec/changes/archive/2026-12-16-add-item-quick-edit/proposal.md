# UX plan step U12: quick edit and closed forms on the item page

## Why

Section 5.3 of the UX plan. To change one value (the owner, the
criticality), a person opens the whole Edit form, or scrolls to the
Contacts form. The forms "Add a contact" and "Add a relationship" are
always open: a writer sees long forms on every item page. And the button
"Where does the value come from" is on every attribute, also on the ones
that no source gives, where it has nothing to explain.

## What changes

- **Quick edit in a side panel** (the Drawer part) for four fields: owner,
  support team, criticality and lifecycle. The key facts show the owner
  and the support team, and each of the four facts has a pencil button
  "Change the …" for a person who may change the item. The panel has the
  one field and the reason fields of the full form (Reason, Ticket, and the
  name in open mode). Criticality and lifecycle are saved with the update
  of the item (with the version read, as the full form); the lifecycle
  offers the states the rules of the class allow. For a role, the panel
  says who has it now, and the person or team chosen takes their place: the
  new contact is added, then the old ones of that role are removed, with
  the same reason. A refusal of the server shows its message in the panel.
  After a save the panel closes, the page and the history show the change,
  and the focus goes back to the button.
- The pill "No owner" opens the quick edit of the owner for a person who
  may change the item; for a reader it still opens the contacts.
- **Closed forms**: "Add a contact", "Add a relationship" and the other
  forms that add a relationship (the APIs of a component or an
  application, "Add a provider") are buttons that open the form in place,
  with the focus on its first field. Save or Cancel closes the form and
  the focus goes back to the button. A new part, `ui/open-form.ts`, does
  this for every such form.
- **"Where does the value come from"** is only on an attribute that a
  source feeds (a claim of a source that is not "by hand"), also when it is
  set by hand over a source. It opens the same side panel as before.
- The new parts load with `@defer` or a dynamic import: the first download
  grows by 0.7 kB (498.13 kB to 498.82 kB, budget 500 kB). The
  criticality, effective criticality and lifecycle facts move into the
  deferred part of the key facts.

## Out of scope

Quick edit of other fields (they stay in Edit); a "where does the value
come from" link on the key facts (name, lifecycle, organization); the
"Upload an SBOM" form of the Security tab (a file upload, not an "Add"
form) stays open. No API change.
