"""Exposure service, stage 3: dependencies, reading the past, and plans.

State lives in SQLite (WAL, synchronous=FULL), so every accepted response
survives a container restart including SIGKILL. One connection guarded by one
lock serialises requests, which makes the stage-1 section 1 rules hold under
concurrent requests and retries.
"""

from __future__ import annotations

import hashlib
import heapq
import json
import os
import re
import sqlite3
import threading

from versions import (
    ECOSYSTEMS,
    VersionError,
    key_in_range,
    key_in_ranges,
    range_keys,
    version_key,
)

VERSION_RE = re.compile(r"^(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})$")
PACKAGE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")

EXPORT_FORMAT_STAGE1 = "exposure-stage-1"
EXPORT_FORMAT_STAGE2 = "exposure-stage-2"
EXPORT_FORMAT_STAGE3 = "exposure-stage-3"
EXPORT_FORMAT_STAGE4 = "exposure-stage-4"
EXPORT_VERSION = 1


class ApiError(Exception):
    """An error rendered as the documented error envelope."""

    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message

    def body(self):
        return {"error": {"code": self.code, "message": self.message}}


def _vf(message):
    raise ApiError(422, "validation_failed", message)


def _not_found(message):
    raise ApiError(404, "not_found", message)


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def parse_version(value):
    """Return (major, minor, patch) for a valid version string, else None."""
    if not isinstance(value, str):
        return None
    match = VERSION_RE.fullmatch(value)
    if match is None:
        return None
    return tuple(int(part) for part in match.groups())


def version_str(version):
    return "%d.%d.%d" % version


def valid_package(value):
    return isinstance(value, str) and PACKAGE_RE.fullmatch(value) is not None


def valid_id(value):
    return isinstance(value, str) and ID_RE.fullmatch(value) is not None


def in_range(version, rng):
    introduced, fixed = rng
    if introduced is not None and version < introduced:
        return False
    if fixed is not None and not version < fixed:
        return False
    return True


def in_any_range(version, ranges):
    return any(in_range(version, rng) for rng in ranges)


def _only_keys(obj, allowed, what="body"):
    if not isinstance(obj, dict):
        _vf("%s must be a JSON object" % what)
    unknown = set(obj) - set(allowed)
    if unknown:
        _vf("%s has unknown field(s): %s" % (what, ", ".join(sorted(unknown))))


def _require(obj, keys, what="body"):
    _only_keys(obj, keys, what)
    missing = [key for key in keys if key not in obj]
    if missing:
        _vf("%s is missing field(s): %s" % (what, ", ".join(missing)))


def _int_field(obj, key, low, high, what="body"):
    value = obj[key]
    if type(value) is not int:
        _vf("%s.%s must be an integer" % (what, key))
    if value < low or value > high:
        _vf("%s.%s is out of range" % (what, key))
    return value


def _day(obj, key="day"):
    return _int_field(obj, key, 0, 10 ** 15)


def _windows(value):
    if not isinstance(value, list) or not value:
        _vf("windows must be a non-empty list")
    result = []
    for item in value:
        if type(item) is not int or not 0 <= item <= 6:
            _vf("windows must hold integers 0 to 6")
        if item in result:
            _vf("windows must hold distinct integers")
        result.append(item)
    return result


def _version_field(obj, key, what="body"):
    version = parse_version(obj[key])
    if version is None:
        _vf("%s.%s is not a version" % (what, key))
    return version


def _id_field(obj, key, what="body"):
    value = obj[key]
    if not valid_id(value):
        _vf("%s.%s is not a valid id" % (what, key))
    return value


def _package_field(obj, key, what="body"):
    value = obj[key]
    if not valid_package(value):
        _vf("%s.%s is not a valid package name" % (what, key))
    return value


def _token_value(value, what="token"):
    if not isinstance(value, str) or value == "":
        _vf("%s must be a non-empty string" % what)
    return value


def _ecosystem_field(obj, what="body"):
    """An optional ecosystem field: absent means plain, anything else is 422."""
    if "ecosystem" not in obj:
        return "plain"
    value = obj["ecosystem"]
    if not isinstance(value, str) or value not in ECOSYSTEMS:
        _vf("%s.ecosystem must be one of plain, wren, heron, crane" % what)
    return value


def _version_field_for(obj, key, ecosystem, what="body"):
    value = obj[key]
    try:
        version_key(ecosystem, value)
    except VersionError as exc:
        _vf("%s.%s is not a %s version: %s" % (what, key, ecosystem, exc))
    return value


def _range_version(ecosystem, value, what):
    if value is None:
        return None
    try:
        version_key(ecosystem, value)
    except VersionError as exc:
        _vf("%s is not a %s version: %s" % (what, ecosystem, exc))
    return value


def parse_ranges(value, ecosystem):
    """Validate 1-10 ranges for an ecosystem; return (ready ranges, key bounds)."""
    if not isinstance(value, list) or not 1 <= len(value) <= 10:
        _vf("ranges must be a list of 1 to 10 ranges")
    ready = []
    parsed = []
    for item in value:
        if not isinstance(item, dict) or set(item) != {"introduced", "fixed"}:
            _vf("each range must have exactly introduced and fixed")
        introduced = _range_version(ecosystem, item["introduced"], "range.introduced")
        fixed = _range_version(ecosystem, item["fixed"], "range.fixed")
        try:
            bounds = range_keys(ecosystem, {"introduced": introduced, "fixed": fixed})
        except VersionError as exc:
            _vf("invalid range: %s" % exc)
        ready.append({"introduced": introduced, "fixed": fixed})
        parsed.append(bounds)
    return ready, parsed


def _scan_packages(value):
    if not isinstance(value, list):
        _vf("packages must be a list")
    result = []
    seen = set()
    for item in value:
        _only_keys(item, ("ecosystem", "package", "version"), "package")
        for key in ("package", "version"):
            if key not in item:
                _vf("package is missing field: %s" % key)
        ecosystem = _ecosystem_field(item, "package")
        package = _package_field(item, "package")
        version = _version_field_for(item, "version", ecosystem, "package")
        identity = (ecosystem, package)
        if identity in seen:
            _vf("a package may appear only once")
        seen.add(identity)
        result.append({"ecosystem": ecosystem, "package": package,
                       "version": version})
    return result


def _requires_field(body, ecosystem, package):
    if "requires" not in body:
        return []
    value = body["requires"]
    if not isinstance(value, list) or len(value) > 10:
        _vf("requires must be a list of up to 10 requirements")
    result = []
    seen = set()
    for item in value:
        if not isinstance(item, dict) or set(item) != {"package", "range"}:
            _vf("each requirement must have exactly package and range")
        required = item["package"]
        if not valid_package(required):
            _vf("a requirement names an invalid package")
        if required == package:
            _vf("a release cannot require its own package")
        if required in seen:
            _vf("a requirement may name a package only once")
        seen.add(required)
        rng = item["range"]
        if not isinstance(rng, dict) or set(rng) != {"introduced", "fixed"}:
            _vf("a requirement range must have exactly introduced and fixed")
        introduced = _range_version(
            ecosystem, rng["introduced"], "requirement.range.introduced")
        fixed = _range_version(
            ecosystem, rng["fixed"], "requirement.range.fixed")
        try:
            range_keys(ecosystem, {"introduced": introduced, "fixed": fixed})
        except VersionError as exc:
            _vf("invalid requirement range: %s" % exc)
        result.append({
            "package": required,
            "range": {"introduced": introduced, "fixed": fixed},
        })
    return result


def validate_release(body):
    _only_keys(body, ("ecosystem", "package", "version", "day", "requires"))
    for key in ("package", "version", "day"):
        if key not in body:
            _vf("body is missing field: %s" % key)
    ecosystem = _ecosystem_field(body)
    package = _package_field(body, "package")
    return {
        "ecosystem": ecosystem,
        "package": package,
        "version": _version_field_for(body, "version", ecosystem),
        "requires": _requires_field(body, ecosystem, package),
        "day": _day(body),
    }


def validate_advisory(body):
    _only_keys(body, ("advisory_id", "ecosystem", "package", "ranges",
                      "severity", "likelihood", "day"))
    for key in ("advisory_id", "package", "ranges", "severity", "likelihood",
                "day"):
        if key not in body:
            _vf("body is missing field: %s" % key)
    ecosystem = _ecosystem_field(body)
    ranges, _ = parse_ranges(body["ranges"], ecosystem)
    return {
        "advisory_id": _id_field(body, "advisory_id"),
        "ecosystem": ecosystem,
        "package": _package_field(body, "package"),
        "ranges": ranges,
        "severity": _int_field(body, "severity", 0, 100),
        "likelihood": _int_field(body, "likelihood", 0, 1000),
        "day": _day(body),
    }


def validate_exploited(body):
    _only_keys(body, ("day", "since"))
    if "day" not in body:
        _vf("body is missing field: day")
    day = _day(body)
    since = None
    if "since" in body:
        since = _int_field(body, "since", 0, day, "body")
    return {"day": day, "since": since}


def validate_amendment(body, ecosystem):
    _only_keys(body, ("day", "ranges", "severity"))
    if "day" not in body:
        _vf("body is missing field: day")
    if "ranges" not in body and "severity" not in body:
        _vf("an amendment needs ranges, severity or both")
    result = {"day": _day(body), "ranges": None, "severity": None}
    if "ranges" in body:
        result["ranges"], _ = parse_ranges(body["ranges"], ecosystem)
    if "severity" in body:
        result["severity"] = _int_field(body, "severity", 0, 100)
    return result


def validate_withdrawal(body):
    _require(body, ("day",))
    return {"day": _day(body)}


def validate_acceptance(body):
    _require(body, ("deployment_id", "advisory_id", "until", "day"))
    day = _day(body)
    until = _int_field(body, "until", 0, 10 ** 15, "acceptance")
    if until < day:
        _vf("acceptance.until must be at least day")
    return {
        "deployment_id": _id_field(body, "deployment_id"),
        "advisory_id": _id_field(body, "advisory_id"),
        "until": until,
        "day": day,
    }


def validate_scan(body):
    _require(body, ("day", "packages"))
    return {"day": _day(body), "packages": _scan_packages(body["packages"])}


def validate_yank(body):
    _only_keys(body, ("ecosystem", "package", "version", "day"))
    for key in ("package", "version", "day"):
        if key not in body:
            _vf("body is missing field: %s" % key)
    ecosystem = _ecosystem_field(body)
    return {
        "ecosystem": ecosystem,
        "package": _package_field(body, "package"),
        "version": _version_field_for(body, "version", ecosystem),
        "day": _day(body),
    }


def validate_freeze(body):
    _require(body, ("deployment_id", "from", "until", "day"))
    deployment_id = _id_field(body, "deployment_id")
    day = _day(body)
    from_day = _int_field(body, "from", 0, 10 ** 15, "freeze")
    until_day = _int_field(body, "until", 0, 10 ** 15, "freeze")
    if from_day < day:
        _vf("freeze.from must be at least day")
    if until_day < from_day:
        _vf("freeze.until must be at least freeze.from")
    return {"deployment_id": deployment_id, "from": from_day,
            "until": until_day, "day": day}


def validate_change(body):
    if not isinstance(body, dict):
        _vf("body must be a JSON object")
    _only_keys(body, ("day", "criticality", "windows"))
    if "day" not in body:
        _vf("body is missing field: day")
    if "criticality" not in body and "windows" not in body:
        _vf("a change needs criticality, windows or both")
    result = {"day": _day(body)}
    if "criticality" in body:
        result["criticality"] = _int_field(body, "criticality", 1, 5)
    if "windows" in body:
        result["windows"] = _windows(body["windows"])
    return result


def validate_tokens(body):
    if not isinstance(body, dict):
        _vf("body must be a JSON object")
    _only_keys(body, ("token", "day", "team_id", "role"))
    if "token" not in body:
        _vf("body is missing field: token")
    if "day" not in body:
        _vf("body is missing field: day")
    has_team = "team_id" in body
    has_role = "role" in body
    if has_team == has_role:
        _vf("name exactly one of role or team_id")
    result = {"token": _token_value(body["token"]), "day": _day(body)}
    if has_team:
        result["team_id"] = _id_field(body, "team_id")
    else:
        role = body["role"]
        if role not in ("feed", "scanner"):
            _vf("role must be feed or scanner")
        result["role"] = role
    return result


def validate_plan(body):
    _require(body, ("day", "slots"))
    return {"day": _day(body), "slots": _int_field(body, "slots", 0, 1000)}


def validate_reset(body):
    _require(body, ("teams", "deployments", "feed_token", "scanner_token", "ops_token"))
    teams = body["teams"]
    deployments = body["deployments"]
    if not isinstance(teams, list):
        _vf("teams must be a list")
    if not isinstance(deployments, list):
        _vf("deployments must be a list")
    tokens = set()

    def add_token(value):
        token = _token_value(value)
        if token in tokens:
            _vf("tokens must be unique")
        tokens.add(token)
        return token

    clean_teams = []
    team_ids = set()
    for item in teams:
        _require(item, ("team_id", "token"), "team")
        team_id = _id_field(item, "team_id", "team")
        if team_id in team_ids:
            _vf("team ids must be unique")
        team_ids.add(team_id)
        clean_teams.append({"team_id": team_id, "token": add_token(item["token"])})

    clean_deployments = []
    deployment_ids = set()
    for item in deployments:
        _require(item, ("deployment_id", "team_id", "criticality", "windows"), "deployment")
        deployment_id = _id_field(item, "deployment_id", "deployment")
        if deployment_id in deployment_ids:
            _vf("deployment ids must be unique")
        deployment_ids.add(deployment_id)
        team_id = _id_field(item, "team_id", "deployment")
        if team_id not in team_ids:
            _vf("deployment %s names an unknown team" % deployment_id)
        clean_deployments.append({
            "deployment_id": deployment_id,
            "team_id": team_id,
            "criticality": _int_field(item, "criticality", 1, 5, "deployment"),
            "windows": _windows(item["windows"]),
        })

    return {
        "teams": clean_teams,
        "deployments": clean_deployments,
        "feed_token": add_token(body["feed_token"]),
        "scanner_token": add_token(body["scanner_token"]),
        "ops_token": add_token(body["ops_token"]),
    }


class Caller:
    """An authenticated caller: role plus, for a team, its team_id."""

    __slots__ = ("role", "team_id")

    def __init__(self, role, team_id=None):
        self.role = role
        self.team_id = team_id

    @property
    def key(self):
        return self.role if self.role != "team" else "team:" + self.team_id


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS teams(team_id TEXT PRIMARY KEY, token TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS deployments(
    deployment_id TEXT PRIMARY KEY, team_id TEXT NOT NULL,
    criticality INTEGER NOT NULL, windows TEXT NOT NULL,
    initial_criticality INTEGER NOT NULL, initial_windows TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS deployment_changes(
    id INTEGER PRIMARY KEY AUTOINCREMENT, deployment_id TEXT NOT NULL,
    day INTEGER NOT NULL, criticality INTEGER NOT NULL, windows TEXT NOT NULL,
    accepted_seq INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS releases(
    ecosystem TEXT NOT NULL, package TEXT NOT NULL, version TEXT NOT NULL,
    day INTEGER NOT NULL, requires TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY(ecosystem, package, version));
CREATE TABLE IF NOT EXISTS advisories(
    advisory_id TEXT PRIMARY KEY, ecosystem TEXT NOT NULL,
    package TEXT NOT NULL, ranges TEXT NOT NULL,
    severity INTEGER NOT NULL, likelihood INTEGER NOT NULL,
    published_day INTEGER NOT NULL, exploited_day INTEGER,
    published_ranges TEXT NOT NULL, published_severity INTEGER NOT NULL,
    amended_day INTEGER, withdrawn_day INTEGER,
    accepted_seq INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS scans(
    id INTEGER PRIMARY KEY AUTOINCREMENT, deployment_id TEXT NOT NULL,
    day INTEGER NOT NULL, packages TEXT NOT NULL,
    accepted_seq INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS runs(
    deployment_id TEXT PRIMARY KEY, packages TEXT NOT NULL,
    last_scan_day INTEGER NOT NULL, last_scan_seq INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS exposures(
    id INTEGER PRIMARY KEY AUTOINCREMENT, deployment_id TEXT NOT NULL,
    advisory_id TEXT NOT NULL, ecosystem TEXT NOT NULL,
    package TEXT NOT NULL, version TEXT NOT NULL,
    opened_day INTEGER NOT NULL, closed_day INTEGER, fix_by INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS yanks(
    ecosystem TEXT NOT NULL, package TEXT NOT NULL, version TEXT NOT NULL,
    day INTEGER NOT NULL, PRIMARY KEY(ecosystem, package, version));
CREATE TABLE IF NOT EXISTS freezes(
    id INTEGER PRIMARY KEY AUTOINCREMENT, deployment_id TEXT NOT NULL,
    from_day INTEGER NOT NULL, until_day INTEGER NOT NULL, day INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS plans(
    day INTEGER PRIMARY KEY, slots INTEGER NOT NULL, upgrades TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tokens_ever(token TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS token_changes(
    id INTEGER PRIMARY KEY AUTOINCREMENT, day INTEGER NOT NULL,
    target TEXT NOT NULL, token TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS idempotency(
    caller TEXT NOT NULL, key TEXT NOT NULL, path TEXT NOT NULL,
    body TEXT NOT NULL, status INTEGER NOT NULL, response TEXT NOT NULL,
    PRIMARY KEY(caller, key));
CREATE TABLE IF NOT EXISTS request_log(
    seq INTEGER PRIMARY KEY AUTOINCREMENT, day INTEGER NOT NULL,
    kind TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS advisory_amendments(
    id INTEGER PRIMARY KEY AUTOINCREMENT, advisory_id TEXT NOT NULL,
    day INTEGER NOT NULL, ranges TEXT, severity INTEGER,
    accepted_seq INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS advisory_withdrawals(
    id INTEGER PRIMARY KEY AUTOINCREMENT, advisory_id TEXT NOT NULL,
    day INTEGER NOT NULL, accepted_seq INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS exploit_flags(
    id INTEGER PRIMARY KEY AUTOINCREMENT, advisory_id TEXT NOT NULL,
    day INTEGER NOT NULL, exploited_day INTEGER NOT NULL,
    accepted_seq INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS acceptances(
    id INTEGER PRIMARY KEY AUTOINCREMENT, deployment_id TEXT NOT NULL,
    advisory_id TEXT NOT NULL, from_day INTEGER NOT NULL,
    until_day INTEGER NOT NULL, day INTEGER NOT NULL,
    accepted_seq INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS idx_exposures_open
    ON exposures(closed_day, deployment_id, advisory_id);
CREATE INDEX IF NOT EXISTS idx_exposures_dep
    ON exposures(deployment_id, closed_day);
CREATE INDEX IF NOT EXISTS idx_advisories_pkg ON advisories(ecosystem, package);
CREATE INDEX IF NOT EXISTS idx_releases_pkg ON releases(ecosystem, package);
CREATE INDEX IF NOT EXISTS idx_freezes_dep ON freezes(deployment_id, from_day, until_day);
CREATE INDEX IF NOT EXISTS idx_scans_dep_day ON scans(deployment_id, day, accepted_seq);
CREATE INDEX IF NOT EXISTS idx_amendments_adv
    ON advisory_amendments(advisory_id, day, accepted_seq);
CREATE INDEX IF NOT EXISTS idx_acceptances_pair
    ON acceptances(deployment_id, advisory_id, from_day, until_day);
"""

ALL_TABLES = (
    "meta", "teams", "deployments", "deployment_changes", "releases",
    "advisories", "scans", "runs", "exposures", "plans", "tokens_ever",
    "token_changes", "idempotency", "yanks", "freezes", "request_log",
    "advisory_amendments", "advisory_withdrawals", "exploit_flags",
    "acceptances",
)


def fix_by_for(severity, opened_day):
    if severity >= 90:
        return opened_day + 7
    if severity >= 70:
        return opened_day + 30
    if severity >= 40:
        return opened_day + 90
    return opened_day + 180


class Service:
    def __init__(self, data_dir):
        os.makedirs(data_dir, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(
            os.path.join(data_dir, "state.db"), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute("PRAGMA busy_timeout=30000")
        self._db.executescript(SCHEMA)
        for key, default in (("highest_day", "0"), ("feed_token", ""),
                             ("scanner_token", ""), ("ops_token", ""),
                             ("history_floor", "0"), ("known_floor", "0"),
                             ("scan_floor", "0")):
            self._db.execute(
                "INSERT OR IGNORE INTO meta(key,value) VALUES(?,?)", (key, default))
        self._db.commit()
        self._version = 0
        self._summary_cache = None
        self._requires_cache = {}

    def _bump_version(self):
        self._version += 1
        self._summary_cache = None
        self._requires_cache.clear()

    # -- meta ------------------------------------------------------------- #
    def _get_meta(self, key, default=None):
        row = self._db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row is not None else default

    def _set_meta(self, key, value):
        self._db.execute(
            "INSERT INTO meta(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

    def highest_day(self):
        with self._lock:
            return int(self._get_meta("highest_day", "0"))

    def _check_stale(self, day):
        if day < int(self._get_meta("highest_day", "0")):
            raise ApiError(409, "stale_time", "day is lower than the highest accepted day")

    def _accept_day(self, day):
        if day > int(self._get_meta("highest_day", "0")):
            self._set_meta("highest_day", day)

    # -- auth ------------------------------------------------------------- #
    def resolve_caller(self, token):
        with self._lock:
            if not token:
                return None
            row = self._db.execute(
                "SELECT team_id FROM teams WHERE token=?", (token,)).fetchone()
            if row is not None:
                return Caller("team", row["team_id"])
            if token == self._get_meta("feed_token"):
                return Caller("feed")
            if token == self._get_meta("scanner_token"):
                return Caller("scanner")
            if token == self._get_meta("ops_token"):
                return Caller("ops")
            return None

    # -- request helpers -------------------------------------------------- #
    def _parse_body(self, raw):
        if not raw:
            _vf("a JSON body is required")

        def bad_constant(text):
            raise ValueError(text)

        try:
            data = json.loads(raw.decode("utf-8"), parse_constant=bad_constant)
        except (UnicodeDecodeError, ValueError):
            _vf("body is not valid JSON")
        if not isinstance(data, dict):
            _vf("body must be a JSON object")
        return data

    def _idempotency_replay(self, caller, key, path, body):
        if not isinstance(key, str) or not 1 <= len(key) <= 200:
            _vf("Idempotency-Key must be 1 to 200 characters")
        canonical = canonical_json(body)
        row = self._db.execute(
            "SELECT path,body,status,response FROM idempotency "
            "WHERE caller=? AND key=?", (caller.key, key)).fetchone()
        if row is None:
            return None, canonical
        if row["path"] == path and row["body"] == canonical:
            return (row["status"], json.loads(row["response"])), canonical
        raise ApiError(409, "idempotency_key_reuse",
                       "this Idempotency-Key was used for a different request")

    def _idempotency_store(self, caller, key, path, canonical, status, payload):
        self._db.execute(
            "INSERT INTO idempotency(caller,key,path,body,status,response) "
            "VALUES(?,?,?,?,?,?)",
            (caller.key, key, path, canonical, status, canonical_json(payload)))

    def _mutate(self, caller, key, path, body, apply, kind="state"):
        """Run one idempotent change: replay, or apply and record atomically."""
        replay, canonical = self._idempotency_replay(caller, key, path, body)
        if replay is not None:
            return replay
        try:
            with self._db:
                day = body.get("day") if isinstance(body, dict) else None
                if type(day) is not int:
                    day = int(self._get_meta("highest_day", "0"))
                self._db.execute(
                    "INSERT INTO request_log(day,kind) VALUES(?,?)", (day, kind))
                self._pending_seq = self._db.execute(
                    "SELECT last_insert_rowid()").fetchone()[0]
                status, payload = apply(body)
                self._bump_version()
                self._idempotency_store(caller, key, path, canonical, status, payload)
        except ApiError as exc:
            with self._db:
                self._idempotency_store(
                    caller, key, path, canonical, exc.status, exc.body())
            raise
        return status, payload

    # -- lookup helpers --------------------------------------------------- #
    def _advisory_row_or_404(self, advisory_id):
        row = self._db.execute(
            "SELECT * FROM advisories WHERE advisory_id=?", (advisory_id,)).fetchone()
        if row is None:
            _not_found("unknown advisory")
        return row

    def _advisory_dict_from_row(self, row):
        return {
            "advisory_id": row["advisory_id"],
            "ecosystem": row["ecosystem"],
            "package": row["package"],
            "ranges": json.loads(row["ranges"]),
            "severity": row["severity"],
            "likelihood": row["likelihood"],
            "published_day": row["published_day"],
            "exploited_day": row["exploited_day"],
            "amended_day": row["amended_day"],
            "withdrawn_day": row["withdrawn_day"],
        }

    def _deployment_row_or_404(self, deployment_id, caller=None):
        row = self._db.execute(
            "SELECT * FROM deployments WHERE deployment_id=?",
            (deployment_id,)).fetchone()
        if row is None:
            _not_found("unknown deployment")
        if caller is not None and caller.role == "team" and row["team_id"] != caller.team_id:
            _not_found("unknown deployment")
        return row

    def _deployment_dict(self, row):
        run = self._db.execute(
            "SELECT packages,last_scan_day FROM runs WHERE deployment_id=?",
            (row["deployment_id"],)).fetchone()
        packages = json.loads(run["packages"]) if run is not None else []
        packages.sort(key=lambda item: (item["ecosystem"], item["package"]))
        return {
            "deployment_id": row["deployment_id"],
            "team_id": row["team_id"],
            "criticality": row["criticality"],
            "windows": json.loads(row["windows"]),
            "packages": packages,
            "last_scan_day": run["last_scan_day"] if run is not None else None,
        }

    def _release_requires(self, ecosystem, package, version_text):
        cache_key = (ecosystem, package, version_text)
        if cache_key in self._requires_cache:
            return self._requires_cache[cache_key]
        try:
            wanted = version_key(ecosystem, version_text)
        except VersionError:
            result = []
        else:
            result = []
            rows = self._db.execute(
                "SELECT version,requires FROM releases "
                "WHERE ecosystem=? AND package=?",
                (ecosystem, package)).fetchall()
            for row in rows:
                try:
                    if version_key(ecosystem, row["version"]) == wanted:
                        result = json.loads(row["requires"])
                        break
                except VersionError:
                    continue
        self._requires_cache[cache_key] = result
        return result

    def _via_for(self, ecosystem, package, runs):
        """Top-level packages that reach this package in its ecosystem."""
        nodes = {pkg for (eco, pkg) in runs if eco == ecosystem}
        if package not in nodes:
            return []
        incoming = {pkg: 0 for pkg in nodes}
        reverse = {pkg: [] for pkg in nodes}
        for requiring in nodes:
            requires = self._release_requires(
                ecosystem, requiring, runs[(ecosystem, requiring)])
            for requirement in requires:
                required = requirement["package"]
                if required in nodes and required != requiring:
                    incoming[required] += 1
                    reverse[required].append(requiring)
        top = {pkg for pkg in nodes if incoming[pkg] == 0}
        reachable = set()
        stack = [package]
        while stack:
            current = stack.pop()
            if current in reachable:
                continue
            reachable.add(current)
            stack.extend(reverse[current])
        return sorted(top & reachable)

    def _runs_by_deployment(self):
        result = {}
        for row in self._db.execute("SELECT deployment_id,packages FROM runs"):
            result[row["deployment_id"]] = {
                (item["ecosystem"], item["package"]): item["version"]
                for item in json.loads(row["packages"])}
        return result

    def _runs_at(self, day):
        result = {}
        scan_days = {}
        rows = self._db.execute(
            "SELECT s.deployment_id,s.packages,s.day FROM scans s "
            "WHERE s.day <= ? AND s.id = ("
            "  SELECT s2.id FROM scans s2 "
            "  WHERE s2.deployment_id=s.deployment_id AND s2.day <= ? "
            "  ORDER BY s2.day DESC, s2.id DESC LIMIT 1)",
            (day, day)).fetchall()
        for row in rows:
            result[row["deployment_id"]] = {
                (item["ecosystem"], item["package"]): item["version"]
                for item in json.loads(row["packages"])}
            scan_days[row["deployment_id"]] = row["day"]
        return result, scan_days

    def _criticality_at(self, day, cut=None):
        result = {}
        clause, extra = self._view_clause(cut, "c.")
        params = [day]
        if cut is not None:
            params.extend(extra)
        rows = self._db.execute(
            "SELECT d.deployment_id,d.initial_criticality,"
            " (SELECT c.criticality FROM deployment_changes c "
            "  WHERE c.deployment_id=d.deployment_id AND c.day <= ? "
            "  AND " + clause +
            "  ORDER BY c.day DESC, c.id DESC LIMIT 1) AS changed "
            "FROM deployments d", params).fetchall()
        for row in rows:
            result[row["deployment_id"]] = (
                row["changed"] if row["changed"] is not None
                else row["initial_criticality"])
        return result

    def _parse_as_of(self, query):
        if "as_of" not in query:
            return None
        raw = query["as_of"][0]
        if not re.fullmatch(r"[0-9]+", raw):
            _vf("as_of must be an integer day")
        day = int(raw)
        highest = int(self._get_meta("highest_day", "0"))
        floor = int(self._get_meta("history_floor", "0"))
        if day < floor or day > highest:
            _vf("as_of must be at least the imported history floor and at "
                "most the highest accepted day")
        return day

    def _deployment_dict_at(self, row, day):
        change = self._db.execute(
            "SELECT criticality,windows FROM deployment_changes "
            "WHERE deployment_id=? AND day <= ? "
            "ORDER BY day DESC, id DESC LIMIT 1",
            (row["deployment_id"], day)).fetchone()
        if change is not None:
            criticality = change["criticality"]
            windows = json.loads(change["windows"])
        else:
            criticality = row["initial_criticality"]
            windows = json.loads(row["initial_windows"])
        scan = self._db.execute(
            "SELECT packages,day FROM scans WHERE deployment_id=? AND day <= ? "
            "ORDER BY day DESC, id DESC LIMIT 1",
            (row["deployment_id"], day)).fetchone()
        packages = json.loads(scan["packages"]) if scan is not None else []
        packages.sort(key=lambda item: (item["ecosystem"], item["package"]))
        return {
            "deployment_id": row["deployment_id"],
            "team_id": row["team_id"],
            "criticality": criticality,
            "windows": windows,
            "packages": packages,
            "last_scan_day": scan["day"] if scan is not None else None,
        }

    def _open_exposures_for_advisory(self, advisory_id, ecosystem, package,
                                     ranges, severity, day):
        rows = self._db.execute("SELECT deployment_id,packages FROM runs").fetchall()
        for row in rows:
            packages = {(item["ecosystem"], item["package"]): item["version"]
                        for item in json.loads(row["packages"])}
            raw_version = packages.get((ecosystem, package))
            if raw_version is None:
                continue
            version = version_key(ecosystem, raw_version)
            if not key_in_ranges(version, ranges):
                continue
            existing = self._db.execute(
                "SELECT 1 FROM exposures WHERE deployment_id=? AND advisory_id=? "
                "AND closed_day IS NULL",
                (row["deployment_id"], advisory_id)).fetchone()
            if existing is not None:
                continue
            self._db.execute(
                "INSERT INTO exposures(deployment_id,advisory_id,ecosystem,package,"
                "version,opened_day,closed_day,fix_by) "
                "VALUES(?,?,?,?,?,?,NULL,?)",
                (row["deployment_id"], advisory_id, ecosystem, package,
                 raw_version, day, fix_by_for(severity, day)))

    def _sync_exposures(self, deployment_id, day):
        run = self._db.execute(
            "SELECT packages FROM runs WHERE deployment_id=?",
            (deployment_id,)).fetchone()
        packages = {}
        if run is not None:
            packages = {(item["ecosystem"], item["package"]): item["version"]
                        for item in json.loads(run["packages"])}
        open_rows = self._db.execute(
            "SELECT * FROM exposures WHERE deployment_id=? AND closed_day IS NULL",
            (deployment_id,)).fetchall()
        still_open = set()
        for row in open_rows:
            advisory = self._advisory_row_or_404(row["advisory_id"])
            raw_version = packages.get((advisory["ecosystem"], advisory["package"]))
            version = (version_key(advisory["ecosystem"], raw_version)
                       if raw_version is not None else None)
            _, ranges = parse_ranges(json.loads(advisory["ranges"]),
                                     advisory["ecosystem"])
            if version is not None and key_in_ranges(version, ranges):
                if raw_version != row["version"]:
                    self._db.execute(
                        "UPDATE exposures SET version=? WHERE id=?",
                        (raw_version, row["id"]))
                still_open.add(row["advisory_id"])
            else:
                self._db.execute(
                    "UPDATE exposures SET closed_day=? WHERE id=?", (day, row["id"]))
        for advisory_row in self._db.execute("SELECT * FROM advisories").fetchall():
            raw_version = packages.get(
                (advisory_row["ecosystem"], advisory_row["package"]))
            if raw_version is None:
                continue
            version = version_key(advisory_row["ecosystem"], raw_version)
            _, ranges = parse_ranges(json.loads(advisory_row["ranges"]),
                                     advisory_row["ecosystem"])
            if advisory_row["advisory_id"] in still_open:
                continue
            if not key_in_ranges(version, ranges):
                continue
            self._db.execute(
                "INSERT INTO exposures(deployment_id,advisory_id,ecosystem,package,"
                "version,opened_day,closed_day,fix_by) "
                "VALUES(?,?,?,?,?,?,NULL,?)",
                (deployment_id, advisory_row["advisory_id"],
                 advisory_row["ecosystem"], advisory_row["package"], raw_version,
                 day, fix_by_for(advisory_row["severity"], day)))


    # -- stage 4: time-aware state ------------------------------------- #
    def _check_scan_stale(self, day):
        highest = int(self._get_meta("highest_day", "0"))
        floor = int(self._get_meta("scan_floor", "0"))
        if day < floor or day < highest - 14:
            raise ApiError(409, "stale_time",
                           "scan day is too far behind the highest accepted day")

    def _advisory_current_state(self, row):
        return {
            "ecosystem": row["ecosystem"],
            "package": row["package"],
            "ranges": json.loads(row["ranges"]),
            "severity": row["severity"],
            "published_day": row["published_day"],
            "withdrawn_day": row["withdrawn_day"],
        }

    def _runs_current(self, deployment_id):
        row = self._db.execute(
            "SELECT packages FROM runs WHERE deployment_id=?",
            (deployment_id,)).fetchone()
        if row is None:
            return {}
        return {(item["ecosystem"], item["package"]): item["version"]
                for item in json.loads(row["packages"])}

    def _open_row(self, deployment_id, advisory_id):
        return self._db.execute(
            "SELECT * FROM exposures WHERE deployment_id=? AND advisory_id=? "
            "AND closed_day IS NULL", (deployment_id, advisory_id)).fetchone()

    def _pair_held(self, runs, advisory_state, day):
        if advisory_state["published_day"] > day:
            return False
        withdrawn = advisory_state["withdrawn_day"]
        if withdrawn is not None and withdrawn <= day:
            return False
        version = runs.get((advisory_state["ecosystem"], advisory_state["package"]))
        if version is None:
            return False
        try:
            key = version_key(advisory_state["ecosystem"], version)
            _, ranges = parse_ranges(advisory_state["ranges"],
                                     advisory_state["ecosystem"])
        except (VersionError, ApiError):
            return False
        return key_in_ranges(key, ranges)

    def _sync_deployment_current(self, deployment_id, day, old_packages, new_packages):
        old_runs = {(item["ecosystem"], item["package"]): item["version"]
                    for item in old_packages}
        new_runs = {(item["ecosystem"], item["package"]): item["version"]
                    for item in new_packages}
        affected = set(old_runs) | set(new_runs)
        if not affected:
            return
        open_rows = {
            row["advisory_id"]: row
            for row in self._db.execute(
                "SELECT * FROM exposures WHERE deployment_id=? AND closed_day IS NULL",
                (deployment_id,))}
        for row in self._db.execute("SELECT * FROM advisories"):
            package = (row["ecosystem"], row["package"])
            if package not in affected:
                continue
            state = self._advisory_current_state(row)
            version = new_runs.get(package)
            existing = open_rows.get(row["advisory_id"])
            if self._pair_held(new_runs, state, day):
                if existing is not None:
                    if version != existing["version"]:
                        self._db.execute(
                            "UPDATE exposures SET version=? WHERE id=?",
                            (version, existing["id"]))
                else:
                    self._db.execute(
                        "INSERT INTO exposures(deployment_id,advisory_id,ecosystem,"
                        "package,version,opened_day,closed_day,fix_by) "
                        "VALUES(?,?,?,?,?,?,NULL,?)",
                        (deployment_id, row["advisory_id"], row["ecosystem"],
                         row["package"], version, day,
                         fix_by_for(row["severity"], day)))
            elif existing is not None:
                self._db.execute(
                    "UPDATE exposures SET closed_day=? WHERE id=?",
                    (day, existing["id"]))

    def _scan_events(self, deployment_id):
        return self._db.execute(
            "SELECT day,accepted_seq,packages FROM scans WHERE deployment_id=? "
            "ORDER BY day, accepted_seq", (deployment_id,)).fetchall()

    def _advisory_events(self, advisory_id, through=None, cut=None, state_row=None):
        events = []
        row = state_row if state_row is not None else self._db.execute(
            "SELECT * FROM advisories WHERE advisory_id=?", (advisory_id,)).fetchone()
        if row is None:
            return events
        if through is not None and row["published_day"] > through:
            return events
        events.append((row["published_day"], row["accepted_seq"], "publish",
                       row["published_ranges"], row["published_severity"]))
        clause, extra = self._view_clause(cut)
        day_clause = "" if through is None else " AND day<=?"
        params_base = [advisory_id] + ([] if through is None else [through])
        params = params_base + (extra if cut is not None else [])
        for amendment in self._db.execute(
                "SELECT day,accepted_seq,ranges,severity FROM advisory_amendments "
                "WHERE advisory_id=? " + day_clause + " AND " + clause +
                " ORDER BY day, accepted_seq", params):
            events.append((amendment["day"], amendment["accepted_seq"], "amend",
                           amendment["ranges"], amendment["severity"]))
        for withdrawal in self._db.execute(
                "SELECT day,accepted_seq FROM advisory_withdrawals "
                "WHERE advisory_id=? " + day_clause + " AND " + clause +
                " ORDER BY day, accepted_seq", params):
            events.append((withdrawal["day"], withdrawal["accepted_seq"],
                           "withdraw", None, None))
        events.sort(key=lambda event: (event[0], event[1]))
        return events

    def _merge_pair_events(self, deployment_id, row, through=None, cut=None):
        package = row["package"]
        events = []
        for scan in self._scan_events(deployment_id):
            if through is not None and scan["day"] > through:
                continue
            if cut is not None and not (scan["accepted_seq"] == 0
                                       or scan["accepted_seq"] <= cut):
                continue
            version = None
            for item in json.loads(scan["packages"]):
                if (item["ecosystem"], item["package"]) == (row["ecosystem"], package):
                    version = item["version"]
                    break
            events.append((scan["day"], scan["accepted_seq"], "scan", version, None))
        events.extend(self._advisory_events(
            row["advisory_id"], through=through, cut=cut, state_row=row))
        events.sort(key=lambda event: (event[0], event[1]))
        active = False
        ranges = None
        severity = None
        run_version = None
        held = False
        opened = None
        closed = None
        for event_day, _seq, kind, value, extra in events:
            if kind == "scan":
                run_version = value
            elif kind == "publish":
                active = True
                ranges = json.loads(value)
                severity = extra
            elif kind == "amend":
                if value is not None:
                    ranges = json.loads(value)
                if extra is not None:
                    severity = extra
            elif kind == "withdraw":
                active = False
            is_held = False
            if active and ranges is not None and run_version is not None:
                try:
                    _, parsed = parse_ranges(ranges, row["ecosystem"])
                    is_held = key_in_ranges(
                        version_key(row["ecosystem"], run_version), parsed)
                except VersionError:
                    is_held = False
            if is_held and not held:
                opened = event_day
                closed = None
            if not is_held and held:
                closed = event_day
            held = is_held
        return {"held": held, "opened_day": opened, "version": run_version,
                "closed_day": closed, "severity": severity}

    def _pair_current_hold(self, deployment_id, advisory_id):
        row = self._db.execute("SELECT * FROM advisories WHERE advisory_id=?",
                               (advisory_id,)).fetchone()
        if row is None:
            return None
        return self._merge_pair_events(deployment_id, row)

    def _recompute_deployment_current(self, deployment_id):
        for row in self._db.execute("SELECT * FROM advisories"):
            state = self._merge_pair_events(deployment_id, row)
            existing = self._open_row(deployment_id, row["advisory_id"])
            if state["held"] and state["opened_day"] is not None:
                opened = state["opened_day"]
                if existing is not None:
                    if (state["version"] != existing["version"]
                            or opened != existing["opened_day"]):
                        self._db.execute(
                            "UPDATE exposures SET version=?,opened_day=?,fix_by=? "
                            "WHERE id=?",
                            (state["version"], opened,
                             fix_by_for(row["severity"], opened),
                             existing["id"]))
                else:
                    self._db.execute(
                        "INSERT INTO exposures(deployment_id,advisory_id,ecosystem,"
                        "package,version,opened_day,closed_day,fix_by) "
                        "VALUES(?,?,?,?,?,?,NULL,?)",
                        (deployment_id, row["advisory_id"], row["ecosystem"],
                         row["package"], state["version"], opened,
                         fix_by_for(row["severity"], opened)))
            elif existing is not None:
                closed = state["closed_day"]
                if closed is None:
                    closed = int(self._get_meta("highest_day", "0"))
                self._db.execute(
                    "UPDATE exposures SET closed_day=? WHERE id=?",
                    (closed, existing["id"]))

    def _sync_advisory_current(self, advisory_id, day):
        row = self._db.execute("SELECT * FROM advisories WHERE advisory_id=?",
                               (advisory_id,)).fetchone()
        if row is None:
            return
        state = self._advisory_current_state(row)
        open_rows = {
            item["deployment_id"]: item
            for item in self._db.execute(
                "SELECT * FROM exposures WHERE advisory_id=? AND closed_day IS NULL",
                (advisory_id,))}
        for deployment in self._db.execute("SELECT deployment_id FROM deployments"):
            deployment_id = deployment["deployment_id"]
            runs = self._runs_current(deployment_id)
            existing = open_rows.get(deployment_id)
            version = runs.get((state["ecosystem"], state["package"]))
            if self._pair_held(runs, state, day):
                if existing is not None:
                    if version != existing["version"]:
                        self._db.execute(
                            "UPDATE exposures SET version=? WHERE id=?",
                            (version, existing["id"]))
                else:
                    self._db.execute(
                        "INSERT INTO exposures(deployment_id,advisory_id,ecosystem,"
                        "package,version,opened_day,closed_day,fix_by) "
                        "VALUES(?,?,?,?,?,?,NULL,?)",
                        (deployment_id, advisory_id, state["ecosystem"],
                         state["package"], version, day,
                         fix_by_for(state["severity"], day)))
            elif existing is not None:
                self._db.execute(
                    "UPDATE exposures SET closed_day=? WHERE id=?",
                    (day, existing["id"]))

    def _close_advisory_exposures(self, advisory_id, day):
        self._db.execute(
            "UPDATE exposures SET closed_day=? WHERE advisory_id=? "
            "AND closed_day IS NULL", (day, advisory_id))

    def _acceptance_until(self, deployment_id, advisory_id, day, cut=None):
        clause, extra = self._view_clause(cut)
        sql = ("SELECT MAX(until_day) AS until_day FROM acceptances "
               "WHERE deployment_id=? AND advisory_id=? AND from_day<=? "
               "AND until_day>=? AND " + clause)
        params = [deployment_id, advisory_id, day, day]
        if cut is not None:
            params.extend(extra)
        row = self._db.execute(sql, params).fetchone()
        return row["until_day"] if row is not None else None

    def _known_cut(self, known):
        row = self._db.execute(
            "SELECT MIN(seq) AS first_seq FROM request_log WHERE day > ?",
            (known,)).fetchone()
        if row is not None and row["first_seq"] is not None:
            return row["first_seq"] - 1
        row = self._db.execute("SELECT MAX(seq) AS last_seq FROM request_log").fetchone()
        if row is not None and row["last_seq"] is not None:
            return row["last_seq"]
        return 0

    def _view_clause(self, cut, prefix=""):
        column = prefix + "accepted_seq"
        if cut is None:
            return "1=1", []
        return "(%s=0 OR %s<=?)" % (column, column), [cut]

    def _runs_at_view(self, day, cut):
        clause, extra = self._view_clause(cut)
        sql = ("SELECT deployment_id,packages,day,accepted_seq FROM scans "
               "WHERE day<=? AND " + clause +
               " ORDER BY deployment_id, day, accepted_seq")
        params = [day]
        if cut is not None:
            params.extend(extra)
        runs = {}
        scan_days = {}
        for row in self._db.execute(sql, params):
            runs[row["deployment_id"]] = {
                (item["ecosystem"], item["package"]): item["version"]
                for item in json.loads(row["packages"])}
            scan_days[row["deployment_id"]] = row["day"]
        return runs, scan_days

    def _scan_history_at_view(self, day, cut):
        """Runs at the view plus every scan event, parsed once per scan."""
        clause, extra = self._view_clause(cut)
        sql = ("SELECT deployment_id,packages,day,accepted_seq FROM scans "
               "WHERE day<=? AND " + clause +
               " ORDER BY deployment_id, day, accepted_seq")
        params = [day]
        if cut is not None:
            params.extend(extra)
        history = {}
        runs = {}
        for row in self._db.execute(sql, params):
            parsed = {}
            for item in json.loads(row["packages"]):
                try:
                    parsed[(item["ecosystem"], item["package"])] = (
                        item["version"],
                        version_key(item["ecosystem"], item["version"]))
                except VersionError:
                    continue
            deployment_id = row["deployment_id"]
            history.setdefault(deployment_id, []).append(
                (row["day"], row["accepted_seq"], parsed))
            runs[deployment_id] = parsed
        return runs, history

    def _advisory_event_map(self, day, cut):
        """Every advisory event at the view, with ranges parsed once."""
        clause, extra = self._view_clause(cut)
        params = [day]
        if cut is not None:
            params.extend(extra)
        events = {}
        ecosystem_of = {}
        for row in self._db.execute(
                "SELECT advisory_id,ecosystem,published_day,accepted_seq,"
                "published_ranges,published_severity FROM advisories"):
            advisory_id = row["advisory_id"]
            ecosystem_of[advisory_id] = row["ecosystem"]
            if row["published_day"] > day:
                continue
            try:
                _, bounds = parse_ranges(
                    json.loads(row["published_ranges"]), row["ecosystem"])
            except (VersionError, ApiError):
                bounds = []
            events.setdefault(advisory_id, []).append(
                (row["published_day"], row["accepted_seq"], "publish",
                 bounds, row["published_severity"]))
        for row in self._db.execute(
                "SELECT advisory_id,day,accepted_seq,ranges,severity "
                "FROM advisory_amendments WHERE day<=? AND " + clause +
                " ORDER BY advisory_id, day, accepted_seq", params):
            advisory_id = row["advisory_id"]
            ecosystem = ecosystem_of.get(advisory_id)
            if ecosystem is None:
                continue
            bounds = None
            if row["ranges"] is not None:
                try:
                    _, bounds = parse_ranges(
                        json.loads(row["ranges"]), ecosystem)
                except (VersionError, ApiError):
                    bounds = []
            events.setdefault(advisory_id, []).append(
                (row["day"], row["accepted_seq"], "amend",
                 bounds, row["severity"]))
        for row in self._db.execute(
                "SELECT advisory_id,day,accepted_seq FROM advisory_withdrawals "
                "WHERE day<=? AND " + clause +
                " ORDER BY advisory_id, day, accepted_seq", params):
            events.setdefault(row["advisory_id"], []).append(
                (row["day"], row["accepted_seq"], "withdraw", None, None))
        for entries in events.values():
            entries.sort(key=lambda event: (event[0], event[1]))
        return events

    def _pair_opened_day(self, scans, advisory_events, ecosystem, package):
        """Day the current held interval began, or None when not held."""
        i = j = 0
        active = False
        bounds = None
        run_key = None
        held = False
        opened = None
        while i < len(scans) or j < len(advisory_events):
            if j >= len(advisory_events) or (
                    i < len(scans)
                    and (scans[i][0], scans[i][1])
                    <= (advisory_events[j][0], advisory_events[j][1])):
                event_day, _seq, packages = scans[i]
                i += 1
                entry = packages.get((ecosystem, package))
                run_key = entry[1] if entry is not None else None
            else:
                event_day, _seq, kind, event_bounds, _severity = \
                    advisory_events[j]
                j += 1
                if kind == "publish":
                    active = True
                    bounds = event_bounds
                elif kind == "amend":
                    if event_bounds is not None:
                        bounds = event_bounds
                else:
                    active = False
            is_held = (active and bounds is not None and run_key is not None
                       and key_in_ranges(run_key, bounds))
            if is_held and not held:
                opened = event_day
            held = is_held
        return opened if held else None

    def _advisory_states_at_view(self, day, cut):
        states = {}
        clause, extra = self._view_clause(cut)
        for row in self._db.execute("SELECT * FROM advisories"):
            if cut is not None and not (row["accepted_seq"] == 0
                                        or row["accepted_seq"] <= cut):
                continue
            if row["published_day"] > day:
                continue
            ranges = json.loads(row["published_ranges"])
            severity = row["published_severity"]
            amend_params = [row["advisory_id"], day]
            if cut is not None:
                amend_params.extend(extra)
            range_row = self._db.execute(
                "SELECT ranges FROM advisory_amendments WHERE advisory_id=? "
                "AND day<=? AND ranges IS NOT NULL AND " + clause +
                " ORDER BY day DESC, accepted_seq DESC LIMIT 1",
                amend_params).fetchone()
            if range_row is not None:
                ranges = json.loads(range_row["ranges"])
            severity_row = self._db.execute(
                "SELECT severity FROM advisory_amendments WHERE advisory_id=? "
                "AND day<=? AND severity IS NOT NULL AND " + clause +
                " ORDER BY day DESC, accepted_seq DESC LIMIT 1",
                amend_params).fetchone()
            if severity_row is not None:
                severity = severity_row["severity"]
            withdrawn = None
            withdraw_params = [row["advisory_id"], day]
            if cut is not None:
                withdraw_params.extend(extra)
            withdrawal = self._db.execute(
                "SELECT day FROM advisory_withdrawals WHERE advisory_id=? "
                "AND day<=? AND " + clause +
                " ORDER BY day DESC, accepted_seq DESC LIMIT 1",
                withdraw_params).fetchone()
            if withdrawal is not None:
                withdrawn = withdrawal["day"]
            exploited = None
            exploit_params = [row["advisory_id"]]
            if cut is not None:
                exploit_params.extend(extra)
            flag = self._db.execute(
                "SELECT exploited_day FROM exploit_flags WHERE advisory_id=? "
                "AND " + clause + " ORDER BY accepted_seq DESC LIMIT 1",
                exploit_params).fetchone()
            if flag is not None:
                exploited = flag["exploited_day"]
            states[row["advisory_id"]] = {
                "ecosystem": row["ecosystem"],
                "package": row["package"],
                "ranges": ranges,
                "severity": severity,
                "published_day": row["published_day"],
                "withdrawn_day": withdrawn,
                "exploited_day": exploited,
            }
        return states

    def _pair_state_at(self, deployment_id, advisory_id, day, cut):
        row = self._db.execute("SELECT * FROM advisories WHERE advisory_id=?",
                               (advisory_id,)).fetchone()
        if row is None:
            return None
        if cut is not None and not (row["accepted_seq"] == 0
                                    or row["accepted_seq"] <= cut):
            return None
        return self._merge_pair_events(
            deployment_id, row, through=day, cut=cut)

    # -- test endpoints --------------------------------------------------- #
    def reset(self, raw_body):
        with self._lock:
            body = self._parse_body(raw_body)
            values = validate_reset(body)
            with self._db:
                for table in ALL_TABLES:
                    self._db.execute("DELETE FROM " + table)
                for team in values["teams"]:
                    self._db.execute(
                        "INSERT INTO teams(team_id,token) VALUES(?,?)",
                        (team["team_id"], team["token"]))
                for deployment in values["deployments"]:
                    self._db.execute(
                        "INSERT INTO deployments(deployment_id,team_id,criticality,"
                        "windows,initial_criticality,initial_windows) "
                        "VALUES(?,?,?,?,?,?)",
                        (deployment["deployment_id"], deployment["team_id"],
                         deployment["criticality"],
                         canonical_json(deployment["windows"]),
                         deployment["criticality"],
                         canonical_json(deployment["windows"])))
                self._set_meta("feed_token", values["feed_token"])
                self._set_meta("scanner_token", values["scanner_token"])
                self._set_meta("ops_token", values["ops_token"])
                self._set_meta("highest_day", 0)
                self._set_meta("history_floor", 0)
                self._set_meta("known_floor", 0)
                self._set_meta("scan_floor", 0)
                for token in [values["feed_token"], values["scanner_token"],
                              values["ops_token"]] + [
                                  team["token"] for team in values["teams"]]:
                    self._db.execute(
                        "INSERT OR IGNORE INTO tokens_ever(token) VALUES(?)", (token,))
                self._bump_version()
            return None

    # -- feed ------------------------------------------------------------- #
    def post_release(self, caller, raw_body, idem_key, path):
        with self._lock:
            body = self._parse_body(raw_body)
            values = validate_release(body)

            def apply(_body):
                self._check_stale(values["day"])
                ecosystem = values["ecosystem"]
                wanted = version_key(ecosystem, values["version"])
                existing = self._db.execute(
                    "SELECT version FROM releases WHERE ecosystem=? AND package=?",
                    (ecosystem, values["package"])).fetchall()
                for row in existing:
                    if version_key(ecosystem, row["version"]) == wanted:
                        raise ApiError(409, "already_released",
                                       "package and version already released")
                self._db.execute(
                    "INSERT INTO releases(ecosystem,package,version,day,requires) "
                    "VALUES(?,?,?,?,?)",
                    (ecosystem, values["package"], values["version"],
                     values["day"], canonical_json(values["requires"])))
                self._accept_day(values["day"])
                return 201, {"release": {
                    "ecosystem": ecosystem,
                    "package": values["package"],
                    "version": values["version"],
                    "requires": values["requires"],
                    "day": values["day"],
                }}

            return self._mutate(caller, idem_key, path, body, apply)

    def post_advisory(self, caller, raw_body, idem_key, path):
        with self._lock:
            body = self._parse_body(raw_body)
            values = validate_advisory(body)

            def apply(_body):
                self._check_stale(values["day"])
                exists = self._db.execute(
                    "SELECT 1 FROM advisories WHERE advisory_id=?",
                    (values["advisory_id"],)).fetchone()
                if exists is not None:
                    raise ApiError(409, "already_exists", "advisory_id already exists")
                self._db.execute(
                    "INSERT INTO advisories(advisory_id,ecosystem,package,ranges,"
                    "severity,likelihood,published_day,exploited_day,"
                    "published_ranges,published_severity,amended_day,"
                    "withdrawn_day,accepted_seq) "
                    "VALUES(?,?,?,?,?,?,?,NULL,?,?,NULL,NULL,?)",
                    (values["advisory_id"], values["ecosystem"],
                     values["package"], canonical_json(values["ranges"]),
                     values["severity"], values["likelihood"], values["day"],
                     canonical_json(values["ranges"]), values["severity"],
                     self._pending_seq))
                self._sync_advisory_current(values["advisory_id"], values["day"])
                self._accept_day(values["day"])
                return 201, {"advisory": self._advisory_dict_from_row(
                    self._advisory_row_or_404(values["advisory_id"]))}

            return self._mutate(caller, idem_key, path, body, apply)

    def post_exploited(self, caller, advisory_id, raw_body, idem_key, path):
        with self._lock:
            self._advisory_row_or_404(advisory_id)
            body = self._parse_body(raw_body)
            values = validate_exploited(body)

            def apply(_body):
                self._check_stale(values["day"])
                row = self._advisory_row_or_404(advisory_id)
                if row["withdrawn_day"] is not None:
                    raise ApiError(409, "withdrawn", "advisory was withdrawn")
                if row["exploited_day"] is not None:
                    raise ApiError(409, "already_exploited",
                                   "advisory already flagged exploited")
                exploited_day = values["since"] if values["since"] is not None else values["day"]
                if exploited_day < row["published_day"]:
                    raise ApiError(409, "before_publication",
                                   "since is earlier than the publication day")
                self._db.execute(
                    "UPDATE advisories SET exploited_day=? WHERE advisory_id=?",
                    (exploited_day, advisory_id))
                self._db.execute(
                    "INSERT INTO exploit_flags(advisory_id,day,exploited_day,"
                    "accepted_seq) VALUES(?,?,?,?)",
                    (advisory_id, values["day"], exploited_day, self._pending_seq))
                self._accept_day(values["day"])
                return 200, {"advisory": self._advisory_dict_from_row(
                    self._advisory_row_or_404(advisory_id))}

            return self._mutate(caller, idem_key, path, body, apply)

# -- advisory revisions ---------------------------------------------- #
    def post_amendment(self, caller, advisory_id, raw_body, idem_key, path):
        with self._lock:
            row = self._advisory_row_or_404(advisory_id)
            body = self._parse_body(raw_body)
            values = validate_amendment(body, row["ecosystem"])

            def apply(_body):
                self._check_stale(values["day"])
                current = self._advisory_row_or_404(advisory_id)
                if current["withdrawn_day"] is not None:
                    raise ApiError(409, "withdrawn", "advisory was withdrawn")
                day = values["day"]
                ranges = values["ranges"]
                severity = values["severity"]
                self._db.execute(
                    "INSERT INTO advisory_amendments(advisory_id,day,ranges,"
                    "severity,accepted_seq) VALUES(?,?,?,?,?)",
                    (advisory_id, day,
                     canonical_json(ranges) if ranges is not None else None,
                     severity, self._pending_seq))
                new_ranges = ranges if ranges is not None else json.loads(current["ranges"])
                new_severity = severity if severity is not None else current["severity"]
                self._db.execute(
                    "UPDATE advisories SET ranges=?, severity=?, amended_day=? "
                    "WHERE advisory_id=?",
                    (canonical_json(new_ranges), new_severity, day, advisory_id))
                self._sync_advisory_current(advisory_id, day)
                self._accept_day(day)
                return 200, {"advisory": self._advisory_dict_from_row(
                    self._advisory_row_or_404(advisory_id))}

            return self._mutate(caller, idem_key, path, body, apply)

    def post_withdrawal(self, caller, advisory_id, raw_body, idem_key, path):
        with self._lock:
            self._advisory_row_or_404(advisory_id)
            body = self._parse_body(raw_body)
            values = validate_withdrawal(body)

            def apply(_body):
                self._check_stale(values["day"])
                current = self._advisory_row_or_404(advisory_id)
                if current["withdrawn_day"] is not None:
                    raise ApiError(409, "withdrawn", "advisory was withdrawn")
                day = values["day"]
                self._db.execute(
                    "INSERT INTO advisory_withdrawals(advisory_id,day,accepted_seq) "
                    "VALUES(?,?,?)", (advisory_id, day, self._pending_seq))
                self._db.execute(
                    "UPDATE advisories SET withdrawn_day=? WHERE advisory_id=?",
                    (day, advisory_id))
                self._close_advisory_exposures(advisory_id, day)
                self._accept_day(day)
                return 200, {"advisory": self._advisory_dict_from_row(
                    self._advisory_row_or_404(advisory_id))}

            return self._mutate(caller, idem_key, path, body, apply)

# -- tokens ----------------------------------------------------------- #
    def post_tokens(self, caller, raw_body, idem_key, path):
        with self._lock:
            body = self._parse_body(raw_body)
            values = validate_tokens(body)

            def apply(_body):
                self._check_stale(values["day"])
                team_id = values.get("team_id")
                if team_id is not None:
                    row = self._db.execute(
                        "SELECT 1 FROM teams WHERE team_id=?", (team_id,)).fetchone()
                    if row is None:
                        _not_found("unknown team")
                token = values["token"]
                taken = self._db.execute(
                    "SELECT 1 FROM tokens_ever WHERE token=?", (token,)).fetchone()
                if taken is None and token in (
                        self._get_meta("feed_token"),
                        self._get_meta("scanner_token"),
                        self._get_meta("ops_token")):
                    taken = True
                if taken is not None:
                    raise ApiError(409, "token_taken", "token is held or was held")
                role = values.get("role")
                if team_id is not None:
                    self._db.execute(
                        "UPDATE teams SET token=? WHERE team_id=?", (token, team_id))
                    target = "team:" + team_id
                    descriptor = {"team_id": team_id, "day": values["day"]}
                else:
                    self._set_meta(role + "_token", token)
                    target = role
                    descriptor = {"role": role, "day": values["day"]}
                self._db.execute(
                    "INSERT INTO tokens_ever(token) VALUES(?)", (token,))
                self._db.execute(
                    "INSERT INTO token_changes(day,target,token) VALUES(?,?,?)",
                    (values["day"], target, token))
                self._accept_day(values["day"])
                return 200, {"token": descriptor}

            return self._mutate(caller, idem_key, path, body, apply)

    # -- deployments and scans ------------------------------------------- #
    def post_scan(self, caller, deployment_id, raw_body, idem_key, path):
        with self._lock:
            self._deployment_row_or_404(deployment_id)
            body = self._parse_body(raw_body)
            values = validate_scan(body)

            def apply(_body):
                day = values["day"]
                self._check_scan_stale(day)
                for item in values["packages"]:
                    ecosystem = item["ecosystem"]
                    wanted = version_key(ecosystem, item["version"])
                    released = self._db.execute(
                        "SELECT version FROM releases WHERE ecosystem=? AND package=?",
                        (ecosystem, item["package"])).fetchall()
                    if not any(version_key(ecosystem, row["version"]) == wanted
                               for row in released):
                        raise ApiError(409, "unknown_release",
                                       "package and version are not released")
                packages = sorted(
                    values["packages"],
                    key=lambda item: (item["ecosystem"], item["package"]))
                seq = self._pending_seq
                previous_highest = int(self._get_meta("highest_day", "0"))
                old = self._db.execute(
                    "SELECT packages,last_scan_day,last_scan_seq FROM runs "
                    "WHERE deployment_id=?", (deployment_id,)).fetchone()
                is_latest = (old is None or
                             (day, seq) > (old["last_scan_day"], old["last_scan_seq"]))
                old_packages = json.loads(old["packages"]) if old is not None else []
                self._db.execute(
                    "INSERT INTO scans(deployment_id,day,packages,accepted_seq) "
                    "VALUES(?,?,?,?)",
                    (deployment_id, day, canonical_json(packages), seq))
                if is_latest:
                    self._db.execute(
                        "INSERT INTO runs(deployment_id,packages,last_scan_day,"
                        "last_scan_seq) VALUES(?,?,?,?) ON CONFLICT(deployment_id) "
                        "DO UPDATE SET packages=excluded.packages, "
                        "last_scan_day=excluded.last_scan_day, "
                        "last_scan_seq=excluded.last_scan_seq",
                        (deployment_id, canonical_json(packages), day, seq))
                if day < previous_highest:
                    self._recompute_deployment_current(deployment_id)
                elif is_latest:
                    self._sync_deployment_current(
                        deployment_id, day, old_packages, packages)
                self._accept_day(day)
                row = self._deployment_row_or_404(deployment_id)
                return 200, {"deployment": self._deployment_dict(row)}

            return self._mutate(caller, idem_key, path, body, apply)

    def post_change(self, caller, deployment_id, raw_body, idem_key, path):
        with self._lock:
            deployment = self._deployment_row_or_404(deployment_id)
            body = self._parse_body(raw_body)
            values = validate_change(body)

            def apply(_body):
                self._check_stale(values["day"])
                criticality = values.get("criticality", deployment["criticality"])
                windows = values.get("windows", json.loads(deployment["windows"]))
                self._db.execute(
                    "UPDATE deployments SET criticality=?, windows=? "
                    "WHERE deployment_id=?",
                    (criticality, canonical_json(windows), deployment_id))
                self._db.execute(
                    "INSERT INTO deployment_changes(deployment_id,day,criticality,"
                    "windows,accepted_seq) VALUES(?,?,?,?,?)",
                    (deployment_id, values["day"], criticality,
                     canonical_json(windows), self._pending_seq))
                self._accept_day(values["day"])
                row = self._deployment_row_or_404(deployment_id)
                return 200, {"deployment": self._deployment_dict(row)}

            return self._mutate(caller, idem_key, path, body, apply)

    # -- yanks and freezes ------------------------------------------------ #
    def post_yank(self, caller, raw_body, idem_key, path):
        with self._lock:
            body = self._parse_body(raw_body)
            values = validate_yank(body)

            def apply(_body):
                self._check_stale(values["day"])
                ecosystem = values["ecosystem"]
                wanted = version_key(ecosystem, values["version"])
                released = self._db.execute(
                    "SELECT version FROM releases WHERE ecosystem=? AND package=?",
                    (ecosystem, values["package"])).fetchall()
                release_text = None
                for row in released:
                    if version_key(ecosystem, row["version"]) == wanted:
                        release_text = row["version"]
                        break
                if release_text is None:
                    raise ApiError(409, "unknown_release",
                                   "package and version are not released")
                already = self._db.execute(
                    "SELECT version FROM yanks WHERE ecosystem=? AND package=?",
                    (ecosystem, values["package"])).fetchall()
                for row in already:
                    if version_key(ecosystem, row["version"]) == wanted:
                        raise ApiError(409, "already_yanked",
                                       "release is already yanked")
                self._db.execute(
                    "INSERT INTO yanks(ecosystem,package,version,day) "
                    "VALUES(?,?,?,?)",
                    (ecosystem, values["package"], release_text, values["day"]))
                self._accept_day(values["day"])
                return 200, {"yank": {
                    "ecosystem": ecosystem,
                    "package": values["package"],
                    "version": release_text,
                    "day": values["day"],
                }}

            return self._mutate(caller, idem_key, path, body, apply)

    def post_freeze(self, caller, raw_body, idem_key, path):
        with self._lock:
            body = self._parse_body(raw_body)
            values = validate_freeze(body)

            def apply(_body):
                self._check_stale(values["day"])
                self._deployment_row_or_404(values["deployment_id"], caller)
                self._db.execute(
                    "INSERT INTO freezes(deployment_id,from_day,until_day,day) "
                    "VALUES(?,?,?,?)",
                    (values["deployment_id"], values["from"], values["until"],
                     values["day"]))
                self._accept_day(values["day"])
                return 201, {"freeze": {
                    "deployment_id": values["deployment_id"],
                    "from": values["from"],
                    "until": values["until"],
                    "day": values["day"],
                }}

            return self._mutate(caller, idem_key, path, body, apply)

    # -- accepted risk --------------------------------------------------- #
    def post_acceptance(self, caller, raw_body, idem_key, path):
        with self._lock:
            body = self._parse_body(raw_body)
            values = validate_acceptance(body)

            def apply(_body):
                self._check_stale(values["day"])
                self._deployment_row_or_404(values["deployment_id"], caller)
                open_row = self._open_row(values["deployment_id"],
                                          values["advisory_id"])
                if open_row is None:
                    raise ApiError(409, "not_exposed",
                                   "the deployment has no open exposure to this advisory")
                self._db.execute(
                    "INSERT INTO acceptances(deployment_id,advisory_id,from_day,"
                    "until_day,day,accepted_seq) VALUES(?,?,?,?,?,?)",
                    (values["deployment_id"], values["advisory_id"],
                     values["day"], values["until"], values["day"],
                     self._pending_seq))
                self._accept_day(values["day"])
                return 201, {"acceptance": {
                    "deployment_id": values["deployment_id"],
                    "advisory_id": values["advisory_id"],
                    "from": values["day"],
                    "until": values["until"],
                }}

            return self._mutate(caller, idem_key, path, body, apply)

    def get_deployment(self, caller, deployment_id, query):
        with self._lock:
            row = self._deployment_row_or_404(deployment_id, caller)
            as_of = self._parse_as_of(query)
            if as_of is None:
                return 200, {"deployment": self._deployment_dict(row)}
            return 200, {"deployment": self._deployment_dict_at(row, as_of)}

    # -- advisories / exposures ------------------------------------------- #
    def get_advisory(self, advisory_id):
        with self._lock:
            row = self._advisory_row_or_404(advisory_id)
            return 200, {"advisory": self._advisory_dict_from_row(row)}

    def get_exposures(self, caller, query):
        with self._lock:
            deployment_filter = query.get("deployment_id", [None])[0]
            if deployment_filter is not None:
                self._deployment_row_or_404(deployment_filter, caller)
            limit = 100
            if "limit" in query:
                try:
                    limit = int(query["limit"][0])
                except (TypeError, ValueError):
                    _vf("limit must be an integer")
                if not 1 <= limit <= 500:
                    _vf("limit must be 1 to 500")
            after = None
            if "after" in query:
                parts = query["after"][0].split("/")
                if len(parts) != 2 or not valid_id(parts[0]) or not valid_id(parts[1]):
                    _vf("after must be <deployment_id>/<advisory_id>")
                after = (parts[0], parts[1])
            ecosystem_filter = query.get("ecosystem", [None])[0]
            if ecosystem_filter is not None and ecosystem_filter not in ECOSYSTEMS:
                _vf("ecosystem must be one of plain, wren, heron, crane")
            as_of = self._parse_as_of(query)
            known = self._parse_known(query, as_of)
            highest = int(self._get_meta("highest_day", "0"))
            if as_of is None or (as_of == highest and known is None):
                return 200, self._exposures_current(
                    caller, deployment_filter, ecosystem_filter, limit, after)
            cut = self._known_cut(known) if known is not None else None
            return 200, self._exposures_view(
                caller, as_of, cut, deployment_filter, ecosystem_filter,
                limit, after)

    def _exposures_current(self, caller, deployment_filter, ecosystem_filter,
                           limit, after):
        highest = int(self._get_meta("highest_day", "0"))
        sql = ("SELECT e.deployment_id,e.advisory_id,e.ecosystem,e.package,"
               "e.version,e.opened_day,a.severity AS a_severity,"
               "a.exploited_day AS a_exploited_day "
               "FROM exposures e "
               "JOIN advisories a ON a.advisory_id=e.advisory_id "
               "JOIN deployments d ON d.deployment_id=e.deployment_id "
               "WHERE e.closed_day IS NULL")
        params = []
        if deployment_filter is not None:
            sql += " AND e.deployment_id=?"
            params.append(deployment_filter)
        if caller.role == "team":
            sql += " AND d.team_id=?"
            params.append(caller.team_id)
        if ecosystem_filter is not None:
            sql += " AND e.ecosystem=?"
            params.append(ecosystem_filter)
        if after is not None:
            sql += (" AND (e.deployment_id > ? OR "
                    "(e.deployment_id = ? AND e.advisory_id > ?))")
            params.extend((after[0], after[0], after[1]))
        sql += " ORDER BY e.deployment_id, e.advisory_id LIMIT ?"
        params.append(limit + 1)
        rows = self._db.execute(sql, params).fetchall()
        run_map = self._runs_by_deployment()
        page = []
        for row in rows[:limit]:
            dep_runs = run_map.get(row["deployment_id"], {})
            fix_by = fix_by_for(row["a_severity"], row["opened_day"])
            accepted_until = self._acceptance_until(
                row["deployment_id"], row["advisory_id"], highest)
            exploited = (row["a_exploited_day"] is not None
                         and row["a_exploited_day"] <= highest)
            page.append({
                "deployment_id": row["deployment_id"],
                "advisory_id": row["advisory_id"],
                "ecosystem": row["ecosystem"],
                "package": row["package"],
                "version": row["version"],
                "via": self._via_for(
                    row["ecosystem"], row["package"], dep_runs),
                "opened_day": row["opened_day"],
                "fix_by": fix_by,
                "exploited": exploited,
                "accepted_until": accepted_until,
                "overdue": accepted_until is None and highest > fix_by,
            })
        return {"exposures": page, "has_more": len(rows) > limit}

    def _exposures_view(self, caller, day, cut, deployment_filter,
                        ecosystem_filter, limit, after):
        runs, _scan_days = self._runs_at_view(day, cut)
        states = self._advisory_states_at_view(day, cut)
        teams = {
            row["deployment_id"]: row["team_id"]
            for row in self._db.execute(
                "SELECT deployment_id,team_id FROM deployments")}
        by_package = {}
        for dep, packages in runs.items():
            if caller.role == "team" and teams.get(dep) != caller.team_id:
                continue
            if deployment_filter is not None and dep != deployment_filter:
                continue
            for key, version in packages.items():
                by_package.setdefault(key, []).append((dep, version))
        pairs = []
        for advisory_id, state in states.items():
            if (ecosystem_filter is not None
                    and state["ecosystem"] != ecosystem_filter):
                continue
            if (state["withdrawn_day"] is not None
                    and state["withdrawn_day"] <= day):
                continue
            key = (state["ecosystem"], state["package"])
            if key not in by_package:
                continue
            _, ranges = parse_ranges(state["ranges"], state["ecosystem"])
            for dep, version in by_package[key]:
                try:
                    if not key_in_ranges(
                            version_key(state["ecosystem"], version), ranges):
                        continue
                except VersionError:
                    continue
                pairs.append((dep, advisory_id))
        pairs.sort()
        if after is not None:
            pairs = [pair for pair in pairs if pair > after]
        page_pairs = pairs[:limit]
        has_more = len(pairs) > limit
        page = []
        for dep, advisory_id in page_pairs:
            state = states[advisory_id]
            pair_state = self._pair_state_at(dep, advisory_id, day, cut)
            if pair_state is None or not pair_state["held"]:
                continue
            opened = pair_state["opened_day"]
            if opened is None:
                continue
            key = (state["ecosystem"], state["package"])
            version = runs.get(dep, {}).get(key)
            fix_by = fix_by_for(state["severity"], opened)
            exploited = (state["exploited_day"] is not None
                         and state["exploited_day"] <= day)
            accepted_until = self._acceptance_until(dep, advisory_id, day, cut)
            page.append({
                "deployment_id": dep,
                "advisory_id": advisory_id,
                "ecosystem": state["ecosystem"],
                "package": state["package"],
                "version": version,
                "via": self._via_for(state["ecosystem"], state["package"],
                                     runs.get(dep, {})),
                "opened_day": opened,
                "fix_by": fix_by,
                "exploited": exploited,
                "accepted_until": accepted_until,
                "overdue": accepted_until is None and day > fix_by,
            })
        return {"exposures": page, "has_more": has_more}

    def _parse_known(self, query, as_of):
        if "known" not in query:
            return None
        if as_of is None:
            _vf("known requires as_of")
        raw = query["known"][0]
        if not re.fullmatch(r"[0-9]+", raw):
            _vf("known must be an integer day")
        known = int(raw)
        highest = int(self._get_meta("highest_day", "0"))
        floor = int(self._get_meta("known_floor", "0"))
        if known < as_of or known > highest or known < floor:
            _vf("known must be between as_of and the highest accepted day")
        return known

    # -- plans and summary ------------------------------------------------ #
    def post_plan(self, caller, raw_body, idem_key, path):
        with self._lock:
            body = self._parse_body(raw_body)
            values = validate_plan(body)

            def apply(_body):
                day = values["day"]
                slots = values["slots"]
                self._check_stale(day)
                existing = self._db.execute(
                    "SELECT 1 FROM plans WHERE day=?", (day,)).fetchone()
                if existing is not None:
                    raise ApiError(409, "already_planned",
                                   "a plan for that day already exists")
                upgrades = self._compute_plan(day, slots)
                self._db.execute(
                    "INSERT INTO plans(day,slots,upgrades) VALUES(?,?,?)",
                    (day, slots, canonical_json(upgrades)))
                self._accept_day(day)
                return 201, {"plan": {
                    "day": day, "slots": slots, "upgrades": upgrades,
                }}

            return self._mutate(caller, idem_key, path, body, apply)

    def _compute_plan(self, day, slots):
        if slots <= 0:
            return []
        runs = {}
        for row in self._db.execute("SELECT deployment_id,packages FROM runs"):
            runs[row["deployment_id"]] = {
                (item["ecosystem"], item["package"]): item["version"]
                for item in json.loads(row["packages"])}
        current_runs = {}
        for deployment_id, packages in runs.items():
            parsed = {}
            for key, text in packages.items():
                try:
                    parsed[key] = (text, version_key(key[0], text))
                except VersionError:
                    continue
            current_runs[deployment_id] = parsed
        release_versions = {}
        release_by_key = {}
        for row in self._db.execute(
                "SELECT ecosystem,package,version,requires FROM releases"):
            ecosystem = row["ecosystem"]
            try:
                key = version_key(ecosystem, row["version"])
            except VersionError:
                continue
            requires = []
            try:
                raw_requires = json.loads(row["requires"])
            except ValueError:
                raw_requires = []
            for requirement in raw_requires:
                try:
                    bounds = range_keys(ecosystem, requirement["range"])
                except (KeyError, VersionError):
                    bounds = (None, None)
                requires.append((requirement.get("package"), bounds))
            release_versions.setdefault((ecosystem, row["package"]), []).append(
                (key, row["version"]))
            release_by_key[(ecosystem, row["package"], key)] = (
                row["version"], requires)
        for versions in release_versions.values():
            versions.sort(key=lambda pair: pair[0])
        yanked = {}
        for row in self._db.execute(
                "SELECT ecosystem,package,version FROM yanks"):
            ecosystem = row["ecosystem"]
            try:
                key = version_key(ecosystem, row["version"])
            except VersionError:
                continue
            yanked.setdefault((ecosystem, row["package"]), set()).add(key)
        frozen = {
            row["deployment_id"] for row in self._db.execute(
                "SELECT DISTINCT deployment_id FROM freezes "
                "WHERE from_day <= ? AND until_day >= ?", (day, day))}
        accepted_pairs = set()
        for acceptance in self._db.execute(
                "SELECT deployment_id,advisory_id,from_day,until_day "
                "FROM acceptances"):
            if acceptance["from_day"] <= day <= acceptance["until_day"]:
                accepted_pairs.add((acceptance["deployment_id"],
                                    acceptance["advisory_id"]))
        rows = self._db.execute(
            "SELECT e.deployment_id,e.advisory_id,e.ecosystem,e.package,"
            "e.opened_day,a.severity,a.exploited_day,a.ranges,"
            "d.criticality,d.windows "
            "FROM exposures e "
            "JOIN advisories a ON a.advisory_id=e.advisory_id "
            "JOIN deployments d ON d.deployment_id=e.deployment_id "
            "WHERE e.closed_day IS NULL").fetchall()
        candidate_cache = {}
        ranking = []
        for row in rows:
            deployment_id = row["deployment_id"]
            if deployment_id in frozen:
                continue
            if (deployment_id, row["advisory_id"]) in accepted_pairs:
                continue
            ecosystem = row["ecosystem"]
            package = row["package"]
            key = (ecosystem, package)
            current = current_runs.get(deployment_id, {}).get(key)
            if current is None:
                continue
            run_key = current[1]
            if day % 7 not in json.loads(row["windows"]):
                continue
            cache_key = (ecosystem, package, row["advisory_id"], run_key)
            if cache_key not in candidate_cache:
                _, ranges = parse_ranges(json.loads(row["ranges"]), ecosystem)
                yanked_keys = yanked.get(key, set())
                candidates = [
                    (version, text)
                    for version, text in release_versions.get(key, ())
                    if version > run_key and version not in yanked_keys
                    and not key_in_ranges(version, ranges)]
                candidate_cache[cache_key] = candidates
            candidates = candidate_cache[cache_key]
            if not candidates:
                continue
            multiplier = 1
            if row["exploited_day"] is not None and row["exploited_day"] <= day:
                multiplier *= 10
            if day > fix_by_for(row["severity"], row["opened_day"]):
                multiplier *= 5
            weight = row["criticality"] * row["severity"] * multiplier
            ranking.append({
                "weight": -weight,
                "deployment_id": deployment_id,
                "advisory_id": row["advisory_id"],
                "ecosystem": ecosystem,
                "package": package,
                "key": key,
                "candidates": candidates,
            })
        ranking.sort(key=lambda item: (item["weight"], item["deployment_id"],
                                       item["advisory_id"]))
        has_requirements = any(requires for (_text, requires)
                               in release_by_key.values())
        if not has_requirements:
            upgrades = []
            slot_groups = set()
            slots_used = 0
            used = set()
            for entry in ranking:
                pair = (entry["deployment_id"], entry["ecosystem"],
                        entry["package"])
                if pair in used:
                    continue
                chosen = None
                for version, text in entry["candidates"]:
                    if entry["ecosystem"] == "plain":
                        if slots_used < slots:
                            chosen = (version, text)
                            break
                    else:
                        group = (entry["ecosystem"], entry["package"], version)
                        if group in slot_groups or slots_used < slots:
                            chosen = (version, text)
                            break
                if chosen is None:
                    continue
                used.add(pair)
                if entry["ecosystem"] == "plain":
                    slots_used += 1
                else:
                    group = (entry["ecosystem"], entry["package"], chosen[0])
                    if group not in slot_groups:
                        slot_groups.add(group)
                        slots_used += 1
                upgrades.append({
                    "deployment_id": entry["deployment_id"],
                    "ecosystem": entry["ecosystem"],
                    "package": entry["package"],
                    "version": chosen[1],
                })
            return upgrades

        plan_upgrades = {}
        slot_groups = set()
        plain_slots = 0
        upgrades = []

        def effective(dep, extra=None):
            result = dict(current_runs.get(dep, {}))
            for key, value in plan_upgrades.get(dep, {}).items():
                result[key] = value
            if extra:
                for key, value in extra.items():
                    result[key] = value
            return result

        def release_of(key, version):
            return release_by_key.get((key[0], key[1], version))

        def rule3_ok(dep, extra):
            eff = effective(dep, extra)
            upgraded = set(plan_upgrades.get(dep, {})) | set(extra or {})
            for x in upgraded:
                if x not in eff:
                    return False
                release = release_of(x, eff[x][1])
                if release is None:
                    return False
                for required_name, bounds in release[1]:
                    q = (x[0], required_name)
                    if q not in eff:
                        return False
                    if not key_in_range(eff[q][1], bounds):
                        return False
            for rkey, value in eff.items():
                release = release_of(rkey, value[1])
                if release is None:
                    continue
                for required_name, bounds in release[1]:
                    x = (rkey[0], required_name)
                    if x in upgraded and not key_in_range(eff[x][1], bounds):
                        return False
            return True

        def slots_delta(extra):
            new_groups = set()
            plain_count = 0
            for key, value in extra.items():
                if key[0] == "plain":
                    plain_count += 1
                else:
                    group = (key[0], key[1], value[1])
                    if group not in slot_groups:
                        new_groups.add(group)
            return plain_count + len(new_groups)

        def slots_ok(extra):
            return len(slot_groups) + plain_slots + slots_delta(extra) <= slots

        def add_upgrade(dep, key, text, version):
            plan_upgrades.setdefault(dep, {})[key] = (text, version)
            nonlocal plain_slots
            if key[0] == "plain":
                plain_slots += 1
            else:
                slot_groups.add((key[0], key[1], version))
            upgrades.append({
                "deployment_id": dep,
                "ecosystem": key[0],
                "package": key[1],
                "version": text,
            })

        def candidate_versions(dep, key, target_key, entry):
            current_value = current_runs.get(dep, {}).get(key)
            if current_value is None:
                return []
            if key == target_key:
                return list(entry["candidates"])
            return [(version, text)
                    for version, text in release_versions.get(key, ())
                    if version > current_value[1]
                    and version not in yanked.get(key, set())]

        def canonical(state):
            return tuple(sorted((key[0], key[1], repr(value[1]))
                                for key, value in state.items()))

        def first_violation(dep, state):
            eff = effective(dep, state)
            upgraded = set(plan_upgrades.get(dep, {})) | set(state)
            for x in sorted(upgraded):
                if x not in eff:
                    return ("dead",)
                release = release_of(x, eff[x][1])
                if release is None:
                    return ("dead",)
                for required_name, bounds in release[1]:
                    q = (x[0], required_name)
                    if q not in eff:
                        return ("dead",)
                    if not key_in_range(eff[q][1], bounds):
                        return ("requires", x, q, bounds)
            for rkey in sorted(eff):
                release = release_of(rkey, eff[rkey][1])
                if release is None:
                    continue
                for required_name, bounds in release[1]:
                    x = (rkey[0], required_name)
                    if x in upgraded and not key_in_range(eff[x][1], bounds):
                        return ("on", rkey, x, bounds)
            return None

        def replace(state, key, value):
            result = dict(state)
            result[key] = value
            return result

        def fixes(dep, state, violation, target_key, entry):
            result = []
            fixed = plan_upgrades.get(dep, {})
            eff = effective(dep, state)
            if violation[0] == "requires":
                _kind, x, q, bounds = violation
                if x in state:
                    for version, text in candidate_versions(
                            dep, x, target_key, entry):
                        if version == state[x][1]:
                            continue
                        release = release_of(x, version)
                        if release is None:
                            continue
                        ok = True
                        for required_name, req_bounds in release[1]:
                            if (x[0], required_name) == q:
                                if not key_in_range(eff[q][1], req_bounds):
                                    ok = False
                                    break
                        if ok:
                            result.append(replace(state, x, (text, version)))
                if q not in fixed:
                    for version, text in candidate_versions(
                            dep, q, target_key, entry):
                        if not key_in_range(version, bounds):
                            continue
                        if q in state and version == state[q][1]:
                            continue
                        result.append(replace(state, q, (text, version)))
            elif violation[0] == "on":
                _kind, rkey, x, bounds = violation
                if rkey not in fixed:
                    for version, text in candidate_versions(
                            dep, rkey, target_key, entry):
                        if rkey in state and version == state[rkey][1]:
                            continue
                        release = release_of(rkey, version)
                        if release is None:
                            continue
                        ok = True
                        for required_name, req_bounds in release[1]:
                            if (rkey[0], required_name) == x:
                                if not key_in_range(eff[x][1], req_bounds):
                                    ok = False
                                    break
                        if ok:
                            result.append(replace(state, rkey, (text, version)))
                if x in state:
                    for version, text in candidate_versions(
                            dep, x, target_key, entry):
                        if version == state[x][1]:
                            continue
                        if not key_in_range(version, bounds):
                            continue
                        result.append(replace(state, x, (text, version)))
            return result

        def find_set(entry, dep, target_key):
            if target_key in plan_upgrades.get(dep, {}):
                return None
            best = None
            for target_version, target_text in entry["candidates"]:
                start = {target_key: (target_text, target_version)}
                if not slots_ok(start):
                    continue
                heap = [(1, canonical(start), 0, start)]
                visited = {canonical(start)}
                counter = 1
                pops = 0
                while heap and pops < 3000:
                    size, _canon, _order, state = heapq.heappop(heap)
                    pops += 1
                    if best is not None and size >= best[0]:
                        break
                    violation = first_violation(dep, state)
                    if violation is None:
                        if slots_ok(state) and rule3_ok(dep, state):
                            if best is None or size < best[0]:
                                best = (size, state)
                        continue
                    if violation[0] == "dead":
                        continue
                    for new_state in fixes(dep, state, violation,
                                           target_key, entry):
                        if not slots_ok(new_state):
                            continue
                        canon = canonical(new_state)
                        if canon in visited:
                            continue
                        visited.add(canon)
                        heapq.heappush(heap, (len(new_state), canon,
                                              counter, new_state))
                        counter += 1
            return best[1] if best is not None else None

        dep_requirement = {}

        def dep_has_requirements(dep):
            if dep not in dep_requirement:
                found = False
                for key, value in current_runs.get(dep, {}).items():
                    for version, _text in release_versions.get(key, ()):
                        if version < value[1]:
                            continue
                        release = release_of(key, version)
                        if release is not None and release[1]:
                            found = True
                            break
                    if found:
                        break
                dep_requirement[dep] = found
            return dep_requirement[dep]

        while True:
            added = False
            for entry in ranking:
                dep = entry["deployment_id"]
                key = entry["key"]
                if key in plan_upgrades.get(dep, {}):
                    continue
                for version, text in entry["candidates"]:
                    extra = {key: (text, version)}
                    if slots_ok(extra) and rule3_ok(dep, extra):
                        add_upgrade(dep, key, text, version)
                        added = True
                        break
                if added:
                    break
            if added:
                continue
            found = None
            for entry in ranking:
                dep = entry["deployment_id"]
                key = entry["key"]
                if key in plan_upgrades.get(dep, {}):
                    continue
                if not dep_has_requirements(dep):
                    continue
                state = find_set(entry, dep, key)
                if state is not None:
                    found = (dep, state)
                    break
            if found is None:
                break
            dep, state = found
            for key, value in state.items():
                add_upgrade(dep, key, value[0], value[1])
        return upgrades

    def get_summary(self, query):
        with self._lock:
            as_of = self._parse_as_of(query)
            known = self._parse_known(query, as_of)
            highest = int(self._get_meta("highest_day", "0"))
            if as_of is None or (as_of == highest and known is None):
                return 200, self._summary_current()
            cut = self._known_cut(known) if known is not None else None
            return 200, self._summary_view(as_of, cut)

    def _summary_current(self):
        day = int(self._get_meta("highest_day", "0"))
        if (self._summary_cache is not None
                and self._summary_cache[0] == self._version
                and self._summary_cache[1] == day):
            return self._summary_cache[2]
        advisories = {
            row["advisory_id"]: row
            for row in self._db.execute("SELECT * FROM advisories")}
        criticality = {
            row["deployment_id"]: row["criticality"]
            for row in self._db.execute(
                "SELECT deployment_id,criticality FROM deployments")}
        accepted = {}
        for row in self._db.execute(
                "SELECT deployment_id,advisory_id,until_day FROM acceptances "
                "WHERE from_day<=? AND until_day>=?", (day, day)):
            key = (row["deployment_id"], row["advisory_id"])
            accepted[key] = max(accepted.get(key, 0), row["until_day"])
        open_count = 0
        overdue = 0
        exploited_open = 0
        risk = 0
        for row in self._db.execute(
                "SELECT deployment_id,advisory_id,opened_day FROM exposures "
                "WHERE closed_day IS NULL"):
            open_count += 1
            advisory = advisories[row["advisory_id"]]
            severity = advisory["severity"]
            fix_by = fix_by_for(severity, row["opened_day"])
            exploited = (advisory["exploited_day"] is not None
                         and advisory["exploited_day"] <= day)
            if exploited:
                exploited_open += 1
            if accepted.get((row["deployment_id"], row["advisory_id"])) is not None:
                continue
            overdue_now = day > fix_by
            if overdue_now:
                overdue += 1
            multiplier = 10 if exploited else 1
            if overdue_now:
                multiplier *= 5
            risk += (criticality.get(row["deployment_id"], 0)
                     * severity * multiplier)
        payload = {
            "day": day,
            "open_exposures": open_count,
            "overdue": overdue,
            "exploited_open": exploited_open,
            "risk": risk,
        }
        self._summary_cache = (self._version, day, payload)
        return payload

    def _summary_view(self, day, cut):
        runs, scan_history = self._scan_history_at_view(day, cut)
        advisory_events = self._advisory_event_map(day, cut)
        states = self._advisory_states_at_view(day, cut)
        criticality = self._criticality_at(day, cut)
        accepted = {}
        clause, extra = self._view_clause(cut, "a.")
        sql = ("SELECT deployment_id,advisory_id,from_day,until_day "
               "FROM acceptances a WHERE " + clause)
        params = list(extra) if cut is not None else []
        for row in self._db.execute(sql, params):
            if row["from_day"] <= day <= row["until_day"]:
                key = (row["deployment_id"], row["advisory_id"])
                accepted[key] = max(accepted.get(key, 0), row["until_day"])
        by_package = {}
        for dep, packages in runs.items():
            for key in packages:
                by_package.setdefault(key, []).append(dep)
        open_count = 0
        overdue = 0
        exploited_open = 0
        risk = 0
        for advisory_id, state in states.items():
            if (state["withdrawn_day"] is not None
                    and state["withdrawn_day"] <= day):
                continue
            key = (state["ecosystem"], state["package"])
            deployments = by_package.get(key)
            if not deployments:
                continue
            events = advisory_events.get(advisory_id, ())
            for dep in deployments:
                opened = self._pair_opened_day(
                    scan_history.get(dep, ()), events, key[0], key[1])
                if opened is None:
                    continue
                open_count += 1
                fix_by = fix_by_for(state["severity"], opened)
                exploited = (state["exploited_day"] is not None
                             and state["exploited_day"] <= day)
                if exploited:
                    exploited_open += 1
                if accepted.get((dep, advisory_id)) is not None:
                    continue
                overdue_now = day > fix_by
                if overdue_now:
                    overdue += 1
                multiplier = 10 if exploited else 1
                if overdue_now:
                    multiplier *= 5
                risk += (criticality.get(dep, 0)
                         * state["severity"] * multiplier)
        return {
            "day": day,
            "open_exposures": open_count,
            "overdue": overdue,
            "exploited_open": exploited_open,
            "risk": risk,
        }

    # -- state transfer --------------------------------------------------- #
    def export_document(self):
        with self._lock:
            state = {
                "highest_day": int(self._get_meta("highest_day", "0")),
                "history_floor": int(self._get_meta("history_floor", "0")),
                "known_floor": int(self._get_meta("known_floor", "0")),
                "scan_floor": int(self._get_meta("scan_floor", "0")),
                "feed_token": self._get_meta("feed_token", ""),
                "scanner_token": self._get_meta("scanner_token", ""),
                "ops_token": self._get_meta("ops_token", ""),
                "teams": [
                    {"team_id": row["team_id"], "token": row["token"]}
                    for row in self._db.execute(
                        "SELECT team_id,token FROM teams ORDER BY team_id")],
                "deployments": [
                    {"deployment_id": row["deployment_id"],
                     "team_id": row["team_id"],
                     "criticality": row["criticality"],
                     "windows": json.loads(row["windows"]),
                     "initial_criticality": row["initial_criticality"],
                     "initial_windows": json.loads(row["initial_windows"])}
                    for row in self._db.execute(
                        "SELECT * FROM deployments ORDER BY deployment_id")],
                "deployment_changes": [
                    {"deployment_id": row["deployment_id"], "day": row["day"],
                     "criticality": row["criticality"],
                     "windows": json.loads(row["windows"]),
                     "accepted_seq": row["accepted_seq"]}
                    for row in self._db.execute(
                        "SELECT * FROM deployment_changes ORDER BY id")],
                "releases": [
                    {"ecosystem": row["ecosystem"], "package": row["package"],
                     "version": row["version"], "day": row["day"],
                     "requires": json.loads(row["requires"])}
                    for row in self._db.execute(
                        "SELECT * FROM releases ORDER BY ecosystem,package,version")],
                "advisories": [
                    dict(self._advisory_dict_from_row(row),
                         published_ranges=json.loads(row["published_ranges"]),
                         published_severity=row["published_severity"],
                         accepted_seq=row["accepted_seq"])
                    for row in self._db.execute(
                        "SELECT * FROM advisories ORDER BY advisory_id")],
                "scans": [
                    {"deployment_id": row["deployment_id"], "day": row["day"],
                     "packages": json.loads(row["packages"]),
                     "accepted_seq": row["accepted_seq"]}
                    for row in self._db.execute("SELECT * FROM scans ORDER BY id")],
                "runs": [
                    {"deployment_id": row["deployment_id"],
                     "packages": json.loads(row["packages"]),
                     "last_scan_day": row["last_scan_day"],
                     "last_scan_seq": row["last_scan_seq"]}
                    for row in self._db.execute(
                        "SELECT * FROM runs ORDER BY deployment_id")],
                "exposures": [
                    {"deployment_id": row["deployment_id"],
                     "advisory_id": row["advisory_id"],
                     "ecosystem": row["ecosystem"],
                     "package": row["package"], "version": row["version"],
                     "opened_day": row["opened_day"],
                     "closed_day": row["closed_day"],
                     "fix_by": row["fix_by"]}
                    for row in self._db.execute(
                        "SELECT * FROM exposures ORDER BY id")],
                "plans": [
                    {"day": row["day"], "slots": row["slots"],
                     "upgrades": json.loads(row["upgrades"])}
                    for row in self._db.execute("SELECT * FROM plans ORDER BY day")],
                "tokens_ever": [
                    row["token"]
                    for row in self._db.execute(
                        "SELECT token FROM tokens_ever ORDER BY token")],
                "token_changes": [
                    {"day": row["day"], "target": row["target"],
                     "token": row["token"]}
                    for row in self._db.execute(
                        "SELECT * FROM token_changes ORDER BY id")],
                "idempotency": [
                    {"caller": row["caller"], "key": row["key"],
                     "path": row["path"], "body": json.loads(row["body"]),
                     "status": row["status"],
                     "response": json.loads(row["response"])}
                    for row in self._db.execute(
                        "SELECT * FROM idempotency ORDER BY caller,key")],
                "yanks": [
                    {"ecosystem": row["ecosystem"], "package": row["package"],
                     "version": row["version"], "day": row["day"]}
                    for row in self._db.execute(
                        "SELECT * FROM yanks ORDER BY ecosystem,package,version")],
                "freezes": [
                    {"deployment_id": row["deployment_id"],
                     "from": row["from_day"], "until": row["until_day"],
                     "day": row["day"]}
                    for row in self._db.execute(
                        "SELECT * FROM freezes ORDER BY id")],
                "request_log": [
                    {"seq": row["seq"], "day": row["day"], "kind": row["kind"]}
                    for row in self._db.execute(
                        "SELECT * FROM request_log ORDER BY seq")],
                "advisory_amendments": [
                    {"advisory_id": row["advisory_id"], "day": row["day"],
                     "ranges": (json.loads(row["ranges"])
                                if row["ranges"] is not None else None),
                     "severity": row["severity"],
                     "accepted_seq": row["accepted_seq"]}
                    for row in self._db.execute(
                        "SELECT * FROM advisory_amendments ORDER BY id")],
                "advisory_withdrawals": [
                    {"advisory_id": row["advisory_id"], "day": row["day"],
                     "accepted_seq": row["accepted_seq"]}
                    for row in self._db.execute(
                        "SELECT * FROM advisory_withdrawals ORDER BY id")],
                "exploit_flags": [
                    {"advisory_id": row["advisory_id"], "day": row["day"],
                     "exploited_day": row["exploited_day"],
                     "accepted_seq": row["accepted_seq"]}
                    for row in self._db.execute(
                        "SELECT * FROM exploit_flags ORDER BY id")],
                "acceptances": [
                    {"deployment_id": row["deployment_id"],
                     "advisory_id": row["advisory_id"],
                     "from": row["from_day"], "until": row["until_day"],
                     "day": row["day"], "accepted_seq": row["accepted_seq"]}
                    for row in self._db.execute(
                        "SELECT * FROM acceptances ORDER BY id")],
            }
            return {
                "format": EXPORT_FORMAT_STAGE4,
                "version": EXPORT_VERSION,
                "checksum": _state_checksum(state),
                "state": state,
            }

    def import_document(self, raw_body):
        with self._lock:
            document = self._parse_body(raw_body)
            _only_keys(document, ("format", "version", "checksum", "state"))
            if document.get("version") != EXPORT_VERSION:
                _vf("unsupported export version")
            state = document.get("state")
            if not isinstance(state, dict):
                _vf("document state is missing")
            if document.get("checksum") != _state_checksum(state):
                _vf("document checksum does not match")
            export_format = document.get("format")
            if export_format == EXPORT_FORMAT_STAGE4:
                values = validate_stage4_export_state(state)
            elif export_format == EXPORT_FORMAT_STAGE3:
                values = _as_stage4_legacy(
                    validate_stage3_export_state(state))
            elif export_format == EXPORT_FORMAT_STAGE2:
                values = _as_stage4_legacy(_as_stage3(
                    validate_stage2_export_state(state), state["highest_day"]))
            elif export_format == EXPORT_FORMAT_STAGE1:
                values = _as_stage4_legacy(_as_stage3(
                    validate_stage1_export_state(state), state["highest_day"]))
            else:
                _vf("document was not produced by this service")
            with self._db:
                self._apply_export_state(values)
            return None

    def _apply_export_state(self, values):
        for table in ALL_TABLES:
            self._db.execute("DELETE FROM " + table)
        for team in values["teams"]:
            self._db.execute(
                "INSERT INTO teams(team_id,token) VALUES(?,?)",
                (team["team_id"], team["token"]))
        for deployment in values["deployments"]:
            self._db.execute(
                "INSERT INTO deployments(deployment_id,team_id,criticality,"
                "windows,initial_criticality,initial_windows) "
                "VALUES(?,?,?,?,?,?)",
                (deployment["deployment_id"], deployment["team_id"],
                 deployment["criticality"],
                 canonical_json(deployment["windows"]),
                 deployment["initial_criticality"],
                 canonical_json(deployment["initial_windows"])))
        for change in values["deployment_changes"]:
            self._db.execute(
                "INSERT INTO deployment_changes(deployment_id,day,criticality,"
                "windows,accepted_seq) VALUES(?,?,?,?,?)",
                (change["deployment_id"], change["day"],
                 change["criticality"], canonical_json(change["windows"]),
                 change["accepted_seq"]))
        for release in values["releases"]:
            self._db.execute(
                "INSERT INTO releases(ecosystem,package,version,day,requires) "
                "VALUES(?,?,?,?,?)",
                (release["ecosystem"], release["package"],
                 release["version"], release["day"],
                 canonical_json(release["requires"])))
        for advisory in values["advisories"]:
            self._db.execute(
                "INSERT INTO advisories(advisory_id,ecosystem,package,ranges,"
                "severity,likelihood,published_day,exploited_day,"
                "published_ranges,published_severity,amended_day,"
                "withdrawn_day,accepted_seq) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (advisory["advisory_id"], advisory["ecosystem"],
                 advisory["package"], canonical_json(advisory["ranges"]),
                 advisory["severity"], advisory["likelihood"],
                 advisory["published_day"], advisory["exploited_day"],
                 canonical_json(advisory.get("published_ranges",
                                             advisory["ranges"])),
                 advisory.get("published_severity", advisory["severity"]),
                 advisory.get("amended_day"), advisory.get("withdrawn_day"),
                 advisory.get("accepted_seq", 0)))
        for scan in values["scans"]:
            self._db.execute(
                "INSERT INTO scans(deployment_id,day,packages,accepted_seq) "
                "VALUES(?,?,?,?)",
                (scan["deployment_id"], scan["day"],
                 canonical_json(scan["packages"]),
                 scan.get("accepted_seq", 0)))
        for run in values["runs"]:
            self._db.execute(
                "INSERT INTO runs(deployment_id,packages,last_scan_day,"
                "last_scan_seq) VALUES(?,?,?,?)",
                (run["deployment_id"], canonical_json(run["packages"]),
                 run["last_scan_day"], run.get("last_scan_seq", 0)))
        for exposure in values["exposures"]:
            self._db.execute(
                "INSERT INTO exposures(deployment_id,advisory_id,ecosystem,"
                "package,version,opened_day,closed_day,fix_by) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (exposure["deployment_id"], exposure["advisory_id"],
                 exposure["ecosystem"], exposure["package"],
                 exposure["version"], exposure["opened_day"],
                 exposure["closed_day"], exposure["fix_by"]))
        for plan in values["plans"]:
            self._db.execute(
                "INSERT INTO plans(day,slots,upgrades) VALUES(?,?,?)",
                (plan["day"], plan["slots"], canonical_json(plan["upgrades"])))
        for token in values["tokens_ever"]:
            self._db.execute("INSERT INTO tokens_ever(token) VALUES(?)", (token,))
        for change in values["token_changes"]:
            self._db.execute(
                "INSERT INTO token_changes(day,target,token) VALUES(?,?,?)",
                (change["day"], change["target"], change["token"]))
        for entry in values["idempotency"]:
            self._db.execute(
                "INSERT INTO idempotency(caller,key,path,body,status,response) "
                "VALUES(?,?,?,?,?,?)",
                (entry["caller"], entry["key"], entry["path"],
                 canonical_json(entry["body"]), entry["status"],
                 canonical_json(entry["response"])))
        for yank in values["yanks"]:
            self._db.execute(
                "INSERT INTO yanks(ecosystem,package,version,day) "
                "VALUES(?,?,?,?)",
                (yank["ecosystem"], yank["package"], yank["version"],
                 yank["day"]))
        for freeze in values["freezes"]:
            self._db.execute(
                "INSERT INTO freezes(deployment_id,from_day,until_day,day) "
                "VALUES(?,?,?,?)",
                (freeze["deployment_id"], freeze["from"], freeze["until"],
                 freeze["day"]))
        for entry in values.get("request_log", []):
            self._db.execute(
                "INSERT INTO request_log(seq,day,kind) VALUES(?,?,?)",
                (entry["seq"], entry["day"], entry["kind"]))
        for amendment in values.get("advisory_amendments", []):
            self._db.execute(
                "INSERT INTO advisory_amendments(advisory_id,day,ranges,"
                "severity,accepted_seq) VALUES(?,?,?,?,?)",
                (amendment["advisory_id"], amendment["day"],
                 (canonical_json(amendment["ranges"])
                  if amendment["ranges"] is not None else None),
                 amendment["severity"], amendment["accepted_seq"]))
        for withdrawal in values.get("advisory_withdrawals", []):
            self._db.execute(
                "INSERT INTO advisory_withdrawals(advisory_id,day,accepted_seq) "
                "VALUES(?,?,?)",
                (withdrawal["advisory_id"], withdrawal["day"],
                 withdrawal["accepted_seq"]))
        for flag in values.get("exploit_flags", []):
            self._db.execute(
                "INSERT INTO exploit_flags(advisory_id,day,exploited_day,"
                "accepted_seq) VALUES(?,?,?,?)",
                (flag["advisory_id"], flag["day"], flag["exploited_day"],
                 flag["accepted_seq"]))
        for acceptance in values.get("acceptances", []):
            self._db.execute(
                "INSERT INTO acceptances(deployment_id,advisory_id,from_day,"
                "until_day,day,accepted_seq) VALUES(?,?,?,?,?,?)",
                (acceptance["deployment_id"], acceptance["advisory_id"],
                 acceptance["from"], acceptance["until"], acceptance["day"],
                 acceptance["accepted_seq"]))
        self._set_meta("highest_day", values["highest_day"])
        self._set_meta("history_floor", values["history_floor"])
        self._set_meta("known_floor", values.get("known_floor",
                                                values["highest_day"]))
        self._set_meta("scan_floor", values.get("scan_floor",
                                               values["highest_day"]))
        self._set_meta("feed_token", values["feed_token"])
        self._set_meta("scanner_token", values["scanner_token"])
        self._set_meta("ops_token", values["ops_token"])
        self._bump_version()

BIG_DAY = 10 ** 15

STAGE1_STATE_KEYS = (
    "highest_day", "feed_token", "scanner_token", "ops_token", "teams",
    "deployments", "deployment_changes", "releases", "advisories", "scans",
    "runs", "exposures", "plans", "tokens_ever", "token_changes", "idempotency",
)

STAGE2_STATE_KEYS = STAGE1_STATE_KEYS + ("yanks", "freezes")


def _state_checksum(state):
    return hashlib.sha256(canonical_json(state).encode("utf-8")).hexdigest()


def _list_field(obj, key, what):
    value = obj[key]
    if not isinstance(value, list):
        _vf("%s.%s must be a list" % (what, key))
    return value


def _export_ecosystem(obj, what):
    value = obj.get("ecosystem")
    if not isinstance(value, str) or value not in ECOSYSTEMS:
        _vf("%s.ecosystem must be one of plain, wren, heron, crane" % what)
    return value


def _export_version(obj, key, ecosystem, what):
    value = obj[key]
    try:
        version_key(ecosystem, value)
    except VersionError as exc:
        _vf("%s.%s is not a %s version: %s" % (what, key, ecosystem, exc))
    return value


def _validate_common_state(state):
    highest_day = state["highest_day"]
    if type(highest_day) is not int or highest_day < 0:
        _vf("state.highest_day must be a non-negative integer")
    meta_tokens = {}
    for key in ("feed_token", "scanner_token", "ops_token"):
        if not isinstance(state[key], str):
            _vf("state.%s must be a string" % key)
        meta_tokens[key] = state[key]
    tokens = set()
    teams = []
    team_ids = set()
    for item in _list_field(state, "teams", "state"):
        _require(item, ("team_id", "token"), "team")
        team_id = _id_field(item, "team_id", "team")
        if team_id in team_ids:
            _vf("team ids must be unique")
        team_ids.add(team_id)
        token = _token_value(item["token"])
        if token in tokens:
            _vf("tokens must be unique")
        tokens.add(token)
        teams.append({"team_id": team_id, "token": token})
    for key in ("feed_token", "scanner_token", "ops_token"):
        token = meta_tokens[key]
        if token != "":
            if token in tokens:
                _vf("tokens must be unique")
            tokens.add(token)
    deployments = []
    deployment_ids = set()
    for item in _list_field(state, "deployments", "state"):
        _require(item, ("deployment_id", "team_id", "criticality", "windows"),
                 "deployment")
        deployment_id = _id_field(item, "deployment_id", "deployment")
        if deployment_id in deployment_ids:
            _vf("deployment ids must be unique")
        deployment_ids.add(deployment_id)
        team_id = _id_field(item, "team_id", "deployment")
        if team_id not in team_ids:
            _vf("deployment names an unknown team")
        deployments.append({
            "deployment_id": deployment_id,
            "team_id": team_id,
            "criticality": _int_field(item, "criticality", 1, 5, "deployment"),
            "windows": _windows(item["windows"]),
        })
    changes = []
    for item in _list_field(state, "deployment_changes", "state"):
        _require(item, ("deployment_id", "day", "criticality", "windows"),
                 "deployment_change")
        deployment_id = _id_field(item, "deployment_id", "deployment_change")
        if deployment_id not in deployment_ids:
            _vf("change names an unknown deployment")
        changes.append({
            "deployment_id": deployment_id,
            "day": _int_field(item, "day", 0, BIG_DAY, "deployment_change"),
            "criticality": _int_field(item, "criticality", 1, 5,
                                      "deployment_change"),
            "windows": _windows(item["windows"]),
        })
    return (highest_day, meta_tokens, tokens, teams, deployment_ids,
            deployments, changes)


def _validate_tokens_ever(state, tokens):
    tokens_ever = []
    seen = set()
    for token in _list_field(state, "tokens_ever", "state"):
        if not isinstance(token, str) or token == "":
            _vf("state.tokens_ever must hold non-empty strings")
        if token in seen:
            _vf("state.tokens_ever must be unique")
        seen.add(token)
        tokens_ever.append(token)
    for token in tokens:
        if token not in seen:
            _vf("tokens_ever must hold every current token")
    return tokens_ever


def _validate_token_changes(state):
    result = []
    for item in _list_field(state, "token_changes", "state"):
        _require(item, ("day", "target", "token"), "token_change")
        target = item["target"]
        if not isinstance(target, str) or target == "":
            _vf("token_change.target must be a non-empty string")
        result.append({
            "day": _int_field(item, "day", 0, BIG_DAY, "token_change"),
            "target": target,
            "token": _token_value(item["token"], "token_change.token"),
        })
    return result


def _validate_idempotency(state):
    result = []
    seen = set()
    for item in _list_field(state, "idempotency", "state"):
        _require(item, ("caller", "key", "path", "body", "status", "response"),
                 "idempotency")
        caller = item["caller"]
        key = item["key"]
        path = item["path"]
        if not isinstance(caller, str) or caller == "":
            _vf("idempotency.caller must be a non-empty string")
        if not isinstance(key, str) or not 1 <= len(key) <= 200:
            _vf("idempotency.key must be 1 to 200 characters")
        if not isinstance(path, str) or path == "":
            _vf("idempotency.path must be a non-empty string")
        if (caller, key) in seen:
            _vf("idempotency entries must be unique per caller and key")
        seen.add((caller, key))
        if not isinstance(item["body"], dict):
            _vf("idempotency.body must be a JSON object")
        if type(item["status"]) is not int or not 200 <= item["status"] <= 599:
            _vf("idempotency.status must be an HTTP status")
        if not isinstance(item["response"], dict):
            _vf("idempotency.response must be a JSON object")
        result.append({
            "caller": caller, "key": key, "path": path,
            "body": item["body"], "status": item["status"],
            "response": item["response"],
        })
    return result


def validate_stage1_export_state(state):
    """Validate a stage-1 export and return it in stage-2 shape (all plain)."""
    _require(state, STAGE1_STATE_KEYS, "state")
    (highest_day, meta_tokens, tokens, teams, deployment_ids,
     deployments, changes) = _validate_common_state(state)

    releases = []
    release_set = set()
    for item in _list_field(state, "releases", "state"):
        _require(item, ("package", "version", "day"), "release")
        package = _package_field(item, "package", "release")
        version = version_str(_version_field(item, "version", "release"))
        identity = ("plain", package, version_key("plain", version))
        if identity in release_set:
            _vf("releases must be unique")
        release_set.add(identity)
        releases.append({
            "ecosystem": "plain", "package": package, "version": version,
            "day": _int_field(item, "day", 0, BIG_DAY, "release"),
        })

    advisories = []
    advisory_ids = set()
    advisory_packages = {}
    for item in _list_field(state, "advisories", "state"):
        _require(item, ("advisory_id", "package", "ranges", "severity",
                        "likelihood", "published_day", "exploited_day"),
                 "advisory")
        advisory_id = _id_field(item, "advisory_id", "advisory")
        if advisory_id in advisory_ids:
            _vf("advisory ids must be unique")
        advisory_ids.add(advisory_id)
        package = _package_field(item, "package", "advisory")
        ranges, _ = parse_ranges(item["ranges"], "plain")
        exploited_day = item["exploited_day"]
        if exploited_day is not None and (type(exploited_day) is not int
                                          or exploited_day < 0):
            _vf("advisory.exploited_day must be null or a non-negative integer")
        advisory_packages[advisory_id] = ("plain", package)
        advisories.append({
            "advisory_id": advisory_id, "ecosystem": "plain",
            "package": package, "ranges": ranges,
            "severity": _int_field(item, "severity", 0, 100, "advisory"),
            "likelihood": _int_field(item, "likelihood", 0, 1000, "advisory"),
            "published_day": _int_field(item, "published_day", 0, BIG_DAY,
                                        "advisory"),
            "exploited_day": exploited_day,
        })

    scans = []
    for item in _list_field(state, "scans", "state"):
        _require(item, ("deployment_id", "day", "packages"), "scan")
        deployment_id = _id_field(item, "deployment_id", "scan")
        if deployment_id not in deployment_ids:
            _vf("scan names an unknown deployment")
        packages = _scan_packages(item["packages"])
        for package in packages:
            identity = (package["ecosystem"], package["package"],
                        version_key(package["ecosystem"], package["version"]))
            if identity not in release_set:
                _vf("scan names a package and version that are not released")
        scans.append({
            "deployment_id": deployment_id,
            "day": _int_field(item, "day", 0, BIG_DAY, "scan"),
            "packages": packages,
        })

    runs = []
    run_deployments = set()
    for item in _list_field(state, "runs", "state"):
        _require(item, ("deployment_id", "packages", "last_scan_day"), "run")
        deployment_id = _id_field(item, "deployment_id", "run")
        if deployment_id not in deployment_ids:
            _vf("run names an unknown deployment")
        if deployment_id in run_deployments:
            _vf("runs must be unique per deployment")
        run_deployments.add(deployment_id)
        packages = _scan_packages(item["packages"])
        for package in packages:
            identity = (package["ecosystem"], package["package"],
                        version_key(package["ecosystem"], package["version"]))
            if identity not in release_set:
                _vf("run names a package and version that are not released")
        runs.append({
            "deployment_id": deployment_id,
            "packages": packages,
            "last_scan_day": _int_field(item, "last_scan_day", 0, BIG_DAY, "run"),
        })

    exposures = []
    for item in _list_field(state, "exposures", "state"):
        _require(item, ("deployment_id", "advisory_id", "package", "version",
                        "opened_day", "closed_day", "fix_by"), "exposure")
        deployment_id = _id_field(item, "deployment_id", "exposure")
        advisory_id = _id_field(item, "advisory_id", "exposure")
        if deployment_id not in deployment_ids:
            _vf("exposure names an unknown deployment")
        if advisory_id not in advisory_ids:
            _vf("exposure names an unknown advisory")
        package = _package_field(item, "package", "exposure")
        if advisory_packages[advisory_id] != ("plain", package):
            _vf("exposure does not match its advisory's package")
        version = version_str(_version_field(item, "version", "exposure"))
        closed_day = item["closed_day"]
        if closed_day is not None and (type(closed_day) is not int
                                       or closed_day < 0):
            _vf("exposure.closed_day must be null or a non-negative integer")
        exposures.append({
            "deployment_id": deployment_id,
            "advisory_id": advisory_id,
            "ecosystem": "plain",
            "package": package,
            "version": version,
            "opened_day": _int_field(item, "opened_day", 0, BIG_DAY, "exposure"),
            "closed_day": closed_day,
            "fix_by": _int_field(item, "fix_by", 0, BIG_DAY, "exposure"),
        })

    plans = []
    plan_days = set()
    for item in _list_field(state, "plans", "state"):
        _require(item, ("day", "slots", "upgrades"), "plan")
        day = _int_field(item, "day", 0, BIG_DAY, "plan")
        if day in plan_days:
            _vf("plan days must be unique")
        plan_days.add(day)
        if not isinstance(item["upgrades"], list):
            _vf("plan.upgrades must be a list")
        upgrades = []
        for upgrade in item["upgrades"]:
            _require(upgrade, ("deployment_id", "package", "version"), "upgrade")
            deployment_id = _id_field(upgrade, "deployment_id", "upgrade")
            if deployment_id not in deployment_ids:
                _vf("upgrade names an unknown deployment")
            upgrades.append({
                "deployment_id": deployment_id,
                "ecosystem": "plain",
                "package": _package_field(upgrade, "package", "upgrade"),
                "version": version_str(
                    _version_field(upgrade, "version", "upgrade")),
            })
        plans.append({
            "day": day,
            "slots": _int_field(item, "slots", 0, 1000, "plan"),
            "upgrades": upgrades,
        })

    return {
        "highest_day": highest_day,
        "feed_token": meta_tokens["feed_token"],
        "scanner_token": meta_tokens["scanner_token"],
        "ops_token": meta_tokens["ops_token"],
        "teams": teams,
        "deployments": deployments,
        "deployment_changes": changes,
        "releases": releases,
        "advisories": advisories,
        "scans": scans,
        "runs": runs,
        "exposures": exposures,
        "plans": plans,
        "tokens_ever": _validate_tokens_ever(state, tokens),
        "token_changes": _validate_token_changes(state),
        "idempotency": _validate_idempotency(state),
        "yanks": [],
        "freezes": [],
    }


def validate_stage2_export_state(state):
    """Validate a stage-2 export completely; return normalized values."""
    _require(state, STAGE2_STATE_KEYS, "state")
    (highest_day, meta_tokens, tokens, teams, deployment_ids,
     deployments, changes) = _validate_common_state(state)

    releases = []
    release_set = set()
    for item in _list_field(state, "releases", "state"):
        _require(item, ("ecosystem", "package", "version", "day"), "release")
        ecosystem = _export_ecosystem(item, "release")
        package = _package_field(item, "package", "release")
        version = _export_version(item, "version", ecosystem, "release")
        identity = (ecosystem, package, version_key(ecosystem, version))
        if identity in release_set:
            _vf("releases must be unique")
        release_set.add(identity)
        releases.append({
            "ecosystem": ecosystem, "package": package, "version": version,
            "day": _int_field(item, "day", 0, BIG_DAY, "release"),
        })

    advisories = []
    advisory_ids = set()
    advisory_packages = {}
    for item in _list_field(state, "advisories", "state"):
        _require(item, ("advisory_id", "ecosystem", "package", "ranges",
                        "severity", "likelihood", "published_day",
                        "exploited_day"), "advisory")
        advisory_id = _id_field(item, "advisory_id", "advisory")
        if advisory_id in advisory_ids:
            _vf("advisory ids must be unique")
        advisory_ids.add(advisory_id)
        ecosystem = _export_ecosystem(item, "advisory")
        package = _package_field(item, "package", "advisory")
        ranges, _ = parse_ranges(item["ranges"], ecosystem)
        exploited_day = item["exploited_day"]
        if exploited_day is not None and (type(exploited_day) is not int
                                          or exploited_day < 0):
            _vf("advisory.exploited_day must be null or a non-negative integer")
        advisory_packages[advisory_id] = (ecosystem, package)
        advisories.append({
            "advisory_id": advisory_id, "ecosystem": ecosystem,
            "package": package, "ranges": ranges,
            "severity": _int_field(item, "severity", 0, 100, "advisory"),
            "likelihood": _int_field(item, "likelihood", 0, 1000, "advisory"),
            "published_day": _int_field(item, "published_day", 0, BIG_DAY,
                                        "advisory"),
            "exploited_day": exploited_day,
        })

    scans = []
    for item in _list_field(state, "scans", "state"):
        _require(item, ("deployment_id", "day", "packages"), "scan")
        deployment_id = _id_field(item, "deployment_id", "scan")
        if deployment_id not in deployment_ids:
            _vf("scan names an unknown deployment")
        packages = _scan_packages(item["packages"])
        for package in packages:
            identity = (package["ecosystem"], package["package"],
                        version_key(package["ecosystem"], package["version"]))
            if identity not in release_set:
                _vf("scan names a package and version that are not released")
        scans.append({
            "deployment_id": deployment_id,
            "day": _int_field(item, "day", 0, BIG_DAY, "scan"),
            "packages": packages,
        })

    runs = []
    run_deployments = set()
    for item in _list_field(state, "runs", "state"):
        _require(item, ("deployment_id", "packages", "last_scan_day"), "run")
        deployment_id = _id_field(item, "deployment_id", "run")
        if deployment_id not in deployment_ids:
            _vf("run names an unknown deployment")
        if deployment_id in run_deployments:
            _vf("runs must be unique per deployment")
        run_deployments.add(deployment_id)
        packages = _scan_packages(item["packages"])
        for package in packages:
            identity = (package["ecosystem"], package["package"],
                        version_key(package["ecosystem"], package["version"]))
            if identity not in release_set:
                _vf("run names a package and version that are not released")
        runs.append({
            "deployment_id": deployment_id,
            "packages": packages,
            "last_scan_day": _int_field(item, "last_scan_day", 0, BIG_DAY, "run"),
        })

    exposures = []
    for item in _list_field(state, "exposures", "state"):
        _require(item, ("deployment_id", "advisory_id", "ecosystem", "package",
                        "version", "opened_day", "closed_day", "fix_by"),
                 "exposure")
        deployment_id = _id_field(item, "deployment_id", "exposure")
        advisory_id = _id_field(item, "advisory_id", "exposure")
        if deployment_id not in deployment_ids:
            _vf("exposure names an unknown deployment")
        if advisory_id not in advisory_ids:
            _vf("exposure names an unknown advisory")
        ecosystem = _export_ecosystem(item, "exposure")
        package = _package_field(item, "package", "exposure")
        if advisory_packages[advisory_id] != (ecosystem, package):
            _vf("exposure does not match its advisory's package")
        version = _export_version(item, "version", ecosystem, "exposure")
        closed_day = item["closed_day"]
        if closed_day is not None and (type(closed_day) is not int
                                       or closed_day < 0):
            _vf("exposure.closed_day must be null or a non-negative integer")
        exposures.append({
            "deployment_id": deployment_id,
            "advisory_id": advisory_id,
            "ecosystem": ecosystem,
            "package": package,
            "version": version,
            "opened_day": _int_field(item, "opened_day", 0, BIG_DAY, "exposure"),
            "closed_day": closed_day,
            "fix_by": _int_field(item, "fix_by", 0, BIG_DAY, "exposure"),
        })

    plans = []
    plan_days = set()
    for item in _list_field(state, "plans", "state"):
        _require(item, ("day", "slots", "upgrades"), "plan")
        day = _int_field(item, "day", 0, BIG_DAY, "plan")
        if day in plan_days:
            _vf("plan days must be unique")
        plan_days.add(day)
        if not isinstance(item["upgrades"], list):
            _vf("plan.upgrades must be a list")
        upgrades = []
        for upgrade in item["upgrades"]:
            _require(upgrade, ("deployment_id", "ecosystem", "package",
                               "version"), "upgrade")
            deployment_id = _id_field(upgrade, "deployment_id", "upgrade")
            if deployment_id not in deployment_ids:
                _vf("upgrade names an unknown deployment")
            ecosystem = _export_ecosystem(upgrade, "upgrade")
            package = _package_field(upgrade, "package", "upgrade")
            version = _export_version(upgrade, "version", ecosystem, "upgrade")
            identity = (ecosystem, package, version_key(ecosystem, version))
            if identity not in release_set:
                _vf("upgrade names an unreleased version")
            upgrades.append({
                "deployment_id": deployment_id,
                "ecosystem": ecosystem,
                "package": package,
                "version": version,
            })
        plans.append({
            "day": day,
            "slots": _int_field(item, "slots", 0, 1000, "plan"),
            "upgrades": upgrades,
        })

    yanks = []
    yank_set = set()
    for item in _list_field(state, "yanks", "state"):
        _require(item, ("ecosystem", "package", "version", "day"), "yank")
        ecosystem = _export_ecosystem(item, "yank")
        package = _package_field(item, "package", "yank")
        version = _export_version(item, "version", ecosystem, "yank")
        identity = (ecosystem, package, version_key(ecosystem, version))
        if identity not in release_set:
            _vf("yank names an unreleased version")
        if identity in yank_set:
            _vf("yanks must be unique")
        yank_set.add(identity)
        yanks.append({
            "ecosystem": ecosystem, "package": package, "version": version,
            "day": _int_field(item, "day", 0, BIG_DAY, "yank"),
        })

    freezes = []
    for item in _list_field(state, "freezes", "state"):
        _require(item, ("deployment_id", "from", "until", "day"), "freeze")
        deployment_id = _id_field(item, "deployment_id", "freeze")
        if deployment_id not in deployment_ids:
            _vf("freeze names an unknown deployment")
        day = _int_field(item, "day", 0, BIG_DAY, "freeze")
        from_day = _int_field(item, "from", 0, BIG_DAY, "freeze")
        until_day = _int_field(item, "until", 0, BIG_DAY, "freeze")
        if from_day < day:
            _vf("freeze.from must be at least day")
        if until_day < from_day:
            _vf("freeze.until must be at least freeze.from")
        freezes.append({
            "deployment_id": deployment_id,
            "from": from_day, "until": until_day, "day": day,
        })

    return {
        "highest_day": highest_day,
        "feed_token": meta_tokens["feed_token"],
        "scanner_token": meta_tokens["scanner_token"],
        "ops_token": meta_tokens["ops_token"],
        "teams": teams,
        "deployments": deployments,
        "deployment_changes": changes,
        "releases": releases,
        "advisories": advisories,
        "scans": scans,
        "runs": runs,
        "exposures": exposures,
        "plans": plans,
        "tokens_ever": _validate_tokens_ever(state, tokens),
        "token_changes": _validate_token_changes(state),
        "idempotency": _validate_idempotency(state),
        "yanks": yanks,
        "freezes": freezes,
    }


def _validate_export_requires(value, ecosystem, package, what):
    if not isinstance(value, list) or len(value) > 10:
        _vf("%s.requires must be a list of up to 10 requirements" % what)
    result = []
    seen = set()
    for item in value:
        if not isinstance(item, dict) or set(item) != {"package", "range"}:
            _vf("each requirement must have exactly package and range")
        required = item["package"]
        if not valid_package(required):
            _vf("a requirement names an invalid package")
        if required == package:
            _vf("a release cannot require its own package")
        if required in seen:
            _vf("a requirement may name a package only once")
        seen.add(required)
        rng = item["range"]
        if not isinstance(rng, dict) or set(rng) != {"introduced", "fixed"}:
            _vf("a requirement range must have exactly introduced and fixed")
        introduced = rng["introduced"]
        fixed = rng["fixed"]
        try:
            range_keys(ecosystem, {"introduced": introduced, "fixed": fixed})
        except VersionError as exc:
            _vf("invalid requirement range: %s" % exc)
        result.append({
            "package": required,
            "range": {"introduced": introduced, "fixed": fixed},
        })
    return result


def _as_stage3(values, floor):
    for release in values["releases"]:
        release.setdefault("requires", [])
    for deployment in values["deployments"]:
        deployment.setdefault("initial_criticality", deployment["criticality"])
        deployment.setdefault("initial_windows", list(deployment["windows"]))
    values["history_floor"] = floor
    return values


def validate_stage3_export_state(state):
    """Validate a stage-3 export; reuse the stage-2 schema for the common part."""
    if not isinstance(state, dict):
        _vf("state must be a JSON object")
    if "history_floor" not in state:
        _vf("state.history_floor is missing")
    releases_raw = state.get("releases")
    deployments_raw = state.get("deployments")
    if not isinstance(releases_raw, list) or not isinstance(deployments_raw, list):
        _vf("state.releases and state.deployments must be lists")
    for item in releases_raw:
        if not isinstance(item, dict):
            _vf("each release must be a JSON object")
    for item in deployments_raw:
        if not isinstance(item, dict):
            _vf("each deployment must be a JSON object")
    v2_state = dict(state)
    v2_state.pop("history_floor", None)
    v2_state["releases"] = [
        {key: item.get(key) for key in
         ("ecosystem", "package", "version", "day")}
        for item in releases_raw]
    v2_state["deployments"] = [
        {key: item.get(key) for key in
         ("deployment_id", "team_id", "criticality", "windows")}
        for item in deployments_raw]
    values = validate_stage2_export_state(v2_state)
    floor = _int_field(state, "history_floor", 0, BIG_DAY, "state")
    if floor > values["highest_day"]:
        _vf("history_floor must not exceed the highest accepted day")
    original_deployments = {
        item.get("deployment_id"): item for item in deployments_raw}
    for deployment in values["deployments"]:
        original = original_deployments.get(deployment["deployment_id"], {})
        _require(original, ("deployment_id", "team_id", "criticality",
                            "windows", "initial_criticality",
                            "initial_windows"), "deployment")
        deployment["initial_criticality"] = _int_field(
            original, "initial_criticality", 1, 5, "deployment")
        deployment["initial_windows"] = _windows(original["initial_windows"])
    original_releases = {
        (item.get("ecosystem"), item.get("package"), item.get("version")): item
        for item in releases_raw}
    for release in values["releases"]:
        original = original_releases.get(
            (release["ecosystem"], release["package"], release["version"]), {})
        _require(original, ("ecosystem", "package", "version", "day",
                            "requires"), "release")
        release["requires"] = _validate_export_requires(
            original["requires"], release["ecosystem"], release["package"],
            "release")
    values["history_floor"] = floor
    return values


def _as_stage4_legacy(values):
    for advisory in values["advisories"]:
        advisory.setdefault("published_ranges", advisory["ranges"])
        advisory.setdefault("published_severity", advisory["severity"])
        advisory.setdefault("amended_day", None)
        advisory.setdefault("withdrawn_day", None)
        advisory.setdefault("accepted_seq", 0)
    for scan in values["scans"]:
        scan.setdefault("accepted_seq", 0)
    for change in values["deployment_changes"]:
        change.setdefault("accepted_seq", 0)
    for run in values["runs"]:
        run.setdefault("last_scan_seq", 0)
    values.setdefault("request_log", [])
    values.setdefault("advisory_amendments", [])
    values.setdefault("advisory_withdrawals", [])
    values.setdefault("exploit_flags", [])
    values.setdefault("acceptances", [])
    for advisory in values["advisories"]:
        if advisory.get("exploited_day") is not None:
            values["exploit_flags"].append({
                "advisory_id": advisory["advisory_id"],
                "day": advisory["exploited_day"],
                "exploited_day": advisory["exploited_day"],
                "accepted_seq": 0,
            })
    highest = values["highest_day"]
    values["known_floor"] = highest
    values["scan_floor"] = highest
    return values


def validate_stage4_export_state(state):
    if not isinstance(state, dict):
        _vf("state must be a JSON object")
    extra_keys = ("known_floor", "scan_floor", "request_log",
                  "advisory_amendments", "advisory_withdrawals",
                  "exploit_flags", "acceptances")
    for key in extra_keys:
        if key not in state:
            _vf("state.%s is missing" % key)
    raw_lists = {}
    for key in ("advisories", "scans", "deployment_changes", "runs"):
        raw = state.get(key)
        if not isinstance(raw, list):
            _vf("state.%s must be a list" % key)
        for item in raw:
            if not isinstance(item, dict):
                _vf("each %s entry must be a JSON object" % key)
        raw_lists[key] = raw
    v3_state = dict(state)
    for key in extra_keys:
        v3_state.pop(key, None)
    v3_state["advisories"] = [
        {key: item.get(key) for key in
         ("advisory_id", "ecosystem", "package", "ranges", "severity",
          "likelihood", "published_day", "exploited_day")}
        for item in raw_lists["advisories"]]
    v3_state["scans"] = [
        {key: item.get(key) for key in ("deployment_id", "day", "packages")}
        for item in raw_lists["scans"]]
    v3_state["deployment_changes"] = [
        {key: item.get(key) for key in
         ("deployment_id", "day", "criticality", "windows")}
        for item in raw_lists["deployment_changes"]]
    v3_state["runs"] = [
        {key: item.get(key) for key in
         ("deployment_id", "packages", "last_scan_day")}
        for item in raw_lists["runs"]]
    values = validate_stage3_export_state(v3_state)
    highest = values["highest_day"]
    known_floor = _int_field(state, "known_floor", 0, BIG_DAY, "state")
    scan_floor = _int_field(state, "scan_floor", 0, BIG_DAY, "state")
    if known_floor > highest or scan_floor > highest:
        _vf("state floors must not exceed the highest accepted day")
    for index, advisory in enumerate(values["advisories"]):
        original = raw_lists["advisories"][index]
        _require(original, ("advisory_id", "ecosystem", "package", "ranges",
                            "severity", "likelihood", "published_day",
                            "exploited_day", "published_ranges",
                            "published_severity", "amended_day",
                            "withdrawn_day", "accepted_seq"), "advisory")
        published_ranges, _ = parse_ranges(
            original["published_ranges"], advisory["ecosystem"])
        advisory["published_ranges"] = published_ranges
        advisory["published_severity"] = _int_field(
            original, "published_severity", 0, 100, "advisory")
        amended = original["amended_day"]
        withdrawn = original["withdrawn_day"]
        if amended is not None and (type(amended) is not int or amended < 0):
            _vf("advisory.amended_day must be null or a non-negative integer")
        if withdrawn is not None and (type(withdrawn) is not int or withdrawn < 0):
            _vf("advisory.withdrawn_day must be null or a non-negative integer")
        advisory["amended_day"] = amended
        advisory["withdrawn_day"] = withdrawn
        advisory["accepted_seq"] = _int_field(
            original, "accepted_seq", 0, BIG_DAY, "advisory")
    for index, scan in enumerate(values["scans"]):
        scan["accepted_seq"] = _int_field(
            raw_lists["scans"][index], "accepted_seq", 0, BIG_DAY, "scan")
    for index, change in enumerate(values["deployment_changes"]):
        change["accepted_seq"] = _int_field(
            raw_lists["deployment_changes"][index], "accepted_seq", 0,
            BIG_DAY, "deployment_change")
    for index, run in enumerate(values["runs"]):
        run["last_scan_seq"] = _int_field(
            raw_lists["runs"][index], "last_scan_seq", 0, BIG_DAY, "run")

    log = []
    log_seqs = set()
    for item in _list_field(state, "request_log", "state"):
        _require(item, ("seq", "day", "kind"), "request_log")
        seq = _int_field(item, "seq", 0, BIG_DAY, "request_log")
        if seq in log_seqs:
            _vf("request_log seq values must be unique")
        log_seqs.add(seq)
        kind = item["kind"]
        if not isinstance(kind, str) or kind == "":
            _vf("request_log.kind must be a non-empty string")
        log.append({"seq": seq,
                    "day": _int_field(item, "day", 0, BIG_DAY, "request_log"),
                    "kind": kind})
    log.sort(key=lambda entry: entry["seq"])

    advisory_map = {item["advisory_id"]: item for item in values["advisories"]}
    deployment_ids = {item["deployment_id"] for item in values["deployments"]}

    amendments = []
    for item in _list_field(state, "advisory_amendments", "state"):
        _require(item, ("advisory_id", "day", "ranges", "severity",
                        "accepted_seq"), "amendment")
        advisory_id = _id_field(item, "advisory_id", "amendment")
        if advisory_id not in advisory_map:
            _vf("an amendment names an unknown advisory")
        day = _int_field(item, "day", 0, BIG_DAY, "amendment")
        ranges = item["ranges"]
        if ranges is not None:
            ranges, _ = parse_ranges(
                ranges, advisory_map[advisory_id]["ecosystem"])
        severity = item["severity"]
        if severity is not None:
            severity = _int_field(item, "severity", 0, 100, "amendment")
        if ranges is None and severity is None:
            _vf("an amendment must change ranges or severity")
        amendments.append({
            "advisory_id": advisory_id, "day": day, "ranges": ranges,
            "severity": severity,
            "accepted_seq": _int_field(item, "accepted_seq", 0, BIG_DAY,
                                       "amendment"),
        })

    withdrawals = []
    for item in _list_field(state, "advisory_withdrawals", "state"):
        _require(item, ("advisory_id", "day", "accepted_seq"), "withdrawal")
        advisory_id = _id_field(item, "advisory_id", "withdrawal")
        if advisory_id not in advisory_map:
            _vf("a withdrawal names an unknown advisory")
        withdrawals.append({
            "advisory_id": advisory_id,
            "day": _int_field(item, "day", 0, BIG_DAY, "withdrawal"),
            "accepted_seq": _int_field(item, "accepted_seq", 0, BIG_DAY,
                                       "withdrawal"),
        })

    flags = []
    for item in _list_field(state, "exploit_flags", "state"):
        _require(item, ("advisory_id", "day", "exploited_day",
                        "accepted_seq"), "exploit_flag")
        advisory_id = _id_field(item, "advisory_id", "exploit_flag")
        if advisory_id not in advisory_map:
            _vf("an exploit flag names an unknown advisory")
        day = _int_field(item, "day", 0, BIG_DAY, "exploit_flag")
        exploited_day = _int_field(item, "exploited_day", 0, BIG_DAY,
                                   "exploit_flag")
        if exploited_day > day:
            _vf("an exploit flag's exploited_day must not exceed its day")
        flags.append({
            "advisory_id": advisory_id, "day": day,
            "exploited_day": exploited_day,
            "accepted_seq": _int_field(item, "accepted_seq", 0, BIG_DAY,
                                       "exploit_flag"),
        })

    acceptances = []
    for item in _list_field(state, "acceptances", "state"):
        _require(item, ("deployment_id", "advisory_id", "from", "until",
                        "day", "accepted_seq"), "acceptance")
        deployment_id = _id_field(item, "deployment_id", "acceptance")
        advisory_id = _id_field(item, "advisory_id", "acceptance")
        if deployment_id not in deployment_ids:
            _vf("an acceptance names an unknown deployment")
        if advisory_id not in advisory_map:
            _vf("an acceptance names an unknown advisory")
        from_day = _int_field(item, "from", 0, BIG_DAY, "acceptance")
        until_day = _int_field(item, "until", 0, BIG_DAY, "acceptance")
        if until_day < from_day:
            _vf("an acceptance's until must be at least from")
        acceptances.append({
            "deployment_id": deployment_id, "advisory_id": advisory_id,
            "from": from_day, "until": until_day,
            "day": _int_field(item, "day", 0, BIG_DAY, "acceptance"),
            "accepted_seq": _int_field(item, "accepted_seq", 0, BIG_DAY,
                                       "acceptance"),
        })

    values["known_floor"] = known_floor
    values["scan_floor"] = scan_floor
    values["request_log"] = log
    values["advisory_amendments"] = amendments
    values["advisory_withdrawals"] = withdrawals
    values["exploit_flags"] = flags
    values["acceptances"] = acceptances
    return values
