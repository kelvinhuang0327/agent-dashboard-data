"""Opt-in, local observation cache. A short-lived reader runs outside the review lock."""
import fcntl
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import desk_chain
from . import desk_evidence
from .desk_github import DASH, OID, fetch
from .desk_handoffs import CONFIG, private_sources
from .desk_rounds import ERRORS
from .desk_rulings import issue, observe
from .desk_snapshot import ROOT, digest, package, write_once
from .generate import safe
from .validate import _stamp, load_data

SETTINGS = "github-sync.json"
CACHE = "github-observation.json"
HEALTH = "github-health.json"
FAILURES = (*ERRORS, subprocess.SubprocessError)


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def private(file):
    st = safe(file).stat()
    if st.st_uid != os.getuid() or st.st_mode & 0o077 or st.st_size > 9_000_000:
        raise ValueError("untrusted sync file")
    return load_data(file)


def settings(folder):
    file = folder / SETTINGS
    if not file.exists():
        return None
    opts = private(file)
    if opts.get("enabled") is False:
        return None
    interval = opts.get("interval_seconds", 300)
    if (opts.get("format") != 1 or opts.get("enabled") is not True or type(interval) is not int
            or not 60 <= interval <= 1800):
        raise ValueError("invalid sync settings")
    names = private(folder / CONFIG)["repos"]
    if not isinstance(names, list) or not names or not all(isinstance(v, str) for v in names):
        raise ValueError("no configured repositories")
    return sorted(set(names) | {DASH}), interval


def save(file, data):
    write_once(file, json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")))


def cached(folder, names, root):
    file = folder / CACHE
    if not file.exists():
        return None, None
    doc = private(file)
    entry = doc["observation"]
    if digest(entry) != doc["sha256"] or not OID.fullmatch(entry["source"]):
        raise ValueError("invalid observation")
    if sorted(entry["repos"]) != names:
        return None, None
    if (entry["source"] != entry["repos"][DASH]["sha"]
            or entry["decisions_sha"] != digest(entry["raw"]["decisions"])):
        raise ValueError("invalid source")
    if not (_stamp(entry["raw"]["updated_at"]) <= _stamp(entry["completed_at"])
            and _stamp(entry["observed_at"]) <= _stamp(entry["completed_at"])):
        raise ValueError("invalid observation clock")
    packet = package(root, raw=entry["raw"], ledger=entry["ledger"])
    if "rulings" in entry:
        current = issue(entry, packet, entry["probes"], entry["interval"])
        if current != entry["rulings"]:
            raise ValueError("local ruling scope changed")
        packet["rulings"] = current
    return entry, packet


def due(folder, names, interval, at):
    try:
        health = private(folder / HEALTH)
        age = (_stamp(at) - _stamp(health["attempt"])).total_seconds()
        delay = interval if health["state"] == "ok" else min(interval, 90)
        return health["scope"] != digest(names) or age < 0 or age >= delay
    except ERRORS:
        return True


def refresh(folder, root=ROOT):
    """No retries in a worker. Never publish a half-read snapshot or renew a failed observation."""
    if folder.is_symlink() or folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o077:
        raise ValueError("invalid private directory")
    with safe(folder / "github-sync.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "busy"
        opts = settings(folder)
        if not opts or not due(folder, *opts, utc()):
            return "skipped"
        names, _ = opts
        status = dict(attempt=utc(), scope=digest(names), state="reading")
        try:
            last = private(folder / HEALTH)
            if last.get("scope") == status["scope"] and last.get("state") in ("offline", "invalid"):
                status["state"] = last["state"]
        except ERRORS:
            pass
        save(folder / HEALTH, status)
        try:
            try:
                _, prior = cached(folder, names, root)
            except ERRORS:
                prior = None
            reports = package(root)["snapshot"]["reports"]
            result = fetch(names, private_sources(folder, reports), prior, root)
            workspace = private(folder / CONFIG).get("workspace")
            result["probes"] = observe(result, Path(workspace) if workspace else None)
            register = folder / desk_chain.REGISTER
            pending = {d["id"]: d for d in result["raw"]["decisions"] if d["status"] == "pending"}
            if workspace and desk_chain.KEY in pending and register.exists():
                try:
                    info = result["probes"]["pending_v1"]
                    info["verified_chain"] = desk_chain.registered(
                        Path(workspace), pending[desk_chain.KEY], private(register), info["lineage"])
                except ERRORS:
                    result["warnings"].append("85 組歷史串接證據未能重查，暫停原題，不重跑。")
            later = folder / desk_evidence.LINEAGE_REGISTER
            if workspace and later.exists():
                try:
                    info = result["probes"]["pending_v1"]
                    info["verified_later_lineage"] = desk_evidence.checked_lineage(
                        Path(workspace), private(later), info["history"])
                except ERRORS:
                    result["warnings"].append("後續串接證據已變更或無法核對，保留最後已知狀態。")
            if settings(folder) != opts or private(folder / CONFIG).get("workspace") != workspace:
                raise ValueError("scope changed")
            result.update(observed_at=status["attempt"], completed_at=utc())
            if _stamp(result["completed_at"]) < max(_stamp(result["observed_at"]),
                                                     _stamp(result["raw"]["updated_at"])):
                raise ValueError("clock or source in the future")
            result["interval"] = opts[1]
            packet = package(root, raw=result["raw"], ledger=result["ledger"])
            result["rulings"] = issue(result, packet, result["probes"], opts[1])
            save(folder / CACHE, {"observation": result, "sha256": digest(result)})
            status["state"] = "ok"
        except FAILURES as exc:
            status["state"] = "offline" if isinstance(exc, (OSError, subprocess.SubprocessError)) else "invalid"
        save(folder / HEALTH, status)
        return status["state"]


def schedule(folder):
    """Called only on a native read. Coalesce multiple windows without blocking App refreshes."""
    try:
        opts = settings(folder)
        if not opts or not due(folder, *opts, utc()):
            return
        code = ("import sys;sys.path.insert(0,sys.argv[1]);from pathlib import Path;"
                "from tools.desk_sync import refresh;refresh(Path(sys.argv[2]))")
        subprocess.Popen([sys.executable, "-IB", "-c", code, str(ROOT), str(folder)],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True, start_new_session=True)
    except FAILURES:
        return


def active(root: Path, folder: Path, now):
    """Select the local read model. Never copy GitHub observation time onto the decision ledger."""
    try:
        opts = settings(folder)
        if not opts:
            return package(root)
        names, interval = opts
        entry, packet = cached(folder, names, root)
        state = "waiting"
        if (folder / HEALTH).exists():
            health = private(folder / HEALTH)
            if health.get("scope") == digest(names):
                state = health["state"]
        if entry and packet:
            start = _stamp(entry["observed_at"])
            until = start + timedelta(seconds=interval * 2)
            if not _stamp(entry["completed_at"]) <= _stamp(now) < until:
                state = "late"
            sync = {k: entry[k] for k in ("repos", "source", "refs", "overlay", "observed_at",
                                          "warnings", "completed_at", "decisions_sha")}
            sync.update(interval=interval, state=state, until=until.isoformat(),
                        online=state in ("ok", "reading"))
            packet["sync"] = sync
            packet["exports"] = entry["exports"]
            return packet
    except ERRORS:
        state = "invalid"
    packet = package(root)
    packet["sync"] = {"state": state, "online": False, "repos": {}}
    return packet
