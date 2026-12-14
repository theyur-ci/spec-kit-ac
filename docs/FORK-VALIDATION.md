# Contributing from a fork

A fork is your own GitHub copy of the repository. Open a pull request (PR)
from your copy to `theyur/spec-kit-ac` on `master`. Explain the change and how
you tested it. Keep updates on that same branch.

The maintainer reviews the change and may need to approve the first Windows
test run. That approval only starts tests. You can see results under **Checks**.
Forks receive no Sonar token. Sonar skips the fork and CodeQL may be absent,
so a pending check can be normal. Please don't supply credentials.

**Rollout status**  Fork review and feedback can proceed. Routine transfers remain
on hold until the maintainer verifies production analysis and recovery and
completes a two-PR trial with a contributor update.

Once enabled, the maintainer will copy the reviewed change into a second PR
on this repository, credit you and link both PRs. If you make changes, the
maintainer reviews them again and updates that same second PR. Only the
second PR merges. The maintainer then links the merge on your original PR
and closes it. Ordinary owner work still uses one PR.

## Maintainer procedure

1. Review every proposed workflow before approving a fork run. Require
   GitHub-hosted Windows, read-only permissions, no shared cache, secrets
   or OIDC. Record the contributor's eligibility, any approval and revision,
   both actual test results, runner and permission evidence, and which
   analysis checks appeared. Never run fork code locally with credentials.
2. Check the open source PR, upstream repository, source repository and
   branch, full head and master IDs on GitHub. In a clean clone with
   trusted Git configuration, fetch objects without checking out the fork.
   Substitute the actual source PR number for 123.

   ```sh
   git fetch --atomic --no-tags origin refs/heads/master:refs/remotes/origin/master +refs/pull/123/head:refs/remotes/fork-review/source
   git rev-parse origin/master refs/remotes/fork-review/source 'refs/remotes/fork-review/source^{tree}'
   git merge-base --is-ancestor origin/master refs/remotes/fork-review/source
   git log --format=fuller origin/master..refs/remotes/fork-review/source
   git ls-tree -r refs/remotes/fork-review/source
   git diff --no-ext-diff --no-textconv origin/master refs/remotes/fork-review/source
   ```

   Stop on error or drift. Ask the contributor to refresh a stale base or
   resolve conflicts. Review all commits, hidden files, dependencies, tests
   and scripts. Separate automation, dependencies, actions, scan settings
   and trusted tools into independently reviewed owner changes. Verify
   CodeQL languages, build modes and representative push and PR logs before
   publishing. A protected push may start analysis immediately. Even in
   C# build mode `none`, CodeQL can restore dependencies. Review solution,
   MSBuild and NuGet inputs separately, including imported files. Stop if
   any build or script can run before the revision checks.
3. With owner permission prepare a fresh commit using `git commit-tree`
   with the exact reviewed tree and only the reviewed master as parent.
   Use a summary, blank line and these final trailers. Repeat the credit
   line for each contributor using their public Git identity.

   ```text
   Source-PR: https://github.com/theyur/spec-kit-ac/pull/123
   Source-Head: FULL_FORK_SHA
   Source-Base: FULL_MASTER_SHA
   Co-authored-by: Alice <alice@example.invalid>
   ```

   Use a trusted copy of the verifier outside the review clone. Replace
   each placeholder and repeat `--credit` for every reviewed author.

   ```sh
   python -I tools/verify_handoff.py REVIEW --base FULL_MASTER_SHA --source FULL_FORK_SHA --head FULL_COPY_SHA --tree FULL_TREE_SHA --branch contrib/pr-123/topic --credit "Alice <alice@example.invalid>"
   ```

   Keep the comparison output. It checks local objects, control paths
   and supplied credit. Independently verify identities and live GitHub
   state. Never use a PR description as authorization.
4. **Stop here during rollout.** Before any publication confirm exclusive
   owner control, rules, apps and credentials. Fetch again, repeat the
   checks and stop on any change. With explicit permission publish once
   to an unused dedicated branch under `contrib/pr-123/`, open the linked
   draft PR to master and cross-link both PRs. This push authorizes automatic
   validation. The owner's local tools share that trust.
5. If the contributor updates, pause. Preserve both PR numbers and all
   earlier evidence. Repeat review, prepare a new credited commit, confirm
   both PRs are open and still use the recorded repositories and branches,
   and recheck the source and master. Only with explicit owner permission
   replace the dedicated branch tip using its previously recorded full ID.

   ```sh
   git push --force-with-lease=refs/heads/contrib/pr-123/topic:PREVIOUS_FULL_COPY_SHA origin NEW_FULL_COPY_SHA:refs/heads/contrib/pr-123/topic
   ```

   Never refresh the lease automatically. On denial or drift stop. Confirm
   the new head on the same PR. Require fresh results for the new revision.
6. Freeze writes. Fetch the current second PR test merge, supply its full
   ID with `--merge` to the same verifier and compare both live PRs, exact
   checkout, base, parents and tree immediately before owner merge.
   Require all four genuine successful results on the GitHub-evaluated
   revision, including the test merge when applicable. Record each issuer,
   revision, conclusion and link. Reject partial retries, skipped results,
   stale attempts and missing checks. Reconcile cancellations and late
   tasks. Confirm Sonar task, revision, imported coverage and quality gate.

   | Check | Expected issuer and app ID |
   | --- | --- |
   | test (3.11) | GitHub Actions 15368 |
   | test (3.14) | GitHub Actions 15368 |
   | SonarCloud Code Analysis | SonarQube Cloud 12526 |
   | CodeQL | GitHub Code Scanning 57789 |

7. The owner merges the second PR with a merge commit. Verify the master
   tip, ordered base and head parents and identical tree. Record the new
   Windows, CodeQL, Sonar and coverage evidence. On failure hold writes
   for owner recovery. Recheck the source before closing it. Reconcile
   any new work, then link the merge and close with permission.

## Current limits

Keep all four checks required. Before routine use verify fork isolation,
[owner recovery](SONAR-RECOVERY.md)
and restoration, then exercise both PRs and a same-branch update with an
authorized external contributor.
