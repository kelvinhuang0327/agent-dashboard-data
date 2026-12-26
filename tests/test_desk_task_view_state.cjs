"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = name => fs.readFileSync(path.join(__dirname, "..", "tools", name), "utf8");

class Element {
  constructor(tag) {
    this.tag = tag; this.children = []; this.attributes = {}; this.dataset = {};
    this.textContent = ""; this.value = ""; this.className = ""; this.checked = false; this.hidden = false;
    const classes = new Set();
    this.classList = {add: c => classes.add(c), remove: c => classes.delete(c)};
  }
  append(...items) { this.children.push(...items); }
  prepend(...items) { this.children.unshift(...items); }
  replaceChildren(...items) { this.children = [...items]; }
  setAttribute(name, value) { this.attributes[name] = value; }
  querySelectorAll() { return []; }
}
const all = root => [root, ...(root.children || []).filter(c => c instanceof Element).flatMap(all)];

const row = (code, extra) => ({repo: "a", code, title: code, state: "reported", kind: "task",
  provider: "codex", executor: "eng", observed: "2026-12-19T00:00:00Z", until: "2099-01-01T00:00:00Z", ...extra});

function desk(rows) {
  const elements = new Map();
  const $ = id => {
    if (!elements.has(id)) elements.set(id, new Element("div"));
    return elements.get(id);
  };
  $("packet").textContent = "null";
  const context = vm.createContext({
    document: {getElementById: $, createElement: tag => new Element(tag), activeElement: null},
    setInterval: () => 0, setTimeout: () => 0, clearTimeout: () => {},
  });
  context.window = context;
  for (const name of ["desk-attention.js", "desk-focus.js", "desk-list.js", "desk.js"])
    vm.runInContext(source(name), context, {filename: name});
  let reports = {};
  const present = next => context.present({sha256: "a".repeat(64), private: {},
    snapshot: {updated_at: "2026-12-19T00:00:00Z", stale_at: "2026-12-19T01:00:00Z",
      decisions: [], ledgers: [], reports: {tasks: reports, sources: {}},
      task_feed: {rows: next, repos: [...new Set(next.map(r => r.repo))]}}});
  present(rows);
  const bar = () => all($("filters"));
  return {
    present,
    linkModel: model => { context.DashDecisionLinkModel = model; },
    go: tab => context.navigate(tab),
    openFromDecision: (code, repo) => {
      reports = {[code]: [{repo}]};
      present(rows);
      context.navigate("tasks", code);
    },
    statButton: label => all($("counts")).find(el => el.tag === "button" && el.textContent === label),
    control: label => bar().find(el => el.attributes["aria-label"] === label),
    group: () => bar().find(el => el.type === "checkbox"),
    sortButton: label => bar().find(el => el.tag === "button" && el.textContent.startsWith(label)
      && el.onclick && ["任務", "代號", "Repo", "狀態", "回報時間"].includes(label)),
    list: () => $("list").children,
    codes: () => $("list").children.filter(el => el.dataset.taskKey).map(el => el.dataset.taskKey.split("\u001f")[1]),
    homeButton: label => all($("counts")).find(el => el.tag === "button" && el.textContent.startsWith(label + " ")),
    countsButton: label => all($("counts")).find(el => el.tag === "button" && el.textContent === label),
    listed: () => all($("counts")).map(el => el.textContent).find(t => t.startsWith("清單 ")),
  };
}

const change = (el, value) => { el.value = value; el.onchange(); };

test("filters, sort, grouping and collapsed repos survive a refresh with new reports", () => {
  const rows = [row("A1"), row("A2", {observed: "2026-12-19T02:00:00Z"}), row("B1", {repo: "b"})];
  const ui = desk(rows);
  ui.go("tasks");
  change(ui.control("任務狀態"), "");
  change(ui.control("所有平台"), "codex");
  change(ui.control("所有執行者"), "eng");
  change(ui.control("所有時效"), "fresh");
  change(ui.control("回報起日"), "2026-01-01");
  change(ui.control("回報迄日"), "2026-12-31");
  ui.group().checked = true;
  ui.group().onchange();
  ui.sortButton("回報時間").onclick();
  const header = () => ui.list().find(el => el.className.includes("repo-header") && el.textContent.includes(" b "));
  header().onclick();
  const before = ui.codes();
  assert.deepEqual(before, ["A2", "A1"]);

  ui.present([...rows, row("A3", {observed: "2026-12-19T03:00:00Z"})]);

  assert.equal(ui.control("所有平台").value, "codex");
  assert.equal(ui.control("所有執行者").value, "eng");
  assert.equal(ui.control("所有時效").value, "fresh");
  assert.equal(ui.control("回報起日").value, "2026-01-01");
  assert.equal(ui.control("回報迄日").value, "2026-12-31");
  assert.equal(ui.group().checked, true);
  assert.equal(ui.sortButton("回報時間").textContent, "回報時間 ↓");
  assert.equal(header().attributes["aria-expanded"], "false");
  assert.deepEqual(ui.codes(), ["A3", "A2", "A1"]);
});

test("a selected value that left the data stays visible instead of filtering silently", () => {
  const ui = desk([row("A1"), row("A2", {executor: "ops"})]);
  ui.go("tasks");
  change(ui.control("任務狀態"), "");
  change(ui.control("所有執行者"), "ops");
  ui.present([row("A1")]);
  assert.equal(ui.control("所有執行者").value, "ops");
  assert.ok(ui.control("所有執行者").children.some(o => o.value === "ops"));
  assert.deepEqual(ui.codes(), []);
});

test("clearing filters resets the preserved view", () => {
  const ui = desk([row("A1")]);
  ui.go("tasks");
  change(ui.control("回報起日"), "2027-01-01");
  ui.group().checked = true;
  ui.group().onchange();
  ui.countsButton("清除篩選").onclick();
  assert.equal(ui.control("回報起日").value, "");
  assert.equal(ui.group().checked, false);
});

test("home type, incomplete and last-known buttons count the rows they open", () => {
  const rows = [
    row("T1"),
    row("T2", {state: "last", last_state: "reported", archived: true}),
    row("T3", {state: "last", last_state: "incomplete", archived: true}),
    row("P1", {kind: "plan", state: "last", last_state: "pending", archived: true}),
    row("S1", {kind: "summary", state: "last", last_state: "reported"}),
  ];
  for (const label of ["逐項任務", "計畫", "交付摘要", "阻塞缺件", "最後已知"]) {
    const ui = desk(rows);
    // Filters left over from an earlier visit must not shrink the opened list.
    ui.go("tasks");
    change(ui.control("回報起日"), "2027-01-01");
    ui.go("home");
    const b = ui.homeButton(label), shown = Number(b.textContent.slice(label.length + 1) || b.children[0]?.textContent);
    b.onclick();
    assert.ok(shown > 0, label);
    assert.equal(ui.codes().length, shown, label);
  }
});

test("home status buttons and headings open only the current rows they count", () => {
  const fresh = {observed: "2026-12-19T00:00:00Z", until: "2099-01-01T00:00:00Z"};
  const rows = ["running", "blocked", "reported"].flatMap(state => [
    row(state + "-now", {...fresh, state, blocker: "x", next: "y"}),
    row(state + "-old", {...fresh, state, blocker: "x", next: "y", archived: true}),
  ]);
  for (const [state, label] of [["running", "進行中"], ["blocked", "阻塞"], ["reported", "已回報待驗"]]) {
    const ui = desk(rows);
    ui.statButton(label).onclick();
    assert.deepEqual(ui.codes(), [state + "-now"], label);
    ui.present(rows);
    assert.deepEqual(ui.codes(), [state + "-now"], label + " after refresh");
    // Picking a status by hand is a new question, history included.
    change(ui.control("任務狀態"), state === "running" ? "reported" : state);
    assert.equal(ui.codes().length, 2, label + " after picking a status");
  }
});

test("opening a task from a decision is not hidden by earlier filters", () => {
  const ui = desk([row("A1")]);
  ui.go("tasks");
  change(ui.control("回報起日"), "2027-01-01");
  ui.openFromDecision("A1", "a");
  assert.deepEqual(ui.codes(), ["A1"]);
});

test("review rows display every reason and default priority includes not run", () => {
  const rows = [
    row("expired", {until:"2026-12-21T00:00:00Z", state:"running"}),
    row("offline", {offline:true, state:"running"}),
    row("gap", {state:"running", metadata_gaps:[{field:"來源", reason:"缺件"}]}),
    row("acceptance", {state:"unverified"}),
    row("notrun", {state:"not_run"}),
    row("multi", {state:"not_run", offline:true, until:"2026-12-21T00:00:00Z",
      metadata_gaps:[{field:"來源", reason:"缺件"}]}),
  ];
  const ui=desk(rows); ui.go("tasks");
  assert.ok(ui.codes().includes("notrun"));
  change(ui.control("任務狀態"),"attention");
  assert.equal(ui.codes().length,rows.length);
  const multi=ui.list().find(el=>el.dataset.taskKey?.includes("multi"));
  const labels=all(multi).map(el=>el.textContent);
  for(const label of ["未執行","來源離線","回報已逾期","缺少來源或驗收證據"]) assert.ok(labels.includes(label),label);
});


test("a task row displays status, freshness, missing evidence and decision together", () => {
  const ui=desk([row("linked", {state:"blocked", offline:true, attempt:1,
    metadata_gaps:[{field:"來源",reason:"缺件"}]})]);
  ui.linkModel({associationState:()=>({state:"linked"})});
  ui.go("tasks");
  const labels=all(ui.list()[0]).map(el=>el.textContent);
  for(const label of ["主狀態 · 最後已知 · 原為阻塞","來源離線","缺少來源或驗收證據","裁定 · 關聯裁定"])
    assert.ok(labels.some(value=>value.includes(label)),label);
});
