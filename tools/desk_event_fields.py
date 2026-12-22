"""Normalize task event identity and metadata without guessing.

This adapter keeps safe source values separate from values eligible for the
shared task view. It is intentionally independent of source text parsers: the
caller supplies one selected, pinned event and any model proof must come from
the trusted local proof register, not from the event's ``model_verified`` bit.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any


PROVIDERS = {"claude", "codex", "gemini", "dot", "muse"}
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z")
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:+-]{0,79}\Z")
REVISION = re.compile(r"(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})\Z")
SHA_REF = re.compile(r"sha256:[a-fA-F0-9]{64}\Z")

ALIASES: dict[str, tuple[str, ...]] = {
    "repo": ("repo",),
    "task_id": ("task_id", "task_code", "code"),
    "attempt": ("attempt",),
    "revision": ("revision", "version"),
    "provider": ("source_provider", "provider", "platform"),
    "actor": ("actor",),
    "executor": ("executor", "worker"),
    "coordinator": ("coordinator",),
    "verifier": ("verifier",),
    "model": ("model", "verified_model"),
    "model_ref": ("model_ref",),
    "observed_at": ("observed_at", "observed_at_utc"),
    "source_ref": ("source_ref",),
    "state": ("state", "status"),
}

FIELD_LABELS = {
    "provider": "平台",
    "actor": "回報者",
    "executor": "執行者",
    "coordinator": "協調者",
    "verifier": "驗收者",
    "model": "模型",
    "observed_at": "回報時間",
}


def _body(event: dict[str, Any]) -> dict[str, Any]:
    payload = event.get("payload", event.get("content", event.get("report")))
    if isinstance(payload, dict):
        return payload
    return event


def _values(event: dict[str, Any], body: dict[str, Any], name: str) -> list[Any]:
    aliases = ALIASES[name]
    found: list[Any] = []
    for source in (event, body):
        for key, value in source.items():
            if str(key).strip().lower() in aliases and value is not None:
                found.append(value)
    return found


def _safe_source(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if LABEL.fullmatch(cleaned):
        return cleaned
    return None


def _field(values: list[Any], *, field: str, eligible: bool, reason: str) -> dict[str, Any]:
    """Keep a sanitized source value while withholding unproven values."""
    safe = [_safe_source(value) for value in values]
    safe_values = [value for value in safe if value is not None]
    distinct = list(dict.fromkeys(safe_values))
    has_source = bool(values)
    if not has_source:
        return {"source_value": None, "value": None, "status": "missing",
                "reason": reason}
    if len(distinct) > 1 or len(safe_values) != len(values):
        return {"source_value": distinct or None, "value": None, "status": "ambiguous",
                "reason": "來源別名互相矛盾或包含不安全內容，已保留未知。"}
    source_value = distinct[0] if distinct else None
    if source_value is None:
        return {"source_value": None, "value": None, "status": "redacted",
                "reason": "來源值不符合安全輸出格式，已遮罩。"}
    if not eligible:
        return {"source_value": source_value, "value": None, "status": "unverified",
                "reason": reason}
    return {"source_value": source_value, "value": source_value, "status": "accepted",
            "reason": None}


def _identity(event: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    values = {name: _values(event, body, name) for name in
              ("repo", "task_id", "attempt", "revision", "source_ref", "observed_at")}

    def one(name: str) -> Any:
        unique = []
        for item in values[name]:
            if item not in unique:
                unique.append(item)
        return unique[0] if len(unique) == 1 else None

    repo = one("repo")
    task_id = one("task_id")
    attempt = one("attempt")
    revision = one("revision")
    source_ref = one("source_ref")
    observed_at = one("observed_at")
    timestamp_ok = False
    if isinstance(observed_at, str):
        try:
            timestamp = datetime.fromisoformat(
                observed_at[:-1] + "+00:00" if observed_at.endswith("Z") else observed_at
            )
            timestamp_ok = timestamp.tzinfo is not None and timestamp.utcoffset() is not None
        except ValueError:
            timestamp_ok = False
    complete = (
        isinstance(repo, str) and REPO.fullmatch(repo) is not None
        and isinstance(task_id, str) and ID.fullmatch(task_id) is not None
        and type(attempt) is int and attempt > 0
        and isinstance(revision, str) and REVISION.fullmatch(revision) is not None
        and isinstance(source_ref, str) and ID.fullmatch(source_ref) is not None
        and timestamp_ok
    )
    return {
        "repo": repo if isinstance(repo, str) and REPO.fullmatch(repo) else None,
        "task_id": task_id if isinstance(task_id, str) and ID.fullmatch(task_id) else None,
        "attempt": attempt if type(attempt) is int and attempt > 0 else None,
        "revision": revision if isinstance(revision, str) and REVISION.fullmatch(revision) else None,
        "source_ref": source_ref if isinstance(source_ref, str) and ID.fullmatch(source_ref) else None,
        # Preserve the original offset; never derive time from publication or file mtime.
        "observed_at": observed_at if timestamp_ok else None,
        "complete": complete,
        "gaps": [key for key, ok in (
            ("repo", isinstance(repo, str) and REPO.fullmatch(repo) is not None),
            ("task_id", isinstance(task_id, str) and ID.fullmatch(task_id) is not None),
            ("attempt", type(attempt) is int and attempt > 0),
            ("revision", isinstance(revision, str) and REVISION.fullmatch(revision) is not None),
            ("source_ref", isinstance(source_ref, str) and ID.fullmatch(source_ref) is not None),
            ("observed_at", timestamp_ok),
        ) if not ok],
    }


def _same_observation(proof: Any, identity: dict[str, Any], *, kind: str) -> bool:
    """Check a trusted-register proof is pinned to this exact source observation."""
    if not isinstance(proof, dict):
        return False
    required = {
        "model", "model_ref", "source_ref", "repo", "task_id", "attempt",
        "revision", "observed_at", "verifier", "result", "evidence",
    }
    if set(proof) != required or proof.get("result") != "PASS":
        return False
    if kind != "model" or not SHA_REF.fullmatch(str(proof.get("model_ref", ""))):
        return False
    if not proof.get("evidence") or not isinstance(proof["evidence"], list):
        return False
    if not all(isinstance(ref, str) and SHA_REF.fullmatch(ref) for ref in proof["evidence"]):
        return False
    for key in ("repo", "task_id", "attempt", "revision", "source_ref", "observed_at"):
        proof_key = "source_ref" if key == "source_ref" else key
        if proof.get(proof_key) != identity.get(key):
            return False
    verifier = _safe_source(proof.get("verifier"))
    model = _safe_source(proof.get("model"))
    return verifier is not None and model is not None


def normalize_event(event: dict[str, Any], *, selected: bool = True,
                    reviewed_model: dict[str, Any] | None = None,
                    reviewed_verification: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return source values and accepted values for a selected task event.

    ``reviewed_model`` and ``reviewed_verification`` must be supplied by a
    trusted local evidence register. A source event's boolean ``model_verified``
    is ignored. Actor is the report author and is never copied to executor.
    """
    if not isinstance(event, dict):
        raise TypeError("event must be an object")
    body = _body(event)
    identity = _identity(event, body)
    bound = selected and identity["complete"]
    reasons = {
        "provider": "來源平台未能綁定至完整且選定的事件身分。",
        "actor": "回報者未能綁定至完整且選定的事件身分。",
        "executor": "來源未明示實際執行者，或任務身分不完整。",
        "coordinator": "協調者未能綁定至完整且選定的事件身分。",
        "model": "缺少同一 task/revision/觀測的可追溯模型證明。",
        "observed_at": "原始觀測時間缺少時區或任務身分不完整。",
    }
    raw_provider = _values(event, body, "provider")
    raw_provider = [value.lower() if isinstance(value, str) and value.strip().lower() in PROVIDERS
                    else value for value in raw_provider]
    provider_candidate = _field(raw_provider, field="provider", eligible=bound,
                                reason=reasons["provider"])
    if isinstance(provider_candidate["value"], str) and provider_candidate["value"] not in PROVIDERS:
        provider_candidate["value"] = None
        if provider_candidate["status"] != "ambiguous":
            provider_candidate["status"] = "unverified"
            provider_candidate["reason"] = "來源平台不在允許清單。"

    raw_actor = _values(event, body, "actor")
    actor = _field(raw_actor, field="actor", eligible=bound, reason=reasons["actor"])
    raw_executor = _values(event, body, "executor")
    executor = _field(raw_executor, field="executor", eligible=bound, reason=reasons["executor"])
    raw_coordinator = _values(event, body, "coordinator")
    coordinator = _field(raw_coordinator, field="coordinator", eligible=bound,
                         reason=reasons["coordinator"])

    raw_verifier = _values(event, body, "verifier")
    verification = body.get("verification", event.get("verification"))
    if isinstance(verification, dict):
        raw_verifier += [verification.get("verifier")] if verification.get("verifier") is not None else []
    verifier_source = _field(raw_verifier, field="verifier", eligible=False,
                             reason="驗收者需有相符任務版本與獨立證據。")
    verification_proof = reviewed_verification or verification
    verification_ok = _verification_matches(verification_proof, identity)
    verification_verifier = (
        _safe_source(verification_proof.get("verifier"))
        if verification_ok and isinstance(verification_proof, dict) else None
    )
    independently_reviewed = verification_verifier is not None and verification_verifier.lower() not in {
        str(actor.get("source_value") or "").lower(),
        str(executor.get("source_value") or "").lower(),
        str(coordinator.get("source_value") or "").lower(),
        str(provider_candidate.get("source_value") or "").lower(),
    }
    verification_ok = verification_ok and independently_reviewed
    if verification_ok and bound:
        verifier_value = verification_verifier
        if verifier_source["status"] != "ambiguous" and verifier_source["source_value"] in {
                None, verifier_value}:
            verifier_source.update(value=verifier_value,
                                   source_value=verifier_value,
                                   status="accepted",
                                   reason=None)

    raw_model = _values(event, body, "model")
    model = _field(raw_model, field="model", eligible=False, reason=reasons["model"])
    proof = reviewed_model
    source_model = model.get("source_value")
    proof_ok = bound and _same_observation(proof, identity, kind="model")
    source_model_refs = _values(event, body, "model_ref")
    proof_ok = proof_ok and len(set(source_model_refs)) == 1 and bool(source_model_refs)
    proof_ok = proof_ok and isinstance(proof, dict) and source_model_refs[0] == proof.get("model_ref")
    proof_verifier = _safe_source(proof.get("verifier")) if isinstance(proof, dict) else None
    not_independent = proof_verifier is not None and proof_verifier.lower() in {
        str(actor.get("source_value") or "").lower(),
        str(executor.get("source_value") or "").lower(),
        str(coordinator.get("source_value") or "").lower(),
        str(provider_candidate.get("source_value") or "").lower(),
        "self", "worker", "ci", "github-actions", "actions", "bot", "unknown", "none",
    }
    proof_ok = proof_ok and not not_independent
    if proof_ok and isinstance(proof, dict) and source_model == proof.get("model"):
        model.update(value=source_model, status="accepted", reason=None)
    elif isinstance(source_model, str) and model["status"] != "ambiguous":
        model.update(value=None, status="unverified",
                     reason="模型只由來源自述；缺少相符的審核證據固定點。")

    raw_time = _values(event, body, "observed_at")
    observed = _field(raw_time, field="observed_at", eligible=bound and identity["observed_at"] is not None,
                      reason=reasons["observed_at"])
    if observed["value"] is not None:
        observed["value"] = identity["observed_at"]

    fields = {
        "provider": provider_candidate,
        "actor": actor,
        "executor": executor,
        "coordinator": coordinator,
        "verifier": verifier_source,
        "model": model,
        "observed_at": observed,
    }
    gaps = []
    for key, item in fields.items():
        if item["value"] is None:
            gaps.append({"field": FIELD_LABELS[key], "reason": item["reason"] or "保留未知。"})
    if identity["gaps"]:
        gaps.append({"field": "來源身分", "reason": "缺少或矛盾欄位：" + ", ".join(identity["gaps"]) + "。"})
    if not selected:
        gaps.append({"field": "來源選定", "reason": "此事件未被明確選定，所有欄位僅保留原載值。"})
    state_values = _values(event, body, "state")
    state = state_values[0] if len(set(map(str, state_values))) == 1 and state_values else None
    return {
        "identity": identity,
        "selected": selected,
        "state": state,
        "fields": fields,
        "gaps": gaps,
    }


def _verification_matches(proof: Any, identity: dict[str, Any]) -> bool:
    if not isinstance(proof, dict) or not identity["complete"]:
        return False
    required = {"task_id", "attempt", "revision", "scope", "verifier", "result", "evidence"}
    if not required.issubset(proof) or proof.get("result") not in {"PASS", "FAIL"}:
        return False
    if (proof.get("task_id") != identity["task_id"]
            or proof.get("attempt") != identity["attempt"]
            or proof.get("revision") != identity["revision"]):
        return False
    verifier = _safe_source(proof.get("verifier"))
    if verifier is None or not proof.get("evidence"):
        return False
    if verifier.lower() in {"self", "worker", "ci", "github-actions", "actions", "bot", "unknown", "none"}:
        return False
    return all(isinstance(ref, str) and SHA_REF.fullmatch(ref) for ref in proof["evidence"])


def to_feed_fields(normalized: dict[str, Any]) -> dict[str, Any]:
    """Adapt normalized values to the existing desk_task_projection feed row."""
    fields = normalized["fields"]
    labels = {"provider": "平台", "executor": "執行者", "actor": "回報者",
              "coordinator": "協調者", "verifier": "驗收者", "model": "模型",
              "observed_at": "回報時間"}
    identity_gap = next((gap for gap in normalized.get("gaps", [])
                         if gap.get("field") == "來源身分"), None)
    return {
        "provider": fields["provider"]["value"],
        "actor": fields["actor"]["value"],
        "executor": fields["executor"]["value"],
        "coordinator": fields["coordinator"]["value"],
        "verifier": fields["verifier"]["value"],
        "model": fields["model"]["value"],
        "observed": fields["observed_at"]["value"],
        "metadata_gaps": [
            {"field": labels[key], "reason": value["reason"] or "來源未提供可採計值。",
             "next": "由原回報來源補上相同任務、版本與觀測的可追溯資訊。"}
            for key, value in fields.items() if value["value"] is None
        ] + ([{"field": "來源身分", "reason": identity_gap["reason"],
              "next": "補齊完整 task/repo/attempt/revision/source_ref/observed_at 後再採計。"}
             ] if identity_gap else []),
    }


def _main() -> None:
    raise SystemExit("Import normalize_event(); source reports are data, never commands.")


if __name__ == "__main__":
    _main()
