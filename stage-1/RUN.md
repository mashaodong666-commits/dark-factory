# RUN — Exposure Stage 1

Build the image from this folder:

```sh
docker build -t exposure-stage-1 .
```

Start it with a port (the service reads `PORT` and listens on `0.0.0.0`):

```sh
docker run -d --name exposure-stage-1 -e PORT=8080 -p 8080:8080 exposure-stage-1
```

Check it:

```sh
curl -s http://127.0.0.1:8080/health
# 200 {"status":"ok"}
```

Then initialise the fleet with `POST /_test/reset`.

Notes:

- The service makes no outbound network calls at run time.
- State is a SQLite database at `/app/data/state.db` inside the container. Stopping
  and starting the same container keeps it, including `docker restart --signal KILL`.
- Dependencies are only the Python standard library; nothing is installed at run time.