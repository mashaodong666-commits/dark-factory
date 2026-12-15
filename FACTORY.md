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
| Planner | Claude Code | deepseek-v4.1-flash | `mandates/planner.md` | Splitting the task into stages in `PLAN.md`, numbered acceptance criteria, issuing one stage at a time, closing the run | Writing or editing the deliverable's code |
| Builder | Claude Code | deepseek-v4.1-flash | `mandates/builder.md` | Implementing exactly one stage, running its tests, recording commands/outputs/exit codes in `HANDOFF.md` | Starting the next stage before the Reviewer approves the current one |
| Reviewer | OpenCode | qwen4-max | `mandates/reviewer.md` | Independently re-running the Builder's commands, checking each numbered criterion, issuing APPROVED / BLOCKED in `REVIEW.md` | Approving on the Builder's word alone; editing the deliverable |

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
| Strongest available Planner/Builder (deepseek-v4.1-flash) with a heterogeneous, fast Reviewer (qwen4-max), chosen from measured bench results | The event allows any model (organizer update, 2026-12-10; the earlier small-model category was removed), so seats are picked on measured performance: in our pre-run bench qwen4-max and glm-5.3 both scored 8/8 but glm-5.3 was far slower, so the Reviewer seat went to the fastest correct model from a different family than the builders | Planner/Builder latency is higher than the Reviewer's; bounded by small stages, numbered criteria, and evidence files instead of open-ended chat |
| Identity anchor as the first line of every mandate (own handle, own mandate path, the other seats are someone else) | In rehearsal #1 the Planner seat misidentified itself as the Builder and the pipeline stalled at the first handoff; the anchor + per-seat smoke checks fixed it | None observed |
| One shared working folder for all seats | Handoffs are files (`PLAN.md`, `HANDOFF.md`, `REVIEW.md`) that every seat — and the judges — can inspect | Seats must respect stage scope; the Reviewer's scope check (git status) guards this |
| Evidence files instead of chat claims | "Done" is a file with commands and exit codes, not a message; the Reviewer re-runs rather than reads | Slightly slower stages |
| Counting/definition rules pinned in `PLAN.md` before building | Two seats computing the same quantity two ways is a classic silent disagreement; the Planner fixes definitions up front | One extra planning step |

## 5. Measured data (official run)

Run: night of 2026-12-14 → 2026-12-15 (Asia/Shanghai). One room, one shared
folder, four stages in order. Times below are when the Reviewer's APPROVED verdict
landed; per-seat message/tool-call counts and total cost were not measured by the
operator (token usage is in `usage.json`; the OpenCode Reviewer seat does not appear
there — see the participant guide — and its spend was not separately metered).

- Stage 1 APPROVED ≈01:30 · Stage 2 APPROVED ≈02:15 · Stage 3 APPROVED ≈03:36
  (after one BLOCKED round) · Stage 4 APPROVED ≈07:28 (after one BLOCKED round).
- Stages: 4 approved / 2 blocked-then-fixed / 0 re-planned.
- Final service verified by the operator in a clean container with `--network none`:
  `/health` returned `{"status":"ok"}`.
- Messages and tool calls per seat: not measured. Total cost: not measured.

## 6. How bad work got caught

Two BLOCKED verdicts in the official run, both fixed and re-reviewed to APPROVED:

- **Stage 3, criterion S3-03** — Reviewer blocked; Builder fixed scoped to that
  criterion; re-review passed (≈03:36).
- **Stage 4, two defects** — (a) late-scan handling left the current `opened_day`
  stale (S4-04/S4-05); (b) the full `as_of`/`known` summary took 1.87s against a
  1s budget (S4-12/S1-01). Builder fixed both; summary dropped to 0.08–0.11s;
  re-review passed (≈07:28).

(In the dress rehearsal the Reviewer independently re-ran all commands, caught no
failing criterion, and filed one non-blocking note: a non-UTF-8 input file produced
a raw traceback instead of a clean error line.)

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

- **Preflight the host, not just the seats.** The official run lost time to host
  faults, not model faults: the system drive filled with ~57 GB of stale temp
  directories (Docker stopped until cleaned), and an unrelated parked agent
  integration leaked 254 helper processes and starved the machine until killed.
  A disk/process preflight and a cleanup guard are now part of our runbook.
- **Permission mode is part of the factory.** The Planner's first session ran in a
  safety-classifier mode that silently blocked file writes; the run only started
  after the seats were switched to unattended mode. Verify each seat can write and
  execute in the smoke check, not just reply.
- **Handoff transport needs a fallback.** One Builder handoff message wedged for
  ~27 minutes; the seat recovered by sending via the peer CLI. Mandates should name
  the fallback explicitly.

## 9. Files in this repo

- `FACTORY.md` — this file
- `mandates/` — the three seats' mandates, exactly as run
- `ROOM-STARTER.md` — the kickoff message shape used to post the task
- `room.json` — the full room transcript export, saved unchanged
- The produced service, its tests, `PLAN.md`, `HANDOFF.md`, `REVIEW.md` — the run's
  evidence chain
