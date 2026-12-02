# Fix review of PR #18

## Why

Review of PR #18: a failed cluster was not evaluated, the report mixed CI classes without saying so, and the
path depth was a magic number.

## What changes

- A failed cluster loses all its member hosts, so what runs on it is evaluated.
- The report docs say that instances without a live host or cluster are listed as `unknown`; a deleted or
  non-operational target no longer counts as a placement.
- `single_points_of_failure(p_max_depth)` takes the path depth (default 50, the API maximum).
- Not done: a new AIX replication class. Any new concrete class changes the protected seed tests; asked in the PR.
