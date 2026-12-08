import { ApplicationConfig, inject, provideAppInitializer, provideBrowserGlobalErrorListeners } from '@angular/core';
import { provideHttpClient, withFetch } from '@angular/common/http';
import { provideRouter, withComponentInputBinding } from '@angular/router';
import { routes } from './app.routes';
import { Auth } from './auth';

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    // Calls to the sign-in service (discovery, tokens); the API calls go through the generated client.
    provideHttpClient(withFetch()),
    // Sign in (or learn that sign-in is off) before the first page shows.
    provideAppInitializer(() => inject(Auth).start()),
    provideRouter(routes, withComponentInputBinding()),
  ],
};
