import { Routes } from '@angular/router';
import { CiDetail } from './ci-detail';
import { CiForm } from './ci-form';
import { CsvImport } from './csv-import';
import { CiList } from './ci-list';
import { Jobs } from './jobs';
import { NotFound } from './not-found';

export const routes: Routes = [
  { path: '', component: CiList, title: 'Configuration items · Cairn' },
  { path: 'cis/new', component: CiForm, title: 'New configuration item · Cairn' },
  { path: 'cis/:id', component: CiDetail },
  { path: 'import', component: CsvImport, title: 'Import from a CSV file · Cairn' },
  { path: 'cis/:id/edit', component: CiForm },
  { path: 'jobs', component: Jobs, title: 'Jobs · Cairn' },
  { path: '**', component: NotFound, title: 'Page not found · Cairn' },
];
