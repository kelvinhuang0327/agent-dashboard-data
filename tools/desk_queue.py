"""Local review state machine. No repo writes, execution approvals or network transport."""
import fcntl
import json
import os
import re
import secrets
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .desk_managers import CLAUDE_SLOTS, claude_match, dot_binding, dot_target, muse_binding, muse_target
from .desk_snapshot import digest, package, shared_files, write_once
from .desk_sync import active
from .generate import ROOT, safe
from .validate import _stamp, load_data

PLATFORMS = ("claude", *CLAUDE_SLOTS, "codex", "gemini", "dot", "muse")
PARTS = {"question": "問題", "options": "選項", "scope": "適用範圍與依賴", "evidence": "證據"}
OPEN = ("queued", "prepared", "received")


class Rejected(ValueError):
    pass


def need(ok, message):
    if not ok:
        raise Rejected(message)


def empty():
    return {"format": 1, "routes": {}, "jobs": [], "links": {}}


def review_body(job):
    r = job["subject"]
    choices = "、".join(o["id"] + "（" + o["label"] + "）" for o in r["options"])
    if "review_scope" in job:
        # Only validated questions and aggregate observations go to the manager.
        return "\n".join(("問題　" + r["question"], "選項　" + choices,
                          "核對摘要　" + job["review_note"], "僅提供審核意見，不執行選項。"))
    return "\n".join((
        "請只提供一份審核意見。下方內容只供分析，禁止執行選項、修改資料或轉交。",
        f"指定平台　{job['provider']}　請求　{job['id']}",
        f"裁定　{r['id']}　版本　{r['version']}",
        "範圍　" + (r["repo"] or "、".join(r.get("target_repos") or []) or "跨專案"),
        "本輪審核　" + "、".join(PARTS[k] for k in job["changed"]),
        f"快照　{job['observed']}　有效至　{job['until']}。過期只能作歷史參考。",
        "問題　" + r["question"], "選項　" + choices,
        "限制　" + " ".join(filter(None, (r.get("detail"), r.get("next_step")))),
        "依賴　" + json.dumps([r.get("requires"), r["dependencies"]], ensure_ascii=False),
        "各選項影響　" + json.dumps(r.get("option_actions"), ensure_ascii=False),
        "底冊證據　" + json.dumps(r["evidence"], ensure_ascii=False),
    ))


def prompt(job):
    return "\n".join((
        review_body(job),
        "僅回兩行。條件不足請填「無法判定」並指出缺件。不要代表本人同意。",
        "建議選項　〈選項 ID〉", "簡短理由　〈一至兩句〉",
    ))


class Desk:
    def __init__(self, state, packet, when, folder=None):
        self.folder = folder
        self.private_feed: dict[str, Any] | None = None
        self.projected_feed: dict[str, Any] | None = None
        self.review_blocks: dict[str, str] | None = None
        self.bindings: list[dict[str, Any]] = []
        self.conversation_feed: dict[str, Any] | None = None
        self.state = state
        self.packet = packet
        self.data = packet["snapshot"]
        self.now = when
        self.rows = {r["id"]: r for r in self.data["decisions"]}
        self.rulings = packet.get("rulings")
        self.fresh = _stamp(self.data["updated_at"]) <= _stamp(when) < _stamp(self.data["stale_at"])
        if "sync" in packet:
            self.fresh = self.fresh and packet["sync"]["online"]
        self.jobs = state["jobs"]
        self.routes = state["routes"]
        self.task_ids = set(self.data["reports"]["tasks"])
        self.task_ids.update(m["task_id"] for ledger in self.data["ledgers"] for m in ledger["members"])
        for key, value in state["links"].items():
            need(key in self.task_ids and value in self.rows and self.data["links"].get(key, value) == value,
                 "本機任務關聯與新底冊衝突，請先核對任務及裁定識別碼。")
        self.latest = {j["subject"]["id"]: j for j in self.jobs}
        if "sync" in packet and not packet["sync"].get("source"):
            # The bundled copy is for display only while no trusted observation is available.
            return
        for job in self.latest.values():
            r = self.rows.get(job["subject"]["id"])
            check = self.check(job["subject"]["id"])
            changed = check.get("state") == "ended" or (
                "proof" in check and job.get("review_scope") != check["scope"])
            if (not r or r["status"] != "pending" or changed or r["version"] != job["subject"]["version"]):
                if job["phase"] not in ("superseded", "closed"):
                    job.update(previous=job["phase"], phase="superseded", ended_at=when)
            elif job["phase"] == "held" and self.current(job):
                self.settle(job)

    def check(self, key):
        return self.rulings["items"].get(key, {}) if self.rulings else {}

    def ready(self, key):
        if not self.rulings:
            return self.fresh
        check = self.check(key)
        return (self.packet["sync"]["online"] and check.get("state") == "ready"
                and self.rows[key]["status"] == "pending" and self.rows[key]["version"] == check["version"]
                and _stamp(self.rulings["completed_at"]) <= _stamp(self.now) < _stamp(self.rulings["stale_at"]))

    def current(self, job):
        key = job["subject"]["id"]
        return (self.ready(key) and job.get("review_scope") == self.check(key).get("scope")
                and self.rows[key]["version"] == job["subject"]["version"])

    def local_snapshot(self):
        """A private read-only projection. Its clocks always come from the completed probe."""
        observations = self.rulings
        rows = []
        for key, row in self.rows.items():
            verification = self.check(key)
            job = self.latest.get(key)
            status = row["status"]
            if status == "pending" and verification["state"] == "ended":
                status = "ended"
            record = dict(id=key, repo=row["repo"], question=row["question"], options=row["options"],
                          source_status=row["status"], status=status, result=row["result"], check=verification)
            # An inconclusive read suspends new business. It cannot erase an observed answer.
            if (job and job["phase"] not in ("superseded", "closed") and job["subject"]["version"] == row["version"]
                    and job.get("review_scope") and status == "pending"):
                record["review"] = {k: job[k] for k in ("provider", "phase", "delivery", "answered", "final_at",
                                                       "result", "review_scope", "review_snapshot", "final_snapshot")
                                    if k in job}
                record["review"]["evidence_current"] = self.current(job)
                if job["phase"] in ("automatic", "owner"):
                    record["status"] = "reviewed"
            record["can_request_review"] = (record["status"] == "pending" and self.ready(key)
                                             and (not job or job["phase"] in ("superseded", "closed")))
            rows.append(record)
        snapshot = {k: v for k, v in observations.items() if k not in ("items", "sha256")}
        snapshot.update(read_only=True, decisions=rows, verification_sha256=observations["sha256"],
                        online=self.packet["sync"]["online"], upstream_updated_at=self.data["updated_at"],
                        upstream_stale_at=self.data["stale_at"])
        return {"snapshot": snapshot, "sha256": digest(snapshot)}

    def row(self, msg):
        row = self.rows.get(msg["decision"])
        if not row or row["status"] != "pending" or row["version"] != msg["version"]:
            raise Rejected("題目已更新或已結案，請重新載入。")
        return row

    def get(self, key):
        job = next((j for j in self.jobs if j["id"] == key), None)
        if not job or job["phase"] in ("superseded", "closed"):
            raise Rejected("請求已失效或不存在。")
        return job

    def can_edit(self, provider):
        need(provider in PLATFORMS, "未知總管。")
        need(not any(j["provider"] == provider and j["channel"] == "manager" and j["phase"] in OPEN
                     for j in self.jobs), "尚有待回覆的請求，不能更換或解除總管。")

    def unpair(self, provider):
        self.can_edit(provider)
        need(provider in self.routes, "找不到原設定。")
        self.routes.pop(provider)
        self.state.get("profiles", {}).pop(provider, None)

    def pair(self, provider, thread, expected=None):
        if provider == "dot":
            need(dot_target(thread), "請核對 SK 的固定訊息連結及完整識別句。")
        elif provider == "muse":
            need(muse_target(thread), "請核對 Muse 主聊天室的名稱與識別句。")
        else:
            need(provider in PLATFORMS and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{2,180}", thread),
                 "請填寫固定對話識別碼，不要貼網址或憑證。")
        self.can_edit(provider)
        if provider in CLAUDE_SLOTS:
            need("claude" not in self.routes, "請先解除舊版 Claude 配對。")
            info = claude_match(thread)
            if not info or (expected is not None and info != expected):
                raise Rejected("找不到唯一的 Claude 總管，或識別資料已更新。請重新搜尋。")
            for name, other in self.state.get("profiles", {}).items():
                if name != provider:
                    need(info["group"] != other["group"] and info["cli"] != other["cli"],
                         "另一個 Claude 總管已使用這組本機資料，請選另一組。")
            self.state.setdefault("profiles", {})[provider] = info
        elif provider == "claude":
            need(not any(k in self.routes for k in CLAUDE_SLOTS), "請使用 Claude1 或 Claude2。")
        self.routes[provider] = thread

    def route_pin(self, provider):
        thread = self.routes[provider]
        if provider in CLAUDE_SLOTS:
            info = self.state.get("profiles", {}).get(provider)
            need(info and info == claude_match(thread), "Claude 對話或群組已變更，請重新核對總管設定。")
            return digest([provider, thread, info])
        return digest([provider, thread])

    def link(self, task, decision):
        need(task in self.task_ids and decision in self.rows, "找不到任務或裁定。")
        known = {**self.state["links"], **self.data["links"]}.get(task)
        need(known in (None, decision), "這個任務已有關聯裁定。")
        self.state["links"][task] = decision

    def queue(self, msg, *, sending=False):
        r = self.row(msg)
        check = self.check(r["id"])
        if self.rulings:
            need(self.ready(r["id"]) and msg.get("review_scope") == check["scope"],
                 "本題未通過當次核對或範圍已改變，請先重新載入。")
        who, channel = msg["provider"], msg["channel"]
        need(who in PLATFORMS and channel in ("manager", "mac"), "請選一個審核入口。")
        need(who != "dot" or (sending and channel == "manager"), "Dot 僅支援指定 SK 立即派送。")
        need(who != "muse" or (sending and channel == "manager"), "Muse 只支援固定主聊天室立即派送。")
        need(channel != "manager" or who in self.routes, "未綁定此平台的固定總管對話。")
        need(type(msg.get("manual", False)) is bool, "無效裁定模式。")
        old = self.latest.get(r["id"])
        need(not old or old["phase"] in ("superseded", "closed"), "同一輪已指定審核者。")
        parts = old["subject"]["parts"] if old and old.get("answer") else {}
        changed = [k for k in PARTS if parts.get(k) != r["parts"][k]]
        job = {"id": secrets.token_hex(16), "provider": who, "channel": channel,
               "manual": msg.get("manual", False), "subject": r, "observed": self.data["updated_at"],
               "until": self.data["stale_at"], "created": self.now,
               "changed": changed or list(PARTS), "phase": "queued" if channel == "manager" else "prepared"}
        if self.rulings:
            job.update(observed=self.rulings["updated_at"], until=self.rulings["stale_at"],
                       review_scope=check["scope"], review_note=check["note"],
                       review_snapshot=self.rulings["sha256"], review_source=self.rulings["source"],
                       review_proof=check["proof"], review_target=check["repo_sha"])
        if channel == "manager":
            job["route_pin"] = self.route_pin(who)
        self.jobs.append(job)
        self.latest[r["id"]] = job
        return job

    def settle(self, j):
        if not self.current(j):
            j["phase"] = "held"
        elif j["manual"]:
            j["phase"] = "waiting"
        else:
            j.update(phase="automatic", final_at=self.now, result=j["answer"]["choice"],
                     final_snapshot=(self.rulings or self.packet)["sha256"])

    def answer(self, j, choice, reason):
        need(isinstance(reason, str) and 0 < len(reason.strip()) <= 360 and reason.strip().isprintable(),
             "理由須為一行，最多 360 字。")
        need(choice in [o["id"] for o in j["subject"]["options"]] + ["無法判定"], "選項不在本題。")
        reply = {"choice": choice, "reason": reason.strip()}
        if "answer" in j:
            need(j["answer"] == reply, "這一輪已有不同回覆，不能覆寫。")
            return
        need(j["phase"] in ("prepared", "received"), "尚未確認收件。")
        # A transport retry with another request id cannot apply an existing reply twice.
        def identity(job):
            return (job["subject"]["id"], job["subject"]["version"], job.get("review_scope"),
                    job["provider"], job.get("route_pin"))
        for prior in self.jobs:
            if prior is not j and "answer" in prior and identity(prior) == identity(j):
                need(prior["answer"] == reply, "同版同一總管已有不同回覆。")
                return
        j.update(answer=reply, answered=self.now)
        if choice == "無法判定":
            j["phase"] = "missing"
        else:
            self.settle(j)

    def relay(self, provider, thread, operation, request=None, choice=None, reason=None):
        need(provider in PLATFORMS and thread and self.routes.get(provider) == thread,
             "此固定總管尚未配對或識別碼不符。")
        pin = self.route_pin(provider)
        if operation == "pull":
            return [{"request": j["id"], "phase": j["phase"], "prompt": prompt(j)}
                    for j in self.jobs if j["provider"] == provider and j["channel"] == "manager"
                    and j["phase"] in OPEN and j["route_pin"] == pin and not j.get("auto_send")
                    and ("review_scope" not in j or self.current(j))]
        j = self.get(request)
        need(not j.get("auto_send"), "自動派送請求不接受手動收件回條。")
        need(j["channel"] == "manager" and j["provider"] == provider
             and j["route_pin"] == pin, "回覆來源不符。")
        if operation == "ack":
            if j["phase"] == "queued":
                j.update(phase="received", received=self.now)
        elif operation == "reply":
            self.answer(j, choice, reason)
        else:
            raise Rejected("無效操作。")
        return {"request": request, "phase": j["phase"]}

    def action(self, msg):
        op = msg["op"]
        if op in ("pair", "unpair"):
            provider = msg["provider"]
            need(msg.get("previous") == self.routes.get(provider), "設定已變更，請重新載入。")
            if op == "unpair":
                self.unpair(provider)
            elif provider == "dot":
                self.pair(provider, dot_binding(msg["link"], msg["quote"]))
            elif provider == "muse":
                self.pair(provider, muse_binding(msg["name"], msg["quote"]))
            else:
                self.pair(provider, msg["thread"], msg.get("expected"))
        elif op == "queue":
            self.queue(msg)
        elif op == "link":
            self.link(msg["task"], msg["decision"])
        elif op == "paste":
            j = self.get(msg["request"])
            need(j["channel"] == "mac", "總管支線需透過配對的入口回傳。")
            self.answer(j, msg["choice"], msg["reason"])
        elif op == "agree":
            j = self.get(msg["request"])
            need(self.current(j) and j["phase"] == "waiting" and j["manual"], "請先核對最新快照及人工裁定狀態。")
            j.update(phase="owner", result=j["answer"]["choice"], final_at=self.now,
                     final_snapshot=(self.rulings or self.packet)["sha256"])
        elif op == "close":
            j = self.get(msg["request"])
            need(j["phase"] in OPEN, "已有回覆，不可撤回。")
            j.update(phase="closed", ended_at=self.now)
        elif op != "read":
            raise Rejected("無效操作。")

    def view(self, private=False):
        # Never project the private queue or reason into a shareable file.
        summary = []
        for j in self.latest.values():
            if j["phase"] not in ("closed", "superseded"):
                route = j.get("outbox") or j.get("reply_source")
                if route == "swift_ax" and j.get("native_result") != "submitted":
                    route = j.get("reply_source")
                summary.append({"decision": j["subject"]["id"], "version": j["subject"]["version"],
                                **({"return_path": route}
                                   if self.data.get("synthetic") else {}),
                                "suggestion": j.get("answer", {}).get("choice"),
                                "provider": "claude" if j["provider"] in CLAUDE_SLOTS else j["provider"],
                                **{k: j[k] for k in ("phase", "delivery", "created", "received", "answered",
                                                      "result", "final_at") if k in j}})
        payload = {**self.data, "local_reviews": summary,
                   "links": {**self.state["links"], **self.data["links"]}}
        if getattr(self, "projected_feed", None) is not None:
            payload["task_feed"] = self.projected_feed
            if self.review_blocks is not None:
                payload["review_blocks"] = self.review_blocks
                payload["task_decisions"] = self.bindings
            if self.conversation_feed is not None:
                payload["codex_conversations"] = self.conversation_feed
        if self.rulings and getattr(self, "projected_feed", None) is not None:
            payload["decision_states"] = {
                row["id"]: row["status"] for row in self.local_snapshot()["snapshot"]["decisions"]
            }
        packet = {"sha256": digest(payload), "snapshot": payload}
        if private:
            packet["private"] = {"etag": digest(self.state), "routes": self.routes,
                                 "profiles": self.state.get("profiles", {}), "jobs": [
                {**j, "prompt": prompt(j) if j["phase"] == "prepared" else None} for j in self.jobs]}
            if "sync" in self.packet:
                packet["private"]["sync"] = self.packet["sync"]
                if self.rulings:
                    packet["private"]["rulings"] = self.rulings
                # Heartbeats must not reset an open review or a partially edited manager form.
                material = {k: v for k, v in self.packet["sync"].items()
                            if k not in ("observed_at", "completed_at", "until", "state")}
                packet["private"]["etag"] = digest([packet["private"]["etag"], material,
                    self.rulings and self.rulings["items"], [k for k in self.rows if self.ready(k)]])
            if getattr(self, "projected_feed", None) is not None:
                packet["private"]["handoffs"] = self.private_feed
                packet["private"]["handoff_sha"] = digest(self.private_feed)
                packet["private"]["task_details"] = self.private_feed
            elif getattr(self, "private_feed", None) is not None:
                packet["private"]["handoffs"] = self.private_feed
                packet["private"]["handoff_sha"] = digest(self.private_feed)
        return packet


def home():
    return Path(os.environ.get("AGENT_DASHBOARD_PREVIEW_HOME") or
                Path.home() / "Library/Application Support/AgentDashboard")


@contextmanager
def transaction(folder=None, root=ROOT, when=None, loader=package):
    folder = folder or home()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    need(not folder.is_symlink() and folder.stat().st_uid == os.getuid() and
         not folder.stat().st_mode & 0o077, "私人工作目錄權限須為 0700，且不能使用符號連結。")
    with safe(folder / "desk.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        file = safe(folder / "reviews.json")
        state = load_data(file) if file.exists() else empty()
        need(state.get("format") == 1, "本機版本不符。")
        before = digest(state)
        now = when or datetime.now(timezone.utc).isoformat(timespec="seconds")

        def load():
            return active(root, folder, now) if loader is package else loader(root)

        packet = load()
        desk = Desk(state, packet, now, folder)
        if (folder / "repo-sources.json").exists():
            from .desk_handoffs import private_sources
            from .desk_task_projection import project
            feed = private_sources(folder, packet["snapshot"]["reports"],
                                   exports=packet.get("exports", {}),
                                   online=packet.get("sync", {}).get("online", False))
            if feed is not None:
                from .desk_roster_overlay import apply_if_present
                feed = apply_if_present(feed, folder)
                from .desk_preview import validate_preview
                try:
                    validate_preview(folder, feed)
                except (OSError, ValueError, TypeError, KeyError):
                    raise Rejected("預覽來源缺失或已變更，保留上次有效快照；請重新核對來源。") from None
                from .desk_run_guards import apply_if_present as apply_run_guards
                feed = apply_run_guards(feed, folder, now=now)
                desk.private_feed = feed
                share = folder / "local-task-sharing.json"
                if share.exists():
                    need(not share.is_symlink() and share.stat().st_uid == os.getuid() and
                         not share.stat().st_mode & 0o077, "共讀設定權限不符。")
                    if load_data(share) == {"format": 1, "enabled": True}:
                        try:
                            desk.projected_feed = project(feed)
                        except ValueError:
                            raise Rejected("共讀任務識別碼重複，保留上次有效快照。") from None
                        current = desk.projected_feed
                        from .desk_comparison import compare, edition
                        config = load_data(folder / "repo-sources.json")
                        try:
                            current["comparison"] = compare(folder, config, current["rows"],
                                                            packet["snapshot"]["ledgers"])
                        except (ValueError, TypeError, KeyError, OSError):
                            current["warnings"].append("前版清單無法核對，未計算異動。")
                        current["edition_at"] = edition(folder, current, now)
                        from .task_decision_links_preview import build_preview
                        decisions = packet["snapshot"]["decisions"]
                        desk.review_blocks = {
                            v["id"]: block["reason"] for v in decisions
                            if (block := config.get("dependency_review", {}).get(v["id"]))
                            and block["version"] == v["version"]
                            and block["reason"] in ("expired_no_send", "missing_no_send", "closed_no_send")
                        }
                        explicit = build_preview(current["rows"], decisions, config.get("decision_links", []),
                                                 evidence_index=config.get("decision_link_evidence"))
                        desk.bindings = [item for item in explicit["associations"] if item["state"] == "linked"]
                        status = folder / "codex-conversation-status.json"
                        if status.exists():
                            from .desk_codex_history import validated
                            try:
                                desk.conversation_feed = validated(status)
                            except (OSError, ValueError, TypeError, KeyError):
                                desk.conversation_feed = {"format": 1, "rows": [], "error": "對話狀態無法核對"}
        yield desk
        if before != digest(state):
            latest = load()
            need(latest["sha256"] == packet["sha256"]
                 and latest.get("rulings", {}).get("items") == packet.get("rulings", {}).get("items")
                 and latest.get("sync", {}).get("online") == packet.get("sync", {}).get("online"),
                 "來源已變更，請重新載入。")
            write_once(file, json.dumps(state, ensure_ascii=False, indent=2))
        if "sync" in packet and not packet["sync"].get("source"):
            return
        if desk.rulings:
            target = safe(folder / "decision-snapshot.json")
            content = json.dumps(desk.local_snapshot(), ensure_ascii=False, indent=2) + "\n"
            if not target.exists() or target.read_bytes() != content.encode():
                write_once(target, content)
        # Derivative files are replaceable. The private journal remains authoritative.
        shared = folder / "shared"
        need(not shared.is_symlink(), "快照目錄不正確。")
        shared.mkdir(exist_ok=True, mode=0o700)
        view = desk.view()
        for name, content in shared_files(view).items():
            target = safe(shared / name)
            if not target.exists() or target.read_bytes() != content.encode():
                write_once(target, content)
