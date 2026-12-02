# Design: how redundancy is modelled

**Provider.** CI X depends on Y when impact flows from Y to X (`rel_flow`, from `rel_type.impact_flows` or the
`rel_rule.impact_flows` override of the most specific rule). The providers of X are grouped by relationship type
(and by side, for asymmetric types).

**Group status.** `all_required`: the group is lost when any provider is down (A depends on B and C).
`any_of`: providers are alternatives, the group is lost when all are down. Either way the group is impaired when
any provider is impaired. A CI is `down` if any of its groups is lost, else `degraded` if any is impaired.
Statuses only grow, so the SQL computes the fixpoint by rounds that recompute the groups touched by the last
change. Non-operational and deleted providers are not providers.

**Seed.** `runs_on`, `contains`, `connected_to`: `any_of`. `depends_on`: `all_required`. An HA application is an
application containing several instances; a database cluster would be a CI containing its nodes, with the
application depending on the cluster.

**Why not a cluster CI with "k of n".** It needs a threshold stored on the CI or the edge and a new class; every
example in the review is covered by `any_of`. A threshold can be added later as a nullable column on `ci_rel`
without changing the API.

**Why one direction for application and instance.** With both directions a degraded application would degrade its
healthy instances. The same rule for `business_service contains business_service` is left container-to-content,
because the existing test `test_ac4_impact_follows_the_direction_of_each_relationship_type` requires it; the owner
can change it with one `update rel_rule` (data, not code).
