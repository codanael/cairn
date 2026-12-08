import { Injectable, inject, signal } from '@angular/core';
import { Auth } from './auth';

const KEY = 'cairn.author';

/**
 * The name the person gave in their last change, kept in this browser, when sign-in is off. With sign-in on, the
 * name is empty and never stored: the API takes it from the token.
 */
@Injectable({ providedIn: 'root' })
export class Author {
  private readonly signedIn = inject(Auth).mode() === 'oidc';
  readonly name = signal(this.signedIn ? '' : read());

  remember(name: string): void {
    if (this.signedIn) {
      return;
    }
    const value = name.trim();
    this.name.set(value);
    try {
      localStorage.setItem(KEY, value);
    } catch {
      // Storage may be off: the name is then asked again next time.
    }
  }
}

function read(): string {
  try {
    return localStorage.getItem(KEY) ?? '';
  } catch {
    return '';
  }
}
