/**
 * The error of a query in the address of a page that is not a query (`fromAddress`): its message is for the person.
 * A page shows the message of this error only; any other error (a failed download of code, a bug) gets the plain
 * message of the page. It is in its own small file so that the item list can test for it without loading the code of
 * the search page.
 */
export class AddressError extends Error {
  override readonly name = 'AddressError';
}
