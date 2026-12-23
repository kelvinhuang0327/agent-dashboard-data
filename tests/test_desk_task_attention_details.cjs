"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const details = require("../tools/desk-task-attention-details.js");

test("owner filter includes only explicit owner action rows", () => {
  const focus = {categories: {owner_action_required: [
    {row: {repo: "A", code: "T1", state: "reported", owner_action_required: true}},
  ]}};
  assert.deepEqual(details.ownerActionRows(focus).map(row => row.code), ["T1"]);
  assert.equal(details.filterOptions[0].value, "owner_action_required");
});

test("date precision stays day-only and is not promoted to an observed timestamp", () => {
  const row = {state: "registered", observed_date: "2026-12-19", date_precision: "day"};
  const sections = details.detailSections(row, {state: "registered", original_state: "registered"});
  assert.ok(sections.some(section => section.key === "date_only" && section.detail.includes("未記錄時分")));
  assert.equal(row.observed, undefined);
});

test("blocker missing a next condition lists the exact missing field and remedy", () => {
  const row = {state: "blocked", observed: "2026-12-20T00:00:00Z", until: "2026-12-21T00:00:00Z", blocker: "等待外部資料"};
  const sections = details.detailSections(row, {
    state: "blocked", original_state: "blocked", reason_flags: {blocker_incomplete: true},
  });
  const blocker = sections.find(section => section.key === "blocker_incomplete");
  assert.match(blocker.detail, /解除條件或下一步/);
  assert.match(blocker.next, /原回報者補明/);
});

test("expired running report renders last known with expiry cause, not running", () => {
  const row = {state: "running", observed: "2026-12-19T00:00:00Z", until: "2026-12-19T01:00:00Z"};
  const classification = {
    state: "last", original_state: "running", reason_flags: {expired: true},
  };
  const sections = details.detailSections(row, classification);
  const last = sections.find(section => section.key === "last_known");
  assert.equal(classification.state, "last");
  assert.match(last.detail, /原狀態：running.*回報已逾期/);
  assert.match(last.next, /不顯示為正在執行/);
});

test("missing evidence carries a specific next action", () => {
  const row = {state: "reported"};
  const sections = details.detailSections(row, {
    state: "reported", original_state: "reported",
    evidence_gaps: [{field: "回報時間", reason: "缺少帶時區時間", next: "由原來源補上。"}],
  });
  assert.ok(sections.some(section => section.label === "缺少欄位：回報時間" && section.next.includes("原來源")));
});
