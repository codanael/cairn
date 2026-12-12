import { Injectable } from '@angular/core';
import { myPerson } from './api/sdk/myPerson.gen';
import { unwrap } from './api.service';

/**
 * The calls of Home that no other page makes, apart from ApiService so that their code stays in the chunk of Home,
 * loaded on first use.
 */
@Injectable({ providedIn: 'root' })
export class HomeApi {
  /**
   * The id of the person of Cairn the signed-in user is (`GET /me/person`), or null: no person has this sign-in, or the
   * caller is no person (sign-in off, a machine client). Asked on Home only, so the sign-in never waits on it.
   */
  async myPerson(): Promise<string | null> {
    return (await unwrap(() => myPerson())).person_id;
  }
}
