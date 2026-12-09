import { Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { CiRef, CiRelationship } from './api';

/** The members of a group of one class, sorted by name. */
export interface MemberClass {
  class: string;
  members: CiRef[];
}

/**
 * The members of a CI group (ADR 0026): the CIs linked to it by `in_group`, by class (largest class first, then by
 * code), each class sorted by name.
 */
export function groupMembers(rels: CiRelationship[]): MemberClass[] {
  const byClass = new Map<string, CiRef[]>();
  for (const r of rels) {
    if (r.rel_type === 'in_group' && r.direction === 'incoming') {
      byClass.set(r.ci.class, [...(byClass.get(r.ci.class) ?? []), r.ci]);
    }
  }
  return [...byClass.entries()]
    .map(([cls, members]) => ({ class: cls, members: members.sort((a, b) => a.name.localeCompare(b.name)) }))
    .sort((a, b) => b.members.length - a.members.length || a.class.localeCompare(b.class));
}

/** The members of a group by class; shown on the page of a CI group. */
@Component({
  selector: 'app-group-members',
  imports: [RouterLink],
  template: `
    <h2>Members</h2>
    @let byClass = view();
    @if (byClass.length === 0) {
      <p id="group-count" class="muted">This group has no members yet.</p>
    } @else {
      <p id="group-count">{{ total() }} {{ total() === 1 ? 'member' : 'members' }}</p>
      <table id="group-members">
        <caption class="visually-hidden">Members of {{ name() }}, by class</caption>
        <thead>
          <tr>
            <th scope="col">Class</th>
            <th scope="col">Count</th>
            <th scope="col">Members</th>
          </tr>
        </thead>
        <tbody>
          @for (g of byClass; track g.class) {
            <tr>
              <th scope="row">{{ labels().get(g.class) ?? g.class }}</th>
              <td>{{ g.members.length }}</td>
              <td>
                @for (m of g.members; track m.id) {
                  <a [routerLink]="['/cis', m.id]">{{ m.name }}</a>{{ $last ? '' : ', ' }}
                }
              </td>
            </tr>
          }
        </tbody>
      </table>
    }
  `,
})
export class GroupMembers {
  readonly name = input('');
  readonly rels = input<CiRelationship[]>([]);
  readonly labels = input(new Map<string, string>());

  protected readonly view = computed(() => groupMembers(this.rels()));
  protected readonly total = computed(() => this.view().reduce((n, g) => n + g.members.length, 0));
}
