"""Exposure Stage 1 HTTP entry point.

The service exposes only HTTP; it makes no outbound calls. PORT names the
listening port and DATA_DIR names the directory holding the SQLite state file.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from service import ApiError, Service

DASHBOARD_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "dashboard.html")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128


def _require(caller, *roles):
    if caller.role not in roles:
        raise ApiError(403, "forbidden", "caller may not make this request")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ExposureStage1/1.0"
    sys_version = ""

    def log_message(self, *args):  # keep request logs off the hot path
        pass

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    # -- plumbing --------------------------------------------------------- #
    def _handle(self, method):
        try:
            split = urlsplit(self.path)
            segments = [unquote(part) for part in split.path.split("/") if part]
            query = parse_qs(split.query, keep_blank_values=True)
            raw_body = self._read_body()
            if method == "GET" and segments == ["dashboard"]:
                self._send_dashboard()
                return
            status, payload = self._dispatch(
                method, segments, query, split.path, raw_body)
            self._send(status, payload)
        except ApiError as exc:
            self._send(exc.status, exc.body())
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:  # pragma: no cover - defensive
            traceback.print_exc()
            self._send(500, {"error": {
                "code": "internal_error", "message": "internal error"}})

    def _read_body(self):
        length = self.headers.get("Content-Length")
        if length is None:
            return b""
        try:
            size = int(length)
        except ValueError:
            raise ApiError(422, "validation_failed", "invalid Content-Length")
        if size <= 0:
            return b""
        return self.rfile.read(size)

    def _send_dashboard(self):
        try:
            with open(DASHBOARD_PATH, "rb") as handle:
                body = handle.read()
        except OSError:
            self._send(500, {"error": {
                "code": "internal_error", "message": "dashboard unavailable"}})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send(self, status, payload):
        if status == 204 or payload is None:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = json.dumps(
            payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _authenticate(self, service):
        value = self.headers.get("Authorization")
        if not value or len(value) < 7 or value[:7].lower() != "bearer ":
            raise ApiError(401, "unauthenticated", "a bearer token is required")
        caller = service.resolve_caller(value[7:])
        if caller is None:
            raise ApiError(401, "unauthenticated", "unknown token")
        return caller

    def _idempotency_key(self):
        return self.headers.get("Idempotency-Key")

    # -- routing ---------------------------------------------------------- #
    def _dispatch(self, method, segments, query, path, raw_body):
        service = self.server.service

        if method == "GET" and segments == ["health"]:
            return 200, {"status": "ok"}
        if method == "POST" and segments == ["_test", "reset"]:
            service.reset(raw_body)
            return 204, None
        if method == "GET" and segments == ["_test", "export"]:
            return 200, service.export_document()
        if method == "POST" and segments == ["_test", "import"]:
            service.import_document(raw_body)
            return 204, None

        if method == "POST" and segments == ["tokens"]:
            caller = self._authenticate(service)
            _require(caller, "ops")
            return service.post_tokens(
                caller, raw_body, self._idempotency_key(), path)

        if method == "POST" and segments == ["releases"]:
            caller = self._authenticate(service)
            _require(caller, "feed")
            return service.post_release(
                caller, raw_body, self._idempotency_key(), path)

        if method == "POST" and segments == ["advisories"]:
            caller = self._authenticate(service)
            _require(caller, "feed")
            return service.post_advisory(
                caller, raw_body, self._idempotency_key(), path)

        if method == "POST" and segments == ["yanks"]:
            caller = self._authenticate(service)
            _require(caller, "feed")
            return service.post_yank(
                caller, raw_body, self._idempotency_key(), path)

        if method == "POST" and segments == ["freezes"]:
            caller = self._authenticate(service)
            _require(caller, "team", "ops")
            return service.post_freeze(
                caller, raw_body, self._idempotency_key(), path)

        if (method == "POST" and len(segments) == 3
                and segments[0] == "advisories" and segments[2] == "amendments"):
            caller = self._authenticate(service)
            _require(caller, "feed")
            return service.post_amendment(
                caller, segments[1], raw_body, self._idempotency_key(), path)

        if (method == "POST" and len(segments) == 3
                and segments[0] == "advisories" and segments[2] == "withdrawal"):
            caller = self._authenticate(service)
            _require(caller, "feed")
            return service.post_withdrawal(
                caller, segments[1], raw_body, self._idempotency_key(), path)

        if method == "POST" and segments == ["acceptances"]:
            caller = self._authenticate(service)
            _require(caller, "team", "ops")
            return service.post_acceptance(
                caller, raw_body, self._idempotency_key(), path)

        if (method == "POST" and len(segments) == 3
                and segments[0] == "advisories" and segments[2] == "exploited"):
            caller = self._authenticate(service)
            _require(caller, "feed")
            return service.post_exploited(
                caller, segments[1], raw_body, self._idempotency_key(), path)

        if (method == "GET" and len(segments) == 2
                and segments[0] == "advisories"):
            caller = self._authenticate(service)
            _require(caller, "ops")
            return service.get_advisory(segments[1])

        if (method == "POST" and len(segments) == 3
                and segments[0] == "deployments" and segments[2] == "scans"):
            caller = self._authenticate(service)
            _require(caller, "scanner")
            return service.post_scan(
                caller, segments[1], raw_body, self._idempotency_key(), path)

        if (method == "GET" and len(segments) == 2
                and segments[0] == "deployments"):
            caller = self._authenticate(service)
            _require(caller, "team", "ops")
            return service.get_deployment(caller, segments[1], query)

        if (method == "POST" and len(segments) == 3
                and segments[0] == "deployments" and segments[2] == "changes"):
            caller = self._authenticate(service)
            _require(caller, "ops")
            return service.post_change(
                caller, segments[1], raw_body, self._idempotency_key(), path)

        if method == "GET" and segments == ["exposures"]:
            caller = self._authenticate(service)
            _require(caller, "team", "ops")
            return service.get_exposures(caller, query)

        if method == "POST" and segments == ["plans"]:
            caller = self._authenticate(service)
            _require(caller, "ops")
            return service.post_plan(
                caller, raw_body, self._idempotency_key(), path)

        if method == "GET" and segments == ["summary"]:
            caller = self._authenticate(service)
            _require(caller, "ops")
            return service.get_summary(query)

        raise ApiError(404, "not_found", "unknown path")


def main():
    port = int(os.environ.get("PORT", "8080"))
    data_dir = os.environ.get("DATA_DIR", "/app/data")
    service = Service(data_dir)
    server = Server(("0.0.0.0", port), Handler)
    server.service = service
    print("exposure stage-3 listening on port %d" % port, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())