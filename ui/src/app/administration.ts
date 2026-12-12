import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { AREA_GROUPS, areaLinks } from './admin-items';
import { Auth } from './auth';
import { profilesOf } from './profile';
import { PageHeader } from './ui/page-header';
import { Prefs } from './ui/prefs';
import { Section } from './ui/section';

/**
 * The index page of the Administration area (UX plan step U3, section 4.2): the set-up pages in groups, each link
 * with one line on what it is for. The links are those of the area navigation for this person (`admin-items.ts`).
 */
@Component({
  selector: 'app-administration',
  imports: [PageHeader, RouterLink, Section],
  host: { class: 'c-page--detail' },
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: `
    .c-admin-index { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--space-3); max-width: 72ch; }
    .c-admin-index a { font-weight: 600; }
    .c-admin-index p { margin: 2px 0 0; color: var(--text-muted); }
  `,
  template: `
    <header appPageHeader heading="Administration">
      <ng-container ngProjectAs="[pageMeta]">
        <span>The set-up of Cairn: the data model, the sources and their rules, data quality, access and jobs.</span>
      </ng-container>
    </header>
    @for (g of groups(); track g.group) {
      <section appSection [id]="'admin-' + g.id">
        <h2>{{ g.group }}</h2>
        <ul class="c-admin-index">
          @for (item of g.items; track item.route) {
            <li>
              <a [routerLink]="'/' + item.route">{{ item.label }}</a>
              <p>{{ item.about }}</p>
            </li>
          }
        </ul>
      </section>
    }
  `,
})
export class Administration {
  private readonly auth = inject(Auth);
  private readonly prefs = inject(Prefs);

  protected readonly groups = computed(() => {
    const items = areaLinks(this.auth, profilesOf(this.auth.mode(), this.auth.user()?.roles), this.prefs.allPages());
    return AREA_GROUPS.map((group) => ({
      group,
      id: group.toLowerCase().replace(/\s+/g, '-'),
      items: items.filter((i) => i.group === group),
    })).filter((g) => g.items.length > 0);
  });
}
