"""One-shot fixed-manager delivery. Reserve before I/O and never retry an uncertain send."""
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone

from .desk_dot import dot_receipt
from .desk_muse import muse_receipt
from .desk_queue import OPEN, Rejected, need, transaction
from .desk_receipts import local_answer
from .desk_snapshot import ROOT, digest
from .desk_transport import DeliveryError, extract, parse_answer, prepare, question, run_cli


def request_send(desk, msg):
    need(msg["channel"] == "manager", "請選擇固定總管。")
    need(desk.ready(msg.get("decision")), "本題沒有時效內的核對證據，暫停派送。")
    need(not any(j["phase"] in OPEN and j["channel"] == "manager" and j["provider"] == msg["provider"]
                 for j in desk.jobs), "這個總管已有未完成的請求。")
    j = desk.queue(msg, sending=True)
    j.update(auto_send=True, delivery="ready", synthetic=desk.data.get("synthetic") is True)
    return j["id"]


def verify_open(desk, key, stage):
    j = desk.get(key)
    need(j.get("auto_send") and j.get("delivery") == stage and j["phase"] == "queued",
         "請求已處理或不適用。")
    need(j["route_pin"] == desk.route_pin(j["provider"]), "總管已變更。")
    need(j["synthetic"] == (desk.data.get("synthetic") is True), "測試與正式範圍不符。")
    return j


def finish(desk, key, expected, text, stage="sending", *, sent=None):
    job = verify_open(desk, key, stage)
    need(job["route_pin"] == expected, "回覆來源已變更。")
    choice, reason = parse_answer(text, job)
    job.update(phase="received", received=desk.now, delivery="returned",
               reply_source="local" if sent else "cli",
               response_digest=digest(text), request_digest=digest(sent or question(job)))
    desk.answer(job, choice, reason)
    return job["phase"]


def collect(desk, base=None):
    """Inspect pending, pinned requests only. Reading never starts or retries a send."""
    for job in desk.latest.values():
        if not job.get("auto_send") or job["phase"] != "queued":
            continue
        stage = job["delivery"]
        if stage == "reserved":
            elapsed = datetime.fromisoformat(desk.now) - datetime.fromisoformat(job["reserved_at"])
            if elapsed.total_seconds() >= 300:
                stage = "uncertain"
                job.update(delivery=stage, delivery_error="timeout")
        if stage in ("ready", "checking", "sending"):
            at = job.get("started", job.get("checked", job["created"]))
            if (datetime.fromisoformat(desk.now) - datetime.fromisoformat(at)).total_seconds() < 300:
                continue
            stage = "uncertain" if stage == "sending" else "blocked"
            job.update(delivery=stage, delivery_error="interrupted")
        if stage not in ("blocked", "uncertain", "reserved"):
            continue
        if job["provider"] in ("dot", "muse"):
            if stage == "blocked":
                continue
            try:
                muse = job["provider"] == "muse"
                matched = muse_receipt(desk, job) if muse else dot_receipt(desk, job)
                if matched:
                    sent, answer, pin = matched
                    if digest(sent) != job["request_digest"]:
                        raise DeliveryError("identity")
                    finish(desk, job["id"], job["route_pin"], answer, stage, sent=sent)
                    job.update(reply_source="muse_ax" if muse else "dot_file", reply_sha256=pin)
                    job.pop("delivery_error", None)
            except (DeliveryError, Rejected, KeyError, TypeError):
                job.update(delivery="uncertain", delivery_error="invalid-reply")
            continue
        try:
            receipt = local_answer(desk, job, base)
            if receipt:
                sent, answer = receipt
                if job.get("outbox") and digest(sent) != job["request_digest"]:
                    continue
                finish(desk, job["id"], job["route_pin"], answer, stage, sent=sent)
        except (DeliveryError, sqlite3.Error, OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
            # A missing, inconsistent or changing index must not block other managers or publish an answer.
            continue


def launch(key, trial=""):
    """Run a single reserved dispatch after releasing the journal lock."""
    code = ("import sys; sys.path.insert(0,sys.argv[1]); "
            "from tools.desk_dispatch import worker; worker(sys.argv[2], sys.argv[3])")
    try:
        subprocess.Popen([sys.executable, "-IB", "-c", code, str(ROOT), key, trial], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        mark_error(key, "blocked", "launch", worker_session(trial))


def worker_session(trial):
    if not trial:
        return transaction
    from pathlib import Path
    from .desk_trial import session_for
    return session_for(Path(trial))


def worker(key, trial):
    return deliver(key, worker_session(trial))


def mark_error(key, status, detail, session):
    try:
        with session() as desk:
            j = desk.get(key)
            if j.get("auto_send") and j.get("delivery") in ("ready", "checking", "sending"):
                j.update(delivery=status, delivery_error=detail, checked=desk.now)
    except (Rejected, OSError, ValueError, KeyError):
        return "invalidated"
    return status


def deliver(key, session=transaction):
    # Only the process that performs the ready -> checking transition may send.
    with session() as desk:
        job = verify_open(desk, key, "ready")
        provider = job["provider"]
        need(provider not in ("dot", "muse"), "Dot 與 Muse 只允許由本機 App 派送。")
        thread = desk.routes[provider]
        info = desk.state.get("profiles", {}).get(provider)
        job.update(delivery="checking", checked=desk.now)
    launched = False
    try:
        argv, cwd, identity = prepare(provider, thread, info)
        with session() as desk:
            job = verify_open(desk, key, "checking")
            if not desk.current(job):
                raise DeliveryError("stale")
            if desk.routes[provider] != thread:
                raise DeliveryError("identity")
            expected = job["route_pin"]
            text = question(job)
            job.update(delivery="sending", started=desk.now, request_digest=digest(text))
        launched = True
        output = run_cli(argv, cwd, text, timeout=180)
        result = extract(provider, identity, output)
        with session() as desk:
            return finish(desk, key, expected, result)
    except (DeliveryError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        code = str(exc) if isinstance(exc, DeliveryError) else "invalid"
        uncertain = launched and code != "busy"
        return mark_error(key, "uncertain" if uncertain else "blocked", code, session)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("One pending request required")
    print(deliver(sys.argv[1]))
