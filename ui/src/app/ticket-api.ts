import { Injectable } from '@angular/core';
import { ChangeTicketLinks, TicketLink, TicketLinkList, TicketSystem, TicketSystemIn, TicketSystemList, TicketSystemPatch } from './api';
import { addCiTicket } from './api/sdk/addCiTicket.gen';
import { addTicketSystem } from './api/sdk/addTicketSystem.gen';
import { changeTicketLinks } from './api/sdk/changeTicketLinks.gen';
import { ciTickets } from './api/sdk/ciTickets.gen';
import { deleteCiTicket } from './api/sdk/deleteCiTicket.gen';
import { deleteTicketSystem } from './api/sdk/deleteTicketSystem.gen';
import { ticketSystems } from './api/sdk/ticketSystems.gen';
import { updateTicketSystem } from './api/sdk/updateTicketSystem.gen';
import { Change, changeHeaders, unwrap } from './api.service';

/**
 * The calls of the ticket tools and of the ticket links of an item (roadmap 7.4, ADR 0069). The history of an item,
 * the block "Tickets" and the page "Ticket tools" use them; all load on first use, so this file is not in the first
 * download.
 */
@Injectable({ providedIn: 'root' })
export class TicketApi {
  private systemsRead: Promise<TicketSystemList> | null = null;

  /** The ticket tools, read once for the session of the page; `fresh` reads them again. */
  systems(fresh = false): Promise<TicketSystemList> {
    if (fresh || !this.systemsRead) {
      const read = unwrap(() => ticketSystems());
      this.systemsRead = read;
      read.catch(() => {
        if (this.systemsRead === read) {
          this.systemsRead = null;
        }
      });
    }
    return this.systemsRead;
  }

  addSystem(body: TicketSystemIn, change: Change): Promise<TicketSystem> {
    return this.forget(unwrap(() => addTicketSystem({ body, headers: changeHeaders(change) })));
  }

  updateSystem(code: string, body: TicketSystemPatch, change: Change): Promise<TicketSystem> {
    return this.forget(unwrap(() => updateTicketSystem({ path: { code }, body, headers: changeHeaders(change) })));
  }

  removeSystem(code: string, change: Change): Promise<void> {
    return this.forget(unwrap(() => deleteTicketSystem({ path: { code }, headers: changeHeaders(change) }))).then(() => undefined);
  }

  /**
   * The address of the ticket of each change (`ticket_ref`) in the default tool, or null. The server checks each
   * reference against the pattern of the tool: the browser never runs it. At most 100 references in one call.
   */
  changeLinks(refs: string[]): Promise<ChangeTicketLinks> {
    return unwrap(() => changeTicketLinks({ query: { ref: refs } }));
  }

  /** The ticket links of an item, each with the address of its ticket. */
  tickets(ciId: string): Promise<TicketLinkList> {
    return unwrap(() => ciTickets({ path: { ci_id: ciId } }));
  }

  addTicket(ciId: string, system: string, ref: string, label: string | null, change: Change): Promise<TicketLink> {
    return unwrap(() => addCiTicket({ path: { ci_id: ciId }, body: { system, ref, label }, headers: changeHeaders(change) }));
  }

  removeTicket(id: string, change: Change): Promise<void> {
    return unwrap(() => deleteCiTicket({ path: { ticket_id: id }, headers: changeHeaders(change) })).then(() => undefined);
  }

  /** After a change of the tools, the next read asks the server again. */
  private forget<T>(write: Promise<T>): Promise<T> {
    return write.finally(() => (this.systemsRead = null));
  }
}
