import { ApplicationConfig, PendingTasks, inject, provideAppInitializer, provideBrowserGlobalErrorListeners } from '@angular/core';
import { provideHttpClient, withFetch } from '@angular/common/http';
import { TitleStrategy, provideRouter, withComponentInputBinding } from '@angular/router';
import { routes } from './app.routes';
import { trackApiCalls } from './api.service';
import { Auth } from './auth';
import { CairnTitleStrategy } from './title';

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    // Calls to the sign-in service (discovery, tokens); the API calls go through the generated client.
    provideHttpClient(withFetch()),
    // Print and the scroll to a section wait for the API calls under way.
    provideAppInitializer(() => trackApiCalls(inject(PendingTasks))),
    // Sign in (or learn that sign-in is off) before the first page shows.
    provideAppInitializer(() => inject(Auth).start()),
    provideRouter(routes, withComponentInputBinding()),
    // The no-role, signed-out and error pages have their own title, whatever the route.
    { provide: TitleStrategy, useExisting: CairnTitleStrategy },
  ],
};
