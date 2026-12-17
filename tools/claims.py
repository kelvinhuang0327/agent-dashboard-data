"""One trusted local coordinator for simulated work. Never dispatches an action."""

import hashlib
import json
import math
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path


class ClaimError(Exception):
    """Rejected operation: no lease or completion was granted."""


def _check(ok, code):
    if not ok:
        raise ClaimError(code)


def _name(value):
    _check(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:@#/-]{0,127}", value),
           "invalid_identifier")
    return value


def _deadline(now, ttl):
    _check(type(ttl) is int and 1 <= ttl <= 3600, "invalid_ttl")
    return now + ttl


def _digest(result):
    try:
        text = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                          allow_nan=False).encode("utf-8")
        _check(json.loads(text) == result, "invalid_result")
    except (ValueError, TypeError, RecursionError) as exc:
        raise ClaimError("invalid_result") from exc
    return hashlib.sha256(text).hexdigest()


_LEASE = ("task", "holder", "generation", "lease_id", "expires_at")
_RECEIPT = ("task", "holder", "generation", "key", "result_sha256", "completed_at")


def _row(db, task):
    return db.execute("SELECT * FROM jobs WHERE task=?", (_name(task),)).fetchone()


def _view(row, fields):
    return {field: row[field] for field in fields}


def _match(db, lease):
    _check(isinstance(lease, dict) and set(lease) == set(_LEASE)
           and type(lease["generation"]) is int
           and type(lease["expires_at"]) in (int, float), "invalid_lease")
    row = _row(db, lease["task"])
    _check(row and _view(row, _LEASE) == lease, "fenced")
    return row


def _live(row, now):
    _check(row["state"] == "active" and now < row["expires_at"], "not_live")


class Coordinator:
    """Use one dedicated SQLite file on a trusted local disk, never a Git snapshot."""

    def __init__(self, path, clock=time.time, *, expected_identity=None):
        self.path = Path(path).absolute()
        self.clock = clock
        _check(not self.path.is_symlink() and str(path) not in ("", ":memory:"), "unsafe_path")
        if expected_identity is None:
            try:
                os.close(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            except FileExistsError:
                pass
        _check(self.path.is_file(), "missing_database")
        with self._db() as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not tables:
                _check(expected_identity is None and self.path.stat().st_size == 0,
                       "foreign_database")
                db.execute("CREATE TABLE local_claims_v1 (identity TEXT PRIMARY KEY, last_time REAL NOT NULL)")
                db.execute("INSERT INTO local_claims_v1 VALUES (?,0)", (secrets.token_hex(16),))
                db.execute("""CREATE TABLE jobs (
                    task TEXT PRIMARY KEY, holder TEXT NOT NULL, generation INTEGER NOT NULL,
                    lease_id TEXT NOT NULL, expires_at REAL NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('active','released','completed')),
                    key TEXT UNIQUE, result_sha256 TEXT, completed_at REAL,
                    CHECK ((state='completed' AND key IS NOT NULL AND result_sha256 IS NOT NULL
                            AND completed_at IS NOT NULL) OR
                           (state!='completed' AND key IS NULL AND result_sha256 IS NULL
                            AND completed_at IS NULL)))""")
            else:
                _check(tables == {"local_claims_v1", "jobs"}, "foreign_database")
            ids = db.execute("SELECT identity FROM local_claims_v1").fetchall()
            _check(len(ids) == 1, "invalid_coordinator")
            self.identity = ids[0][0]
            _check(expected_identity is None or expected_identity == self.identity,
                   "coordinator_changed")

    @contextmanager
    def _db(self):
        # mode=rw prevents accidental recreation after an interrupted move.
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True,
                                     isolation_level=None, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    @contextmanager
    def _transaction(self):
        denied = None
        with self._db() as db:
            meta = db.execute("SELECT identity,last_time FROM local_claims_v1").fetchall()
            _check(len(meta) == 1 and meta[0][0] == self.identity, "coordinator_changed")
            now = self.clock()  # after acquiring writer lock, never from an agent
            _check(type(now) in (int, float) and 0 <= now < 253402300800
                   and math.isfinite(now) and now >= meta[0][1], "unsafe_clock")
            db.execute("UPDATE local_claims_v1 SET last_time=?", (now,))
            # Persist the observed clock even on denial. A rollback in wall time
            # must not reactivate a lease that was already observed to expire.
            db.execute("SAVEPOINT attempt")
            try:
                yield db, now
            except ClaimError as exc:
                db.execute("ROLLBACK TO attempt")
                denied = exc
        if denied is not None:
            raise denied

    def status(self, task):
        with self._transaction() as (db, now):
            row = _row(db, task)
            if not row:
                return {"task": task, "state": "available", "generation": 0}
            view = _view(row, ("task", "holder", "generation", "state", "expires_at"))
            if view["state"] == "active" and now >= view["expires_at"]:
                view["state"] = "expired"
            return view  # do not disclose the holder's token

    def claim(self, task, holder, ttl, expected_generation=0):
        _name(holder)
        _check(type(expected_generation) is int and 0 <= expected_generation < 2**63 - 1,
               "invalid_generation")
        with self._transaction() as (db, now):
            row = _row(db, task)
            _check(expected_generation == (row["generation"] if row else 0), "generation_conflict")
            if row:
                _check(row["state"] != "completed", "completed")
                _check(row["state"] == "released" or now >= row["expires_at"], "busy")
            values = (holder, expected_generation + 1, secrets.token_hex(16), _deadline(now, ttl), task)
            if row:
                db.execute("""UPDATE jobs SET holder=?,generation=?,lease_id=?,expires_at=?,
                              state='active' WHERE task=?""", values)
            else:
                db.execute("""INSERT INTO jobs(holder,generation,lease_id,expires_at,task,state)
                              VALUES (?,?,?,?,?,'active')""", values)
            return _view(_row(db, task), _LEASE)

    def renew(self, lease, ttl):
        with self._transaction() as (db, now):
            row = _match(db, lease)
            _live(row, now)
            end = _deadline(now, ttl)
            _check(end > row["expires_at"], "not_extension")
            db.execute("UPDATE jobs SET expires_at=?,lease_id=? WHERE task=?",
                       (end, secrets.token_hex(16), row["task"]))
            return _view(_row(db, row["task"]), _LEASE)

    def release(self, lease):
        with self._transaction() as (db, now):
            row = _match(db, lease)
            _live(row, now)
            db.execute("UPDATE jobs SET state='released' WHERE task=?", (row["task"],))

    def complete(self, lease, key, result):
        """Record only a simulation result hash; terminal per task, key unique per DB."""
        _name(key)
        digest = _digest(result)
        with self._transaction() as (db, now):
            row = _match(db, lease)
            if row["state"] == "completed":
                _check(row["key"] == key and row["result_sha256"] == digest, "receipt_conflict")
                return _view(row, _RECEIPT)  # exact replay, no second effect
            _live(row, now)
            _check(not db.execute("SELECT 1 FROM jobs WHERE key=?", (key,)).fetchone(), "key_used")
            db.execute("""UPDATE jobs SET state='completed',key=?,result_sha256=?,completed_at=?
                          WHERE task=?""", (key, digest, now, row["task"]))
            return _view(_row(db, row["task"]), _RECEIPT)

    def receipt(self, task, key):
        _name(key)
        with self._transaction() as (db, _):
            row = _row(db, task)
            return _view(row, _RECEIPT) if row and row["key"] == key else None
