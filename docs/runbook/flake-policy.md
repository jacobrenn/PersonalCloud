# Flake quarantine and rerun policy

**Status:** Active policy · **Issue:** #3 · **Milestone:** Operational Verification and Release Evidence · **Deliverable:** CI E2E gate (`951c3cbc`)
**Applies to:** all automated tests in this repository (unit, integration, API/service E2E, browser smoke).

This policy defines how flaky tests are retried, when they are quarantined out of the blocking path, how long a quarantine may last, who owns it, and what quarantining does — and does not — change about merge gating. It is the counterpart to the required-check policy (issue #15) and the test-level ADR (issue #1).

> **Repository state note.** This repository does not yet contain a test runner or CI workflow (`.github/workflows/` is absent). The retry budget and commands below are therefore stated per test *level*, not per runner, until the ADR from issue #1 pins down exact commands. The CI annotation behavior in §6 is a required specification; it becomes enforceable once issue #14 lands the CI workflow. Until then the policy is documentation only and the audit script in §6 is the reference implementation used to validate the quarantine registry (see `tools/quarantine_check.py`).

## 1. Definitions

- **Flake:** a test that fails and then passes on re-run against the same code and environment, or fails intermittently across runs without a code change. A deterministic failure is a bug, not a flake, and is never quarantined.
- **Quarantine:** moving a test out of the required/blocking set while still executing it (non-blocking) and reporting its result.
- **Quarantine registry:** the tracked, machine-readable file `.ci/quarantine.yml` listing every quarantined test. No external service is required.
- **Release gate:** the stricter check applied to release/deploy-candidate runs (issue #14/#15). Never relaxed for quarantines.

## 2. Retry budget

Retries are **diagnostic, not a repair**. A pass on retry means the test is flaky and is counted toward quarantine; it does not mean the failure is ignored.

| Test level | Auto retries allowed | Notes |
| :--- | :--- | :--- |
| Unit | 0 | A unit failure must be diagnosed or the test fixed. No automatic retry. |
| Integration | 1 | For environment-dependent setup (ports, DB readiness). One retry only; repeat failure = flake, counted. |
| API / service E2E | 2 | Budget per test, per run. |
| Browser smoke | 2 | Budget per test, per run. |
| Release / deploy gate | **0** | No retries of any level. A flake on the release gate blocks the release until fixed or explicitly quarantined with expiry by the release approver. |

Additional rules:

- **Total retry budget:** a pipeline may consume at most **10 retry minutes** and **5 retried tests** per run. Exceeding either cap fails the run visibly (the retry itself is not a silent pass) and requires triage.
- **Passing on retry:** the job is marked `flaky` in the test report; the test is added to a watch list and counted toward its quarantine threshold (§3).
- **No retry to merge:** a merge is never gated on "it passed on retry". Either the test passes deterministically, or it is quarantined under this policy with owner and expiry.

## 3. Quarantine criteria

A test is a quarantine candidate when any of the following holds:

1. **≥ 3 flake failures in 7 days** on the same test (across branches/runs), or
2. **Failure rate > 10%** over the trailing 20 runs with no root-cause fix merged, or
3. A known environmental defect (shared port, clock, fixture) is identified and a tracking issue exists.

To quarantine a test, add an entry to `.ci/quarantine.yml` with **all** of:

| Field | Required | Meaning |
| :--- | :--- | :--- |
| `test_id` | yes | Stable identifier `<suite>::<test name>` (must match the runner's test id). |
| `owner` | yes | Human owner — GitHub handle or team slug (e.g. `@jacobrenn`). Not a bot, not empty. |
| `expires` | yes | ISO-8601 date (`YYYY-MM-DD`). **≤ 14 days** from `created` by default; **30 days** is a hard cap that requires explicit approval from the project lead. |
| `issue` | yes | Tracking issue URL or repo issue number. |
| `reason` | yes | One-line cause or hypothesis (e.g. "port collision in service harness"). |
| `created` | yes | ISO-8601 date the quarantine was added. |
| `created_by` | no | Who added it (defaults to PR author). |

Example:

```yaml
- test_id: e2e::upload_download_roundtrip
  owner: "@jacobrenn"
  expires: 2026-01-15
  issue: "#21"
  reason: "intermittent 503 from storage stub under parallel load"
  created: 2026-01-01
```

Unknown fields, duplicate `test_id`s, missing required fields, malformed dates, or `expires` before `created` are registry errors and fail the audit (§6).

**Quarantine ≠ delete.** The test still runs and its result is reported; it just does not block merge.

## 4. Expiry and enforcement

- **Default expiry 14 days; hard cap 30 days.** Expired entries automatically re-block the pipeline — the audit job (§6) exits non-zero, which turns the required check red until the entry is removed, extended, or the test is fixed.
- **Extensions** require: a new `expires` date within the 30-day cap, renewed owner sign-off, and an update to the tracking issue documenting why. Extensions past the 30-day cap are not permitted; the test must be fixed or **deleted/rewritten**.
- **Chronic offenders** (quarantined → expired → re-quarantined twice, or 3 consecutive expiries) must be deleted or rewritten. A test that cannot be made deterministic within its budget has negative value.
- **Audit cadence:** the audit runs on every PR that touches the registry and, once CI exists, as a scheduled weekly job. Scheduled audits file or update an issue listing expired/unowned entries.

## 5. Owner assignment

- Every quarantine entry names exactly one **accountable human** (GitHub handle or team). Ownership means: receives expiry reminders, drives the fix or the deletion decision, and approves extensions.
- **Unowned, bot-only, or ambiguous owners (e.g. `@everyone`, `unknown`, empty) are rejected** by the audit.
- The owner is responsible before the expiry date: fix the root cause and remove the entry, extend with justification, or delete the test.
- On PTO/departure, the project lead reassigns the entry in the same PR that updates this registry.

## 6. CI annotation behavior (required)

When the CI workflow lands (issue #14), a job `quarantine-audit` runs **before** test jobs and on a weekly schedule. It:

1. Parses `.ci/quarantine.yml` with a dependency-free stdlib check (reference: `tools/quarantine_check.py`, Python ≥ 3.8, no third-party packages).
2. Emits GitHub Actions annotations, one `::notice title=Quarantined test::...` per entry, containing `test_id`, `owner`, `expires`, and `issue`, so reviewers see quarantine status on the Checks tab.
3. **Fails the check** (annotation `::error`, exit 1) when:
   - any entry is missing `owner`, `expires`, `issue`, `reason`, `created`, or `test_id`;
   - `owner` is blank/placeholder/bot-only;
   - `expires` is missing, malformed, not an ISO date, earlier than `created`, or **in the past** (expired quarantine blocks);
   - `expires` exceeds the 30-day hard cap from `created`;
   - duplicate `test_id` or unknown top-level/entry fields are present (guards typos that would silently disable enforcement).
4. Uploads a report artifact (`quarantine-report.txt` / `quarantine-report.json`) alongside test artifacts (feeds the "artifacts are retained" criterion of deliverable `951c3cbc`).
5. Quarantined tests are executed with non-blocking semantics (e.g. `continue-on-error: true` or a runner tag filter) and reported separately; non-quarantined tests remain required.

**Dry-run / advisory mode.** In PR jobs the audit may be demoted from failure to warning **only** for "expires within 7 days" (upcoming-expiry warning). Everything in step 3 is always a failure. A hard failure on the *scheduled* audit is never demoted — that is the backstop for unrelated PRs.

**Current evidence boundary.** Until `.github/workflows/` exists, no live CI annotation can be produced. The audit script has been validated against fixtures (valid, missing owner, missing/expired/malformed expiry, duplicate id, unknown field) locally; see the issue #3 PR description for exact commands and output. The "CI annotation behavior" box is **not checked** until issue #14 runs the job on a real workflow.

## 7. Merge impact

- Quarantined tests are **not** required for merge. The required merge gate is the non-quarantined suite; quarantining a test removes it from that gate only for the duration of its valid (non-expired) entry.
- Quarantining **does not weaken** any other required check (lint, build, security scan, smoke). It is scoped to the named test only.
- Expired quarantine **re-adds** the test to the blocking set — the audit failure blocks merge.
- **Release gates treat every quarantine entry** (valid or expired) as blocking unless the release approver explicitly signs off on the specific entry, recorded in the release notes with owner and expiry.
- Merge gating and required checks are governed by the required-check policy (issue #15); this document only describes the flake slice and must stay consistent with it.

## 8. Triage steps

1. **File:** reproduce locally; confirm it is a flake (two runs, same commit); open a tracking issue; add the registry entry via PR with owner + expiry ≤ 14 days; merge only after the audit passes.
2. **Watch:** CI reports the test as non-blocking; reviewers see the annotation. Count further failures on the tracking issue.
3. **Resolve:** fix root cause, delete the entry **in the same PR**, confirm the test passes deterministically (3 consecutive green runs) before closing the tracking issue.
4. **Extend:** if not fixed by day 10, comment on the tracking issue; owners re-approve with a new `expires` ≤ 30-day cap.
5. **Expire:** at expiry the audit fails; either the fix merges (entry removed) or the test is deleted/rewritten. No silent carry-over.
6. **Revert:** to remove a quarantine early, delete the entry; no other bookkeeping needed.

## 9. Out of scope / dependencies

- Exact test runner commands, retry flags (`--reruns`, `--retry`, etc.), and required-check wiring are pinned by issues #1 (ADR), #14 (CI workflow), and #15 (required-check policy). Until they land, the retry numbers above are policy targets, not enforced settings.
- The quarantine registry is committed in-repo; no secrets or production endpoints belong in it.
- `docker-compose.yml` and service configs are unchanged by this policy.
