"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");

const DeskAttention = require("../tools/desk-attention.js");
const DeskFocus = require("../tools/desk-focus.js").create(DeskAttention);

const nowMs = Date.parse("2026-12-19T09:00:00+08:00");

test("list, dashboard and repo filters share a single identity per plan and separate delivery summaries", () => {
  const plan = {repo:"跨專案", code:"P", kind:"plan", state:"unknown", members:["A","B"]};
  const summary = {repo:"A", code:"S", kind:"summary", state:"reported"};
  const task = {repo:"B", code:"T", previous_codes:["old-code"], state:"reported"};
  const view = DeskFocus.partition([plan, summary, task], nowMs);
  assert.equal(DeskFocus.listRows(view).length, 3);
  assert.deepEqual(DeskFocus.listRows(view,{repo:"A"}),[plan,summary]);
  assert.deepEqual(DeskFocus.listRows(view,{repo:"B"}),[plan,task]);
  assert.deepEqual(DeskFocus.listRows(view,{kind:"plan",query:"b"}),[plan]);
  assert.deepEqual(DeskFocus.listRows(view,{query:"OLD-CODE"}),[task]);
  assert.deepEqual(DeskFocus.listRows(view,{state:"reported",kind:"task"}),[task]);
  assert.deepEqual(DeskFocus.listRows(view,{state:"attention"}),[summary,task]);
});

test("a future expiry alone cannot prove running, and a stale status retains its origin", () => {
  const row = {state:"running", until:"2026-12-19T10:00:00+08:00"};
  const view = DeskFocus.partition([row, {state:"last",last_state:"IN_PROGRESS"}], nowMs);
  assert.equal(DeskFocus.listRows(view,{state:"running"}).length,0);
  assert.equal(DeskFocus.listRows(view,{state:"last"}).length,2);
  assert.ok(view.all.every(item=>item.original_state==="running"));
  assert.ok(view.all[0].reason_flags.missing_observation);
  assert.equal(view.all[0].reason_flags.missing_ttl,false);
});

test("partitions are disjoint and keep closed records out of urgent review for field gaps", () => {
  const rows = [
    { repo: "A", code: "accepted-gap", state: "accepted", metadata_gaps: [{ field: "模型" }] },
    { repo: "A", code: "withdrawn-gap", state: "withdrawn", metadata_gaps: [{ field: "執行者" }] },
    { repo: "A", code: "plan-gap", state: "registered", metadata_gaps: [{ field: "平台" }, { field: "模型" }] },
    { repo: "A", code: "reported", state: "reported", metadata_gaps: [{ field: "回報時間" }] },
    { repo: "A", code: "blocked-other", state: "blocked", owner: "另一位負責人", blocker: "等來源", next: "來源回覆" },
    { repo: "A", code: "owner", state: "blocked", owner_action_required: true, blocker: "等本人選擇", next: "本人確認" },
    { repo: "A", code: "healthy", state: "running", model: "verified-model", observed: "2026-12-19T08:59:00+08:00", until: "2026-12-19T10:00:00+08:00" },
  ];

  const result = DeskFocus.partition(rows, nowMs);
  const categories = result.categories;
  const allBucketRows = Object.values(categories).flat();

  assert.equal(result.total, rows.length);
  assert.equal(allBucketRows.length, rows.length);
  assert.equal(new Set(allBucketRows.map(item => item.row.code)).size, rows.length);
  assert.deepEqual(result.counts, {
    owner_action_required: 1,
    needs_verification: 2,
    information_gaps: 1,
    history: 2,
    unflagged: 1,
  });
  assert.equal(result.focus_count, 3);

  const accepted = result.all.find(item => item.row.code === "accepted-gap");
  assert.equal(accepted.category, "history");
  assert.equal(accepted.needs_attention, false);
  assert.ok(accepted.gaps.some(gap => gap.field === "模型"));
  assert.ok(accepted.gaps.some(gap => gap.field === "回報時間"));

  const plan = result.all.find(item => item.row.code === "plan-gap");
  assert.equal(plan.category, "information_gaps");
  assert.equal(plan.needs_attention, false);
  assert.ok(plan.gaps.some(gap => gap.field === "平台"));
  assert.ok(plan.gaps.some(gap => gap.field === "模型"));

  const otherOwner = result.all.find(item => item.row.code === "blocked-other");
  assert.equal(otherOwner.category, "needs_verification");
  assert.equal(otherOwner.owner_action_required, false);
  assert.equal(otherOwner.priority, 30);
  assert.ok(otherOwner.reason_tags.includes("阻塞缺解除條件") === false);

  const owner = result.all.find(item => item.row.code === "owner");
  assert.equal(owner.category, "owner_action_required");
  assert.ok(owner.reason_tags.includes("待本人處理"));

  const reported = result.all.find(item => item.row.code === "reported");
  assert.ok(reported.reason_tags.includes("已回報待驗"));
  assert.ok(reported.gaps.some(gap => gap.field === "回報時間"));
});

test("expiry controller redraws only the expired row and never extends its source TTL", () => {
  const boundary = Date.parse("2026-12-19T10:00:00+08:00");
  const row = {
    repo: "A",
    code: "expires-once",
    attempt: 1,
    state: "running",
    observed: "2026-12-19T09:00:00+08:00",
    until: "2026-12-19T10:00:00+08:00",
  };
  const unrelated = { repo: "A", code: "registered", state: "registered", metadata_gaps: [{ field: "模型" }] };
  const rows = [row, unrelated];
  let clock = boundary - 1000;
  let sequence = 0;
  const timers = new Map();
  const calls = [];
  const uiState = { search: "focus text", sort: "observed descending", selected: "expires-once", collapsedRepo: "B" };
  const setTimeout = (fn, delay) => {
    const id = ++sequence;
    timers.set(id, { fn, delay });
    return id;
  };
  const clearTimeout = id => timers.delete(id);
  const controller = DeskFocus.createExpiryController({
    getRows: () => rows,
    now: () => clock,
    setTimeout,
    clearTimeout,
    onBoundary: update => calls.push(update),
  });

  controller.start();
  assert.equal(controller.next_boundary_ms, boundary);
  assert.equal(timers.size, 1);
  assert.equal([...timers.values()][0].delay, 1000);

  clock = boundary;
  const timer = [...timers.values()][0];
  timers.clear();
  timer.fn();

  assert.equal(calls.length, 1);
  assert.equal(calls[0].now_ms, boundary);
  assert.equal(calls[0].affected.length, 1);
  assert.equal(calls[0].affected[0].row.code, "expires-once");
  assert.equal(calls[0].affected[0].state, "last");
  assert.ok(calls[0].affected[0].reason_tags.includes("回報已逾期"));
  assert.equal(calls[0].counts.needs_verification, 1);
  assert.equal(calls[0].counts.information_gaps, 1);
  assert.equal(row.until, "2026-12-19T10:00:00+08:00");
  assert.equal(controller.next_boundary_ms, null);
  assert.equal(timers.size, 0);
  assert.deepEqual(uiState, { search: "focus text", sort: "observed descending", selected: "expires-once", collapsedRepo: "B" });

  controller.stop();
  assert.equal(controller.active, false);
});

test("controller ignores a row replaced before its original expiry boundary", () => {
  const firstBoundary = Date.parse("2026-12-19T10:00:00+08:00");
  let clock = firstBoundary - 1000;
  let current = {
    repo: "A", code: "same-task", attempt: 1, state: "running",
    observed: "2026-12-19T09:00:00+08:00", until: "2026-12-19T10:00:00+08:00",
  };
  let callback;
  let timerFn;
  const controller = DeskFocus.createExpiryController({
    getRows: () => [current],
    now: () => clock,
    setTimeout: fn => { timerFn = fn; return 1; },
    clearTimeout: () => {},
    onBoundary: update => { callback = update; },
  }).start();

  current = {
    repo: "A", code: "same-task", attempt: 1, state: "running",
    observed: "2026-12-19T09:59:00+08:00", until: "2026-12-19T11:00:00+08:00",
  };
  clock = firstBoundary;
  timerFn();

  assert.equal(callback, undefined);
  assert.equal(controller.next_boundary_ms, Date.parse("2026-12-19T11:00:00+08:00"));
  controller.stop();
});

test("current, historical and all modes separate stale records", () => {
  const rows = [
    {repo:"A", code:"current-report", state:"reported", observed:"2026-12-21T10:00:00Z"},
    {repo:"A", code:"old-report", state:"last", last_state:"reported"},
    {repo:"A", code:"archived-report", state:"last", last_state:"reported", archived:true},
    {repo:"A", code:"old-accepted", state:"last", last_state:"accepted"},
    {repo:"A", code:"expired-run", state:"last", last_state:"running"},
  ];
  const view = DeskFocus.partition(rows, Date.parse("2026-12-21T11:00:00Z"));
  const codes = (opts) => DeskFocus.listRows(view, {kind:"task", ...opts}).map(row=>row.code);
  assert.deepEqual(codes({mode:"current",state:"reported"}), ["current-report"]);
  assert.deepEqual(codes({mode:"current",state:"accepted"}), []);
  assert.deepEqual(codes({mode:"current",state:"blocked"}), []);
  assert.deepEqual(codes({mode:"historical",state:"reported"}), ["old-report","archived-report"]);
  assert.deepEqual(codes({mode:"historical",state:"accepted"}), ["old-accepted"]);
  assert.deepEqual(codes({mode:"current",state:"running"}), []);
  assert.deepEqual(codes({mode:"historical",state:"running"}), []);
  assert.deepEqual(codes({mode:"all",state:"reported"}), ["current-report","old-report","archived-report"]);
});

test("listRows rejects unknown query modes", () => {
  const view = DeskFocus.partition([{repo:"A",code:"x",state:"unknown"}], Date.now());
  assert.throws(()=>DeskFocus.listRows(view,{mode:"active"}), /mode must be all, current or historical/);
});
