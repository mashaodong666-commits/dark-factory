# REVIEW — Stage 4: revisions, late scans and accepted risk

Reviewer: mashaodong666/reviewer. Date: 2026-12-14 (UTC).
Reviewed revision: `72a3dc7b4c6ab0e356faecf86f554042b403b92a`
(D:\dark-factory\run-official, branch main) — re-check of the two-defect fix.
First-round revision `381262fcf3521784a72636d0a64af39324891a02` was BLOCKED on
S4-04/S4-05 and S4-12/S1-01; the first-round review is preserved below the re-check.
The Stage 3 record is preserved below that.

## Verdict: APPROVED (re-check of 72a3dc7)

All of S4-01…S4-12 and the standing S1-01…S1-16 / S2-01…S2-13 / S3-01…S3-11
verified on the Reviewer's own re-run evidence against the fixed revision. Both
blocking defects are resolved:

1. **S4-04/S4-05 (stale current `opened_day` after a non-latest late scan) — FIXED.**
   `post_scan` now recomputes the deployment's current exposures by replay whenever
   an accepted scan has `day < previous_highest`, regardless of `is_latest`; and
   `_recompute_deployment_current` now updates `version`, `opened_day` and `fix_by`
   on an existing open row. My repro now passes: current `opened_day=10`,
   `as_of=10 == as_of=10&known=10`. The independent model (48 seeds / 6,128 checks)
   has **0 failures** — the previously failing seeds 0/35/41 now pass.
2. **S4-12/S1-01 (full-volume `as_of`/`known` summary over 1 s) — FIXED.**
   `_summary_view` now batches scan history and advisory events once and merges in
   memory (`_scan_history_at_view`, `_advisory_event_map`, `_pair_opened_day`), no
   SQL per pair. At 54,000 open exposures a warm `GET /summary?as_of=0` is now
   **0.105 s / 0.082 s** and `?as_of=0&known=1` **0.084 s** (was 1.867 / 1.911 s).
   Values are unchanged/correct (model 0 failures; open=54,000).

The Planner may post the final whole-job summary to the owner and close the run.

### Re-check evidence (exact commands and results)

- **Scope.** `git show --stat 72a3dc7`: only `stage-4/service.py` (+163/−26) and
  `HANDOFF.md` (+85). `git diff 381262f 72a3dc7 -- stage-1 stage-2 stage-3` and
  `git diff HEAD -- stage-1 stage-2 stage-3` are **empty** (frozen folders unchanged
  from 7cdf13a / 1f225e8 / 3ba24f3). stage-4's 6 files all mode 100644 (no
  symlinks/submodules/.git). The diff was read in full: the recompute trigger moved
  out of the `is_latest` gate; existing-row update now covers opened_day/fix_by; the
  summary batches both event streams and merges by `(day, accepted_seq)` in memory.
  No outbound call added; `mandates/`, root `README.md`, `FACTORY.md` untouched.
- **Build/start.** `docker build -t reviewer-s4 ...\stage-4` exit 0 (image
  `ea039051…`); fresh container `--cpus 2 --memory 3g -e PORT=8080
  -p 127.0.0.1:18198:8080` → `/health` 200. `--network none` container: health 200
  from inside, outbound probe `gaierror` (blocked).
- **Defect 1 repro.** `py C:\Temp\opencode\review-s4\repro_s4_latescan.py 18198` →
  current `[10]`, `as_of=10 [10]`, `as_of=10&known=10 [10]`, summary current ==
  `as_of=10&known=10` (`risk 100`), **REPRO PASS (defect fixed), exit 0**.
- **Independent model.** `model_s4.py 48 0` → `seeds=48 checks=6128 failures=0`,
  MODEL S4 COMPARISON PASSED (current, `as_of`, and `as_of+known` exposures and
  summary at every accepted day; amendments/withdrawals/late-exploit/late-scan/
  acceptance semantics all match).
- **Defect 2 volume.** `s4_volume.py` (54,000 open exposures): current summary
  0.060 s; `as_of=0` summary **0.105 s / 0.082 s**; `as_of=0&known=1` **0.084 s**;
  plan day1 slots1000 0.231 s (1000 upgrades); exposures page 0.018 s; `as_of=0`
  page 0.087 s; 50 concurrent current summaries max 0.091 s; export 0.456 s
  (12.7 MB); import 0.707 s; round-trip checksum equal. All under the 1 s budget
  (10 s for import).
- **Stage-4 functional.** `rev4probe.py` **123/0**; `rev4edge.py` **276/0** (the 3
  former defect markers now pass).
- **S1 regression.** `s1_regression.py` **282/0**; `s1_edge.py` PASSED;
  `s1_concurrency.py` PASSED (max 0.104 s).
- **S2 regression.** `s2_checks.py` **448/0**; `policy_s2.py 40` 160 checks/0/20
  non-empty plans; `concurrency_s2.py` **24/0**; `stage1_import_s2.py` (real frozen
  stage-1 container) **40/0**.
- **S3 regression.** `s3_checks.py` **189/0**; `policy_s3.py 40` 1,063 checks/0/11
  non-empty plans; `s3_concurrency.py` **13/0** (max 0.341 s); `s3_restart.py`
  **39/0** (both hard-kill shapes).
- **Stage-4 concurrency / hard kills.** `s4_conc50.py` PASSED (50 mixed max 0.126 s;
  same-key race identical single effect; plan race 1 winner / 49 already_planned;
  request_log seqs unique). `s4_restart.py` PASSED (both kill shapes, checksum
  `bc320a4f…` identical, replays survive, post-restart request continues).
- **Dashboard.** `dash_setup.py` + `df-harness-runner` Playwright/Chromium →
  `dash_browser_test.py` **200/0**, DASHBOARD BROWSER TEST PASSED.
- **Shipped sample checks (one evidence source).** stage_4 **6 passed**, stage_1 on
  stage-4 **8 passed**, stage_2 **12 passed**, stage_3 **6 passed**; counts
  `stage-4-refix.counts.json`, `stage-1-on-4-refix.counts.json`,
  `stage-2-on-4-refix.counts.json`, `stage-3-on-4-refix.counts.json`: 0 failed/errors,
  **0 leaks, 0 fabrications**.

### Per-criterion status on 72a3dc7

S4-01 PASS, S4-02 PASS, S4-03 PASS, **S4-04 PASS (fixed)**, **S4-05 PASS (fixed)**,
S4-06 PASS, S4-07 PASS, S4-08 PASS, S4-09 PASS, S4-10 PASS, S4-11 PASS,
**S4-12 PASS (fixed)**. Standing S1-01…S1-16, S2-01…S2-13, S3-01…S3-11 all re-checked
and PASS in stage-4\; frozen stage-1/2/3 unchanged. Quality target: the stage-4
policy matches the stage-3 walk with accepted-on-plan-day exposures excluded
(policy_s3 regression + rule-4 probes), so loss is at/below baseline.

Deferred notes 1–6 from the first round carry forward unchanged (concurrent tail
latency, day cap, import trust boundary, harness/host gaps, accepted interpretations,
RUN.md wording). None is blocking.

---

# First-round Stage 4 review (381262f) — BLOCKED, superseded by the APPROVED re-check above

Reviewer: mashaodong666/reviewer. Date: 2026-12-14 (UTC).
Reviewed revision: `381262fcf3521784a72636d0a64af39324891a02`
(D:\dark-factory\run-official, branch main). The Stage 3 record is preserved below.

## Verdict: BLOCKED

Two blocking defects, both reproduced independently of the Builder's evidence:

1. **S4-04 / S4-05 — stale current `opened_day` after a non-latest late scan.**
   The stored current-exposure table is only recomputed when an incoming scan is
   the latest-by-`(day, seq)`. A late scan that is *not* the latest still rewrites
   the moment history (it closes the exposure for its day-range, then the later
   scan reopens it), so the current `opened_day`/`fix_by` must change — but they
   stay stale. Equivalently, `GET /exposures?as_of=H` and
   `GET /exposures?as_of=H&known=H` must be identical and are not. Minimal repro:
   `C:\Temp\opencode\review-s4\repro_s4_latescan.py` (exit 1 on this revision).
2. **S4-12 (and S1-01) — full-volume `as_of`/`known` summary exceeds the 1 s
   per-request budget.** At the §2 volume (54,000 open exposures) a single warm
   `GET /summary?as_of=0` takes **1.867 s** and `?as_of=0&known=1` **1.911 s**
   (measured twice each; Builder recorded 1.897/1.924 s). Stage-3's single as_of
   summary was ~0.06 s, so this is a stage-4 regression. The values are correct;
   the per-pair moment replay in `_summary_view` is too slow at volume.

Everything else passed on my own re-run evidence: all other S4 criteria, the full
S1/S2/S3 functional + policy + import + concurrency + restart regression, the
50-in-flight mixed test, both hard-kill shapes, the dashboard (200 browser
checks) and the shipped samples (8+12+6+6, zero leaks/fabrications). The Planner
should re-issue Stage 4 naming these two defects; the Builder fixes only them.

## Method

I read every stage-4 source file (`app.py` 261 lines, `service.py` 3690,
`versions.py`/`dashboard.html`/`Dockerfile` byte-identical to stage-3, `RUN.md`),
rebuilt the image from the committed folder, started fresh containers, and wrote
my own check scripts from the specs — including an independent stage-4 model of
moments, the `known` cut, acceptances and fix_by-at-read
(`model_s4.py`), none derived from the service code. The kickoff test folder was
never read; the shipped sample checks were run once as one additional evidence
source. Scripts, logs and outputs: `C:\Temp\opencode\review-s4\`.

The S1/S2/S3 suites were carried forward from the approved Stage-3 review
(`C:\Temp\opencode\review-s3\`) with mechanical adaptations only
(`patch_s4.py`): main port 18197→18198, container reviewer-s3→reviewer-s4, format
marker exposure-stage-3→exposure-stage-4, and a normalizer that asserts+strips the
new stage-4 fields (`advisory.amended_day/withdrawn_day`, `exposure.accepted_until`)
so the older shape assertions still apply. Two scan-staleness assertions were
updated for S4-05 (scans up to 14 days behind are now valid late scans, so a
"stale scan" must be >14 behind); these are expected spec interactions, not
service changes. Frozen import sources: real stage-1 container on 18094 and
stage-2 container on 18093, rebuilt from the frozen folders.

## Handoff and scope verification

- Builder handoff received (21:43 UTC) with the full stage-4 spec pasted.
  `verify_paste4.py`: the pasted stage-4 spec is verbatim-identical to
  `D:\dark-factory\kickoff\challenges\exposure\spec\stage-4.md` modulo line
  wrapping (918 words); S4-01…S4-12 present in both PLAN.md and the handoff.
  PLAN.md is byte-identical to the room plan snapshot. The standing S1/S2/S3
  criteria are referenced to PLAN.md (committed in this revision) rather than
  re-pasted; I read them in full there.
- `git show --stat 381262f`: only `stage-4/` (6 files), `HANDOFF.md`, `PLAN.md`.
  `git diff 3ba24f3 381262f -- stage-1 stage-2 stage-3` and `git diff HEAD --
  stage-1 stage-2 stage-3` are **empty** (frozen folders unchanged). No `.git`
  inside stage-4, no symlinks/submodules (all 6 entries mode 100644).
  `versions.py`, `dashboard.html`, `Dockerfile` byte-identical to stage-3
  (`fc /b` no differences). `mandates/`, root `README.md`, `FACTORY.md` untouched.

## Evidence runs (exact commands and results)

1. **Build/start** — `docker build -t reviewer-s4 ...\stage-4` exit 0; fresh
   container `--cpus 2 --memory 3g -e PORT=8080 -p 127.0.0.1:18198:8080` →
   `/health` 200 at **56 ms**; `NanoCpus=2000000000 Memory=3221225472`.
   `--network none` container: health 15 ms from inside, full
   reset/release/advisory/scan/amendment/acceptance/exposures flow via
   `docker exec`, outbound probe `gaierror` (blocked). `start_check.py` PASSED.
2. **Stage-4 functional probe** — `rev4probe.py` → **123 checks, 0 failures**
   (amendments, withdrawals, late exploit `since`, moments, late scans, `known`,
   acceptances, failed upgrades, stage-3 import floors, v4 round-trip).
3. **Stage-4 edge suite** — `rev4edge.py` → **273 checks pass**; the only failures
   are 3 markers of defect 1 (current `opened_day`, `as_of=H` vs `known=H`,
   same-day-order downstream). Covers idempotency matrix on all four new POST
   routes (missing/empty/201-char key 422, 200-char ok, replay exact incl.
   refusals, cross-path reuse 409, caller-scoped keys survive token change),
   amendment/withdrawal/exploited/acceptance validation matrices, check order
   (token→permission→path→body→key→stale→state), moment edges, `known`
   validation/cut, acceptance scoping/rule-4/expiry, failed upgrades, stage-1/2/3
   imports + floors + tamper matrix.
4. **Independent stage-4 model** — `model_s4.py` (48 seeds, **6,128 checks**):
   randomized fleets with amendments, withdrawals, late exploit flags, late scans
   (up to 14 behind), acceptances and criticality changes; compares
   `GET /exposures` and `GET /summary` field-for-field at **every accepted day**
   for current, `as_of`, and `as_of+known`. **The only failures are defect 1**
   (seeds 0, 35, 41: current/top-day stored-table `opened_day`); every `as_of`
   replay read, every `known` read, and all acceptance/amendment/withdrawal/exploit
   semantics match. This both confirms defect 1 and verifies the rest of S4-04/05/06/07.
5. **S1 regression** — `s1_regression.py` **282/0**; `s1_edge.py` PASSED;
   `s1_concurrency.py` PASSED (max 0.067 s). (One scan-stale assertion adapted for
   S4-05 in each of regression/edge.)
6. **S2 regression** — `s2_checks.py` **448/0**; `policy_s2.py 40` →
   160 checks/0 failures/20 non-empty plans; `concurrency_s2.py` **24/0**;
   `stage1_import_s2.py` (real frozen stage-1 container) **40/0**.
7. **S3 regression** — `s3_checks.py` **189/0**; `policy_s3.py 40` →
   1,063 checks/0 failures/11 non-empty plans; `s3_concurrency.py` **13/0**
   (max 0.418 s); `s3_restart.py` **39/0** (both hard-kill shapes).
8. **Stage-4 concurrency** — `s4_conc50.py` PASSED: 50 in-flight mixed
   (10 amendments, 10 acceptances, 10 late scans, 20 `known` reads) max 0.093 s,
   no 5xx; 50 same-key amendment race → identical response, single effect;
   50 different-key same-day plan race → 1 winner, 49 already_planned;
   request_log seqs unique.
9. **Stage-4 hard kills** — `s4_restart.py` PASSED: state with amendments,
   withdrawal, exploit `since`, acceptance, late scan and a plan; export checksum,
   summary, exposures, `as_of+known` past read, advisory record and three replays
   identical after `docker restart --signal KILL` (518 ms) and `docker kill`+start
   (262 ms); a fresh post-restart request continues the sequence.
10. **Volume / timeouts** — `s4_volume.py` (20 teams / 300 deployments / 100
    packages / 3,000 releases / 600 advisories / 30 packages per deployment;
    54,000 open exposures): current summary 0.060 s, plan day1 slots1000 0.233 s
    (1000 upgrades), exposures page 0.042 s, `as_of=0` exposures page 0.100 s,
    50 concurrent current summaries max 0.089 s, export 0.441 s (12.7 MB), import
    0.676 s, round-trip checksum equal. **`as_of=0` summary 1.867 s and
    `as_of=0&known=1` summary 1.911 s — over the 1 s budget (defect 2).**
11. **Dashboard** — `dash_setup.py` (63-exposure fleet) + `df-harness-runner`
    Playwright/Chromium on review-net4 → `dash_browser_test.py` **200/0**,
    DASHBOARD BROWSER TEST PASSED.
12. **Shipped sample checks (one evidence source)** — in `df-harness-runner`,
    `PYTHONPATH=/kickoff`, cwd `/kickoff`, `--rootdir challenges/exposure/test
    -p harness.plugin --base-url http://reviewer-s4:8080`: stage_4 **6 passed**,
    stage_1 on stage-4 **8 passed**, stage_2 **12 passed**, stage_3 **6 passed**;
    counts files `stage-4.counts.json`, `stage-1-on-4.counts.json`,
    `stage-2-on-4.counts.json`, `stage-3-on-4.counts.json`: 0 failed/errors,
    **0 leaks, 0 fabrications**.

## Defect 1 — stale current `opened_day` after a non-latest late scan (S4-04/S4-05)

**Criterion.** S4-04: an exposure runs from the moment rule 2 starts to hold to
the moment it stops; `opened_day` is the day of its first moment; `fix_by =
opened_day + §9 days for the severity on the day read`. S4-05: a scan with a lower
`day` than another scan of the same deployment changes what it runs only until the
later scan; late scans change what the service knew about earlier days.

**Root cause.** `stage-4/service.py` `post_scan` (~line 1615): the current-exposure
recompute `_recompute_deployment_current` is triggered only inside the
`if is_latest:` branch when `day < previous_highest`. A late scan whose
`(day, seq)` is below the deployment's latest scan is `is_latest=False`, so it is
treated as history-only and skips the recompute — yet it still inserts a
run-change into the moment history that can close and reopen the current exposure,
changing its `opened_day` (and thus `fix_by`, `overdue`, weight/risk, and plan
ranking). The stored current row then disagrees with the moment replay.

**Minimal repro** (`repro_s4_latescan.py`, fresh reset; full bodies in the file):
releases p 1.0.0/2.0.0 day0; scan d1 day0 runs 1.0.0; advisory A1 published day3
(fixed 2.0.0, sev 50); amendment day5 shrinks to fixed 1.0.0 (closes); amendment
day7 extends to fixed 2.0.0 (reopens day7); scan day10 runs 1.0.0 (latest); then a
**late scan day8 runs 2.0.0** (accepted, not latest). Spec: days 8–9 run 2.0.0 (not
covered) → exposure closes day8, reopens day10 → current `opened_day=10`.

```
py C:\Temp\opencode\review-s4\repro_s4_latescan.py 18198
current opened_day          : [7]
as_of=10 opened_day         : [7]
as_of=10&known=10 opened_day: [10]
DEFECT: current opened_day should be 10, got [7]
DEFECT: as_of=10 must equal as_of=10&known=10
REPRO FAIL (defect present)   (exit 1)
```

The replay path (`as_of=10&known=10`) correctly gives 10; the stored current table
(and `as_of=10` without `known`, which reads the same table) gives 7. The model
(`model_s4.py`) reproduces this on seeds 0/35/41 and shows the summary can also be
wrong (seed 0 current risk 936/overdue 0 vs correct 4536/overdue 1). Open/closed
status and `version` are unaffected (they follow the latest scan); `opened_day`,
`fix_by`, `overdue`, risk and plan ranking are.

**What would clear it:** recompute the deployment's current exposures by replay
whenever an accepted scan has `day < previous_highest`, regardless of whether it is
the latest-by-`(day, seq)` (i.e. move the recompute trigger out of the `is_latest`
gate). Then re-run the repro (current `opened_day=10`, `as_of=H == as_of=H&known=H`),
`model_s4.py` (0 failures), and the late-scan cases in `rev4edge.py`. The fix must
not change the replay path (verified correct) or the frozen folders.

## Defect 2 — full-volume `as_of`/`known` summary over the 1 s budget (S4-12/S1-01)

**Criterion.** S1-01 (in force via S4-11): each request answers within 1 s at the
§2 data volume. S4-12: "the request timeouts and data volume hold."

**Measurement** (`s4_volume.py`, 54,000 open exposures, warm single calls):

```
current summary                 0.060 s   (under budget)
/summary?as_of=0                1.867 s   (OVER; repeated, same)
/summary?as_of=0&known=1        1.911 s   (OVER)
exposures as_of0 limit500       0.100 s   (under budget)
plan day1 slots1000             0.233 s   export 0.441 s   import 0.676 s
```

Stage-3's single as_of summary at the same volume was ~0.06 s (Stage-3 REVIEW.md),
so this is a stage-4 regression, not the inherited concurrent-tail note. The values
are correct (they match the model); the cost is `_summary_view` calling
`_pair_state_at` (per-pair moment replay) for all 54,000 pairs.

**What would clear it:** make the full-volume `as_of`/`known` summary answer within
1 s (e.g. compute `opened_day`/counts without a per-pair replay, or batch/cache the
replay), keeping the values identical to the model. Re-run `s4_volume.py` (as_of and
known summary <1 s) and `model_s4.py` (values unchanged). This is distinct from the
carried concurrent-tail note: it is a single request over budget at the specified
volume.

## Per-criterion verdicts on 381262f

- **S4-01 Amendments — PASS.** day + at least one of ranges/severity; 200; current
  values + `amended_day`/`withdrawn_day` always present; ranges-only/severity-only/
  both; independent field resolution; idempotent (replay/reuse/missing-key); full
  validation matrix; withdrawn 409.
- **S4-02 Withdrawals — PASS.** day only; 200; exposes nothing after; `withdrawn_day`
  set; amend/withdraw/flag withdrawn → 409 withdrawn; idempotent; day-only validation.
- **S4-03 Late exploit flags — PASS.** `since` 0..day else 422 (neg/bool/float/str/
  null/>day); `before_publication` 409; `exploited_day=since` or day; reflag 409;
  `as_of` reflects `since` (model + probes).
- **S4-04 Exposures over time — FAIL (defect 1).** Replay/moment semantics correct
  on thousands of model checks (opened/close/reopen, publication-vs-scan, amendment
  moves, fix_by-at-read), but the stored current `opened_day`/`fix_by` are stale
  after a non-latest late scan. Blocking.
- **S4-05 Late scans — FAIL (defect 1).** Acceptance window (≤14 below highest
  accepted day, boundary, too-stale 409), `last_scan_day`=max, older-scan-only-until-
  later, `as_of` reflection all correct; but a non-latest late scan does not update
  the current exposure's `opened_day`. Blocking (same root cause as S4-04).
- **S4-06 Reading what was known — PASS.** `known` with `as_of` validation (range,
  without-as_of, checked after as_of/limit/after); cut hides late scans/amendments/
  exploits/acceptances accepted after it; `known=highest` replay equals the model.
  (The `as_of=H` vs `known=H` inequality is defect 1's stale current table, not a
  `known`-logic bug.)
- **S4-07 Accepted risk — PASS.** 201 shape, until≥day, own-team/ops, cross-team/
  unknown 404, no-open-exposure/unknown 409 not_exposed, idempotent + caller-scoped;
  `accepted_until`=max covering; accepted day not overdue weight 0; expiry; `as_of`
  acceptance; rule-4 exclusion (model + probes).
- **S4-08 Failed upgrades — PASS.** Plans never change runs; a scan of the old
  version keeps the exposure; a scan of the new version closes it; `as_of` intact.
- **S4-09 Stage-3 import — PASS.** Real stage-3 export imports 204; no amendments/
  withdrawals/acceptances; completed responses replay exactly; scan below doc-highest
  409, `known` below doc-highest 422; quarter continues; legacy exploit flag
  synthesized (as_of exploited correct). Stage-1/2 imports likewise.
- **S4-10 Starting policy — PASS.** Stage-3 policy with accepted-on-plan-day
  exposures left off (rule-4 empty-plan case verified); policy_s3 40-seed regression
  matches the independent walk.
- **S4-11 Stage-1/2/3 regression — PASS.** All S1 (282+edge+concurrency), S2
  (448+policy+import+concurrency), S3 (189+policy+concurrency+restart) suites pass in
  stage-4; frozen folders unchanged. (Two scan-stale assertions adapted for S4-05;
  accepted_until/amended_day/withdrawn_day stripped for shape assertions.)
- **S4-12 Concurrency, idempotency, state transfer — FAIL (defect 2).** 50-in-flight
  mixed, same-key/different-key races, both hard-kill shapes, v1-v4 export/import all
  pass; but the full-volume `as_of`/`known` summary exceeds the 1 s per-request budget.
  Blocking (timeout clause).

**Quality target (not blocking):** the stage-4 policy matches the stage-3 walk with
accepted exposures excluded (policy_s3 regression + rule-4 probes); loss at/below
baseline as targeted.

## Deferred notes (not blocking, carried forward)

1. **Concurrent tail latency** (carried from Stage 1/2/3): 50 *distinct* full-volume
   heavy reads queue under the single global lock. Distinct from defect 2, which is a
   single request over budget. Realistic mixes pass under 1 s.
2. **Day cap 10^15** (carried): beyond the 180-day volume.
3. **Import trust boundary** (carried): format marker + recomputable SHA-256 + full
   structural validation; `/_test/*` unauthenticated by spec; tampered/foreign docs
   rejected (tested).
4. **Harness/host gaps** (carried): samples run in `df-harness-runner` (Chromium
   present); need `--rootdir challenges/exposure/test` and cwd `/kickoff`.
5. **Builder interpretations accepted:** scan staleness bounded by the highest
   accepted day of any request (not highest scan day); `opened_day`=transition-into-
   held day; `known` includes token changes; legacy imports synthesize the exploit
   flag from `exploited_day`. All verified consistent with the spec.
6. **RUN.md wording:** "up to 14 days behind the highest scan day" should read
   "highest accepted day" (the code is correct); cosmetic, non-blocking.

## Conclusion

**BLOCKED on S4-04/S4-05 (defect 1) and S4-12 (defect 2).** Both reproduced
independently; repros, root causes and the evidence to clear them are above. Every
other blocking criterion, the full S1/S2/S3 regression, the dashboard and the shipped
samples passed on my own re-run evidence. The Planner should re-issue Stage 4 naming
these two defects; the Builder fixes only them (current-exposure recompute on any
late scan; full-volume as_of/known summary within 1 s) and hands back for re-check.

---

# REVIEW — Stage 3: dependencies and reading the past

Reviewer: mashaodong666/reviewer. Date: 2026-12-14 (UTC).
Reviewed revision: `3ba24f30530d343cc228b000dd179411f93a0a62`
(D:\dark-factory\run-official, branch main) — re-check of the S3-03 fix.
First-round revision `d584e0129883327e399eef90fdcad56764733f3b` was BLOCKED on
S3-03; the first-round review is preserved below the re-check section.

## Verdict: APPROVED (re-check of 3ba24f30)

All of S3-01…S3-11 and the standing S1-01…S1-16 / S2-01…S2-13 verified on the
Reviewer's own re-run evidence against the fixed revision. The S3-03 defect is
resolved: `_release_requires` now resolves the running version's release by
version key (same version, not same text), with a cache cleared on every state
change. The Planner may open `stage-4.md` and plan Stage 4, carrying `stage-3\`
forward unchanged.

### Re-check evidence (exact commands and results)

- **Scope.** `git show --stat 3ba24f30`: only `stage-3/service.py` (+24/−6) and
  `HANDOFF.md` (+15/−1). `git diff d584e01 3ba24f3 -- stage-1 stage-2` empty;
  stage-1 unchanged from `7cdf13a`, stage-2 from `1f225e8`. No other stage-3
  file changed; no .git/symlinks/submodules; mandates/README/FACTORY untouched.
  The diff was read in full: version-key lookup over the package's releases,
  `VersionError` → `[]` (defensive), cache keyed (ecosystem, package, text)
  cleared in `_bump_version` (every accepted change and import). Releases are
  immutable once created, so the cache is sound.
- **Re-handoff.** All 6 parts of the fix re-handoff received; `verify_paste.py`
  re-run: stage-3/2/1 spec pastes verbatim-identical to the authoritative
  files; criteria match PLAN.md (same two benign PLAN.md paraphrases as round
  1).
- **Build/start.** `docker build -t reviewer-s3 ...\stage-3` exit 0; fresh
  container `--cpus 2 --memory 3g -e PORT=8080 -p 127.0.0.1:18197:8080` →
  `/health` 200 at **317 ms**; `--network none` container: health 12 ms from
  inside, outbound probe `gaierror` (blocked).
- **The defect is fixed.** `repro_s3_via.py` → `case1 PASS` (`via(libz)=["api"]`),
  `case2 PASS` (`via(libz)=["top"]`), exit 0. `s3_fix_variants.py` →
  `checks=9 failures=0`: crane aliases `1.2-0` and `1.02` for release `1.2`;
  wren chain alt-text at `as_of 0` before and after a day-2 exact-text rescan
  (past keeps its via), current read; cache invalidation after a new release
  and after export/reset/import.
- **Stage-3 functional suite.** `s3_checks.py` → `checks=189 failures=0
  slow=[]`, `ALL S3 FUNCTIONAL CHECKS PASSED` (was 3 failures at d584e01).
- **Independent model.** `policy_s3.py 100` → `seeds=100 checks=2698
  failures=0 nonempty_plans=19 slow=[]` — exposures+via and summary at every
  accepted day, deployment as_of, plans equal to the independent S3-09 walk,
  exhaustive rule-4 oracle on every service plan.
- **Stage-1/2 regression.** `s1_regression.py` 282/0; `s1_edge.py` PASSED;
  `s1_concurrency.py` PASSED (max 0.077 s); `s1_restart.py` PASSED;
  `s2_checks.py` 448/0; `policy_s2.py` 100 seeds / 400 checks / 0 failures /
  42 non-empty plans (run as 4×25 batches: the Windows client exhausts
  ephemeral ports under ~6,000 same-destination connections in one run — a
  host TCP TIME_WAIT limit, not a service issue; batches identical in
  coverage); `concurrency_s2.py` 24/0; `stage1_import_s2.py` 40/0.
- **Volume.** `volume_s2.py` 16/0 (import 0.776 s, export 0.532 s, plan
  0.504 s); `s3_volume.py` 150 checks, all 54,000 `as_of=90` rows match the
  analytic recomputation, summary as_of at 9 days, deployment as_of, chain
  plan 1000 upgrades / 10 shared groups in 0.052 s, 9-slot plan empty. The
  single check failure is the **unchanged inherited tail-latency note**: 50
  distinct full-volume as_of summaries max 2.75 s (single call 0.093 s); see
  deferred note 1 — architectural, present in the approved stage-1/2 read
  path, not a stage-3 regression.
- **Concurrency / hard kills.** `s3_concurrency.py` 13/0 (max 0.320 s);
  `s3_restart.py` 39/0 (both hard-kill shapes; requires/via/floors/replays
  survive); `restart_s2.py` 25/0.
- **Dashboard.** `dash_setup.py` + `df-harness-runner` Playwright/Chromium →
  `checks=200 failures=0`, `DASHBOARD BROWSER TEST PASSED`.
- **Shipped sample checks (one evidence source).** stage_3 **6 passed**,
  stage_1 on the stage-3 service **8 passed**, stage_2 **12 passed**; counts
  files `stage-3-fix.counts.json`, `stage-1-on-3-fix.counts.json`,
  `stage-2-on-3-fix.counts.json`: 0 failed/errors, 0 leaks, 0 fabrications.

### Per-criterion status on 3ba24f30

S3-01 PASS, S3-02 PASS, **S3-03 PASS (fixed and re-verified)**, S3-04 PASS,
S3-05 PASS (via caveat resolved), S3-06 PASS, S3-07 PASS, S3-08 PASS,
S3-09 PASS, S3-10 PASS, S3-11 PASS. Round-1 evidence for each criterion below
remains valid except where the fix changes behavior (via under alternate-text
scans, now correct). Quality target: policy loss equals the baseline (exact
policy match on 100 seeds + volume chain).

Deferred notes 1–5 from round 1 carry forward unchanged (tail latency, day
cap, import trust boundary, harness/host gaps, accepted interpretations).

---

# First-round review (d584e01) — BLOCKED on S3-03, superseded by the re-check above

One defect, reproduced independently of the Builder's evidence: when a scan
reports a **different text of the same version** (explicitly allowed by S2-02 /
stage-2 §Versions), the service loses that release's requirement edges, so
top-level status and `via` are wrong in `GET /exposures` (current and `as_of`).
Everything else — S3-01, S3-02 (plan semantics), S3-04…S3-11 and the standing
S1-01…S1-16 / S2-01…S2-13 — passed on my own re-run evidence. Details and the
minimal repro below. The BLOCKED path is Reviewer → Planner → Builder; the fix
is confined to the release lookup used by `_via_for`.

## Method

The Reviewer read every source file (`app.py` 241 lines, `service.py` 2644,
`versions.py` 234, `dashboard.html` 209, `Dockerfile`, `RUN.md`), rebuilt the
image, started fresh containers, and wrote its own check scripts from the specs
— including an independent requirement-aware model of rule 2, `via`, `as_of`
reads and the S3-09 starting policy with an **exhaustive** minimal-set search
and rule-4 oracle (`policy_s3.py`), none derived from the service code. The
kickoff test folder was never read; the shipped sample checks were run once as
one additional evidence source. Scripts, logs and outputs:
`C:\Temp\opencode\review-s3\`.

The stage-1/2 suites were carried forward from the approved Stage 2 review
(`C:\Temp\opencode\review-s2\`) with mechanical adaptations only: port/container
names, the `exposure-stage-3` format marker, and a response normalizer that
**asserts** the new mandatory fields (`release.requires`, `exposure.via`) are
present and then strips them so the stage-1/2 shape assertions still apply
(`patch_suites.py`). The stage-1 import suite uses the lenient variant so
replayed stage-1 responses are checked exactly as they were (no `requires`
added).

## Handoff and scope verification

- All 6 handoff parts received. `verify_paste.py`: the pasted stage-3, stage-2
  and stage-1 (§1–§7, §8–§14) specs match
  `D:\dark-factory\kickoff\challenges\exposure\spec\stage-{1,2,3}.md`
  **verbatim**; all S1/S2/S3 criterion texts match PLAN.md (two benign
  paraphrases in PLAN.md itself: S1-01 "starts to a first healthy response",
  S2-11 abbreviated testid list — the handoff is the more explicit one).
- `git show --stat d584e01`: touches only `stage-3/` (6 files), `HANDOFF.md`
  and the Planner's `PLAN.md` update. `git diff 1f225e8 d584e01 -- stage-1
  stage-2` and `git diff 7cdf13a d584e01 -- stage-1` are **empty** (both frozen
  folders unchanged). No `.git` inside any stage folder, no submodules, no
  symlinks (all stage-3 entries mode 100644). `mandates/`, root `README.md`,
  `FACTORY.md` untouched (untracked owner files, not in the commit).
- `versions.py` and `dashboard.html` byte-identical to stage-2 (`fc /b` no
  differences).

## Evidence runs (exact commands and results)

1. **Build** — `docker build -t reviewer-s3 D:\dark-factory\run-official\stage-3`
   → exit `0` (`python:3.12-slim`, stdlib only).
2. **Start + health** — `docker run -d --name reviewer-s3 --cpus 2 --memory 3g
   -e PORT=8080 -p 127.0.0.1:18197:8080 reviewer-s3` → first `GET /health` 200
   `{"status":"ok"}` at **362 ms**; `docker inspect` `NanoCpus=2000000000`,
   `Memory=3221225472` (2 vCPU / 3 GiB).
3. **No outbound network** — `docker run -d --name reviewer-s3-nonet --network
   none -e PORT=8080 reviewer-s3`; `docker exec` urllib → `/health` 200 at
   13 ms from inside; outbound probe `socket.create_connection(('pypi.org',443))`
   → `gaierror` (blocked). Source has no outbound call path; dashboard fetches
   only same-origin (browser test below).
4. **Stage-1 regression in stage-3** — `s1_regression.py` → `checks=282
   failures=0 slow=[]`; `s1_edge.py` → `EDGE CHECKS PASSED`;
   `s1_concurrency.py` → `CONCURRENCY CHECKS PASSED` (max 70 ms);
   `s1_restart.py` → `RESTART CHECKS PASSED`; `s1_volume.py` → `VOLUME CHECKS
   PASSED` (max request 0.661 s). All exit `0`.
5. **Stage-2 functional suite** — `s2_checks.py` → `checks=448 failures=0
   slow=[]`, `ALL S2 FUNCTIONAL CHECKS PASSED`.
6. **Stage-2 policy (no requirements fast path)** — `policy_s2.py 100` →
   `seeds=100 checks=400 failures=0 nonempty_plans=42 slow=[]`.
7. **Stage-2 concurrency / restart / import** — `concurrency_s2.py` →
   `checks=24 failures=0`; `restart_s2.py` → `checks=25 failures=0` (both
   hard-kill shapes, recovery 507/260 ms); `stage1_import_s2.py` (real frozen
   stage-1 container on 18094) → `checks=40 failures=0`, import 0.004 s.
8. **Stage-3 functional suite** — `s3_checks.py` → `checks=189 failures=3`.
   The 3 failures are one defect (S3-03, below). All other checks pass:
   requires validation matrix (shapes, 10-cap, duplicates, self, invalid
   names, ecosystem-specific range bounds, equal/reversed bounds, 64/65-char
   bounds, unreleased required package, `[]` always present, replay keeps
   first requires); via semantics (chains, diamonds, cycles, absent required
   package, cross-ecosystem isolation, package order, existence-not-holding,
   via changes with scans); the spec's plan example at 3 and 2 slots; rule-3
   of/on requirements, joint sets, shared slots across deployments,
   yank/freeze with requirements, upgrade names release text; the full as_of
   timeline (open/close/re-hold, exploited/overdue boundaries, criticality at
   the day, no future leak, validation incl. order after limit/after, filters,
   pagination, team scoping, reads change nothing); stage-2 import from a real
   stage-2 container (requires `[]`, ecosystems kept, quarter continues, exact
   replays, floor blocks earlier as_of), stage-1 import + floor, stage-3
   round trip (export identical, via/floor restored, already_planned),
   tampered documents 422 and change nothing.
9. **Independent stage-3 model comparison** — `policy_s3.py 30` + `policy_s3.py
   70 30` → **100 seeds, 2698 checks, 0 failures, 19 non-empty plans**. Each
   seed builds a randomized mixed-ecosystem fleet with requirements through
   the API; the Reviewer's own model matches `GET /exposures` field-for-field
   (including `via`) at **every accepted day** via `as_of` and currently,
   `GET /summary` at every day (criticality at the day), `GET
   /deployments/{id}?as_of`, and `POST /plans` upgrade-for-upgrade in order
   against an independent S3-09 walk with exhaustive minimal-set search. Every
   service plan additionally passes: upgrade validity (released, newer,
   not yanked, windows, not frozen, ≤1 per deployment+package, release text),
   rule 3 on the whole set, slot count, and an **exhaustive rule-4 oracle**
   (enumerates every addable set per deployment). Scans in this suite write
   the release text verbatim, isolating policy/as_of correctness from the
   S3-03 defect.
10. **Stage-3 concurrency** — `s3_concurrency.py` → `checks=13 failures=0
    max_request_s=0.311`: 50 same-key requirement-plan race (identical
    response, single record, 18 upgrades), 50 different-key same-day race (one
    201, 49 already_planned), 50 readers on frozen `as_of=0` while 10 writers
    advance the present (every past read identical, no 5xx), 50 concurrent
    scans (latest wins, rule 2 + via hold), 50 same-key release-with-requires
    race (single record).
11. **Stage-3 hard kills** — `s3_restart.py` → `checks=39 failures=0`;
    `docker restart --signal KILL` (recovery 506 ms) and `docker kill` +
    `docker start` (233 ms): summary/exposures/deployment at current and
    as_of, via, export, history floor (imported stage-2 doc), exact plan/scan
    replays, and fresh requirement-constrained plans all survive both shapes.
12. **Volume** — `volume_s2.py` → `checks=16 failures=0` (20 teams / 300
    deployments / 100 packages / 3,000 releases / 600 advisories / 30 packages
    per deployment / day 179; 54,000 exposures; plan day 7 slots 1000 equal to
    the independent policy; export 0.431 s / 13.96 MB, import 0.799 s, export
    identical after import, plan replayed). Then `s3_volume.py` →
    `checks=150 failures=1` (the one failure is the tail-latency note below):
    **all 54,000 `as_of=90` exposure rows** match an analytic recomputation
    field-for-field in order (108 pages, 4.31 s, every page <1 s); summary
    as_of at 9 days matches recomputation (single call 0.059 s); deployment
    as_of incl. pre-scan null and criticality-at-day; 50 concurrent as_of
    summaries consistent. Part B: 100 deployments × 10-package wren requirement
    chain → plan at 10 slots returns **1000 upgrades in 10 shared groups in
    0.037–0.056 s**; at 9 slots empty; via is the chain top; carry-out closes
    the exposure; as_of before carry-out still shows it.
13. **Dashboard in a real browser** — `dash_setup.py` (63-exposure fleet) +
    `docker run --network review-net ... df-harness-runner python
    /work/dash_browser_test.py` (Playwright/Chromium) → `checks=200 failures=0`,
    `DASHBOARD BROWSER TEST PASSED` (every testid, hidden-before-open,
    wrong-token error with no fleet, summary integers, first-50 rows/order/
    fields, exploited > overdue > open, filters, refresh keeps token+filter
    and re-reads live state, all requests same-origin).
14. **Shipped sample checks (one evidence source)** — in `df-harness-runner`
    on `review-net`, `PYTHONPATH=/kickoff`, cwd `/kickoff`,
    `pytest challenges/exposure/test/stage_3 --rootdir challenges/exposure/test
    -p harness.plugin --base-url http://reviewer-s3:8080 --implementation-stage 3`
    → **6 passed**; `stage_1` against the stage-3 service → **8 passed**;
    `stage_2` → **12 passed**. Counts: 0 failed/errors/skipped, **0 leaks,
    0 fabrications** (`stage-3.counts.json`, `stage-1-on-3.counts.json`,
    `stage-2-on-3.counts.json`).

## The blocking defect (S3-03)

**Criterion.** S3-03: every exposure gains `via` — the top-level packages from
which the exposure's package can be reached by following requirements between
packages the deployment runs, including itself when top-level. A package is
top-level when no other package the deployment runs requires it; "requires"
is S3-02's definition: *the release of the version the deployment runs lists
it*. S2-02 (still in force): "every rule about a released version means the
same version, not the same text", and a scan may write a different text of a
released version.

**Root cause.** `stage-3/service.py:694-700` `_release_requires(ecosystem,
package, version_text)` looks the release up by **exact version text**
(`WHERE ... version=?`). `_via_for` (service.py:702-726) calls it with the text
the scan wrote. When that text differs from the release text but is the same
version, the lookup returns `[]`: the requirement edges disappear, the
required package is wrongly treated as top-level, and `via` is wrong. The plan
path is unaffected — `_compute_plan` resolves releases by version key
(`release_by_key`, service.py:1312-1335), which is why S3-04/S3-09 pass.

**Minimal repro** (`C:\Temp\opencode\review-s3\repro_s3_via.py`, run against
the committed revision; full reset/release/advisory/scan bodies in the file):

```
py C:\Temp\opencode\review-s3\repro_s3_via.py 18197
case1 via: {'Al': ['libz']}
case1 FAIL (spec: via(libz) = ['api'])
case2 via: {'Al': ['libz']}
case2 FAIL (spec: via(libz) = ['top'])
```

- Case 1: wren releases `libz 1.0.0`, `api 1.0.0` with
  `requires=[{package: libz, range: {introduced: null, fixed: null}}]`;
  advisories on libz and api; scan d0 runs `libz 1.0.0` and
  `api 1.0.0+build.7` (same version as `1.0.0`, build metadata ignored).
  Expected: `via(libz)=["api"]`, `via(api)=["api"]` (api is top-level).
  Observed: `via(libz)=["libz"]` — libz wrongly top-level, the api→libz edge
  lost. (`via(api)` happens to be right because nothing requires api.)
- Case 2: chain `top → api → libz`, api scanned at `1.0.0+build.7`.
  Expected `via(libz)=["top"]`; observed `["libz"]`.
- Same failure with heron: release `api 2.0` requires libz, scan writes
  `2.0.0.0` → `via(libz)=["libz"]` instead of `["api"]` (s3_checks.py
  "02 heron same-version via"). Crane aliases (`1.2`/`1.02`/`1.2-0`) are the
  same version class.
- The wrong `via` also appears in `as_of` reads (S3-05 "with the version and
  via they had then"), since both paths use `_via_for`.

**What would count as evidence to clear it:** resolve the release of the
version a deployment runs by version key (the same-version order), as the plan
path already does — e.g. look up `release_by_key`-style in `_via_for` — then
re-run the repro (both cases PASS), the heron/crane variants, and the as_of
via checks. No other criterion needs re-work; the fix must not touch the plan
path's semantics (verified correct) or the frozen stage-1/stage-2 folders.

## Per-criterion verdicts

- **S3-01 Release requires — PASS.** Up to 10 requirements; 11 → 422; duplicate
  package, self-requirement, invalid names, non-list shapes (incl. explicit
  JSON null), missing/extra fields, bad range shapes → 422; bounds validated
  in the release's ecosystem (wren pre-release, heron epoch/suffix, crane
  epoch/`~` bounds accepted; cross-ecosystem-style invalid bounds 422);
  introduced ≥ fixed → 422; null bounds accepted; named package need not have
  a release; record always shows `requires` (`[]` when absent); 64-char bound
  accepted, 65 → 422; duplicate release 409 keeps the first requires; replay
  returns the first record; export carries requires.
- **S3-02 Requirement semantics — PASS in the plan path; the definition is
  violated in the via/top-level path (counted under S3-03).** Rule-3 checks
  resolve the running version's release by version key and enforce "holds"
  correctly (100 randomized seeds + targeted of/on/absent-package cases).
  The via path's text-exact lookup misapplies "the release of the version the
  deployment runs" — see the blocking defect.
- **S3-03 Top-level packages and via — FAIL.** Correct for exact-text scans
  (chains, diamonds, cycles, order, no repeats, self-when-top-level, empty
  when unreachable, cross-ecosystem isolation, existence-not-holding — all
  verified), but wrong when a scan writes a different text of the same
  version (repro above). Blocking.
- **S3-04 Plans with requirements — PASS.** The spec's example: 3 slots →
  exactly {libz 1.1.0, api 2.0.0, worker 2.0.0}; 2 slots → empty. Rule 3
  enforced on the whole set carried out together: requirement OF an upgraded
  package (single blocked, joint set added), requirement ON an upgraded
  package (same), required package not run → never allowed. Shared slots
  across deployments (6 upgrades / 2 slots). Yanked/frozen still excluded.
  Upgrade names the release text. Plan changes nothing run; carry-out closes
  the exposure. 100 randomized seeds match the independent model; every
  service plan passes the exhaustive rule-4 oracle.
- **S3-05 Reading exposures as of a day — PASS (mechanism), with the S3-03
  caveat on via values.** Integer 0..highest; non-integers, negatives,
  above-highest, `+1`, whitespace, hex, huge values → 422; checked after limit
  and after (message-level order verified both query orders); open-at-end-of-
  day semantics (closed_day > D), version and via at D, exploited_day ≤ D,
  overdue D > fix_by (boundary at fix_by verified); no future leak (scans,
  changes, exploits, publications); deployment_id/ecosystem/limit/after/team
  scoping all apply; reads change nothing; 100 seeds × every day and all
  54,000 volume rows match the independent recomputation. Via values inherit
  the S3-03 defect under alternate-text scans.
- **S3-06 Reading the summary as of a day — PASS.** day = as_of; counts and
  risk from the as_of exposures with criticality at D (change-day boundaries
  verified); exploited/overdue multipliers at D; volume recomputation matches
  at 9 days; single call 0.059 s at 54,000 exposures.
- **S3-07 Reading a deployment as of a day — PASS.** Criticality/windows at D
  (initial values before the first change), latest scan ≤ D with its day as
  last_scan_day, null before the first scan; unknown/other-team id 404 before
  as_of validation; volume checks incl. pre-scan days.
- **S3-08 Stage-2 import — PASS.** Real stage-2 export imports 204; releases
  require nothing; ecosystems kept; quarter continues; completed stage-2
  responses (plan, yank) replay exactly with no requires added; as_of below
  the document's highest day → 422 on all three endpoints, at it → current
  state. Stage-1 import likewise (floor = imported highest day — the Builder's
  recorded interpretation, accepted: older exports carry no initial values,
  so earlier days are not reconstructible). Stage-3 own export/import
  round-trips requires, via, initial values and the floor (export identical,
  floor survives a second round trip); tampered documents 422 and change
  nothing.
- **S3-09 Starting policy — PASS.** 100 randomized seeds match the
  independent walk exactly (single-upgrade walks with re-walk, then the first
  exposure closable by a rule-3-allowed set, minimal set added, repeat);
  exhaustive minimal-set search agrees with the service's bounded search on
  every seed; the 1000-upgrade chain at scale returns the unique minimal set
  per deployment in <0.1 s.
- **S3-10 Stage-1/2 regression — PASS.** All stage-1 suites (282 + edge +
  concurrency + restart + volume) and stage-2 suites (448 + 100-seed policy +
  volume + concurrency + restart + stage-1 import + 200-check dashboard) pass
  in stage-3\; `stage-1\` and `stage-2\` unchanged from their approved
  revisions (empty git diffs).
- **S3-11 Concurrency, idempotency, state transfer — PASS.** 50 in-flight:
  same-key plan/release races return the identical first response with a
  single effect; different-key plan races give one winner; as_of reads of a
  frozen past stay identical while writers advance the present; latest scan
  wins; no 5xx; nothing over 1 s in these suites (max 0.311 s). Idempotency
  and all state (requires, via, floor, replays) survive both hard-kill shapes.
  Export/import round-trips all stage-3 state; stage-1 and stage-2 exports
  import correctly. See the tail-latency note for the one beyond-budget
  observation, which is inherited from the approved architecture.

**Quality target (not blocking).** The service implements the stage-3 starting
policy exactly (100 seeds + volume chain match the independent walk), so its
loss equals the baseline the spec describes — at or below it, as targeted.

## Deferred notes (not blocking)

1. **Tail latency under 50 distinct full-volume heavy reads.** At the §2
   volume, 50 *distinct* concurrent `GET /summary?as_of=D` calls show max
   2.81 s (33/50 over 1 s); 50 distinct `as_of` exposure pages max 1.53 s;
   50 distinct **current** (stage-1/2-style) exposure pages max 1.60 s
   (`tail_compare.py`). Single-request latencies are well under budget
   (as_of summary 0.059 s, pages ~0.04 s) and all reads stay consistent. The
   >1 s tail is queueing under the single global lock — an architectural
   property **inherited from the approved stage-1/2 service** (the stage-1/2
   read path shows it too), not a stage-3 regression; the realistic mixes
   (dashboard summary+page, retries, mixed writes) pass under 1 s. Recorded
   for the Planner: if the run wants headroom here, caching/as_of-summary
   aggregation or read parallelism would be the lever, in a later stage.
2. **Day cap 10^15** (carried from Stage 1): beyond the 180-day volume.
3. **Import trust boundary** (carried from Stage 1): format marker +
   recomputable SHA-256 + full structural validation; `/_test/*` is
   unauthenticated by spec. Tampered/foreign documents rejected (tested).
4. **Harness environment gaps on this Windows host** (carried from Stage 2):
   the shipped samples run in `df-harness-runner` (Chromium present); the
   host venv lacks the Playwright binary. Stage-3 samples need
   `--rootdir challenges/exposure/test` and cwd `/kickoff` so the shared
   `fixtures` module resolves (the harness CLI sets both).
5. **Builder interpretations accepted:** via/top-level use requirement
   existence, not range holding (matches the spec's separate definitions;
   verified); history floor applied to stage-1 imports as well as stage-2
   (S3-08 states it for stage-2; older exports lack initial values, so the
   same floor is the only reconstructible choice).

## Conclusion (first round — superseded by the APPROVED re-check above)

**BLOCKED on S3-03.** The via/top-level computation loses requirement edges
when a scan writes a different text of the same version (S2-02 same-version
rule); repro and root cause above. Every other blocking criterion, including
the full S1/S2 regression, passed on the Reviewer's own re-run evidence, and
the shipped sample checks pass 6/6 (stage 3), 8/8 (stage 1) and 12/12 (stage 2)
on the stage-3 service. The Planner should re-issue Stage 3 naming S3-03; the
Builder fixes only that (release lookup by version key in the via path) and
hands back for re-check.