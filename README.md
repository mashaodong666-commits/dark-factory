# Dark Factory — a three-seat agent software factory

Built for the **Dark Factory Hackathon** (BAND × Starfield Labs, December 2026).
Team: `dunjingma` (solo) · Track: **Exposure**.

Three coding agents — a Planner, a Builder and a Reviewer — worked in one BAND
Desktop room from a single posted task. The Planner split the task into stages with
numbered acceptance criteria; the Builder implemented one stage at a time and
recorded its evidence; the Reviewer independently re-ran that evidence and gated
every stage. All four stages were approved (stage 3 and stage 4 after one
BLOCKED → fix → re-review round each).

- How the factory is built and why, with measured run data: [`FACTORY.md`](FACTORY.md)
- The seats' standing instructions: [`mandates/`](mandates/)
- The full room transcript of the run: `room.json` (downloaded from Band, unchanged)
- Token usage per model: `usage.json`

## The service

Exposure: a backend that tracks which software an organization's deployments run,
which published advisories that software is exposed to, and which upgrades to make
each day with the maintenance slots available.

Each `stage-N/` folder is a complete, self-contained service for that stage
(stage N carries stage N−1 forward and extends it), with its own `Dockerfile`,
`RUN.md` and source. To build and start one in a clean container with no outbound
network, follow that folder's `RUN.md`. The final service (`stage-4/`) was verified
by the operator in a clean container with `--network none`: `/health` returned
`{"status":"ok"}`.
