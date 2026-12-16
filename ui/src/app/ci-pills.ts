import { ApplicationRef, Component, effect, inject, input, output, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Exposure } from './api';
import { ApiService } from './api.service';
import { whenSettled } from './ui/later';
import { Pill } from './ui/status';
import { VulnerabilitiesApi } from './vulnerabilities-api';

/** The roles that make someone answer for an item: without one of them, the item has no owner. */
const OWNER_ROLES: readonly string[] = ['owner', 'business_owner', 'technical_owner'];

/**
 * Does this exposure call for action as an exploited CVE? Open, on the CISA list, and with no decision that answers
 * it: risk accepted, mitigated, not affected or false positive do; only "Confirmed: affected" still calls for action.
 */
export function exploitedToAct(e: Pick<Exposure, 'closed_at' | 'vulnerability' | 'decision'>): boolean {
  return e.closed_at === null && !!e.vulnerability.kev_added && (!e.decision || e.decision.status === 'confirmed');
}

/** "1 exploited CVE", "3 exploited CVEs". */
export function exploitedText(n: number): string {
  return `${n} exploited CVE${n === 1 ? '' : 's'}`;
}

/**
 * The action pills under the header of the item page (UX plan section 5.3): only what needs action, each a link to
 * its place. Today: the open vulnerabilities of the CISA list of known exploited ones, and an item with no owner.
 * It also says how many open exposures the item has, for the count of the Security tab. The page loads this file on
 * first use (`@defer`), so the first download does not grow. A read that fails shows no pill.
 */
@Component({
  selector: 'app-ci-pills',
  imports: [RouterLink, Pill],
  host: { class: 'c-ci-pills' },
  template: `
    @if (exploited() > 0) {
      <a appPill id="pill-exploited" [routerLink]="[]" [queryParams]="{ tab: 'security' }" queryParamsHandling="merge" fragment="ci-vulnerabilities" (click)="scroll('ci-vulnerabilities')">{{ exploitedText(exploited()) }}</a>
    }
    @if (noOwner() && mayEdit()) {
      <!-- A person who may change the item sets the owner at once: the quick edit (UX plan U12). -->
      <button appPill kind="warning" type="button" id="pill-owner" (click)="editOwner.emit()">No owner</button>
    } @else if (noOwner()) {
      <a appPill kind="warning" id="pill-owner" [routerLink]="[]" [queryParams]="{ tab: 'overview' }" queryParamsHandling="merge" fragment="contacts" (click)="scroll('contacts')">No owner</a>
    }
  `,
  styles: `
    .c-ci-pills { display: flex; flex-wrap: wrap; gap: var(--space-2); }
    .c-ci-pills:empty { display: none; }
    .c-ci-pills a.c-pill { text-decoration: none; }
    .c-ci-pills a.c-pill:hover, .c-ci-pills button.c-pill:hover { text-decoration: underline; }
    .c-ci-pills button.c-pill { font-family: inherit; cursor: pointer; }
    @media print { .c-ci-pills { display: none !important; } }
  `,
})
export class CiPills {
  readonly ciId = input.required<string>();
  /** A deleted item needs no action: no pill. */
  readonly deleted = input(false);
  /** Changes after a change of the item (a contact added): the pills are read again. */
  readonly reload = input(0);
  /** May the person change the item? Then "No owner" opens the quick edit of the owner. */
  readonly mayEdit = input(false);
  /** The number of open exposures, once read. */
  readonly exposures = output<number>();
  /** "No owner" was clicked by a person who may change the item. */
  readonly editOwner = output<void>();

  private readonly api = inject(ApiService);
  private readonly vulns = inject(VulnerabilitiesApi);
  private readonly appRef = inject(ApplicationRef);
  protected readonly exploited = signal(0);
  protected readonly noOwner = signal(false);
  protected readonly exploitedText = exploitedText;
  private latest = 0;

  constructor() {
    effect(() => {
      const id = this.ciId();
      const deleted = this.deleted();
      this.reload();
      untracked(() => void this.load(id, deleted));
    });
  }

  /**
   * A click on a pill whose place is in the address already changes nothing in the address: the page does not
   * scroll by itself, so the pill brings its place into view (once the page is complete).
   */
  protected async scroll(id: string): Promise<void> {
    await whenSettled(this.appRef);
    document.getElementById(id)?.scrollIntoView();
  }

  private async load(id: string, deleted: boolean): Promise<void> {
    const ticket = ++this.latest;
    const current = () => ticket === this.latest;
    this.exploited.set(0);
    this.noOwner.set(false);
    if (deleted) {
      this.exposures.emit(0);
      return;
    }
    this.vulns.ciVulnerabilities(id, { limit: 100 }).then(
      (found) => {
        if (current()) {
          this.exploited.set(found.items.filter(exploitedToAct).length);
          this.exposures.emit(found.open);
        }
      },
      () => undefined,
    );
    this.api.contacts(id).then(
      (contacts) => current() && this.noOwner.set(!contacts.some((c) => OWNER_ROLES.includes(c.role))),
      () => undefined,
    );
  }
}
