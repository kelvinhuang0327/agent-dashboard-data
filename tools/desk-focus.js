"use strict";

(function attach(root, factory) {
  let attention = root && root.DeskAttention;
  if (!attention && typeof module === "object" && module.exports) {
    try {
      attention = require("./desk-attention.js");
    } catch (_) {
      attention = null;
    }
  }
  const api = factory(attention);
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.DeskFocus = api;
})(typeof globalThis === "object" ? globalThis : this, function createDeskFocus(defaultAttention) {
  const HISTORICAL_STATES = new Set(["accepted", "withdrawn"]);
  const REVIEW_STATES = new Set([
    "reported", "blocked", "incomplete", "failed", "unverified",
    "refuted", "conflict", "unknown", "last", "not_run",
  ]);
  const LABELS = Object.freeze({
    unknown: "狀態未知",
    not_run: "未執行",
    blocked: "任務阻塞",
    incomplete: "阻塞缺件",
    failed: "回報失敗",
    refuted: "驗收未通過",
    unverified: "驗收證據不足",
    offline: "來源離線",
    expired: "回報已逾期",
    time_anomaly: "時間異常",
    missing_observation: "缺少回報時間",
    missing_ttl: "缺少有效期限",
    evidence_gap: "缺少來源或驗收證據",
    insufficient_verification: "驗收證據不足",
    awaiting_verification: "已回報待驗",
    conflict: "狀態衝突",
    blocker_incomplete: "阻塞缺解除條件",
    missing_model: "模型未核實",
    owner_action_required: "待本人處理",
    last_known: "最後已知狀態",
  });
  const MAX_TIMER_DELAY = 2147483647;

  function finiteNow(nowMs) {
    if (!Number.isFinite(nowMs)) throw new TypeError("DeskFocus expects finite nowMs");
  }

  function asText(value) {
    return typeof value === "string" ? value.trim() : "";
  }

  function reasonTags(codes) {
    return codes.map(code => LABELS[code] || `待核對：${code}`);
  }

  function gapsOf(item) {
    return [
      ...(Array.isArray(item.information_gaps) ? item.information_gaps : []),
      ...(Array.isArray(item.evidence_gaps) ? item.evidence_gaps : []),
    ];
  }

  function isHistorical(state) {
    return HISTORICAL_STATES.has(state);
  }

  function needsVerification(item) {
    const state = item.original_state || item.raw_state || item.state;
    const flags = item.reason_flags || {};
    if (flags.offline || flags.expired || flags.time_anomaly || flags.conflict || flags.blocker_incomplete) {
      return true;
    }
    if (state === "unknown" && item.row.kind === "plan") return false;
    if (REVIEW_STATES.has(state)) return true;

    // A registered plan has no execution observation by design. Its missing
    // time/model/actor fields are informational until a report exists.
    if (state === "registered") return false;
    return Boolean(flags.insufficient_verification || flags.awaiting_verification || flags.missing_ttl || flags.evidence_gap);
  }

  function verificationPriority(item) {
    const flags = item.reason_flags || {};
    const state = item.original_state || item.raw_state || item.state;
    if (flags.conflict) return 10;
    if (flags.blocker_incomplete) return 20;
    if (state === "blocked") return 30;
    if (flags.offline || flags.expired || flags.time_anomaly || flags.missing_ttl || item.state === "last") return 40;
    if (state === "unknown") return 50;
    if (flags.insufficient_verification || state === "unverified" || state === "refuted") return 60;
    if (state === "reported") return 70;
    return 80;
  }

  function explicitOwnerAction(row) {
    // Do not infer that an arbitrary owner/responsible_party names the local
    // dashboard owner. Only this explicit boolean is accepted as evidence.
    return row.owner_action_required === true;
  }

  function normalizeRow(row, nowMs, attention) {
    if (!row || typeof row !== "object" || Array.isArray(row)) {
      throw new TypeError("DeskFocus.partition expects task row objects");
    }
    const sourceRow = row.reason_flags?.offline === true && row.offline !== true
      ? { ...row, offline: true } : row;
    const source = attention.classify(sourceRow, nowMs);
    const ownerAction = explicitOwnerAction(row);
    const originalReasons = Array.isArray(source.reasons) ? source.reasons : [];
    const reasons = originalReasons.filter(code => code !== "owner_action_required" || ownerAction);
    const originalState = source.original_state || source.raw_state || source.state;
    if (["not_run", "blocked", "incomplete", "failed", "refuted", "unverified"].includes(originalState)) reasons.push(originalState);
    if (ownerAction && !reasons.includes("owner_action_required")) reasons.push("owner_action_required");

    const reasonFlags = { ...(source.reason_flags || {}), owner_action_required: ownerAction };
    const item = {
      ...source,
      row,
      reason_flags: reasonFlags,
      reasons,
      reason_tags: [...new Set(reasonTags(reasons))],
      gaps: gapsOf(source),
      owner_action_required: ownerAction,
      needs_verification: false,
      needs_attention: false,
      category: "unflagged",
      priority: null,
    };

    const state = source.original_state || source.raw_state || source.state;
    if (ownerAction) {
      item.category = "owner_action_required";
      item.needs_attention = true;
      item.priority = 0;
    } else if (isHistorical(state) || (row.archived === true && row.state === "last" && !reasonFlags.conflict && state === "reported")) {
      item.category = "history";
    } else if (needsVerification(item)) {
      item.category = "needs_verification";
      item.needs_verification = true;
      item.needs_attention = true;
      item.priority = verificationPriority(item);
    } else if (item.gaps.length > 0 || (Array.isArray(row.metadata_gaps) && row.metadata_gaps.length > 0)) {
      item.category = "information_gaps";
    }
    return item;
  }

  function create(attention = defaultAttention) {
    if (!attention || typeof attention.classify !== "function") {
      throw new TypeError("DeskFocus requires DeskAttention.classify");
    }

    function partition(rows, nowMs) {
      if (!Array.isArray(rows)) throw new TypeError("DeskFocus.partition expects task rows");
      finiteNow(nowMs);

      const categories = {
        owner_action_required: [],
        needs_verification: [],
        information_gaps: [],
        history: [],
        unflagged: [],
      };
      const all = rows.map((row, index) => ({ item: normalizeRow(row, nowMs, attention), index }));
      for (const entry of all) categories[entry.item.category].push(entry);

      for (const [name, entries] of Object.entries(categories)) {
        entries.sort((left, right) => {
          if (name === "owner_action_required" || name === "needs_verification") {
            const leftPriority = left.item.priority === null ? Number.MAX_SAFE_INTEGER : left.item.priority;
            const rightPriority = right.item.priority === null ? Number.MAX_SAFE_INTEGER : right.item.priority;
            if (leftPriority !== rightPriority) return leftPriority - rightPriority;
          }
          return left.index - right.index;
        });
      }

      const result = {
        categories: Object.fromEntries(Object.entries(categories).map(([name, entries]) => [name, entries.map(entry => entry.item)])),
        all: all.map(entry => entry.item),
        counts: Object.fromEntries(Object.entries(categories).map(([name, entries]) => [name, entries.length])),
        total: rows.length,
        focus_count: categories.owner_action_required.length + categories.needs_verification.length,
        next_boundary_ms: null,
      };
      const boundaries = result.all.map(item => item.next_boundary_ms).filter(value => Number.isFinite(value));
      if (boundaries.length) result.next_boundary_ms = Math.min(...boundaries);
      return result;
    }

    function listRows(view, {repo = "", state = "", kind = "", query = "", mode = "all"} = {}) {
      if (!["all", "current", "historical"].includes(mode)) {
        throw new TypeError("listRows mode must be all, current or historical");
      }
      const needle = query.trim().toLowerCase();
      const items = state === "attention"
        ? [...view.categories.owner_action_required, ...view.categories.needs_verification] : view.all;
      return items.filter(item => {
        const r = item.row;
        if (kind && (r.kind || "task") !== kind) return false;
        if (repo && r.repo !== repo && !r.members?.includes(repo)) return false;
        const historical = item.state === "last" || r.archived === true;
        if (mode === "current" && historical) return false;
        if (mode === "historical" && !historical) return false;
        // A stale row keeps its last reported status available for history and
        // review filters. Expired running rows are the exception: they must
        // never appear in a query for work that is running now.
        const historicalMatch = mode !== "current" &&
          state === item.original_state && state !== "running";
        if (state && state !== "attention" && state !== item.state &&
            state !== item.category && !historicalMatch) return false;
        return !needle || [r.title, r.repo, r.code, r.provider, r.actor, r.executor, r.model,
          ...(r.members || []), ...(r.previous_codes || [])].join(" ").toLowerCase().includes(needle);
      }).map(item => item.row);
    }

    function createExpiryController(options) {
      if (!options || typeof options !== "object") throw new TypeError("createExpiryController expects options");
      const getRows = typeof options.getRows === "function" ? options.getRows : () => options.rows || [];
      const now = typeof options.now === "function" ? options.now : () => Date.now();
      const setTimer = typeof options.setTimeout === "function" ? options.setTimeout : (fn, delay) => setTimeout(fn, delay);
      const clearTimer = typeof options.clearTimeout === "function" ? options.clearTimeout : id => clearTimeout(id);
      const onBoundary = options.onBoundary;
      if (typeof onBoundary !== "function") throw new TypeError("createExpiryController requires onBoundary");

      let timer = null;
      let running = false;
      let generation = 0;
      let nextBoundary = null;

      function readNow() {
        const value = now();
        finiteNow(value);
        return value;
      }

      function rowKey(row, index) {
        const task = asText(row.task_id) || asText(row.code) || asText(row.id);
        if (!task) return `index:${index}`;
        return `${asText(row.repo)}\u001f${task}\u001f${row.attempt == null ? "" : String(row.attempt)}`;
      }

      function rawBoundary(row) {
        const raw = row.until !== undefined && row.until !== null ? row.until : row.valid_until;
        const value = asText(raw);
        if (!value) return null;
        const parsed = Date.parse(value);
        return Number.isFinite(parsed) ? parsed : null;
      }

      function cancelTimer() {
        generation += 1;
        if (timer !== null) clearTimer(timer);
        timer = null;
        nextBoundary = null;
      }

      function schedule() {
        cancelTimer();
        if (!running) return;
        const currentRows = getRows();
        if (!Array.isArray(currentRows)) throw new TypeError("getRows must return an array");
        const nowMs = readNow();
        const view = partition(currentRows, nowMs);
        if (view.next_boundary_ms === null) return;

        const boundary = view.next_boundary_ms;
        const scheduled = view.all
          .map((item, index) => ({ item, index }))
          .filter(entry => entry.item.next_boundary_ms === boundary)
          .map(entry => ({ key: rowKey(entry.item.row, entry.index), row: entry.item.row, boundary }));
        if (!scheduled.length) return;

        nextBoundary = boundary;
        const token = generation;
        const delay = Math.min(MAX_TIMER_DELAY, Math.max(0, boundary - nowMs));
        timer = setTimer(() => {
          if (!running || token !== generation) return;
          timer = null;
          const at = readNow();
          if (at < boundary) {
            schedule();
            return;
          }

          const current = getRows();
          if (!Array.isArray(current)) throw new TypeError("getRows must return an array");
          const latest = partition(current, at);
          const affected = [];
          for (let index = 0; index < current.length; index += 1) {
            const row = current[index];
            const key = rowKey(row, index);
            const match = scheduled.find(entry => entry.key === key && entry.boundary === rawBoundary(row));
            if (!match) continue;
            const item = normalizeRow(row, at, attention);
            if (item.reason_flags.expired || item.reason_flags.offline || item.reason_flags.time_anomaly) {
              affected.push(item);
            }
          }

          try {
            if (affected.length) {
              onBoundary({
                now_ms: at,
                affected,
                counts: latest.counts,
                total: latest.total,
                focus_count: latest.focus_count,
              });
            }
          } finally {
            schedule();
          }
        }, delay);
      }

      return Object.freeze({
        start() {
          if (!running) running = true;
          schedule();
          return this;
        },
        update() {
          if (running) schedule();
          return this;
        },
        stop() {
          running = false;
          cancelTimer();
        },
        get active() { return running; },
        get next_boundary_ms() { return nextBoundary; },
      });
    }

    return Object.freeze({ partition, listRows, createExpiryController });
  }

  const api = defaultAttention && typeof defaultAttention.classify === "function"
    ? create(defaultAttention)
    : {
      partition() { throw new TypeError("DeskFocus requires DeskAttention.classify"); },
      createExpiryController() { throw new TypeError("DeskFocus requires DeskAttention.classify"); },
    };
  return Object.freeze({ ...api, create, labels: LABELS });
});
