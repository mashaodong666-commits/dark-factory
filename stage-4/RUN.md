# RUN — Exposure Stage 4

Build the image from this folder:

```sh
docker build -t exposure-stage-4 .
```

Start it with a port (the service reads `PORT` and listens on `0.0.0.0`):

```sh
docker run -d --name exposure-stage-4 -e PORT=8080 -p 8080:8080 exposure-stage-4
```

Check it:

```sh
curl -s http://127.0.0.1:8080/health
# 200 {"status":"ok"}
```

Open the operations dashboard at `http://127.0.0.1:8080/dashboard`; enter the ops
token from the reset body and press Open. The page is served by the service and
loads nothing from another host.

Stage 4 reads and writes:

- `POST /advisories/{advisory_id}/amendments` corrects an advisory's ranges,
  severity, or both on a later day.
- `POST /advisories/{advisory_id}/withdrawal` withdraws an advisory from a day.
- `POST /advisories/{advisory_id}/exploited` accepts `since` to record a
  retroactive exploitation day.
- Scans may arrive up to 14 days behind the highest scan day already accepted.
- `POST /acceptances` records a team's accepted risk for an open exposure.
- `GET /exposures` and `GET /summary` accept `as_of=<day>`; they also accept
  `known=<day>` together with `as_of` to read a day as it was known before later
  accepted records. `GET /deployments/{id}` and the dashboard read `as_of` too.

Notes:

- The service makes no outbound network calls at run time.
- State is a SQLite database at `/app/data/state.db` inside the container. Stopping
  and starting the same container keeps it, including `docker restart --signal KILL`.
- Dependencies are only the Python standard library; nothing is installed at run time.