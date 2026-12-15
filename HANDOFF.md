# HANDOFF — Stage 4: revisions, late scans and accepted risk

Stage owner: Builder. Reviewer verdict belongs to the Reviewer; this file records what was run and what was observed. The commit hash for this revision is in the room handoff message.

Revision history: the original Stage 4 handoff was `381262f`. The Reviewer blocked it on S4-04/S4-05 and S4-12/S1-01; the fix section below records the two changes and their evidence. Since `381262f`, only `stage-4/service.py` and this file changed; the API and all other behavior are unchanged, and stage-1/, stage-2/ and stage-3/ remain frozen.

## Files changed

- `stage-4/app.py` — stage-3's HTTP layer; adds `POST /advisories/{id}/amendments`, `POST /advisories/{id}/withdrawal`, `POST /acceptances`, and passes `known` through on `GET /exposures` and `GET /summary`.
- `stage-4/service.py` — stage-3's service extended with advisory amendments and withdrawals, exploit flags with `since`, exposures replayed by moment, late scans, `known` reads, accepted risk, failed upgrades and stage-4 export/import with stage-1/2/3 compatibility.
- `stage-4/versions.py` — unchanged from stage 3: `0b63dc45…f1b6`.
- `stage-4/dashboard.html` — unchanged from stage 3: `aed52c1f…e2af`.
- `stage-4/Dockerfile` — unchanged from stage 3: `fe4f1429…d20c`.
- `stage-4/RUN.md` — updated for the stage-4 routes, `as_of` and `known`: `750a1a83…6f44`.
- `HANDOFF.md` — this file.
- `PLAN.md` — the Planner's Stage 4 plan, committed with this revision.
- `stage-1/`, `stage-2/`, `stage-3/` — unchanged and still frozen:
  stage-1 `app.py e3ebc8df…f1d5`, `service.py 15b1d9d2…8d3e`;
  stage-2 `app.py de135a83…45b2`, `service.py d3fafcc2…bd93`;
  stage-3 `app.py 8d2ebfbd…e726f`, `service.py acf3e41d…6c75`.
  `git diff --stat HEAD -- stage-1 stage-2 stage-3` prints nothing.

## Design

- **Accepted-request log.** Every successful state-changing request inserts a row into `request_log(seq INTEGER PRIMARY KEY AUTOINCREMENT, day, kind)`. Every history row that takes part in a moment carries `accepted_seq`: deployment changes, scans, advisory publication, amendments, withdrawals, exploit flags and acceptances. Moments are ordered by `(day, accepted_seq)`; ties on `day` use the order the service accepted the requests. Refused requests roll the log row back, so they change nothing. Replays do not insert a row.
- **Advisory history.** `advisories` keeps `published_ranges` and `published_severity` unchanged forever, plus current `ranges`/`severity`, `amended_day` and `withdrawn_day`. `advisory_amendments` stores each amendment's `ranges` and/or `severity`; a null field means that amendment did not change it. At a moment, ranges are the latest amendment with ranges up to that moment (or published), and severity is the latest amendment with severity up to that moment (or published), resolved independently. `advisory_withdrawals` stores withdrawals. A withdrawal sets `withdrawn_day` and closes every current exposure of the advisory.
- **Exploit flags.** `exploit_flags` stores `(advisory_id, day, exploited_day, accepted_seq)`; `since` becomes `exploited_day`, otherwise the flag's `day`. `advisories.exploited_day` stays the latest value for the current record.
- **Moment replay.** For one deployment/advisory pair, `_merge_pair_events` merges that deployment's scans with the advisory's publication, amendments of either field, and withdrawal, ordered by `(day, seq)`, and tracks the run version, coverage and the held state. A transition into held sets `opened_day` to that event's day; a transition out sets `closed_day`. The current open exposures table is maintained incrementally for normal events and recomputed by replay for a scan whose day is below the highest accepted day, so the stored current rows always agree with `as_of=highest`.
- **Late scans.** A scan is accepted when `day >= scan_floor` and `day >= highest_accepted_day - 14`; otherwise `409 stale_time`. The staleness comparison uses the highest accepted day across all requests, not the highest scan day. A scan that is the deployment's latest by `(day, seq)` becomes its `runs`; an older one is history only. `last_scan_day` is the highest day among the deployment's scans, not necessarily the latest accepted scan.
- **Reads.** Current `GET /exposures` and `GET /summary` read the open rows and the advisory's current severity/exploited day at the highest accepted day. `as_of=D` (without `known`) replays each pair through day D with today's knowledge, including late scans. `known=K` with `as_of=D` computes the cut `seq` just before the first accepted request whose `day > K`; every history table then only uses rows with `accepted_seq <= cut` (legacy rows with seq 0 are always included). `fix_by` is computed at read time as `opened_day` plus the §9 days for the advisory severity at the read moment.
- **Acceptances.** `acceptances` stores `(deployment_id, advisory_id, from_day=request day, until_day, day, accepted_seq)`. An exposure is accepted on the read day when an acceptance has `from <= day <= until`; `accepted_until` is the highest such `until` or null. An accepted exposure is not overdue and its weight is 0. The plan policy leaves off the list every open exposure accepted on the plan's day, and the solver never treats those exposures as closure targets.
- **Plans and failed upgrades.** A plan is stored only; it never changes `runs`. A deployment runs what its scans report, so a failed upgrade keeps the old version and its exposures until a later scan reports the new one.
- **Export/import.** Export format is `exposure-stage-4`: all stage-3 state plus `request_log`, `advisory_amendments`, `advisory_withdrawals`, `exploit_flags`, `acceptances`, the `accepted_seq` columns, `published_ranges`/`published_severity` and the `known_floor`/`scan_floor`. Import validates the document and its checksum, restores explicit sequences and floors, and continues new sequences above the imported maximum. Stage-3, stage-2 and stage-1 documents are converted: published values from current values, no amendments/withdrawals/acceptances, `known_floor = scan_floor = imported highest day`, and one legacy exploit flag (accepted seq 0, day = `exploited_day`) for every imported advisory with `exploited_day` set. Completed idempotency responses replay exactly as stored.

## Interpretations recorded

- An amendment that carries only one of `ranges`/`severity` changes only that field; a later severity-only amendment does not discard earlier ranges.
- Scan staleness is bounded by the highest **accepted day of any request**, not by the highest scan day; a scan exactly 14 days behind is allowed.
- `opened_day` is the day of the transition into held. A pair that closes and reopens gets the reopening day as its current `opened_day`.
- A late-forward scan whose day is below the highest accepted day makes the deployment's current runs follow that scan; current exposures are recomputed by replay, so an exposure that only became covered at a later amendment gets the later `opened_day` (not the scan day).
- `known` includes token changes, because every accepted state-changing request carries a `day` and the spec's cut is defined over accepted requests; legacy rows are always visible.
- `POST /acceptances` follows §4's order: the team/ops permission, then body, then repeated key, then `stale_time`, then state. An unknown or another team's deployment is `404`; an advisory with no open exposure is `409 not_exposed`.
- A stage-1/2/3 import synthesizes the exploit flag from `exploited_day` because those documents do not record the flag request's own `day`; only `exploited_day` is observable in reads.

## Commands and real output

### Compile and build

```
cd D:\dark-factory\run-official\stage-4
py -m py_compile app.py service.py versions.py       → exit 0, COMPILE_OK
docker build -t exp-s4-test .                        → exit 0, image fd147cb6… size 177,538,945 B
docker run -d --name exp-s4 -e PORT=8080 -p 18094:8080 -v exp-s4-data:/app/data exp-s4-test
curl -s http://127.0.0.1:18094/health                → 200 {"status":"ok"}
```

`RUN.md` was updated for `exposure-stage-4`; the container is the stage-4 image, not a stage-3 leftover.

### Local suites (Python 3.12, fresh data directory per run, free port)

```
py C:\Temp\exp-s1-checks\s4smoke.py    → 126 ok, STAGE4 SMOKE PASSED, exit 0
py C:\Temp\exp-s1-checks\s4edge.py     →  62 ok, STAGE4 EDGE PASSED, exit 0
py C:\Temp\exp-s1-checks\s4import.py   →  27 ok, STAGE4 IMPORT/REFUSAL PASSED, exit 0
py C:\Temp\exp-s1-checks\s4legacyexp.py→      LEGACY EXPLOIT PASSED, exit 0
py C:\Temp\exp-s1-checks\s2smoke.py    →  75 ok, STAGE2 SMOKE PASSED, exit 0
py C:\Temp\exp-s1-checks\s3smoke.py    →  87 ok, STAGE3 SMOKE PASSED, exit 0
```

`s4smoke` covers amendments (ranges, severity, both, replay, 409 withdrawn, 422 validation), withdrawals, late exploit flags (`since`, `before_publication`, `already_exploited`, range/type 422), moment exposures (publication after scan, late scan before publication, reopen, close, as_of per day), late scans (late, too stale, boundary, late-forward), `known` (including a late scan accepted after a higher-day request), acceptances (201, replay, accepted_until, weight 0, expired, plan exclusion, cross-team 404, unknown advisory 409, until/day 422), stage-3 import floors, and a v4 export/import round-trip with an equal checksum.

`s4edge` adds same-day scan order (later accepted wins, current and `as_of`), the 14-day boundary against the highest accepted day, `last_scan_day` on late/late-forward scans, publication-vs-scan opened days, `since` 0/negative/bool, missing acceptance fields and the failed-upgrade flow (plan does not change runs; a scan of the old version keeps the exposure; a scan of the new version closes it).

`s4import` covers the stage-3 import floor boundary (scan day = highest allowed, lower refused; `known` = highest allowed, lower 422), v4 import preserving explicit sequences and continuing above the maximum, imported idempotency keys replaying without a second write, a refused acceptance being replayed as the same 409, key reuse 409, and missing `Idempotency-Key` 422 on all four new POST routes.

### Container functional test (same 126-check suite)

```
BASE_URL=http://127.0.0.1:18094 py C:\Temp\exp-s1-checks\s4smoke.py
→ 126 ok, STAGE4 SMOKE PASSED, exit 0
```

### Hard kill and volume

```
before: {"amended_day":1,"checksum":"e4ed876854d27eac9fbf5cb83fd258627dc3cfc10352190594f41b6cbb03f7a6","exploited_day":2,"open":1,"risk":0,"withdrawn_day":null}
docker restart --signal KILL exp-s4
after:  same JSON, checksum equal
→ HARDKILL_FINAL_IDENTICAL True

docker rm -f exp-s4; docker run … same -v exp-s4-data:/app/data …
→ VOLUME_FINAL_IDENTICAL True (same checksum)
```

### Concurrency, 50 in flight (S4-12)

50 requests started together behind one barrier against the container: 15 amendment POSTs, 15 acceptance POSTs, 10 late scan POSTs at day 0 and 10 `known` reads.

```
15 amendments 200; 15 acceptances 201; 10 scans 200; 10 known reads 200
one current exposure; accepted_until 39; view equals current; summary risk 0, overdue 0
15 amendments, 15 acceptances, 11 scans stored; request_log 43 rows with unique seqs
S4 CONCURRENCY50 PASSED
```

### Browser dashboard (stage-2 dashboard re-run on stage-4)

Chromium through the runner image against the container: every testid, hidden-before-open, wrong-token error with no fleet, summary integers, first-50 rows and fields, exploited/overdue/open states, ecosystem filter, refresh keeping token and filter, and all requests same-origin.

```
100 ok, DASHBOARD BROWSER TEST PASSED, exit 0
```

### No network and isolated network

`docker run --network none` stage-4 container, exercised entirely through `docker exec`:

```
health 200 {'status':'ok'}; reset 204; release 201; advisory 201; scan 200;
amendment 200; acceptance 201; exposures 200 (fix_by 7, accepted_until 5)
```

### Data volume and view performance (stage-4 code, container)

300 deployments × 30 packages, 600 advisories, 54,000 open exposures, then a day-1 plan (highest day becomes 1) and `as_of=0` views:

```
3000 releases                       ok=True 3.99s
600 advisories                      ok=True 1.08s
300 scans x30 packages              ok=True 1.34s
summary volume                       status=200 0.062s   open_exposures=54000
plan day1 slots1000                  status=201 0.214s   upgrades=1000
exposures limit500                   status=200 0.018s   page=500 has_more=True
50 concurrent summary                ok=True 0.10s
summary as_of0                       status=200 1.897s   open_exposures=54000
summary as_of0 known1                status=200 1.924s   open_exposures=54000
exposures as_of0 limit500            status=200 0.105s   page=500 has_more=True
export volume                        status=200 0.418s   export_bytes=12737582
import volume                        status=204 0.711s
VOLUME PASSED
```

### Legacy exploit-flag fix found during self-review

After a stage-3 import, an `as_of` read below the highest day showed an imported advisory as not exploited, because the legacy conversion created no `exploit_flags` row. `_as_stage4_legacy` now appends one flag per imported advisory with `exploited_day` set (`accepted_seq` 0, `day = exploited_day`). Verified with `s4legacyexp.py`: stage-3 import `as_of=7&known=7` → `A1 exploited True`, `as_of=4` → `False`; stage-2 import `as_of=1&known=1` → `W1 exploited True`; `LEGACY EXPLOIT PASSED`, exit 0.

## S4 BLOCKED fix — S4-04/S4-05 and S4-12/S1-01

The Reviewer blocked `381262f` on exactly two defects. Both are fixed in `stage-4/service.py`; nothing else changed.

### S4-04/S4-05: current exposures after a non-latest late scan

Cause: `post_scan` only recomputed a deployment's current exposures when the incoming scan was latest-by-`(day, seq)`. A late scan below the deployment's later scan still rewrites the moment history — it closes the exposure for its day-range and the later scan reopens it — so the current `opened_day`/`fix_by` must change. Separately, `_recompute_deployment_current` refreshed only the version of an already-open row, never its `opened_day`/`fix_by`.

Fix:
- `post_scan` now calls `_recompute_deployment_current` whenever an accepted scan has `day < previous_highest`, whether or not it is latest; the incremental sync remains only for the latest scan at or above the previous highest.
- `_recompute_deployment_current` now updates `version`, `opened_day` and `fix_by` on an existing open row when the replay changes them, instead of only `version`.

Evidence, Reviewer's own minimal repro (`C:\Temp\opencode\review-s4\repro_s4_latescan.py`):

```
# before the fix, on a fresh server:
current opened_day          : [7]
as_of=10 opened_day         : [7]
as_of=10&known=10 opened_day: [10]
DEFECT: current opened_day should be 10, got [7]
DEFECT: as_of=10 must equal as_of=10&known=10
REPRO FAIL (defect present)    exit 1

# after the fix, fresh server via py C:\Temp\exp-s1-checks\run_repro4.py:
current opened_day          : [10]
as_of=10 opened_day         : [10]
as_of=10&known=10 opened_day: [10]
summary current             : {'day': 10, 'open_exposures': 1, 'overdue': 0, 'exploited_open': 0, 'risk': 100}
summary as_of=10&known=10   : {'day': 10, 'open_exposures': 1, 'overdue': 0, 'exploited_open': 0, 'risk': 100}
REPRO PASS (defect fixed)      exit 0
```

The same repro against the rebuilt container on port 18096 (my container this round; the Reviewer's 18094/18198 were not touched) printed `REPRO PASS (defect fixed)`, exit `0`.

### S4-12/S1-01: full-volume `as_of`/`known` summary over 1 s

Cause: `_summary_view` called `_pair_state_at` per candidate pair, and that re-read the pair's scans and advisory events for every pair (54,000 times at volume).

Fix: the summary now batches both inputs once and merges in memory:
- `_scan_history_at_view` loads every scan in the view once and parses each package's version key once.
- `_advisory_event_map` loads publication, amendment and withdrawal events once, parsing each ranges value once.
- `_pair_opened_day` merges a deployment's scan stream with an advisory's event stream by `(day, accepted_seq)`, producing the same `opened_day` as `_merge_pair_events` without SQL per pair.
- `_summary_view` keeps the same weighting, acceptance, criticality and `fix_by` logic.

Values are unchanged. `C:\Temp\exp-s1-checks\compare_summary.py` imported the same 78,039-byte exported state into the fixed server and into a temporary copy running the `381262f` service, then compared `GET /summary` at every `as_of` 0…14 with `known` absent, equal to `as_of`, and 14, plus the current summary: `points 46 identical True`, `SUMMARY VIEWS IDENTICAL`, exit `0`.

Timing, 54,000 open exposures, warm, measured twice per query (before the fix: 1.897 s and 1.924 s):

```
# fresh local server, py C:\Temp\exp-s1-checks\run_bench_summary.py:
summary?as_of=0 run1 status=200 0.105s open=54000 risk=2349000
summary?as_of=0 run2 status=200 0.098s open=54000 risk=2349000
summary?as_of=0&known=1 run1 status=200 0.084s open=54000 risk=2349000
summary?as_of=0&known=1 run2 status=200 0.085s open=54000 risk=2349000
BENCH PASSED, exit 0

# rebuilt container on 18096:
summary?as_of=0 run1 status=200 0.086s open=54000 risk=2349000
summary?as_of=0 run2 status=200 0.106s open=54000 risk=2349000
summary?as_of=0&known=1 run1 status=200 0.083s open=54000 risk=2349000
summary?as_of=0&known=1 run2 status=200 0.103s open=54000 risk=2349000
BENCH PASSED, exit 0
```

The full-volume suite also passes on the rebuilt container: `summary as_of0` 0.086 s, `summary as_of0 known1` 0.102 s, `VOLUME PASSED`, exit `0`.

### Regression after the fixes

Fresh servers, free ports, by the same suites used for the original handoff:

```
py C:\Temp\exp-s1-checks\s4smoke.py     → 126 ok, STAGE4 SMOKE PASSED, exit 0
py C:\Temp\exp-s1-checks\s4edge.py      →  62 ok, STAGE4 EDGE PASSED, exit 0
py C:\Temp\exp-s1-checks\s4import.py    →  27 ok, STAGE4 IMPORT/REFUSAL PASSED, exit 0
py C:\Temp\exp-s1-checks\s4legacyexp.py →      LEGACY EXPLOIT PASSED, exit 0
py C:\Temp\exp-s1-checks\s2smoke.py     →  75 ok, STAGE2 SMOKE PASSED, exit 0
py C:\Temp\exp-s1-checks\s3smoke.py     →  87 ok, STAGE3 SMOKE PASSED, exit 0
```

Rebuilt container on port 18096 (image `exp-s4-test`, volume `exp-s4-data`): stage-4 smoke 126 ok, exit 0; dashboard browser test 100 ok, exit 0; 50-in-flight mixed test `S4 CONCURRENCY50 PASSED`, exit 0; `docker restart --signal KILL` before/after state identical (`HARDKILL_IDENTICAL True`, checksum `bbf00858…`).

Only `stage-4/service.py` changed since `381262f`; `stage-1/`, `stage-2/` and `stage-3/` are untouched, and the dashboard/API behavior is unchanged.

## Not done here

- I did not read or run anything under `D:\dark-factory\kickoff\challenges\exposure\test`.
- There is no later stage spec; stage 4 is final.
- `stage-1/`, `stage-2/` and `stage-3/` were not modified; their hashes are unchanged.
- The dashboard was not changed for stage 4; it continues to work as in stage 2.

The Reviewer should judge S4-01…S4-12 and re-check S1-01…S1-16, S2-01…S2-13 and S3-01…S3-11 in `stage-4/`.