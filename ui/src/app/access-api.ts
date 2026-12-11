import { Injectable } from '@angular/core';
import {
  AccessChange,
  Grant,
  GrantIn,
  ReadScope,
  Right,
  RightChange,
  RightsMatrix,
  WriteScope,
} from './api';
import { createGrant } from './api/sdk/createGrant.gen';
import { deleteGrant } from './api/sdk/deleteGrant.gen';
import { getReadScope } from './api/sdk/getReadScope.gen';
import { getRights } from './api/sdk/getRights.gen';
import { getWriteScope } from './api/sdk/getWriteScope.gen';
import { grantHistory } from './api/sdk/grantHistory.gen';
import { listGrants } from './api/sdk/listGrants.gen';
import { rightsHistory } from './api/sdk/rightsHistory.gen';
import { setReadScope } from './api/sdk/setReadScope.gen';
import { setRights } from './api/sdk/setRights.gen';
import { setWriteScope } from './api/sdk/setWriteScope.gen';
import { updateGrant } from './api/sdk/updateGrant.gen';
import { Change, changeHeaders, unwrap } from './api.service';

/**
 * The calls of the access pages only (grants, the read and write checks, the rights of the roles), apart from ApiService
 * so that their code stays in the chunks of those pages, loaded on first use. Writes still go through `unwrap` and
 * `changeHeaders` of api.service.ts.
 */
@Injectable({ providedIn: 'root' })
export class AccessApi {
  /** Every grant, or those of one person or team. */
  grants(partyId?: string): Promise<Grant[]> {
    return unwrap(() => listGrants({ query: partyId ? { party_id: partyId } : {} }));
  }

  /** Give a person, a team or a machine client access to an organization (administrators only). */
  createGrant(body: GrantIn, change: Change): Promise<Grant> {
    return unwrap(() => createGrant({ body, headers: changeHeaders(change) }));
  }

  /** Change the level of a grant; `rowVersion` is the one read: 409 if it changed since. */
  setGrantLevel(id: string, level: Grant['level'], rowVersion: number, change: Change): Promise<Grant> {
    return unwrap(() => updateGrant({ path: { grant_id: id }, body: { level, row_version: rowVersion }, headers: changeHeaders(change) }));
  }

  removeGrant(id: string, change: Change): Promise<void> {
    return unwrap(() => deleteGrant({ path: { grant_id: id }, headers: changeHeaders(change) })).then(() => undefined);
  }

  /** The latest changes of grants and of the check, newest first. */
  grantHistory(limit = 20): Promise<AccessChange[]> {
    return unwrap(() => grantHistory({ query: { limit } }));
  }

  /** Whether writes are checked against the grants. */
  writeScope(): Promise<WriteScope> {
    return unwrap(() => getWriteScope());
  }

  setWriteScope(checked: boolean, change: Change): Promise<WriteScope> {
    return unwrap(() => setWriteScope({ body: { checked }, headers: changeHeaders(change) }));
  }

  /** Whether reads are limited to the organizations of the caller (ADR 0017, step 3). */
  readScope(): Promise<ReadScope> {
    return unwrap(() => getReadScope());
  }

  setReadScope(checked: boolean, change: Change): Promise<ReadScope> {
    return unwrap(() => setReadScope({ body: { checked }, headers: changeHeaders(change) }));
  }

  /** The rights of every role on every class. */
  rights(): Promise<RightsMatrix> {
    return unwrap(() => getRights());
  }

  /** Replace the stored rights (administrators only); `version` is the one read: 409 if they changed since. */
  setRights(rules: Right[], version: number, change: Change): Promise<RightsMatrix> {
    return unwrap(() => setRights({ body: { rules, version }, headers: changeHeaders(change) }));
  }

  /** The latest changes of rights, newest first. */
  rightsHistory(limit = 20): Promise<RightChange[]> {
    return unwrap(() => rightsHistory({ query: { limit } }));
  }
}
