# Sonar validation and owner recovery

The owner controls GitHub and Sonar settings, credentials, live trials and
merges. During migration, keep merges paused except for the reviewed migration
PR. Verify the resulting master analysis before resuming ordinary merges.

## Normal operation after activation

Use the [two-PR procedure](FORK-VALIDATION.md) for a fork. Owner work
uses one PR. No manual dispatch for a healthy scan. A fresh Windows
job builds coverage. A second job checks the GitHub run, attempt, upload
step, artifact ID, digest, archive contents, source paths and line numbers.
The Linux job checks the normalized report and current checkout, requests
a temporary credential and scans through a pinned container. Only this
job requests identity. The container receives read-only source, tests,
Git history and XML, a new scratch directory and the Sonar token.

The GitHub upload step records the ID and digest in its completed step
name. Confirm both names in GitHub job metadata during rehearsal. Require
the expected run, attempt, successful producer and matching immutable
artifact. Stop if the platform omits or truncates the evidence or if
the producer cannot be established independently. Do not remove the
check or substitute a timestamp.

Before accepting results, compare the scan's task ID and evaluated revision
with the actual Sonar project, PR or master analysis. Confirm that the
coverage report was imported for measured sources, with the 80% new-code
threshold intact. Verify the genuine Sonar app check alongside both Windows
legs and CodeQL. No dispatch result substitutes for a required PR check.

For a PR, compare the event merge with the live merge ref, ordered parents
and tested tree. A webhook can arrive before the merge ID is available.
Use the runner's event revision and the live merge, never a guessed ID.
For repair, the upload belongs to the master dispatch. The reviewed PR
head is the checkout and scan revision. Check both independently. For
master recovery the current merged revision must match all three.

A green gate can still have incomplete coverage evidence. Compare the
test groups and their measured files with the XML from that same run.
A missing group's test log and its report are separate evidence. Prove
the specific omission independently. A lower percentage alone is insufficient.

## If validation fails

Freeze affected writes and merges. Preserve the original conclusions.
A red quality gate requires a code fix. Investigate missing or ambiguous
results. Record the incident ID, workflow, run ID and attempt, reviewed
full revisions, actual conclusions, evidence links and affected tasks.
Reconcile competing, cancelled and late tasks in Sonar before dispatch
and again at acceptance. GitHub run status alone cannot establish this.

## If credentials or the scope of access are uncertain

1. **Freeze.** The owner pauses writes, merges and dispatches across all
   linked projects until the affected scope is known. Record the time and
   incident privately. Preserve task and run IDs without credential values.
2. **Stop issuance.** The owner disables secretless analysis in the Sonar
   organization. Stop eligible jobs and retries, including other repositories.
   Reconcile in-flight exchanges. Under the freeze allow only reviewed
   verification jobs. Require explicit denial of new issuance on previously
   eligible paths, including primary and recovery. Disabling one workflow,
   a failed checkout or an empty queue cannot establish denial.
3. **Account for existing access.** Establish the last possible issuance
   and longest applicable lifetime across affected projects, including
   earlier settings and exchanges in flight. Require proven revocation or
   wait from that last possible issuance through the full lifetime. Use
   the [provider's documented maximum](https://docs.sonarsource.com/sonarqube-cloud/analyzing-source-code/ci-based-analysis/secretless-analysis)
   only if it covers the entire incident. Keep the freeze on unknown
   issuance, uncertain denial or unproven expiry. Escalate to the provider
   if necessary. Never reintroduce the retired personal token.
4. **Contain.** Reconcile late tasks after expiry or revocation and discard
   doubtful results. Determine the cause. The owner rotates exposed
   downstream credentials and verifies containment. Review all bindings,
   auto-import, effective settings, jobs and writers before restoration.
5. **Restore under the freeze.** Only the owner may re-enable issuance.
   Verify the effective scope immediately. Recheck fork isolation and fresh
   authentication, then obtain new attributable results on affected revisions.
   Use the appropriate migration or recovery procedure and verify the
   master push before reopening work. Return to shutdown on any mismatch.

## Before changing access

Review proposed changes before the first action that could expand access,
including binding a repository or pushing a job with identity permission.
Review every affected project, all branches, apps, writers, retries and
inherited scanner settings. Keep automatic import off if it can bypass
review. Record private findings without values. For absent credentials
record how completeness was verified. For exposed credentials require
verified remediation or explicit owner acceptance of their reach. Unknown
scope blocks activation or expansion. Compare actual access immediately
afterward and enter shutdown for unexpected or uncertain live exposure.

## If trust is intact

Before installation fix the migration PR on a newly reviewed head.
After installation, retry complete unchanged runs only. Never rerun a
subset of jobs to reuse earlier results. If primary analysis is broken,
the owner disables **SonarQube Cloud** and drains its runs before using
**Sonar recovery**. Keep required checks active throughout.

Use **Actions → Run workflow** on the current `master` only. Record the
exact master SHA before dispatch and supply it as `controller`. Use an
incident ID containing letters, numbers, hyphen or underscore. Provide
the original `run_id` and `attempt` as decimal strings, never a URL.

| Reason | Evidence to supply |
|---|---|
| `repair` | Sonar recovery only. Supply the reviewed repair PR's successful **CI** run and attempt plus PR `number`, `head`, `base` and GitHub test `merge` full SHAs. Both original test legs must record that exact PR event. |
| `failure` or `cancelled` | Supply the corresponding original master push run and its real conclusion. Use **CI** for both Windows legs and **Sonar recovery** for new coverage and analysis. |
| `unusable` | Supply the successful master push run and describe the specific evidence defect in `defect`. Keep corroborating evidence privately. A green result alone does not justify a rerun. |
| `suppressed` | Sonar recovery only. Before merging the repair, document intentional suppression. Keep primary disabled. Use the same incident ID and the successful pre-merge `repair` scan run and attempt. Require its recorded suppression step, no primary push run and no late tasks. |

For all master modes leave the four PR fields empty. If the scope is
uncertain, repeat both the CI and Sonar routes with their own evidence.
An unexplained absence blocks recovery. Resolve required same-tip results
before merging the repair. Validate all four actual PR checks and merge
only via the owner with a merge commit. Confirm the expected master parents
and tree. After master recovery verify primary is still disabled, confirm
suppression evidence again if applicable and reconcile all scanner tasks.

The owner restores primary under the freeze. Allow one ordinary proof PR
through all four checks and verify its normal master push and coverage
before resuming unrelated work. If recovery itself is broken, repair it
through healthy primary. If neither works, hold merges.

## Maintenance

After editing trusted Python helpers, review the diff and refresh their
SHA-256 pins in every affected workflow using the exact committed LF bytes.
Run actionlint and the workflow, transfer, run, coverage, recovery and
isolated scanner tests. Rehearse before deploying changes to the trust
boundary. Review access expansions before they take effect and verify
the resulting permissions immediately afterward.
