# FACTORY.md — a three-seat agent software factory in BAND Desktop

**One line:** Three coding-agent seats — Planner, Builder, Reviewer — share one BAND
room and one working folder; after a single task message is posted, the factory runs
on its own: the Planner splits the task into stages, the Builder implements one stage
at a time, and the Reviewer independently re-runs the evidence and rules APPROVED or
BLOCKED before anything counts as done. No stage is done until the Reviewer approves it.

Team: `dunjingma` (solo) · BAND handles: `mashaodong666/planner`,
`mashaodong666/builder`, `mashaodong666/reviewer`.

## 1. The seats

| Seat | Runtime | Model | Mandate | Owns | Never does |
|---|---|---|---|---|---|
| Planner | Claude Code | qwen4-max | `mandates/planner.md` | Splitting the task into stages in `PLAN.md`, numbered acceptance criteria, issuing one stage at a time, closing the run | Writing or editing the deliverable's code |
| Builder | Claude Code | qwen4-max | `mandates/builder.md` | Implementing exactly one stage, running its tests, recording commands/outputs/exit codes in `HANDOFF.md` | Starting the next stage before the Reviewer approves the current one |
| Reviewer | OpenCode | glm-5.3 | `mandates/reviewer.md` | Independently re-running the Builder's commands, checking each numbered criterion, issuing APPROVED / BLOCKED in `REVIEW.md` | Approving on the Builder's word alone; editing the deliverable |

All models are reached through one Anthropic-compatible API endpoint (Qianwen Maas).
The mandates are generic by design — they describe the seat, never the task (per the
event rules, task details in a mandate are a disqualifier).

## 2. How a stage flows

1. **Post** — the task (with its numbered acceptance criteria) is dropped into the room
   in one message that @mentions the Planner. BAND routes by @mention: no mention, no work.
2. **Plan** — the Planner writes `PLAN.md` (stages + criteria mapping) and posts stage 1,
   @mentioning the Builder.
3. **Build** — the Builder implements the stage, runs the stage's tests itself, and writes
   `HANDOFF.md` with the exact commands, real output and exit codes, then @mentions the Reviewer.
4. **Review** — the Reviewer re-runs everything itself (never trusting the handoff),
   checks scope (no files from later stages), and posts APPROVED or BLOCKED with
   per-criterion evidence in `REVIEW.md`, @mentioning the next seat.
5. **Loop or freeze** — the return chain for a BLOCKED stage is fixed:
   Reviewer → Planner → Builder. The Reviewer @mentions the Planner (never the
   Builder directly) with the failing criterion named; the Planner re-issues the
   stage to the Builder scoped to that criterion only; the Builder fixes it and
   hands back to the Reviewer. If the same stage is BLOCKED a second time, the
   Planner must re-plan it smaller (or change approach) before re-issuing — the
   Builder never pushes ahead, widens scope, or starts the next stage on its own.
   APPROVED freezes the stage and the Planner issues the next one.

## 3. Stand it up (reproduce this factory)

Prerequisites: BAND Desktop (with its `band` CLI / `jamd` daemon), Claude Code,
OpenCode, Git, and an API key for the model endpoint in the seats' local config
(never in this repo).

1. Create the three agents in BAND Desktop with the runtimes/models above, all pointed
   at one shared project folder, permission mode set to unattended (Auto /
   approve-all) so no seat waits on a human click.
2. Copy `mandates/` into the project folder; copy the project-level `opencode.json`
   (provider + default model for the Reviewer seat) alongside them.
3. Create one room containing exactly the three seats.
4. Post the task using the shape of `ROOM-STARTER.md`: one message, explicit @Planner,
   numbered acceptance criteria, and the clean-container / no-outbound-network
   requirement for the final service.
5. Record the room from the first minute — the submission video is cut from this recording.
6. When the run finishes, export the room (Room actions → Download → Full transcript)
   and save it unchanged as `room.json` in the repo.

## 4. Design choices, reasons, costs

| Choice | Why | Cost / risk |
|---|---|---|
| Reviewer on a different runtime (OpenCode) than the builders (Claude Code) | A reviewer sharing the builder's runtime shares its blind spots; heterogeneity makes the check independent in tooling as well as in model | Two toolchains to install and keep configured |
| Flagship Planner/Builder (qwen4-max) with a heterogeneous Reviewer (GLM-5.3), chosen from measured bench results | The event allows any model (organizer update, 2026-12-10; the earlier small-model category was removed), so seats are picked on measured performance, not category eligibility; the strongest measured model plans and builds, while a different model family reviews so the check stays independent | Higher per-token cost than flash-class seats — bounded by small stages, numbered criteria, and evidence files instead of open-ended chat |
| Identity anchor as the first line of every mandate (own handle, own mandate path, the other seats are someone else) | In rehearsal #1 the Planner seat misidentified itself as the Builder and the pipeline stalled at the first handoff; the anchor + per-seat smoke checks fixed it | None observed |
| One shared working folder for all seats | Handoffs are files (`PLAN.md`, `HANDOFF.md`, `REVIEW.md`) that every seat — and the judges — can inspect | Seats must respect stage scope; the Reviewer's scope check (git status) guards this |
| Evidence files instead of chat claims | "Done" is a file with commands and exit codes, not a message; the Reviewer re-runs rather than reads | Slightly slower stages |
| Counting/definition rules pinned in `PLAN.md` before building | Two seats computing the same quantity two ways is a classic silent disagreement; the Planner fixes definitions up front | One extra planning step |

## 5. Measured data (official run)

_TBD — filled from the official run only. Numbers come from the room export, the
agents' session logs and `band usage`; anything not measured is written as "not
measured", never estimated._

- Run window: TBD
- Stages: TBD (passed / blocked / re-planned counts)
- Wall-clock per stage: TBD
- Messages and tool calls per seat: TBD
- Total cost: TBD

## 6. How bad work got caught

_TBD — every BLOCKED / reject from the official run, with the failing criterion, the
Reviewer's evidence, and the fixing change. (In the dress rehearsal the Reviewer
independently re-ran all commands, caught no failing criterion, and filed one
non-blocking note: a non-UTF-8 input file produced a raw traceback instead of a clean
error line — recorded in the rehearsal `REVIEW.md` as out-of-scope for that stage.)_

## 7. What failed / what we tried and dropped

- **Rehearsal #1 stalled at the first handoff.** The Planner seat answered to the wrong
  identity (see §4). Fix: identity anchors in all three mandates, single-seat smoke
  messages instead of one group message, fresh session for the polluted seat.
- **Seat processes alive but silent.** Twice in rehearsal a seat's process was running
  with zero output while the other seats worked fine. Killing and respawning the seat
  did not help; the cause was the BAND daemon (`jamd`) — it had not restarted in hours
  and its delivery layer was wedged. A full restart of `jamd` + Band Desktop flushed
  the queued messages and the run completed. Recovery procedure recorded in our runbook.
- **Model-slot surprise.** BAND launches Claude Code seats by tier name (opus/sonnet);
  the tier→model mapping lives in the seat's `settings.json`, so "which model is this
  seat really on" must be verified from the seat's own session log, not the GUI label.
  The Planner now states its runtime-reported model in its first room message.

## 8. What we would change next time

_TBD after the official run — mandate revisions and factory changes, with reasons._

## 9. Files in this repo

- `FACTORY.md` — this file
- `mandates/` — the three seats' mandates, exactly as run
- `ROOM-STARTER.md` — the kickoff message shape used to post the task
- `room.json` — the full room transcript export, saved unchanged
- The produced service, its tests, `PLAN.md`, `HANDOFF.md`, `REVIEW.md` — the run's
  evidence chain
