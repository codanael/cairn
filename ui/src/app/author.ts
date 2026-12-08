import { Injectable, signal } from '@angular/core';

const KEY = 'cairn.author';

/** The name the person gave in their last change, kept in this browser until sign-in exists. */
@Injectable({ providedIn: 'root' })
export class Author {
  readonly name = signal(read());

  remember(name: string): void {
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
