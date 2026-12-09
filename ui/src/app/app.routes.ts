import { Routes } from '@angular/router';
import { AccessPage } from './access-page';
import { ApiLog, apiLogReaders } from './api-log';
import { CALLBACK_PAGE, SIGNED_OUT_PAGE, writersOnly } from './auth';
import { catalogWriters } from './catalog';
import { CiDetail } from './ci-detail';
import { CiForm } from './ci-form';
import { CsvImport } from './csv-import';
import { CiList } from './ci-list';
import { Jobs } from './jobs';
import { Locations } from './locations';
import { NotFound } from './not-found';
import { SignInPage } from './title';
import { RightsPage } from './rights-page';
import { mayUpdateCi } from './rights';
import { OrganizationDetail } from './organization-detail';
import { OrganizationForm } from './organization-form';
import { Organizations } from './organizations';
import { partyWriters } from './party';
import { PeopleList, TeamList } from './party-lists';
import { PersonDetail } from './person-detail';
import { PersonForm } from './person-form';
import { TeamDetail } from './team-detail';
import { TeamForm } from './team-form';

export const routes: Routes = [
  { path: '', component: CiList, title: 'Configuration items · Cairn' },
  { path: 'cis/new', component: CiForm, canActivate: [writersOnly], title: 'New configuration item · Cairn' },
  { path: 'cis/:id', component: CiDetail },
  { path: 'import', component: CsvImport, canActivate: [writersOnly], title: 'Import from a CSV file · Cairn' },
  { path: 'cis/:id/edit', component: CiForm, canActivate: [writersOnly, mayUpdateCi] },
  { path: 'locations', component: Locations, title: 'Locations · Cairn' },
  { path: 'organizations', component: Organizations, title: 'Organizations · Cairn' },
  { path: 'organizations/new', component: OrganizationForm, canActivate: [partyWriters], title: 'New organization · Cairn' },
  { path: 'organizations/:id', component: OrganizationDetail },
  { path: 'organizations/:id/edit', component: OrganizationForm, canActivate: [partyWriters] },
  { path: 'teams', component: TeamList, title: 'Teams · Cairn' },
  { path: 'teams/new', component: TeamForm, canActivate: [partyWriters], title: 'New team · Cairn' },
  { path: 'teams/:id', component: TeamDetail },
  { path: 'teams/:id/edit', component: TeamForm, canActivate: [partyWriters] },
  { path: 'people', component: PeopleList, title: 'People · Cairn' },
  { path: 'people/new', component: PersonForm, canActivate: [partyWriters], title: 'New person · Cairn' },
  { path: 'people/:id', component: PersonDetail },
  { path: 'people/:id/edit', component: PersonForm, canActivate: [partyWriters] },
  // Product models and lists: loaded on first use, like the data model.
  { path: 'product-models', loadComponent: () => import('./catalog-pages').then((m) => m.ProductModels), title: 'Product models · Cairn' },
  {
    path: 'product-models/new',
    loadComponent: () => import('./catalog-pages').then((m) => m.ProductModelForm),
    canActivate: [catalogWriters],
    title: 'New product model · Cairn',
  },
  { path: 'product-models/:id/edit', loadComponent: () => import('./catalog-pages').then((m) => m.ProductModelForm), canActivate: [catalogWriters] },
  { path: 'end-of-support', loadComponent: () => import('./catalog-pages').then((m) => m.EndOfSupport), title: 'Items past or near the end of support · Cairn' },
  { path: 'lists', loadComponent: () => import('./catalog-pages').then((m) => m.LookupLists), title: 'Lists · Cairn' },
  { path: 'jobs', component: Jobs, title: 'Jobs · Cairn' },
  { path: CALLBACK_PAGE, component: SignInPage, title: 'Signing in · Cairn' },
  { path: SIGNED_OUT_PAGE, component: SignInPage, title: 'Signed out · Cairn' },
  { path: 'rights', component: RightsPage, title: 'Rights · Cairn' },
  // Loaded on first use: administrators mostly, and rarely.
  { path: 'data-model', loadComponent: () => import('./data-model').then((m) => m.DataModel), title: 'Data model · Cairn' },
  { path: 'access', component: AccessPage, title: 'Access by organization · Cairn' },
  { path: 'api-log', component: ApiLog, canActivate: [apiLogReaders], title: 'API log · Cairn' },
  { path: '**', component: NotFound, title: 'Page not found · Cairn' },
];
