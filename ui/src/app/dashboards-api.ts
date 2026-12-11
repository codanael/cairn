import { Injectable } from '@angular/core';
import { Dashboard, DashboardData, DashboardList } from './api';
import { dashboardData } from './api/sdk/dashboardData.gen';
import { getDashboard } from './api/sdk/getDashboard.gen';
import { listDashboards } from './api/sdk/listDashboards.gen';
import { unwrap } from './api.service';

/**
 * The calls of the dashboards (roadmap 6.6, ADR 0059), apart from ApiService so that their code stays in the chunk of
 * the dashboard pages, loaded on first use. Every number is computed now, among the items the user may read.
 */
@Injectable({ providedIn: 'root' })
export class DashboardsApi {
  /** The dashboards of the user and those shared with them, by name. */
  list(): Promise<DashboardList> {
    return unwrap(() => listDashboards({ query: { limit: 200 } }));
  }

  /** The definition of a dashboard and what needs a fix in its widgets. */
  get(code: string): Promise<Dashboard> {
    return unwrap(() => getDashboard({ path: { code } }));
  }

  /** The numbers of every widget of a dashboard. */
  data(code: string): Promise<DashboardData> {
    return unwrap(() => dashboardData({ path: { code } }));
  }
}
