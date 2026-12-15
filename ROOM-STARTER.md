# Room starter (opening message template)

Post this as ONE message in the room, mentioning ONLY the Planner. BAND routes by
@mention, so mentioning all three seats starts all three at once and breaks the
pipeline order. The Planner hands off to the Builder, the Builder to the Reviewer,
the Reviewer back to the Planner — one explicit mention per handoff.

---

@Planner

Before anything else, read your own mandate file in the shared project folder
(mandates/planner.md) and work by it. When you hand a stage to the Builder, tell
it to read mandates/builder.md first; the Builder does the same for the Reviewer
(mandates/reviewer.md) at its handoff.

The job specification is in the shared project folder (SPEC.md). The flow is
Planner -> Builder -> Reviewer -> Planner. Nobody says a stage is done until the
Reviewer has approved it with evidence. Handoffs are one room message plus an
explicit mention of the next seat - no mention, no handoff.

If the Reviewer rules BLOCKED, the stage goes back Reviewer -> Planner -> Builder:
the Planner re-issues the stage with the failing criterion named, and the Builder
fixes only that. If the same stage is BLOCKED a second time, the Planner re-plans
it smaller (or changes approach) before re-issuing — the Builder never pushes
ahead on its own.

The finished service must start from a clean container with no outbound network
access. Keep that in mind from the first stage.

Planner, start: read SPEC.md and post the plan.
