import { Injectable } from '@angular/core';
import { HomeAttention, HomeChanges, HomeTodo, RunPage, Source } from './api';
import { homeAttention } from './api/sdk/homeAttention.gen';
import { homeChanges } from './api/sdk/homeChanges.gen';
import { homeTodo } from './api/sdk/homeTodo.gen';
import { listSources } from './api/sdk/listSources.gen';
import { listSyncRuns } from './api/sdk/listSyncRuns.gen';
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

  /** "Needs your action" (`GET /home/attention`): the counts of the person's items and the first items that need them. */
  attention(limit: number): Promise<HomeAttention> {
    return unwrap(() => homeAttention({ query: { limit } }));
  }

  /** "Recent changes to your items" (`GET /home/changes`): the newest versions of the person's items. */
  changes(limit: number): Promise<HomeChanges> {
    return unwrap(() => homeChanges({ query: { limit } }));
  }

  /** The "To do" counts of Data care (`GET /home/todo`): each the number of the page that lists them. */
  todo(): Promise<HomeTodo> {
    return unwrap(() => homeTodo());
  }

  /** The newest runs that need a person (`GET /sync-runs?needs_action=true`), as the filter "Needs action" of Sync runs. */
  runsToDo(limit: number): Promise<RunPage> {
    return unwrap(() => listSyncRuns({ query: { needs_action: true, limit } }));
  }

  /** Every source (`GET /sources`): those with no recent successful run have `silent_since`. */
  sources(): Promise<Source[]> {
    return unwrap(() => listSources());
  }
}
