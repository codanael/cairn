import { Routes } from '@angular/router';
import { ApiLog, apiLogReaders } from './api-log';
import { CALLBACK_PAGE, SIGNED_OUT_PAGE, writersOnly } from './auth';
import { CiDetail } from './ci-detail';
import { CiForm } from './ci-form';
import { CsvImport } from './csv-import';
import { CiList } from './ci-list';
import { Jobs } from './jobs';
import { NotFound } from './not-found';
import { SignInPage } from './title';
import { RightsPage } from './rights-page';
import { mayUpdateCi } from './rights';

export const routes: Routes = [
  { path: '', component: CiList, title: 'Configuration items · Cairn' },
  { path: 'cis/new', component: CiForm, canActivate: [writersOnly], title: 'New configuration item · Cairn' },
  { path: 'cis/:id', component: CiDetail },
  { path: 'import', component: CsvImport, canActivate: [writersOnly], title: 'Import from a CSV file · Cairn' },
  { path: 'cis/:id/edit', component: CiForm, canActivate: [writersOnly, mayUpdateCi] },
  { path: 'jobs', component: Jobs, title: 'Jobs · Cairn' },
  { path: CALLBACK_PAGE, component: SignInPage, title: 'Signing in · Cairn' },
  { path: SIGNED_OUT_PAGE, component: SignInPage, title: 'Signed out · Cairn' },
  { path: 'rights', component: RightsPage, title: 'Rights · Cairn' },
  { path: 'api-log', component: ApiLog, canActivate: [apiLogReaders], title: 'API log · Cairn' },
  { path: '**', component: NotFound, title: 'Page not found · Cairn' },
];
