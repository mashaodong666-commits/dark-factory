# PLAN — Exposure (official run)

Job: build the Exposure backend from the official kickoff kit, stage by stage, in
`D:\dark-factory\run-official\`. Stage 1 first; each later stage is the previous stage's
folder carried forward and extended to that stage's spec. Each `stage-N\` is a complete
service with its own `Dockerfile`, `RUN.md` and source, and must build and start in a
clean container with no outbound network access at runtime. Deadline: 2026-12-22 01:00
Beijing time; correctness first, then speed.

Authoritative sources, read in this order (only when their stage starts):

1. `D:\dark-factory\kickoff\docs\participant-guide.md` — rules, gates, rubric, submission layout.
2. `D:\dark-factory\kickoff\challenges\exposure\spec\stage-N.md` — the service spec for the
   current stage. Do not open stage N+1 until stage N's folder is final and approved.
3. `D:\dark-factory\kickoff\challenges\exposure\vocabulary.json` — for the submitter's
   `harness check`; its terms must never appear in `mandates/`.

## Hard rules for the whole run

- Build to the spec, never to the tests. Nobody reads or copies
  `D:\dark-factory\kickoff\challenges\exposure\test`. The Reviewer may RUN the shipped
  sample checks as one evidence source only.
- All code is produced in this room's collaboration: Planner → Builder → Reviewer →
  Planner; one explicit handle mention per handoff; no stage is done until the Reviewer
  approves it with evidence.
- `mandates/` is never edited and stays generic (track-neutral).
- No seat opens a later stage's spec until the previous stage's folder is final and
  approved; no stage folder changes once the next spec is opened.
- The band writes only `stage-N\`, `PLAN.md` (Planner), `HANDOFF.md` (Builder) and
  `REVIEW.md` (Reviewer). Root `README.md`, `FACTORY.md`, `mandates/`, `room.json` and
  `usage.json` belong to the owner and are not edited here.

## Handoff content (per the participant guide)

- Planner → Builder: one or more numbered room messages, an explicit
  `@mashaodong666/builder` mention, and the COMPLETE task and the COMPLETE current-stage
  spec pasted in — never a link or a room-id pointer. Long handoffs are split into
  numbered parts; every part carries the Builder mention.
- Builder → Reviewer: an explicit `@mashaodong666/reviewer` mention; the COMPLETE
  requirements (the task + stage spec) pasted; the committed revision and the exact
  evidence (commands, real output, exit codes) in `HANDOFF.md`.
- Reviewer → Planner: an explicit `@mashaodong666/planner` mention; `REVIEW.md` with a
  verdict per numbered criterion. `APPROVED` only on re-run evidence. `BLOCKED` names
  the failing criterion and what was observed.
- BLOCKED path: Reviewer → Planner → Builder. The Planner re-issues the stage naming the
  failing criterion; the Builder fixes only that; the Reviewer re-checks. A second
  BLOCKED on the same stage triggers a re-plan (smaller stages or a different approach)
  before re-issuing. The Builder never pushes ahead on its own.

## Stage sequence

Later specs are not opened until their stage starts.

- Stage 1 — Exposure core. APPROVED by the Reviewer (revision
  `7cdf13ae207696c4878e6e12a5519751073afa92`); `stage-1\` is frozen from now on.
- Stage 2 — Ecosystems, shared-slot plans, yanks, freezes, stage-1 import and the
  dashboard. APPROVED by the Reviewer (revision
  `1f225e84316a70cfef3ddad2bf6bf75f919daea0`); `stage-2\` is frozen from now on.
- Stage 3 — Dependencies (`requires`), top-level packages and `via`, requirement-constrained
  plans, and reading the past with `as_of`. APPROVED by the Reviewer after one BLOCKED round
  on S3-03 (revision `3ba24f30530d343cc228b000dd179411f93a0a62`); `stage-3\` is frozen from
  now on.
- Stage 4 — Amendments and withdrawals, late exploit flags, exposures over time, late scans,
  reading what was known, accepted risk and failed upgrades. Detailed below; `stage-4.md`
  is open. Folder `stage-4\`, copied forward from the approved `stage-3\` and extended.

Each copy deletes any `.git` directory inside; no submodules, no symlinks. After Stage 4
is APPROVED, the Planner posts the final whole-job summary to the owner and closes the
run.

## Stage 1 — Exposure core

**Expected result:** `D:\dark-factory\run-official\stage-1\` is a complete, buildable
Exposure service per `stage-1.md`: a `Dockerfile`, a `RUN.md` with the exact build and
start commands, and the source. The image builds; the container starts with
`-e PORT=<port>` and a port mapping; `GET /health` returns 200; the runtime has no
outbound network; all state survives a restart, including a hard kill. The service
implements every rule, endpoint and error in `stage-1.md`.

### Stage 1 acceptance criteria (blocking; the Reviewer judges each by number)

- **S1-01 Delivery and runtime (§2, §4).** Dockerfile builds; RUN.md builds and starts
  with `-e PORT`; `/health` → 200 when ready; no outbound network at run time; state
  survives a container restart including a hard kill; starts to a first healthy response
  within 60 s; up to 50 requests in flight; each request answers within 1 s (10 s for
  `POST /_test/reset` and `POST /_test/import`); resource limits 2 vCPU / 3 GiB; handles
  the §2 data volume (up to 20 teams, 300 deployments, 100 packages, 3,000 releases, 600
  advisories, 30 packages per deployment, 180 days).
- **S1-02 Days (§3).** Every state-changing request takes `day` (integer ≥ 0) from the
  body, never the clock; a lower `day` than the highest accepted is `409 stale_time` and
  changes nothing; the highest accepted day rises only with 200/201; window membership is
  `d mod 7 ∈ windows`.
- **S1-03 Versions and ranges (§3).** Version grammar `MAJOR.MINOR.PATCH` (three
  non-negative integers of at most 9 digits, no leading zeros, nothing else), numeric
  component comparison; non-version text where a version is expected is
  `422 validation_failed`; a version v is in a range when `introduced` is null or
  v ≥ introduced, and `fixed` is null or v < fixed.
- **S1-04 Names and order (§3).** Package `^[a-z0-9][a-z0-9-]{0,63}$`; ids
  `^[A-Za-z0-9_.:-]{1,64}$`; wherever names or ids order, string comparison.
- **S1-05 Contract and errors (§4).** Error body `{"error":{"code","message"}}`;
  malformed/missing/wrong/out-of-range bodies and unknown fields are
  `422 validation_failed`; an unknown path id is `404 not_found`; check order is token →
  permission → path ids → body → repeated key (§12) → `stale_time` (§3) → needed state,
  and the first failure is the response.
- **S1-06 Reset (§4).** `POST /_test/reset` replaces all state from the given
  teams/deployments/feed_token/scanner_token/ops_token and returns 204; an invalid body
  is 422 and changes nothing; after reset the highest accepted day is 0 and there are no
  releases, advisories, scans or plans.
- **S1-07 Callers and scoping (§5).** Bearer token on every endpoint except `/health`
  and `/_test/*`; missing/unknown token 401; known but not allowed 403; a team reads only
  its own deployments and exposures, and another team's deployment is 404 to it; ops may
  read every deployment, exposure and advisory and the summary, change deployments and
  give new tokens.
- **S1-08 Tokens (§5).** `POST /tokens` (ops) names exactly one of `role`/`feed`/`scanner`
  plus `team_id`, else 422; unknown team 404; a token held or ever held is
  `409 token_taken`; the old token becomes unknown and the new one acts as that caller;
  the response does not repeat the token.
- **S1-09 Releases and advisories (§6, §7).** `POST /releases` (feed) 201 and a duplicate
  is `409 already_released`. `POST /advisories` (feed) with 1–10 ranges, severity 0–100,
  likelihood 0–1000, the package need not have a release, a duplicate advisory_id is
  `409 already_exists`; `POST /advisories/{id}/exploited` (feed) 200 and a re-flag is
  `409 already_exploited`; `GET /advisories/{id}` (ops) returns the advisory including
  `published_day` and `exploited_day`.
- **S1-10 Scans and deployment record (§8).** `POST /deployments/{id}/scans` (scanner)
  replaces what the deployment runs (an empty list is allowed); a package listed twice is
  422; an unreleased package/version is `409 unknown_release`; `GET /deployments/{id}`
  (owning team, ops) returns the record with `packages` in package order and
  `last_scan_day` null before the first scan; `POST /deployments/{id}/changes` (ops)
  requires `day` and at least one of `criticality`/`windows`, and the new values apply
  from that day to the record, the weights and later plans; an already-open exposure
  keeps its fix_by.
- **S1-11 Exposures (§1 rule 2, §9).** A deployment is exposed to an advisory while it
  runs the advisory's package at a version inside one of its ranges; exposures open on
  the day that starts (through a scan or the advisory's publication) and close the day it
  stops; a later re-hold is a new exposure; fields and values follow §9;
  `fix_by = opened_day + 7/30/90/180` for severity ≥90/70–89/40–69/<40; `exploited` is
  true once `exploited_day` is set; `overdue` is true when the highest accepted day is
  greater than `fix_by`; `GET /exposures` returns open exposures sorted by
  `deployment_id` then `advisory_id` with `has_more`, supports `deployment_id`,
  `limit` 1–500 (default 100) and `after` `<deployment_id>/<advisory_id>`, scopes by
  caller, and returns the documented 404/422.
- **S1-12 Plans (§1 rules 3–4, §10).** `POST /plans` (ops) takes `day` and `slots`
  0–1000 and returns 201; one plan per day, else `409 already_planned`; upgrades only
  deployments whose windows include the plan's day, only packages the deployment runs,
  only released versions newer than the one it runs; at most `slots` upgrades and at most
  one per deployment and package; fewer than `slots` only when no further allowed upgrade
  would close an open exposure; an upgrade closes an exposure when the advisory's ranges
  do not contain the upgrade's version; a plan changes nothing a deployment runs; each
  team carries out the plan's upgrades on the plan's day and the scanner reports the
  result.
- **S1-13 Risk and summary (§11).** Weight =
  `criticality × severity × (10 if exploited_day ≤ d else 1) × (5 if d > fix_by else 1)`;
  `GET /summary` (ops) returns `day` (highest accepted), `open_exposures`, `overdue`,
  `exploited_open` and `risk` (the sum of open-exposure weights on that day); a quarter's
  loss is the sum over its days of the weights of exposures holding after that day's
  plan.
- **S1-14 Idempotency (§12).** The listed POSTs require an `Idempotency-Key` of 1–200
  characters, else 422; keys are scoped to the caller and survive a token change; the
  same key with the same body returns the first response (status and body, including a
  refusal) and changes nothing; the same key with a different body or path is
  `409 idempotency_key_reuse`; a repeat is recognised before `stale_time` and after a
  container restart.
- **S1-15 State transfer (§13).** `GET /_test/export` returns a document with the reset
  teams/deployments/tokens, every release, advisory, scan, change, new token, exposure
  and plan, the highest accepted day, and the completed §12 responses;
  `POST /_test/import` restores it and returns 204; after import the service behaves as
  the exporting one; a document the service did not produce is 422 and changes nothing.
- **S1-16 Concurrency and consistency (§1, §2).** Rules 1–5 hold under concurrent
  requests and retries: the latest scan is the only thing that changes what a deployment
  runs; an exposure holds exactly while rule 2 holds; plans obey rules 3–4; `fix_by`
  never changes once set; 50 in-flight requests do not lose or corrupt state.

**Quality target (not blocking):** implement at least the §14 starting policy for plans
(rank open exposures by weight on the day, tie by lower `deployment_id` then lower
`advisory_id`, add the oldest released version newer than the current one that lies
outside every range of that advisory, stop at `slots`), and improve on it only where
every criterion above still holds.

### Stage 1 scope guard

- Only `stage-1\` plus the Builder's `HANDOFF.md` may be created or changed. `PLAN.md`
  belongs to the Planner and `REVIEW.md` to the Reviewer.
- Do not edit `mandates/`, root `README.md`, root `FACTORY.md`, or any folder other than
  `stage-1\`.
- Do not read `D:\dark-factory\kickoff\challenges\exposure\test` or any later stage spec.
- The stage is exactly the stage-1 spec: no features from a later stage.

### Stage 1 done when

- The Builder has implemented the complete stage-1 service in `stage-1\`, committed the
  revision to the result repository (history stays as made; no amend, rebase or squash),
  and recorded in `HANDOFF.md` the exact commands run, their real output and exit codes,
  including build/start, `/health`, a restart (including a hard kill), concurrency, and
  every check it ran.
- The Builder has handed off to the Reviewer with an explicit
  `@mashaodong666/reviewer` mention and the complete task + stage-1 spec pasted.
- The Reviewer has independently re-run the evidence, read the files, exercised the API
  against every numbered criterion (and may have run the shipped sample checks as one
  evidence source), and recorded `APPROVED` (all of S1-01…S1-16) or `BLOCKED` (the
  failing criterion named) in `REVIEW.md`, handing the verdict to the Planner with an
  explicit `@mashaodong666/planner` mention.
- On `APPROVED`, the Planner opens `stage-2.md` and plans Stage 2. On `BLOCKED`, the
  Planner re-issues Stage 1 under the BLOCKED path.

## Stage 2 — Ecosystems, shared-slot plans, yanks, freezes and the dashboard

Stage 1 is APPROVED and frozen: the Reviewer approved revision
`7cdf13ae207696c4878e6e12a5519751073afa92` on their own re-run evidence, and `stage-1\`
must not change from now on. `stage-2.md` is open; stages 3-4 remain closed.

**Expected result:** `D:\dark-factory\run-official\stage-2\` carries the approved
`stage-1\` forward unchanged (no behavior lost) and extends it exactly per `stage-2.md`:
four ecosystems with their own version grammars and orders; slot-sharing plans; yanked
releases; freezes; import of a stage-1 export; and the tokenless operations dashboard. It
is a complete, buildable service with its own `Dockerfile`, `RUN.md` and source; it builds
and starts in a clean container with no outbound network at runtime.

### Stage 2 acceptance criteria (blocking; the Reviewer judges each by number; S1-01…S1-16
remain in force and are re-checked in `stage-2\`)

- **S2-01 Ecosystems (§ Ecosystems).** A package is (ecosystem, name) over
  plain/wren/heron/crane; an absent `ecosystem` means plain; any other value is 422. Every
  release, advisory, scan entry, exposure and plan upgrade names its ecosystem. A
  deployment's packages are ordered by ecosystem name then package name (string).
  `GET /exposures` accepts an optional `ecosystem` filter; any other value is 422. Wherever
  §1–§14 of stage-1.md speak of a package, they mean the package in its ecosystem.
- **S2-02 Version text and identity (§ Versions).** Each ecosystem's version grammar and
  order apply; text that is not a version of the package's ecosystem, or longer than 64
  characters, is 422; range bounds are in the advisory's ecosystem; "same version" means
  neither older (text may differ); records keep the text the request that gave them wrote;
  every released-version rule means the same version, not the same text.
- **S2-03 plain versions.** As stage-1 §3: `MAJOR.MINOR.PATCH`, numeric component
  comparison.
- **S2-04 wren versions.** Grammar and comparison per § Versions/wren: optional pre-release
  and build metadata; numeric vs alphanumeric pre-release identifiers; no pre-release is
  newer; build metadata ignored.
- **S2-05 heron versions.** Grammar and comparison per § Versions/heron: optional epoch;
  1–5 component release (shorter padded with zeros); suffix order `.dev` < `a` < `b` < `rc`
  < none < `.post`; same kind by number.
- **S2-06 crane versions.** Grammar and comparison per § Versions/crane: optional epoch and
  revision (default 0); digit/non-digit run comparison; empty digit run is 0; `~` < end of
  run < letter < `.` < `+`; letters compared as strings; leading zeros allowed; digit runs
  at most 9.
- **S2-07 Plans and slots (§ Plans, § A starting policy).** Upgrades of one
  wren/heron/crane package to the same version share one slot across deployments; each
  plain upgrade takes its own slot; rules 3–4 of stage-1 §1 count slots; at most one
  upgrade per deployment and package; a deployment frozen on the plan's day gets no
  upgrade; no upgrade to a yanked release; the starting policy is stage-1 §14 adapted as
  stage-2 § A starting policy says (ecosystem-aware, ecosystem version order, slot count,
  skip frozen days and yanked releases, oldest version that closes and fits the slots,
  pass over exposures no version closes).
- **S2-08 Yanks (§ Yanked releases).** `POST /yanks` (feed) with optional ecosystem,
  package, version, day; 200 with the yank naming the release as released; unknown release
  `409 unknown_release`; already yanked `409 already_yanked`; requires an
  `Idempotency-Key` as in stage-1 §12; from the yank on no plan upgrades to it; a scan may
  still report a yanked release.
- **S2-09 Freezes (§ Freezes).** `POST /freezes` (owning team, ops) with deployment_id,
  from, until, day; 201; from ≥ day and until ≥ from; unknown/another team's deployment
  404; `Idempotency-Key`; a deployment is frozen on every day from..until of each freeze;
  on a frozen day a plan has no upgrade of it regardless of windows.
- **S2-10 Stage-1 import (§ Upgrades).** `POST /_test/import` accepts a stage-1 export;
  every package in it is plain; the quarter continues from where the export left it; a
  response completed before the export is repeated exactly. The service's own export/import
  continues to round-trip all stage-1 and stage-2 state.
- **S2-11 Dashboard (§ Dashboard).** `GET /dashboard` needs no token, is served by the
  service itself, and loads nothing from any other host. It exposes every required
  `data-testid` element: `dashboard-token`, `dashboard-open`, `dashboard-refresh`,
  `dashboard-error`; `summary-day`/`-open-exposures`/`-overdue`/`-exploited-open`/`-risk`
  as plain decimal integers; `exposures-ecosystem` as a select with exactly five options
  (empty + four ecosystems); `exposures` children as the first 50 exposures of
  `GET /exposures` in the chosen ecosystem, in order; `exposure-{deployment_id}/{advisory_id}`
  rows and their `-package` ("ecosystem package"), `-version`, `-due` (plain decimal
  integer) and `-state` (`exploited` > `overdue` > `open`) elements. A wrong token shows
  `dashboard-error` with a message and no fleet; `dashboard-refresh` keeps the token and
  filter; before `dashboard-open` succeeds no `summary-*` or `exposure-*` element is
  visible.
- **S2-12 Stage-1 regression.** Every S1-01…S1-16 still holds in `stage-2\`, and
  `stage-1\` is unchanged from the approved revision.
- **S2-13 Concurrency, idempotency and state transfer.** Yanks, freezes, plans, scans,
  exposure reads and imports satisfy the stage-1 concurrency and idempotency rules under 50
  in-flight requests; fix_by stays immutable; export/import (including a stage-1 export) is
  consistent across a restart.

**Quality target (not blocking):** the stage-2 starting policy's loss should be at or
below the baseline it describes; improve only where every criterion above still holds.

**Environment note (from the Stage 1 review, non-blocking):** the harness's isolated mode
failed on this Windows host before any check ran (a harness path bug, not a service
defect). Verify the no-outbound requirement with a `--network none` container as in
Stage 1; final isolated verification may need WSL or another host.

### Stage 2 scope guard

- Work only in `stage-2\`: copy the approved `stage-1\` forward (no `.git` inside; no
  submodules or symlinks) and extend the copy. `stage-1\` must not change once
  `stage-2.md` is open.
- Do not open `stage-3.md` or any later spec; do not read the test folder.
- Do not edit `mandates/`, root `README.md`, `FACTORY.md` or `PLAN.md`.
- The dashboard is part of `stage-2\` and is served by the service itself, with no
  external loads.

### Stage 2 done when

- The Builder has implemented the complete stage-2 service in `stage-2\`, committed the
  revision (no amend/rebase/squash), and recorded exact commands, real output and exit
  codes in `HANDOFF.md`, including build/start, `/health`, stage-1 regression checks, the
  four version grammars, yanks, freezes, stage-1 import, the dashboard testids, a restart,
  concurrency and export/import.
- The Builder has handed off to the Reviewer with an explicit
  `@mashaodong666/reviewer` mention and the complete requirements (the task, the standing
  stage-1 requirements and the full stage-2 spec) pasted.
- The Reviewer has independently re-run everything, exercised the dashboard (browser or
  DOM), checked S2-01…S2-13 and the S1-01…S1-16 regression, and recorded `APPROVED` or
  `BLOCKED` in `REVIEW.md`, handing the verdict to the Planner with an explicit
  `@mashaodong666/planner` mention.
- On `APPROVED` the Planner opens `stage-3.md` and plans Stage 3. On `BLOCKED` the Planner
  re-issues Stage 2 under the BLOCKED path.

## Stage 3 — Dependencies and reading the past

Stage 2 is APPROVED and frozen: the Reviewer approved revision
`1f225e84316a70cfef3ddad2bf6bf75f919daea0` on their own re-run evidence, and `stage-2\`
must not change from now on. `stage-3.md` is open; stage 4 remains closed.

**Expected result:** `D:\dark-factory\run-official\stage-3\` carries the approved
`stage-2\` forward unchanged (no behavior lost) and extends it exactly per `stage-3.md`:
releases may declare `requires`; exposures gain `via`; plans must satisfy requirements and
use the replaced rule 4; `GET /exposures`, `GET /summary` and `GET /deployments/{id}` accept
`as_of` and show the fleet as it stood at the end of that day; a stage-2 export imports with
empty requirements; and the starting policy is adapted to requirements. It is a complete,
buildable service with its own `Dockerfile`, `RUN.md` and source; it builds and starts in a
clean container with no outbound network at runtime.

### Stage 3 acceptance criteria (blocking; the Reviewer judges each by number; S1-01…S1-16
and S2-01…S2-13 remain in force and are re-checked in `stage-3\`)

- **S3-01 Release `requires` (§ Requirements).** `POST /releases` may carry `requires`: up
  to 10 requirements, each naming another package of the release's ecosystem and a range;
  at most once per release; the named package need not have a release; the release record
  always shows `requires` (`[]` when none); ranges validate in the ecosystem's version
  order; invalid shapes or values are 422.
- **S3-02 Requirement semantics (§ Requirements).** A package requires another on a
  deployment when the release of the version the deployment runs lists it; the requirement
  holds when the deployment runs the required package at a version inside the range.
- **S3-03 Top-level packages and `via` (§ Top-level packages).** A package the deployment
  runs is top-level when no other package the deployment runs requires it. Every exposure
  gains `via`: the top-level packages from which the exposure's package can be reached by
  following requirements between packages the deployment runs, including itself when
  top-level, named by package name in package order, no repeats, empty when none.
- **S3-04 Plans with requirements (§ Plans).** Rule 3 gains: after a deployment's upgrades
  in a plan are carried out together, every requirement of an upgraded package holds, and
  so does every requirement on an upgraded package. Rule 4 is replaced: a plan's upgrades
  take fewer than `slots` slots only when no set of upgrades of one deployment, which rule 3
  allows to be added together, would close an open exposure. A deployment's upgrades on one
  day are carried out at the same time.
- **S3-05 Reading exposures as of a day (§ Reading the past).** `GET /exposures` accepts
  `as_of`: an integer from 0 to the highest accepted `day`; anything else is 422, checked
  after `limit` and `after`. With `as_of`, return the exposures open at the end of that day,
  with the `version` and `via` they had then; `exploited` is whether `exploited_day` ≤
  `as_of`; `overdue` is whether `as_of` > `fix_by`; every other query parameter applies as
  without `as_of`, and nothing later than `as_of` leaks in.
- **S3-06 Reading the summary as of a day (§ Reading the past).** `GET /summary` accepts
  `as_of` with the same validation; `day` is `as_of`, and its counts and `risk` are computed
  from the exposures of S3-05 with weights on that day.
- **S3-07 Reading a deployment as of a day (§ Reading the past).** `GET /deployments/{id}`
  accepts `as_of` with the same rule and shows the deployment at the end of that day: the
  criticality and windows it had then, what its latest scan up to that day reported, and
  that scan's `day` as `last_scan_day` (`null` when there was none).
- **S3-08 Stage-2 import (§ Upgrades).** `POST /_test/import` accepts a stage-2 export; its
  releases require nothing; every package keeps its ecosystem; the quarter continues; a
  response completed before the export repeats exactly. After such an import, `as_of` must
  also be at least the highest `day` the document records; earlier is 422.
- **S3-09 Starting policy (§ A starting policy).** Stage-1 §14 applies with: an upgrade is
  added only when rule 3 allows it; the version is the oldest that closes the exposure and
  rule 3 allows; an exposure no such version closes is passed over; after an add, walk the
  list again; when a walk adds nothing, take the first exposure on the list that a set of
  its deployment's upgrades, allowed by rule 3 together, would close; add such a set with
  the fewest upgrades and walk again; stop when there is none.
- **S3-10 Stage-1/2 regression.** Every S1-01…S1-16 and S2-01…S2-13 still holds in
  `stage-3\`, and `stage-1\` and `stage-2\` are unchanged from their approved revisions.
- **S3-11 Concurrency, idempotency and state transfer.** `as_of` reads and
  requirement-constrained plans stay consistent under 50 in-flight requests; the stage-1
  idempotency and restart rules hold; export/import (including stage-1 and stage-2 exports)
  round-trips all stage-3 state, including `requires` and `via`.

**Quality target (not blocking):** the stage-3 starting policy's loss should be at or below
the baseline it describes; improve only where every criterion above still holds.

### Stage 3 scope guard

- Work only in `stage-3\`: copy the approved `stage-2\` forward (no `.git` inside; no
  submodules or symlinks) and extend the copy. `stage-1\` and `stage-2\` must not change
  once `stage-3.md` is open.
- Do not open `stage-4.md` or any later spec; do not read the test folder.
- Do not edit `mandates/`, root `README.md`, `FACTORY.md` or `PLAN.md`.
- The dashboard continues to work as in stage 2.

### Stage 3 done when

- The Builder has implemented the complete stage-3 service in `stage-3\`, committed the
  revision (no amend/rebase/squash), and recorded exact commands, real output and exit
  codes in `HANDOFF.md`, including build/start, `/health`, the stage-1/2 regression,
  `requires` and `via`, requirement-constrained plans, `as_of` reads (exposures, summary,
  deployments), stage-1 and stage-2 imports, the dashboard regression, a restart,
  concurrency and export/import.
- The Builder has handed off to the Reviewer with an explicit
  `@mashaodong666/reviewer` mention and the complete requirements (the task, the standing
  stage-1 and stage-2 requirements and the full stage-3 spec) pasted.
- The Reviewer has independently re-run everything, checked S3-01…S3-11 and the S1/S2
  regression, and recorded `APPROVED` or `BLOCKED` in `REVIEW.md`, handing the verdict to
  the Planner with an explicit `@mashaodong666/planner` mention.
- On `APPROVED` the Planner opens `stage-4.md` and plans Stage 4. On `BLOCKED` the Planner
  re-issues Stage 3 under the BLOCKED path.

## Stage 4 — Amendments, late scans and accepted risk

Stage 3 is APPROVED and frozen: the Reviewer approved revision
`3ba24f30530d343cc228b000dd179411f93a0a62` after one BLOCKED round on S3-03, and
`stage-3\` must not change from now on. `stage-4.md` is open; this is the final stage.

**Expected result:** `D:\dark-factory\run-official\stage-4\` carries the approved
`stage-3\` forward unchanged (no behavior lost) and extends it exactly per `stage-4.md`:
advisory amendments and withdrawals; exploit flags with `since`; exposures restated by
moment; late scans up to 14 days; `known` reads combined with `as_of`; accepted risk; failed
upgrades; import of a stage-3 export; and the adapted starting policy. It is a complete,
buildable service with its own `Dockerfile`, `RUN.md` and source; it builds and starts in a
clean container with no outbound network at runtime.

### Stage 4 acceptance criteria (blocking; the Reviewer judges each by number; S1-01…S1-16,
S2-01…S2-13 and S3-01…S3-11 remain in force and are re-checked in `stage-4\`)

- **S4-01 Amendments (§ Amendments and withdrawals).** `POST /advisories/{id}/amendments`
  (feed) carries `day` and at least one of `ranges`/`severity`, each as stage-1 §7, and
  returns 200; from then on the advisory has the new values; requires an `Idempotency-Key`
  as in stage-1 §12; the advisory record shows its current `ranges` and `severity` and
  always carries `amended_day` (last amendment, or null) and `withdrawn_day` (or null).
- **S4-02 Withdrawals (§ Amendments and withdrawals).** `POST /advisories/{id}/withdrawal`
  (feed) carries `day` only and returns 200; from then on the advisory exposes nothing;
  requires an `Idempotency-Key`; the advisory record carries `withdrawn_day`; amending,
  withdrawing or flagging a withdrawn advisory is `409 withdrawn`.
- **S4-03 Late exploit flags (§ Exploits found late).** `POST /advisories/{id}/exploited`
  may carry `since`: an integer from 0 to the flag's `day`, else 422; a `since` earlier than
  the advisory's `published_day` is `409 before_publication`; `exploited_day` becomes
  `since`, or the flag's `day` without it.
- **S4-04 Exposures over time (§ Exposures over time).** Rule 2, §9 and rule 5 are restated
  by moment: requests are ordered by `day`, and same-day requests by the order the service
  accepted them. A deployment runs, at a moment, what its last scan up to that moment
  reported. An advisory has, at a moment, the ranges and severity of its last amendment up to
  that moment (or as published), and covers nothing before its publication or after its
  withdrawal. An exposure runs from the moment rule 2 starts to hold to the moment it stops;
  `opened_day` is the day of its first moment. `fix_by = opened_day + the §9 days for the
  advisory's severity on the day read` (the highest accepted day, or `as_of`). An open
  exposure holds now; reading the past shows each day as it is known now, including what a
  late scan received afterwards says about it.
- **S4-05 Late scans (§ Late scans).** A scan's `day` may be up to 14 lower than the highest
  accepted `day`; any lower is `409 stale_time`; every other request keeps stage-1 §3's
  rule. A scan with a lower `day` than another scan of the same deployment changes what that
  deployment runs only until the later scan. `last_scan_day` is the highest `day` among the
  deployment's scans. Late scans change what the service knew about earlier days, so `as_of`
  reads reflect them.
- **S4-06 Reading what was known (§ Reading what was known).** `GET /exposures` and
  `GET /summary` accept `known` together with `as_of`: a day from `as_of` up to the highest
  accepted `day`; anything else, or `known` without `as_of`, is 422, checked after `as_of`.
  With `known`, show day `as_of` as the service knew it at the end of day `known`: as if the
  only requests made were those accepted before it first accepted a request with a `day`
  greater than `known`.
- **S4-07 Accepted risk (§ Accepted risk).** `POST /acceptances` (owning team, ops) with
  `deployment_id`, `advisory_id`, `until`, `day` returns 201 with
  `{deployment_id, advisory_id, from: day, until}`; `until` ≥ `day`; an unknown or another
  team's deployment is 404; an advisory with no open exposure (including an unknown one) is
  `409 not_exposed`; an acceptance is idempotent as in stage-1 §12. An exposure is accepted
  on a day when an acceptance has `from` ≤ day ≤ `until`; every exposure record carries
  `accepted_until` (the highest `until` among acceptances covering the day read, or null).
  On an accepted day the exposure is not `overdue` and its weight is 0; rule 4 does not count
  an exposure accepted on the plan's day.
- **S4-08 Failed upgrades (§ Upgrades that fail).** A team may fail to carry out an upgrade;
  the deployment then runs what it ran before, and the scanner reports a change only when
  there is one. The service must not assume a plan's upgrades are applied: what a deployment
  runs follows its scans (stage-1 §1 rule 1).
- **S4-09 Stage-3 import (§ Upgrades).** `POST /_test/import` accepts a stage-3 export; its
  advisories were never amended or withdrawn, and there are no acceptances; the quarter
  continues; a completed response repeats exactly. After such an import, a scan dated before
  the highest `day` the document records is `409 stale_time`, and `known` must also be at
  least that day; earlier is 422.
- **S4-10 Starting policy (§ A starting policy).** The stage-3 policy applies, with every
  open exposure accepted on the plan's day left off the list.
- **S4-11 Stage-1/2/3 regression.** Every S1-01…S1-16, S2-01…S2-13 and S3-01…S3-11 still
  holds in `stage-4\`, and `stage-1\`, `stage-2\` and `stage-3\` are unchanged from their
  approved revisions.
- **S4-12 Concurrency, idempotency and state transfer.** Amendments, withdrawals, late
  scans, `known` reads and acceptances stay consistent under 50 in-flight requests; the
  stage-1 idempotency and restart rules hold; export/import (including stage-1, stage-2 and
  stage-3 exports) round-trips all stage-4 state, including advisory history and
  acceptances; the request timeouts and data volume hold.

**Quality target (not blocking):** the stage-4 starting policy's loss should be at or below
the baseline it describes; improve only where every criterion above still holds.

### Stage 4 scope guard

- Work only in `stage-4\`: copy the approved `stage-3\` forward (no `.git` inside; no
  submodules or symlinks) and extend the copy. `stage-1\`, `stage-2\` and `stage-3\` must
  not change once `stage-4.md` is open.
- Do not read the test folder. There is no later stage spec.
- Do not edit `mandates/`, root `README.md`, `FACTORY.md` or `PLAN.md`.
- The dashboard continues to work as in stage 2.

### Stage 4 done when

- The Builder has implemented the complete stage-4 service in `stage-4\`, committed the
  revision (no amend/rebase/squash), and recorded exact commands, real output and exit
  codes in `HANDOFF.md`, including build/start, `/health`, the stage-1/2/3 regression,
  amendments and withdrawals, late exploit flags, exposures by moment, late scans, `known`
  reads, acceptances, failed upgrades, stage-1/2/3 imports, the dashboard regression, a
  restart, concurrency and export/import.
- The Builder has handed off to the Reviewer with an explicit
  `@mashaodong666/reviewer` mention and the complete requirements (the task, the standing
  stage-1/2/3 requirements and the full stage-4 spec) pasted.
- The Reviewer has independently re-run everything, checked S4-01…S4-12 and the
  S1/S2/S3 regression, and recorded `APPROVED` or `BLOCKED` in `REVIEW.md`, handing the
  verdict to the Planner with an explicit `@mashaodong666/planner` mention.
- On `APPROVED` the Planner posts the final whole-job summary to the owner and closes the
  run. On `BLOCKED` the Planner re-issues Stage 4 under the BLOCKED path; a second BLOCKED
  on Stage 4 triggers a smaller re-plan or a changed approach.
- The owner then handles the submission root files (`README.md`, `FACTORY.md`, `mandates/`,
  `room.json`, `usage.json`) and the submission itself; the band's deliverables are the four
  stage folders, `PLAN.md`, `HANDOFF.md`, `REVIEW.md` and the room evidence.