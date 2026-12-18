import { Routes } from '@angular/router';
import { apiLogReaders } from './api-log-access';
import { CALLBACK_PAGE, HOME_PAGE, SIGNED_OUT_PAGE, writersOnly } from './auth';
import { catalogWriters } from './catalog';
import { CiDetail } from './ci-detail';
import { CiList } from './ci-list';
import { NotFound } from './not-found';
import { SignInPage } from './title';
import { mayUpdateCi } from './rights';
import { partyWriters } from './party';
import { qualityAdmins } from './quality-access';
import { sourceAdmins } from './sources-access';

// Only the item list, the item page and the sign-in pages are in the first download. Every other page is loaded on
// first use (`loadComponent`), so that the first download stays under the size budget of angular.json. A new page
// follows this rule: see "Pages loaded on first use" in docs/ui-design.md. Guards stay here, in small files.
const ciForm = () => import('./ci-form').then((m) => m.CiForm);
const party = () => import('./party-pages');
const catalog = () => import('./catalog-pages');
const sources = () => import('./sources');
const reconRules = () => import('./recon-rules');
const sourceGuide = () => import('./source-guide');
const syncRuns = () => import('./sync-runs');
const vulnerabilities = () => import('./vulnerabilities');
const patches = () => import('./patches');
const quality = () => import('./quality');
const dashboards = () => import('./dashboards');
const dashboardEditor = () => import('./dashboard-editor').then((m) => m.DashboardEditor);
const qualityEditor = () => import('./quality-editor').then((m) => m.QualityRuleEditor);
const templates = () => import('./templates');

export const routes: Routes = [
  { path: '', component: CiList, title: 'Configuration items · Cairn' },
  // Home (UX plan step U5): where a person with a role lands after sign-in. The item list stays at '' (sign-in off).
  { path: HOME_PAGE, loadComponent: () => import('./home').then((m) => m.Home), title: 'Home · Cairn' },
  // To do of Data care (UX plan step U15): the counts of the work that waits, each a link to the page that lists it.
  { path: 'todo', loadComponent: () => import('./todo').then((m) => m.Todo), title: 'To do · Cairn' },
  { path: 'cis/new', loadComponent: ciForm, canActivate: [writersOnly], title: 'New configuration item · Cairn' },
  { path: 'cis/:id', component: CiDetail },
  // The search screen of the filter engine (ADR 0052).
  { path: 'search', loadComponent: () => import('./search').then((m) => m.Search), title: 'Search · Cairn' },
  // Saved searches (ADR 0055): one download for the list and the page of a search.
  { path: 'saved-searches', loadComponent: () => import('./saved-searches').then((m) => m.SavedSearches), title: 'Saved searches · Cairn' },
  { path: 'saved-searches/:code', loadComponent: () => import('./saved-searches').then((m) => m.SavedSearch), title: 'Saved search · Cairn' },
  // Dashboards (ADR 0059): one download for the list and one dashboard; the editor is another. Every role may make its own.
  { path: 'dashboards', loadComponent: () => dashboards().then((m) => m.Dashboards), title: 'Dashboards · Cairn' },
  { path: 'dashboards/new', loadComponent: dashboardEditor, title: 'New dashboard · Cairn' },
  { path: 'dashboards/:code', loadComponent: () => dashboards().then((m) => m.DashboardPage), title: 'Dashboard · Cairn' },
  { path: 'dashboards/:code/edit', loadComponent: dashboardEditor, title: 'Edit a dashboard · Cairn' },
  // Data quality (ADR 0058): one download for the summary and the page of a rule; the editor is another (administrators).
  { path: 'quality', loadComponent: () => quality().then((m) => m.DataQuality), title: 'Data quality · Cairn' },
  { path: 'quality/rules/new', loadComponent: qualityEditor, canActivate: [qualityAdmins], title: 'New data quality rule · Cairn' },
  { path: 'quality/rules/:code', loadComponent: () => quality().then((m) => m.QualityRulePage), title: 'Data quality rule · Cairn' },
  { path: 'quality/rules/:code/edit', loadComponent: qualityEditor, canActivate: [qualityAdmins], title: 'Edit a data quality rule · Cairn' },
  // Delete many items at once, after a preview (roadmap 6.7, ADR 0060).
  { path: 'bulk/delete', loadComponent: () => import('./bulk-delete').then((m) => m.BulkDelete), canActivate: [writersOnly], title: 'Delete items · Cairn' },
  // Change many items at once, after a preview (roadmap 6.7, ADR 0060).
  { path: 'bulk/update', loadComponent: () => import('./bulk-update').then((m) => m.BulkUpdate), canActivate: [writersOnly], title: 'Change items · Cairn' },
  // Templates of items (ADR 0063): one download for the list and the form. Every role reads them; writers manage them.
  { path: 'templates', loadComponent: () => templates().then((m) => m.Templates), title: 'Templates · Cairn' },
  { path: 'templates/new', loadComponent: () => templates().then((m) => m.TemplateForm), canActivate: [writersOnly], title: 'New template · Cairn' },
  { path: 'templates/:code/edit', loadComponent: () => templates().then((m) => m.TemplateForm), canActivate: [writersOnly], title: 'Edit a template · Cairn' },
  { path: 'deleted', loadComponent: () => import('./deleted-items').then((m) => m.DeletedItems), title: 'Deleted items · Cairn' },
  // One entry "Import" (UX plan step U16): its first step asks what the file is, then opens one of the two imports below.
  { path: 'import/start', loadComponent: () => import('./import-start').then((m) => m.ImportStart), canActivate: [writersOnly], title: 'Import · Cairn' },
  { path: 'import', loadComponent: () => import('./csv-import').then((m) => m.CsvImport), canActivate: [writersOnly], title: 'Import from a CSV file · Cairn' },
  {
    path: 'import/file',
    loadComponent: () => import('./file-import').then((m) => m.FileImport),
    canActivate: [writersOnly],
    title: 'Import a CSV file with a column mapping · Cairn',
  },
  { path: 'cis/:id/edit', loadComponent: ciForm, canActivate: [writersOnly, mayUpdateCi] },
  // Copy an item (roadmap 6.7): the copy is made at once, then its edit form opens.
  { path: 'cis/:id/copy', loadComponent: () => import('./ci-copy').then((m) => m.CiCopy), canActivate: [writersOnly] },
  // The item as it was at a date, read from its history (ADR 0057); its title names the item.
  { path: 'cis/:id/at', loadComponent: () => import('./ci-at-date').then((m) => m.CiAtDate) },
  { path: 'locations', loadComponent: () => import('./locations').then((m) => m.Locations), title: 'Locations · Cairn' },
  // Organizations, teams and people: one download for all their pages.
  { path: 'organizations', loadComponent: () => party().then((m) => m.Organizations), title: 'Organizations · Cairn' },
  {
    path: 'organizations/new',
    loadComponent: () => party().then((m) => m.OrganizationForm),
    canActivate: [partyWriters],
    title: 'New organization · Cairn',
  },
  { path: 'organizations/:id', loadComponent: () => party().then((m) => m.OrganizationDetail) },
  { path: 'organizations/:id/edit', loadComponent: () => party().then((m) => m.OrganizationForm), canActivate: [partyWriters] },
  { path: 'teams', loadComponent: () => party().then((m) => m.TeamList), title: 'Teams · Cairn' },
  { path: 'teams/new', loadComponent: () => party().then((m) => m.TeamForm), canActivate: [partyWriters], title: 'New team · Cairn' },
  { path: 'teams/:id', loadComponent: () => party().then((m) => m.TeamDetail) },
  { path: 'teams/:id/edit', loadComponent: () => party().then((m) => m.TeamForm), canActivate: [partyWriters] },
  { path: 'people', loadComponent: () => party().then((m) => m.PeopleList), title: 'People · Cairn' },
  { path: 'people/new', loadComponent: () => party().then((m) => m.PersonForm), canActivate: [partyWriters], title: 'New person · Cairn' },
  { path: 'people/:id', loadComponent: () => party().then((m) => m.PersonDetail) },
  { path: 'people/:id/edit', loadComponent: () => party().then((m) => m.PersonForm), canActivate: [partyWriters] },
  // Product models and lists: one download for all their pages.
  { path: 'product-models', loadComponent: () => catalog().then((m) => m.ProductModels), title: 'Product models · Cairn' },
  {
    path: 'product-models/new',
    loadComponent: () => catalog().then((m) => m.ProductModelForm),
    canActivate: [catalogWriters],
    title: 'New product model · Cairn',
  },
  { path: 'product-models/:id/edit', loadComponent: () => catalog().then((m) => m.ProductModelForm), canActivate: [catalogWriters] },
  { path: 'end-of-support', loadComponent: () => catalog().then((m) => m.EndOfSupport), title: 'Items past or near the end of support · Cairn' },
  { path: 'lists', loadComponent: () => catalog().then((m) => m.LookupLists), title: 'Lists · Cairn' },
  { path: 'uniqueness-rules', loadComponent: () => catalog().then((m) => m.UniquenessRules), title: 'Uniqueness rules · Cairn' },
  { path: 'duplicates', loadComponent: () => catalog().then((m) => m.Duplicates), title: 'Possible duplicates · Cairn' },
  // Sources of the reconciliation: one download for their pages.
  { path: 'sources', loadComponent: () => sources().then((m) => m.Sources), title: 'Sources · Cairn' },
  { path: 'sources/new', loadComponent: () => sources().then((m) => m.SourceForm), canActivate: [sourceAdmins], title: 'New source · Cairn' },
  { path: 'sources/:code/mapping', loadComponent: () => reconRules().then((m) => m.SourceMapping), title: 'Mapping of a source · Cairn' },
  // The last two steps of "Add a source" (UX plan step U16): Source, Mapping (the mapping page with ?guide=1), Test run, Schedule.
  { path: 'sources/:code/test-run', loadComponent: () => sourceGuide().then((m) => m.SourceTestRun), canActivate: [sourceAdmins], title: 'Test run of a source · Cairn' },
  { path: 'sources/:code/schedule', loadComponent: () => sourceGuide().then((m) => m.SourceSchedule), canActivate: [sourceAdmins], title: 'Schedule of a source · Cairn' },
  { path: 'sources/:code', loadComponent: () => sources().then((m) => m.SourceDetail), title: 'Source · Cairn' },
  { path: 'sources/:code/edit', loadComponent: () => sources().then((m) => m.SourceForm), canActivate: [sourceAdmins], title: 'Edit source · Cairn' },
  // Mapping, identification rules and the review queue of the reconciliation: one download for their pages.
  { path: 'identification-rules', loadComponent: () => reconRules().then((m) => m.IdentificationRules), title: 'Identification rules · Cairn' },
  { path: 'sync-review', loadComponent: () => reconRules().then((m) => m.SyncReview), title: 'Records to review · Cairn' },
  // Records of the delivery tools that no item has yet (ADR 0050).
  { path: 'records-to-link', loadComponent: () => import('./records-to-link').then((m) => m.RecordsToLink), title: 'Records to link · Cairn' },
  // Runs of the sources, and one run: one download for both pages.
  { path: 'sync-runs', loadComponent: () => syncRuns().then((m) => m.SyncRuns), title: 'Sync runs · Cairn' },
  { path: 'sync-runs/:id', loadComponent: () => syncRuns().then((m) => m.SyncRun), title: 'Sync run · Cairn' },
  // Packages of the estate, their versions and where they are (ADR 0038).
  { path: 'software', loadComponent: () => import('./software').then((m) => m.Software), title: 'Software · Cairn' },
  // Vulnerabilities ranked by business impact, and the page of one (ADR 0043): one download for both pages.
  { path: 'vulnerabilities', loadComponent: () => vulnerabilities().then((m) => m.Vulnerabilities), title: 'Vulnerabilities · Cairn' },
  { path: 'vulnerabilities/:code', loadComponent: () => vulnerabilities().then((m) => m.CveDetail), title: 'Vulnerability · Cairn' },
  // Advisories that items miss, and the page of one (ADR 0047): one download for both pages.
  { path: 'patches', loadComponent: () => patches().then((m) => m.Patches), title: 'Patches · Cairn' },
  { path: 'patches/:code', loadComponent: () => patches().then((m) => m.PatchDetail), title: 'Patch · Cairn' },
  { path: 'feeds', loadComponent: () => import('./feeds').then((m) => m.Feeds), title: 'Feeds · Cairn' },
  { path: 'recon-rules', loadComponent: () => import('./winner-rules').then((m) => m.WinnerRules), title: 'Which source wins · Cairn' },
  { path: 'jobs', loadComponent: () => import('./jobs').then((m) => m.Jobs), title: 'Jobs · Cairn' },
  { path: CALLBACK_PAGE, component: SignInPage, title: 'Signing in · Cairn' },
  { path: SIGNED_OUT_PAGE, component: SignInPage, title: 'Signed out · Cairn' },
  // Administration pages: administrators mostly, and rarely. The index page of the Administration area (UX plan U3).
  { path: 'administration', loadComponent: () => import('./administration').then((m) => m.Administration), title: 'Administration · Cairn' },
  { path: 'rights', loadComponent: () => import('./rights-page').then((m) => m.RightsPage), title: 'Rights · Cairn' },
  { path: 'data-model', loadComponent: () => import('./data-model').then((m) => m.DataModel), title: 'Data model · Cairn' },
  { path: 'access', loadComponent: () => import('./access-page').then((m) => m.AccessPage), title: 'Access by organization · Cairn' },
  // The ticket tools (roadmap 7.4, ADR 0069): administrators set them up, rarely.
  { path: 'ticket-tools', loadComponent: () => import('./ticket-tools').then((m) => m.TicketTools), title: 'Ticket tools · Cairn' },
  // The events (roadmap 7.2, ADR 0070): what happened, as webhooks and notifications will see it.
  { path: 'events', loadComponent: () => import('./events-page').then((m) => m.EventsPage), title: 'Events · Cairn' },
  // The webhooks (roadmap 7.2, ADR 0071): addresses outside Cairn that get the events; administrators only.
  { path: 'webhooks', loadComponent: () => import('./webhooks-page').then((m) => m.WebhooksPage), title: 'Webhooks · Cairn' },
  // The triggers (roadmap 7.2, ADR 0072): which events, origins, organization, class and conditions call a webhook.
  { path: 'triggers', loadComponent: () => import('./triggers-page').then((m) => m.TriggersPage), title: 'Triggers · Cairn' },
  // Alerts before a date (roadmap 7.3, ADR 0076): tell people about the items whose date comes soon; administrators only.
  { path: 'date-alerts', loadComponent: () => import('./date-alerts-page').then((m) => m.DateAlertsPage), title: 'Alerts before a date · Cairn' },
  // Phase 7 step 7 (ADR 0073): the page of the bell of the top bar ("All notifications"), not in the navigation.
  { path: 'notifications', loadComponent: () => import('./notifications').then((m) => m.Notifications), title: 'Notifications · Cairn' },
  // Phase 7 step 8 (ADR 0074): the email settings of every person, and the channels for an administrator.
  {
    path: 'notification-settings',
    loadComponent: () => import('./notification-settings').then((m) => m.NotificationSettingsPage),
    title: 'Notification settings · Cairn',
  },
  { path: 'api-log', loadComponent: () => import('./api-log').then((m) => m.ApiLog), canActivate: [apiLogReaders], title: 'API log · Cairn' },
  { path: '**', component: NotFound, title: 'Page not found · Cairn' },
];
