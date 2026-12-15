# RUN — Exposure Stage 2

Build the image from this folder:

```sh
docker build -t exposure-stage-2 .
```

Start it with a port (the service reads `PORT` and listens on `0.0.0.0`):

```sh
docker run -d --name exposure-stage-2 -e PORT=8080 -p 8080:8080 exposure-stage-2
```

Check it:

```sh
curl -s http://127.0.0.1:8080/health
# 200 {"status":"ok"}
```

Open the operations dashboard at `http://127.0.0.1:8080/dashboard`; enter the ops
token from the reset body and press Open. The page is served by the service and
loads nothing from another host.

Notes:

- The service makes no outbound network calls at run time.
- State is a SQLite database at `/app/data/state.db` inside the container. Stopping
  and starting the same container keeps it, including `docker restart --signal KILL`.
- Dependencies are only the Python standard library; nothing is installed at run time.