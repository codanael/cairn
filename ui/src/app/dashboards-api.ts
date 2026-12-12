import { Injectable } from '@angular/core';
import { Dashboard, DashboardData, DashboardIn, DashboardList, DashboardPatch, DashboardPreview, WidgetIn } from './api';
import { addDashboardFavourite } from './api/sdk/addDashboardFavourite.gen';
import { createDashboard } from './api/sdk/createDashboard.gen';
import { dashboardData } from './api/sdk/dashboardData.gen';
import { deleteDashboard } from './api/sdk/deleteDashboard.gen';
import { getDashboard } from './api/sdk/getDashboard.gen';
import { listDashboards } from './api/sdk/listDashboards.gen';
import { previewDashboard } from './api/sdk/previewDashboard.gen';
import { removeDashboardFavourite } from './api/sdk/removeDashboardFavourite.gen';
import { updateDashboard } from './api/sdk/updateDashboard.gen';
import { Change, changeHeaders, unwrap } from './api.service';

/**
 * The calls of the dashboards (roadmap 6.6, ADR 0059), apart from ApiService so that their code stays in the chunks
 * of the dashboard pages, loaded on first use. Every number is computed now, among the items the user may read. The
 * writes are the person's own dashboards and stars: every role may make them, and the server checks who may share.
 */
@Injectable({ providedIn: 'root' })
export class DashboardsApi {
  /** The dashboards of the user and those shared with them: the starred ones first, then by name. */
  list(): Promise<DashboardList> {
    return unwrap(() => listDashboards({ query: { limit: 200 } }));
  }

  /** The starred dashboards, in their order. */
  favourites(limit = 10): Promise<DashboardList> {
    return unwrap(() => listDashboards({ query: { favourites: true, limit } }));
  }

  /** The definition of a dashboard and what needs a fix in its widgets. */
  get(code: string): Promise<Dashboard> {
    return unwrap(() => getDashboard({ path: { code } }));
  }

  /** The numbers of every widget of a dashboard. */
  data(code: string): Promise<DashboardData> {
    return unwrap(() => dashboardData({ path: { code } }));
  }

  /** The numbers of widgets that are not saved yet. */
  preview(widgets: WidgetIn[]): Promise<DashboardPreview> {
    return unwrap(() => previewDashboard({ body: { widgets } }));
  }

  create(body: DashboardIn, change: Change): Promise<Dashboard> {
    return unwrap(() => createDashboard({ body, headers: changeHeaders(change) }));
  }

  update(code: string, body: DashboardPatch, change: Change): Promise<Dashboard> {
    return unwrap(() => updateDashboard({ path: { code }, body, headers: changeHeaders(change) }));
  }

  remove(code: string, change: Change): Promise<void> {
    return unwrap(() => deleteDashboard({ path: { code }, headers: changeHeaders(change) })).then(() => undefined);
  }

  /** Add or remove the user's star; gives whether the dashboard has it now. */
  async star(code: string, on: boolean, change: Change): Promise<boolean> {
    const call = on ? addDashboardFavourite : removeDashboardFavourite;
    const reply = await unwrap(() => call({ path: { code }, headers: changeHeaders(change) }));
    return reply.favourite;
  }
}
