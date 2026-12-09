import { Component, effect, inject, input, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { CiRelationship, SubnetAddresses as Addresses } from './api';
import { ApiError, ApiService } from './api.service';
import { errorText, words } from './format';

/** "12 of 254 addresses recorded", or "12 addresses recorded" when the size is not known (IPv6). */
export function usageText(a: Addresses): string {
  const n = a.used === 1 ? '1 address' : `${a.used} addresses`;
  return a.size === null || a.size === undefined ? `${n} recorded` : `${a.used} of ${a.size} addresses recorded`;
}

/**
 * The IP addresses recorded in a subnet (ADR 0025), by address, with the item each one is assigned to. Shown on the
 * page of a subnet. `rels` is the list of relationships of the page: when it changes (an address added or removed),
 * the list is read again.
 */
@Component({
  selector: 'app-subnet-addresses',
  imports: [RouterLink],
  template: `
    <h2>Addresses</h2>
    @if (loadError(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (addresses(); as a) {
      <p id="subnet-usage">{{ usage(a) }}</p>
      @if (a.addresses.length > 0) {
        <table id="subnet-addresses">
          <caption class="visually-hidden">Addresses of {{ a.network }}, by address</caption>
          <thead>
            <tr>
              <th scope="col">Address</th>
              <th scope="col">Name</th>
              <th scope="col">DNS name</th>
              <th scope="col">Assigned to</th>
              <th scope="col">Allocation</th>
              <th scope="col">Lifecycle</th>
            </tr>
          </thead>
          <tbody>
            @for (ip of a.addresses; track ip.id) {
              <tr>
                <th scope="row"><a [routerLink]="['/cis', ip.id]">{{ ip.address ?? ip.name }}</a></th>
                <td>{{ ip.name }}</td>
                <td>{{ ip.dns_name ?? '—' }}</td>
                <td>
                  @if (ip.assigned_to; as h) {
                    <a [routerLink]="['/cis', h.id]">{{ h.name }}</a>
                  } @else {
                    —
                  }
                </td>
                <td>{{ ip.allocation ?? '—' }}</td>
                <td>{{ words(ip.lifecycle) }}</td>
              </tr>
            }
          </tbody>
        </table>
      }
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class SubnetAddressList {
  readonly ciId = input.required<string>();
  readonly rels = input<CiRelationship[]>([]);

  private readonly api = inject(ApiService);
  protected readonly addresses = signal<Addresses | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly usage = usageText;
  protected readonly words = words;
  private latest = 0;
  /** The subnet whose addresses are shown: another one clears the table first. */
  private shown: string | null = null;

  constructor() {
    effect(() => {
      const id = this.ciId();
      this.rels();
      untracked(() => {
        if (id !== this.shown) {
          // Another subnet: the old table must not stay on its page while the new one loads.
          this.shown = id;
          this.addresses.set(null);
          this.loadError.set(null);
        }
        void this.load(id);
      });
    });
  }

  private async load(id: string): Promise<void> {
    const ticket = ++this.latest;
    try {
      const found = await this.api.subnetAddresses(id);
      if (ticket === this.latest) {
        this.addresses.set(found);
        this.loadError.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The addresses'));
      }
    }
  }
}
