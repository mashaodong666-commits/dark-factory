# SPEC - Dark Factory official run: Exposure

Build the Exposure backend specified by the official kickoff kit, stage by stage
(stage-1 first; each later stage includes the earlier ones).

Authoritative sources (read these, in this order):
1. D:\dark-factory\kickoff\docs\participant-guide.md - rules, gates, rubric, submission layout.
2. D:\dark-factory\kickoff\challenges\exposure\spec\stage-1.md ... stage-4.md - the service spec per stage.
3. D:\dark-factory\kickoff\challenges\exposure\vocabulary.json

Hard rules:
- Build to the spec, never to the tests. Do not read or copy the test folder
  (D:\dark-factory\kickoff\challenges\exposure\test) to shape the implementation;
  the Reviewer may run the provided sample checks as evidence only.
- All code must be produced inside this room's collaboration (Planner -> Builder
  -> Reviewer -> Planner), one explicit @mention per handoff.
- Mandates stay generic; never edit mandates/ to add track details.

Where to build:
- Submission tree: D:\dark-factory\run-official\ with stage-1\ ... stage-4\,
  each a complete service (Dockerfile, RUN.md, source). Plus README.md,
  FACTORY.md, mandates\ at that root (already present).
- Each stage folder must build and start in a clean container with no outbound
  network, per its RUN.md. Docker Desktop is available on this machine.
- PLAN.md / HANDOFF.md / REVIEW.md live in D:\dark-factory\run-official\ too.

Order of work:
1. Planner: read the participant guide + stage-1 spec, post the plan with
   numbered acceptance criteria, hand stage-1 to Builder.
2. Builder implements stage-1, runs its own checks, hands evidence to Reviewer.
3. Reviewer verifies independently (reruns commands, reads files), approves or
   BLOCKs naming the missing criterion. BLOCKED goes Reviewer -> Planner -> Builder.
4. Repeat for stage-2, stage-3, stage-4. Do not skip stages.
5. After stage-4 approval, Planner posts a final summary to the human.

Deadline: 2026-12-22 01:00 Beijing time. Speed matters after correctness.