"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

class Element {
  constructor(tag) {
    this.tag = tag; this.children = []; this.textContent = ""; this.className = "";
    this.value = ""; this.dataset = {}; this.style = {}; this.attributes = {};
    this.classList = {add() {}, remove() {}};
  }
  append(...items) { this.children.push(...items); }
  prepend(...items) { this.children.unshift(...items); }
  replaceChildren(...items) { this.children = [...items]; }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, callback) { this["on" + name] = callback; }
  querySelectorAll() { return []; }
  closest() { return null; }
}

const flat = item => typeof item === "string" ? item :
  [item.textContent, ...(item.children || []).map(flat)].join("\n");
const elements = root => [root, ...(root.children || []).filter(child => child instanceof Element).flatMap(elements)];

function setup({rows = [], decisions = [], ledgers = [], intake = {}, privateData = {}, taskDecisions = []} = {}) {
  const ids = {};
  const document = {
    getElementById: id => ids[id] ||= new Element("div"),
    createElement: tag => new Element(tag),
    activeElement: new Element("body"),
  };
  ids.packet = new Element("script"); ids.packet.textContent = "null";
  const ctx = vm.createContext({document, setInterval() {}, clearInterval() {}, setTimeout() { return 1; }, clearTimeout() {}, Date, console});
  ctx.window = ctx;
  for (const name of ["desk-attention.js", "desk-focus.js", "desk-list.js",
    "desk-task-attention-details.js", "desk-decision-link-model.js", "desk-shared-decision-links.js",
    "desk-task-detail.js", "desk.js"]) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, "../tools", name), "utf8"), ctx, {filename: name});
  }
  const packet = {
    sha256: "a".repeat(64), private: privateData,
    snapshot: {
      updated_at: "2026-12-20T00:00:00Z", stale_at: "2099-01-01T00:00:00Z",
      decisions, ledgers, task_decisions: taskDecisions,
      reports: {tasks: {}, sources: {}},
      task_feed: {rows, repos: [...new Set(rows.map(row => row.repo))], intake},
    },
  };
  ctx.fixture = packet;
  vm.runInContext("packet=fixture; data=packet.snapshot", ctx);
  return {ctx, ids, packet};
}

const task = (code, extra = {}) => ({repo: "Example", code, attempt: 1, title: code,
  kind: "task", state: "reported", provider: "codex", model: "verified-model",
  observed: "2026-12-20T00:00:00Z", until: "2099-01-01T00:00:00Z", ...extra});
const decision = (id, extra = {}) => ({id, repo: "Example", question: id, version: "v1",
  status: "pending", options: [{id: "A", label: "採用"}], depends_on: [], evidence: [], ...extra});

test("home limits owner rows to five and both view-all counts match their opened lists", () => {
  const rows = [...Array.from({length: 7}, (_, index) => task("OWNER-" + index, {owner_action_required: true})),
    ...Array.from({length: 7}, (_, index) => task("RUN-" + index, {state: "running"})),
    task("OTHER", {state: "pending"})];
  const decisions = [...Array.from({length: 6}, (_, index) => decision("OWNER-D-" + index, {owner_action_required: true})),
    decision("OTHER-D")];
  const {ctx, ids} = setup({rows, decisions});
  vm.runInContext('tab="home"; draw()', ctx);
  const box = ids.extra.children.find(item => flat(item).includes("待本人處理 · 13 筆"));
  const buttons = elements(box).filter(item => item.tag === "button");
  assert.equal(buttons.filter(item => item.className === "item").length, 5);
  const running = ids.extra.children.find(item => flat(item).includes("進行中 · 7 筆"));
  const attention = ids.extra.children.find(item => flat(item).includes("需要核對 · 7 筆"));
  assert.equal(elements(running).filter(item => item.className === "item").length, 5);
  assert.equal(elements(attention).filter(item => item.className === "item").length, 5);
  const taskButton = buttons.find(item => item.textContent === "查看全部 7 筆");
  assert.ok(taskButton, "task view-all button is present");
  taskButton.onclick();
  assert.equal(ids.list.children.filter(item => item.dataset.taskKey).length, 7);
  assert.ok(ids.list.children.every(item => !item.dataset.taskKey || item.dataset.taskKey.includes("OWNER-")));

  vm.runInContext('tab="home"; draw()', ctx);
  const refreshed = ids.extra.children.find(item => flat(item).includes("待本人處理 · 13 筆"));
  const decisionButton = elements(refreshed).find(item => item.tag === "button" && item.textContent === "查看全部 6 筆");
  assert.ok(decisionButton, "decision view-all button is present");
  decisionButton.onclick();
  assert.equal(ids.list.children.filter(item => item.className.includes("item")).length, 6);
  assert.ok(ids.list.children.every(item => !item.className.includes("item") || flat(item).includes("OWNER-D-")));
});

test("every task line has four stable markers and explicit empty gap and decision values", () => {
  const linked = task("LINKED", {revision: "a".repeat(40), state: "blocked", blocker: "wait", next: "retry",
    until: "2026-12-21T00:00:00Z", metadata_gaps: [{field: "來源", reason: "缺件"}]});
  const clean = task("CLEAN");
  const links = [{repo: "Example", code: "LINKED", attempt: 1, revision: linked.revision, state: "linked", evidence_verified: true,
    evidence_ref: "sha256:" + "b".repeat(64), evidence_summary_sha256: "b".repeat(64),
    decision_id: "D1", ruling_version: "v1"}];
  const {ctx, ids} = setup({rows: [linked, clean], decisions: [decision("D1")], taskDecisions: links});
  vm.runInContext('tab="tasks"; taskState=""; draw()', ctx);
  const row = ids.list.children.find(item => item.dataset.taskKey?.includes("LINKED"));
  const markers = row.children[0].children.find(item => item.className === "row");
  assert.equal(markers.children.length, 4);
  const markerText = markers.children.map(item => item.textContent).join(" ");
  for (const value of ["主狀態", "時效", "缺件", "裁定", "來源", "關聯裁定"]) assert.ok(markerText.includes(value), value);
  const emptyRow = ids.list.children.find(item => item.dataset.taskKey?.includes("CLEAN"));
  const emptyText = flat(emptyRow);
  assert.match(emptyText, /無缺件/);
  assert.match(emptyText, /無關聯裁定/);
});

test("task selection does not silently rebind after the selected revision changes", () => {
  const selected = task("PINNED", {revision: "a".repeat(40), title: "Pinned old revision"});
  const {ctx, ids} = setup({rows: [selected]});
  vm.runInContext('tab="tasks"; taskState=""; taskKind="task"; draw()', ctx);
  const row = ids.list.children.find(item => item.dataset.taskKey?.includes("PINNED"));
  assert.ok(row);
  row.onclick();
  assert.match(flat(ids.detail), /Pinned old revision/);
  selected.revision = "b".repeat(40);
  selected.title = "New revision";
  vm.runInContext('tab="tasks"; draw()', ctx);
  assert.doesNotMatch(flat(ids.detail), /New revision/);
});

test("self-reported ledger progress names its date and stays separate from reconciled completion", () => {
  const {ctx, ids} = setup({ledgers: [
    {id: "seven-repo-88", as_of: "2026-12-17", reported: {done: 58, total: 88}, status: "incomplete", members: []},
    {id: "formal-acceptance-gates", as_of: "2026-12-17", reported: {done: 15, total: 28}, status: "incomplete", members: []},
  ]});
  vm.runInContext('tab="home"; draw()', ctx);
  const output = flat(ids.counts);
  assert.match(output, /來源自報 58／88（65\.9%），截至 2026-12-17，沒有逐項清單，未經核算/);
  assert.match(output, /來源自報 15／28（53\.6%），截至 2026-12-17，沒有逐項清單，未經核算/);
  assert.doesNotMatch(output, /已核算完成率.*65\.9%/);
});

test("offline reason_flags rows appear in needs-to-check with a visible offline marker", () => {
  const {ctx, ids} = setup({rows: [task("OFFLINE", {state: "running", reason_flags: {offline: true}})]});
  vm.runInContext('tab="home"; draw()', ctx);
  const attention = ids.extra.children.find(item => flat(item).includes("需要核對 ·"));
  assert.ok(attention, "needs-to-check section is present");
  assert.match(flat(attention), /OFFLINE/);
  assert.match(flat(attention), /來源離線/);
  assert.doesNotThrow(() => vm.runInContext('tab="tasks"; draw()', ctx),
    "the task list can render offline rows and their repo totals");
  assert.match(flat(ids.list), /OFFLINE/);
});

test("source page uses private read times and displays rejection reasons", () => {
  const {ctx, ids} = setup({
    intake: {codex: {last_success_at: "2026-12-19T00:00:00Z", loaded: 1, skipped: 0}},
    privateData: {source_intake: {codex: {last_success_at: "2026-12-21T01:00:00Z", skipped: 2,
      reasons: ["回報欄位或來源身分不符"]}}},
  });
  vm.runInContext('tab="sources"; draw()', ctx);
  const output = flat(ids.extra);
  assert.match(output, /2026-12-21/);
  assert.doesNotMatch(output, /2026-12-19/);
  assert.match(output, /拒收 2/);
  assert.match(output, /回報欄位或來源身分不符/);

  ctx.fixture.private.source_intake.codex = {last_success_at: null, skipped: 0, reasons: ["匯出目錄不存在"]};
  vm.runInContext('tab="sources"; draw()', ctx);
  const unavailable = flat(ids.extra);
  assert.match(unavailable, /最後成功讀取 未知 · 原因 匯出目錄不存在/);
  assert.doesNotMatch(unavailable, /2026-12-19/);
  assert.doesNotMatch(unavailable, /2026-12-21/);
});
