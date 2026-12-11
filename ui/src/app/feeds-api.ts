import { Injectable } from '@angular/core';
import { Feed, FeedImport } from './api';
import { listFeedImports } from './api/sdk/listFeedImports.gen';
import { listFeeds } from './api/sdk/listFeeds.gen';
import { updateFeed } from './api/sdk/updateFeed.gen';
import { Change, changeHeaders, unwrap } from './api.service';

/** The calls of the Feeds page (ADR 0039). Only that page uses it, so it is not in the first download. */
@Injectable({ providedIn: 'root' })
export class FeedsApi {
  /** Every feed, with the date of its data and its last import. */
  feeds(): Promise<Feed[]> {
    return unwrap(() => listFeeds());
  }

  /** The imports, newest first: of every feed, or of one. */
  imports(feed = '', limit = 50): Promise<FeedImport[]> {
    return unwrap(() => listFeedImports({ query: { limit, ...(feed ? { feed } : {}) } }));
  }

  /** Turn a feed on or off (administrators). */
  setEnabled(code: string, enabled: boolean, change: Change): Promise<Feed> {
    return unwrap(() => updateFeed({ path: { code }, body: { enabled }, headers: changeHeaders(change) }));
  }
}
