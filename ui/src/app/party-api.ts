import { Injectable } from '@angular/core';
import {
  Membership,
  MembershipIn,
  Organization,
  OrganizationDetail,
  OrganizationIn,
  OrganizationPatch,
  PartyContact,
  PartyVersion,
  Person,
  PersonDetail,
  PersonIn,
  PersonPatch,
  Team,
  TeamDetail,
  TeamIn,
  TeamPatch,
} from './api';
import { addTeamMember } from './api/sdk/addTeamMember.gen';
import { createOrganization } from './api/sdk/createOrganization.gen';
import { createPerson } from './api/sdk/createPerson.gen';
import { createTeam } from './api/sdk/createTeam.gen';
import { deactivateOrganization } from './api/sdk/deactivateOrganization.gen';
import { deactivatePerson } from './api/sdk/deactivatePerson.gen';
import { deactivateTeam } from './api/sdk/deactivateTeam.gen';
import { getOrganization } from './api/sdk/getOrganization.gen';
import { getPerson } from './api/sdk/getPerson.gen';
import { getTeam } from './api/sdk/getTeam.gen';
import { partyHistory } from './api/sdk/partyHistory.gen';
import { personContacts } from './api/sdk/personContacts.gen';
import { removeTeamMember } from './api/sdk/removeTeamMember.gen';
import { teamContacts } from './api/sdk/teamContacts.gen';
import { updateOrganization } from './api/sdk/updateOrganization.gen';
import { updatePerson } from './api/sdk/updatePerson.gen';
import { updateTeam } from './api/sdk/updateTeam.gen';
import { updateTeamMember } from './api/sdk/updateTeamMember.gen';
import { Change, changeHeaders, unwrap } from './api.service';

/**
 * The calls of the pages of organizations, teams and people (and of the search, which shows them), apart from
 * ApiService so that their code stays in the chunks of those pages, loaded on first use. The lists of people and teams
 * and the tree of organizations, which the item page and the item list use, stay in ApiService. Writes still go
 * through `unwrap` and `changeHeaders` of api.service.ts.
 */
@Injectable({ providedIn: 'root' })
export class PartyApi {
  getOrganization(id: string): Promise<OrganizationDetail> {
    return unwrap(() => getOrganization({ path: { organization_id: id } }));
  }

  createOrganization(body: OrganizationIn, change: Change): Promise<Organization> {
    return unwrap(() => createOrganization({ body, headers: changeHeaders(change) }));
  }

  updateOrganization(id: string, body: OrganizationPatch, change: Change): Promise<Organization> {
    return unwrap(() => updateOrganization({ path: { organization_id: id }, body, headers: changeHeaders(change) }));
  }

  deactivateOrganization(id: string, change: Change): Promise<void> {
    return unwrap(() => deactivateOrganization({ path: { organization_id: id }, headers: changeHeaders(change) })).then(() => undefined);
  }

  getTeam(id: string): Promise<TeamDetail> {
    return unwrap(() => getTeam({ path: { team_id: id } }));
  }

  createTeam(body: TeamIn, change: Change): Promise<Team> {
    return unwrap(() => createTeam({ body, headers: changeHeaders(change) }));
  }

  updateTeam(id: string, body: TeamPatch, change: Change): Promise<Team> {
    return unwrap(() => updateTeam({ path: { team_id: id }, body, headers: changeHeaders(change) }));
  }

  deactivateTeam(id: string, change: Change): Promise<void> {
    return unwrap(() => deactivateTeam({ path: { team_id: id }, headers: changeHeaders(change) })).then(() => undefined);
  }

  addTeamMember(teamId: string, body: MembershipIn, change: Change): Promise<Membership> {
    return unwrap(() => addTeamMember({ path: { team_id: teamId }, body, headers: changeHeaders(change) }));
  }

  setTeamRole(teamId: string, personId: string, role: Membership['role'], rowVersion: number, change: Change): Promise<Membership> {
    return unwrap(() =>
      updateTeamMember({
        path: { team_id: teamId, person_id: personId },
        body: { role, row_version: rowVersion },
        headers: changeHeaders(change),
      }),
    );
  }

  removeTeamMember(teamId: string, personId: string, change: Change): Promise<void> {
    return unwrap(() =>
      removeTeamMember({ path: { team_id: teamId, person_id: personId }, headers: changeHeaders(change) }),
    ).then(() => undefined);
  }

  getPerson(id: string): Promise<PersonDetail> {
    return unwrap(() => getPerson({ path: { person_id: id } }));
  }

  createPerson(body: PersonIn, change: Change): Promise<Person> {
    return unwrap(() => createPerson({ body, headers: changeHeaders(change) }));
  }

  updatePerson(id: string, body: PersonPatch, change: Change): Promise<Person> {
    return unwrap(() => updatePerson({ path: { person_id: id }, body, headers: changeHeaders(change) }));
  }

  deactivatePerson(id: string, change: Change): Promise<void> {
    return unwrap(() => deactivatePerson({ path: { person_id: id }, headers: changeHeaders(change) })).then(() => undefined);
  }

  /** Versions of an organization, team or person and of its memberships, oldest first. */
  partyHistory(id: string): Promise<PartyVersion[]> {
    return unwrap(() => partyHistory({ path: { party_id: id } }));
  }

  /** The items a person (with their teams) or a team has a role on. */
  partyContacts(kind: 'person' | 'team', id: string): Promise<PartyContact[]> {
    return kind === 'person'
      ? unwrap(() => personContacts({ path: { person_id: id }, query: { include_teams: true } }))
      : unwrap(() => teamContacts({ path: { team_id: id } }));
  }
}
