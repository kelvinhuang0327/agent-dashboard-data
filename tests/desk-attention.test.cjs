"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const DeskAttention = require("../tools/desk-attention.js");

const at = Date.parse("2026-12-19T09:00:00+08:00");

test("TTL changes a report to last-known at the boundary without renewing on redraw", () => {
  const until = "2026-12-19T09:00:00.001+08:00";
  const row = { repo: "sample", code: "T-1", state: "reported", observed: "2026-12-19T08:00:00+08:00", until };
  const before = DeskAttention.classify(row, at);
  const atBoundary = DeskAttention.classify(row, at + 1);
  const repeated = DeskAttention.redraw([row], at + 1)[0];

  assert.equal(before.state, "reported");
  assert.equal(before.next_boundary_ms, at + 1);
  assert.equal(atBoundary.state, "last");
  assert.equal(atBoundary.original_state, "reported");
  assert.ok(atBoundary.reasons.includes("expired"));
  assert.equal(atBoundary.next_boundary_ms, null);
  assert.deepEqual(repeated, atBoundary);
  assert.equal(row.state, "reported");
  assert.equal(row.until, until);
});

test("stale incomplete blockers and stale conflicts retain their review markers", () => {
  const stale = "2026-12-19T08:59:59+08:00";
  const blocker = DeskAttention.classify({
    state: "blocked", observed: stale, until: stale, blocker: "等待來源補件", next: "",
  }, at);
  const conflict = DeskAttention.classify({
    state: "conflict", observed: stale, until: stale,
  }, at);

  assert.equal(blocker.state, "last");
  assert.ok(blocker.reason_flags.blocker_incomplete);
  assert.ok(blocker.reasons.includes("blocker_incomplete"));
  assert.ok(conflict.reason_flags.conflict);
  assert.ok(conflict.reasons.includes("conflict"));
});

test("unknown, offline, time anomaly, evidence gaps, and verification gaps remain distinct", () => {
  const unknown = DeskAttention.classify({ state: "unknown" }, at);
  const offline = DeskAttention.classify({ state: "running", offline: true }, at);
  const anomalous = DeskAttention.classify({
    state: "running", observed: "2026-12-19T09:01:00+08:00", until: "2026-12-19T10:00:00+08:00",
  }, at);
  const evidence = DeskAttention.classify({
    state: "reported", metadata_gaps: [{ field: "回報時間", reason: "缺來源時間" }],
  }, at);
  const verification = DeskAttention.classify({ state: "unverified" }, at);

  assert.equal(unknown.state, "unknown");
  assert.ok(unknown.reason_flags.unknown);
  assert.equal(offline.state, "last");
  assert.ok(offline.reason_flags.offline);
  assert.equal(anomalous.state, "last");
  assert.ok(anomalous.reason_flags.time_anomaly);
  assert.ok(evidence.reason_flags.evidence_gap);
  assert.ok(verification.reason_flags.insufficient_verification);
});

test("missing model is informational and does not alone enter the attention queue", () => {
  const row = {
    state: "accepted", observed: "2026-12-19T08:00:00+08:00", model: "未知",
    metadata_gaps: [{ field: "模型", reason: "未核實" }],
  };
  const info = DeskAttention.classify(row, at);

  assert.ok(info.reason_flags.missing_model);
  assert.equal(info.information_gaps.length, 1);
  assert.equal(info.reason_flags.evidence_gap, false);
  assert.equal(info.needs_attention, false);
  assert.deepEqual(DeskAttention.queue([row], at), []);
});

test("only an explicit owner signal marks a task as needing the owner", () => {
  const actorOnly = DeskAttention.classify({ state: "running", actor: "agent" }, at);
  const explicitOwner = DeskAttention.classify({ state: "running", owner: "reviewer" }, at);

  assert.equal(actorOnly.owner_action_required, false);
  assert.equal(explicitOwner.owner_action_required, true);
  assert.equal(DeskAttention.queue([{ state: "running", owner_action_required: true }], at).length, 1);
});
