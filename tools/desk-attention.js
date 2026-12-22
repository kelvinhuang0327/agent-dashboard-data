"use strict";

(function attach(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.DeskAttention = api;
})(typeof globalThis === "object" ? globalThis : this, function createDeskAttention() {
  const TIMEZONE_SUFFIX = /(?:Z|[+-]\d{2}:\d{2})$/i;
  const EMPTY = new Set(["", "—", "未知", "unknown", "null", "undefined"]);
  const MODEL_FIELDS = new Set(["model", "model_ref", "模型"]);

  function valueOrAlias(row, key, alias) {
    return row[key] !== undefined && row[key] !== null ? row[key] : row[alias];
  }

  function text(value) {
    return typeof value === "string" ? value.trim() : "";
  }

  function isPresent(value) {
    return !EMPTY.has(text(value).toLowerCase());
  }

  function parseTimestamp(value) {
    if (!isPresent(value)) return { present: false, valid: false, ms: null };
    const raw = text(value);
    if (!TIMEZONE_SUFFIX.test(raw)) return { present: true, valid: false, ms: null };
    const ms = Date.parse(raw);
    return { present: true, valid: Number.isFinite(ms), ms: Number.isFinite(ms) ? ms : null };
  }

  function gapsOf(row) {
    const source = Array.isArray(row.metadata_gaps) ? row.metadata_gaps : [];
    const gaps = source.map(gap => {
      if (typeof gap === "string") return { field: gap.trim(), reason: "", next: "" };
      if (!gap || typeof gap !== "object") return null;
      return {
        field: text(gap.field) || "待補資訊",
        reason: text(gap.reason),
        next: text(gap.next),
      };
    }).filter(Boolean);
    const explicit = Array.isArray(row.evidence_gaps) ? row.evidence_gaps : [];
    for (const gap of explicit) {
      if (typeof gap === "string" && gap.trim()) gaps.push({ field: gap.trim(), reason: "", next: "" });
    }
    return gaps;
  }

  function classify(row, nowMs) {
    if (!row || typeof row !== "object" || Array.isArray(row)) {
      throw new TypeError("DeskAttention.classify expects a task row object");
    }
    if (!Number.isFinite(nowMs)) throw new TypeError("DeskAttention.classify expects finite nowMs");

    const rawState = text(row.state).toLowerCase() || "unknown";
    const previous = text(row.last_state).toLowerCase();
    const originalState = rawState === "last" && isPresent(previous)
      ? (previous === "in_progress" ? "running" : previous) : rawState;
    const observed = parseTimestamp(valueOrAlias(row, "observed", "observed_at"));
    const published = parseTimestamp(valueOrAlias(row, "published", "published_at"));
    const until = parseTimestamp(valueOrAlias(row, "until", "valid_until"));
    const reasons = new Set();
    const flags = {
      unknown: originalState === "unknown",
      offline: row.offline === true,
      expired: false,
      time_anomaly: false,
      missing_observation: !observed.present,
      missing_ttl: false,
      evidence_gap: false,
      insufficient_verification: ["unverified", "refuted"].includes(originalState),
      awaiting_verification: originalState === "reported",
      conflict: originalState === "conflict",
      blocker_incomplete: false,
      missing_model: !isPresent(row.model),
      owner_action_required: row.owner_action_required === true ||
        [row.owner, row.responsible_party, row.responsible].some(isPresent),
    };

    if (flags.unknown) reasons.add("unknown");
    if (flags.offline) reasons.add("offline");
    if (flags.missing_observation) reasons.add("missing_observation");
    if (flags.insufficient_verification) reasons.add("insufficient_verification");
    if (flags.awaiting_verification) reasons.add("awaiting_verification");
    if (flags.conflict) reasons.add("conflict");
    if (flags.missing_model) reasons.add("missing_model");
    if (flags.owner_action_required) reasons.add("owner_action_required");

    if (observed.present && (!observed.valid || observed.ms > nowMs)) flags.time_anomaly = true;
    if (published.present && (!published.valid || published.ms > nowMs)) flags.time_anomaly = true;
    if (until.present && !until.valid) flags.time_anomaly = true;
    if (observed.valid && until.valid && until.ms <= observed.ms) flags.time_anomaly = true;
    if (flags.time_anomaly) reasons.add("time_anomaly");

    if (until.valid && until.ms <= nowMs) {
      flags.expired = true;
      reasons.add("expired");
    }
    if (originalState === "running" && !until.valid) {
      flags.missing_ttl = true;
      reasons.add("missing_ttl");
    }

    const gaps = gapsOf(row);
    const informationGaps = [];
    const evidenceGaps = [];
    for (const gap of gaps) {
      const modelField = MODEL_FIELDS.has(gap.field.toLowerCase());
      (modelField ? informationGaps : evidenceGaps).push(gap);
      const conflictText = `${gap.field} ${gap.reason}`.toLowerCase();
      if (conflictText.includes("衝突") || conflictText.includes("conflict")) {
        flags.conflict = true;
      }
    }
    if (!observed.present && !evidenceGaps.some(gap => gap.field === "回報時間")) {
      evidenceGaps.push({ field: "回報時間", reason: "缺少帶時區的狀態觀測時間。", next: "由原回報來源補上觀測時間。" });
    }
    if (evidenceGaps.length) {
      flags.evidence_gap = true;
      reasons.add("evidence_gap");
    }
    if (flags.conflict) reasons.add("conflict");
    if (flags.missing_model && !informationGaps.some(gap => MODEL_FIELDS.has(gap.field.toLowerCase()))) {
      informationGaps.push({ field: "模型", reason: "來源未提供已核實模型。", next: "僅在原來源可核實時補上。" });
    }

    const blockerState = ["blocked", "incomplete"].includes(originalState);
    flags.blocker_incomplete = blockerState && (!isPresent(row.blocker) || !isPresent(row.next));
    if (flags.blocker_incomplete) reasons.add("blocker_incomplete");

    const stale = flags.offline || flags.expired || flags.time_anomaly || flags.missing_ttl ||
      (originalState === "running" && !observed.valid);
    const state = stale || rawState === "last" ? "last" : rawState;
    if (state === "last") reasons.add("last_known");
    const nextBoundary = until.valid && until.ms > nowMs && !stale && state !== "last" ? until.ms : null;

    const actionable = flags.owner_action_required || flags.unknown || flags.missing_observation || flags.offline || flags.expired ||
      flags.time_anomaly || flags.missing_ttl || flags.evidence_gap || flags.insufficient_verification ||
      flags.awaiting_verification || flags.conflict || flags.blocker_incomplete ||
      ["last", "blocked", "incomplete", "failed"].includes(state);
    const priority = flags.owner_action_required ? 0 : flags.conflict ? 10 :
      flags.blocker_incomplete ? 20 : state === "blocked" ? 30 :
      flags.offline || flags.expired || flags.time_anomaly || flags.missing_ttl || state === "last" ? 40 :
      flags.unknown ? 50 : flags.insufficient_verification ? 60 : flags.awaiting_verification ? 70 :
      flags.evidence_gap || flags.missing_observation || state === "failed" || state === "incomplete" ? 80 : null;

    return {
      row,
      state,
      raw_state: rawState,
      original_state: originalState,
      reason_flags: flags,
      reasons: Array.from(reasons),
      information_gaps: informationGaps,
      evidence_gaps: evidenceGaps,
      next_boundary_ms: nextBoundary,
      owner_action_required: flags.owner_action_required,
      needs_attention: Boolean(actionable),
      priority,
    };
  }

  function redraw(rows, nowMs) {
    if (!Array.isArray(rows)) throw new TypeError("DeskAttention.redraw expects task rows");
    if (!Number.isFinite(nowMs)) throw new TypeError("DeskAttention.redraw expects finite nowMs");
    return rows.map(row => classify(row, nowMs));
  }

  function queue(rows, nowMs) {
    return redraw(rows, nowMs)
      .map((item, index) => ({ item, index }))
      .filter(entry => entry.item.needs_attention)
      .sort((left, right) => left.item.priority - right.item.priority || left.index - right.index)
      .map(entry => entry.item);
  }

  return Object.freeze({ classify, queue, redraw });
});
