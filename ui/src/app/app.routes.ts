import { Routes } from '@angular/router';
import { CiDetail } from './ci-detail';
import { CiList } from './ci-list';
import { NotFound } from './not-found';

export const routes: Routes = [
  { path: '', component: CiList, title: 'Configuration items · Cairn' },
  { path: 'cis/:id', component: CiDetail },
  { path: '**', component: NotFound, title: 'Page not found · Cairn' },
];
