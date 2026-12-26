"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = name => fs.readFileSync(path.join(__dirname, "..", "tools", name), "utf8");
class El {
  constructor(tag) { Object.assign(this, {tag, children: [], dataset: {}, style: {}, attributes: {}, textContent: "", value: "", scrollTop: 0}); }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  setAttribute(name, value) { this.attributes[name] = value; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
}
const text = item => typeof item === "string" ? item : item.textContent + item.children.map(text).join(" ");
const walk = (item, found = []) => { if (item instanceof El) { found.push(item); item.children.forEach(child => walk(child, found)); } return found; };

const row = (code, extra) => ({repo: "Example", code, title: code, state: "reported", refs: [], provider: "未知", attempt: null, ...extra});
const rows = [
  row("T1", {provider: "codex", attempt: 2}), row("T2", {repo: "Other"}),
  row("F1", {_run_guard_private: true, observed: "2026-12-24T01:00:00Z"}),
  row("F2", {_run_guard_private: true, observed: "2026-12-23T17:00:00Z", state: "blocked"}),
  row("F3", {_run_guard_private: true, observed: "2026-12-23T01:00:00Z"}),
  row("F4", {_run_guard_private: true, state: "registered"}),
  row("PR 1", {kind: "pr", observed: "2026-12-24T01:00:00Z"}),
];

function host(items = rows) {
  const elements = {counts: new El("div"), extra: new El("div"), foot: new El("p"), list: new El("div"), detail: new El("div")};
  const bar = new El("div"), tabs = new El("div");
  const node = (tag, value = "") => Object.assign(new El(tag), {textContent: String(value)});
  const ctx = {
    panel: {}, packet: {private: {handoffs: {rows: items, repos: ["Example", "Other"], cards: [], warnings: []}}},
    data: {links: {}, reports: {tasks: {}}, decisions: []}, scope: "repos", commonTasks: true, query: "", selected: null, node,
    names: {codex: "Codex"}, taskFeed: () => null, navigate: () => {}, taskView: r => r.state, priorLabel: () => "",
    taskAttemptValue: r => Number.isInteger(r.attempt) && r.attempt > 0 ? String(r.attempt) : "未知",
    div: (cls, ...children) => { const el = node("div"); el.append(...children); return el; },
    small: value => node("small", value), pill: value => node("span", value),
    more: (title, ...children) => { const el = node("details"); el.append(node("summary", title), ...children); return el; },
    button: (value, onclick, cls = "") => Object.assign(node("button", value), {onclick, className: cls}),
    select: (options, label) => { const el = node("select"); el.options = options; el.setAttribute("aria-label", label); return el; },
    date: value => new Date(value).toLocaleString("sv-SE", {timeZone: "Asia/Taipei"}),
    $: id => id === "repo-stats" ? elements.counts.children.find(el => el.id === id) : elements[id],
    list: () => ctx.panel.repoList(),
    draw: () => {
      Object.values(elements).forEach(el => el.replaceChildren()); bar.replaceChildren();
      tabs.replaceChildren(...ctx.panel.pageTabs()); ctx.panel.repoFilters(bar);
    },
  };
  vm.createContext(ctx);
  vm.runInContext(source("desk-repos.js"), ctx);
  const press = name => [...tabs.children, ...ctx.panel.pageShortcuts()].find(el => el.textContent.startsWith(name + "　")).onclick();
  const pick = label => walk(bar).find(el => el.attributes["aria-label"] === label);
  const codes = () => elements.list.children.map(el => items.find(r => el.children.includes(r.title))?.code);
  return {ctx, elements, tabs, bar, press, pick, codes};
}

test("each row is on one page and the pages add up to all rows", () => {
  const h = host(); h.ctx.commonTasks = false; h.ctx.draw();
  assert.deepEqual(h.tabs.children.map(el => el.textContent), ["全部　7 筆", "任務　2 筆", "完成紀錄　4 筆", "PR　1 筆"]);
  assert.equal(h.codes().length, 7);
  const seen = [];
  for (const name of ["任務", "完成紀錄", "PR"]) {
    h.press(name); seen.push(...h.codes());
    assert.equal(h.tabs.children.find(el => el.className === "main").textContent.split("　")[0], name);
    assert.match(text(h.elements.counts), new RegExp(name));
  }
  assert.deepEqual(seen.sort(), rows.map(r => r.code).sort());
});

test("the finish page filters by Taipei finish day and lists the newest first", () => {
  const h = host(); h.press("完成紀錄");
  assert.equal(h.ctx.commonTasks, false);
  assert.deepEqual(h.codes(), ["F2", "F1", "F3", "F4"]);
  const day = h.pick("收尾日期");
  assert.deepEqual(Array.from(day.options, ([, title]) => title), ["所有收尾日期", "2026-12-24 · 2 筆", "2026-12-23 · 1 筆", "尚無收尾 · 1 筆"]);
  assert.equal(h.pick("選擇 Repo"), undefined);
  day.value = "2026-12-24"; day.onchange(); assert.deepEqual(h.codes(), ["F2", "F1"]);
  day.value = "none"; day.onchange(); assert.deepEqual(h.codes(), ["F4"]);
  h.press("任務"); assert.deepEqual(h.codes(), ["T1", "T2"]); assert.equal(h.pick("收尾日期"), undefined);
});

test("search and state stay inside the open page", () => {
  const h = host(); h.press("完成紀錄");
  const state = h.pick("交接狀態"); state.value = "reported"; state.onchange();
  assert.deepEqual(h.codes(), ["F1", "F3"]);
  const search = h.pick("搜尋交接任務"); search.value = "T1"; search.oninput();
  assert.deepEqual(h.codes(), [undefined]);
  assert.match(text(h.elements.list), /沒有符合條件/);
});

test("missing platform and attempt never show raw placeholder values", () => {
  const h = host(); h.press("完成紀錄");
  assert.doesNotMatch(text(h.elements.detail), /undefined|null|嘗試/);
  h.press("任務"); assert.match(text(h.elements.detail), /Codex · 嘗試 2/);
});

test("pages without rows are not offered", () => {
  const h = host(rows.slice(0, 2)); h.ctx.commonTasks = false; h.ctx.draw();
  assert.deepEqual(h.tabs.children.map(el => el.textContent), ["全部　2 筆", "任務　2 筆"]);
  assert.equal(h.ctx.panel.pageShortcuts().length, 0);
});

test("PR page labels and filters the live GitHub states", () => {
  const at = new Date().toISOString();
  const pulls = [
    row("ready", {kind:"pr", pr_state:"open", checks:"pass", mergeable:"yes", repo_read_at:at}),
    row("draft", {kind:"pr", pr_state:"draft", checks:"pass", mergeable:"yes", repo_read_at:at}),
    row("conflict", {kind:"pr", pr_state:"open", checks:"pass", mergeable:"conflict", repo_read_at:at}),
    row("failed", {kind:"pr", pr_state:"open", checks:"fail", mergeable:"yes", repo_read_at:at}),
    row("pending", {kind:"pr", pr_state:"open", checks:"pending", mergeable:"yes", repo_read_at:at}),
    row("merged", {kind:"pr", pr_state:"merged", checks:"none", mergeable:"unknown", state:"unknown", repo_read_at:at}),
    row("closed", {kind:"pr", pr_state:"closed", checks:"none", mergeable:"unknown", state:"unknown", repo_read_at:at}),
  ];
  const h = host(pulls); h.press("PR");
  const filter = h.pick("PR 狀態");
  assert.deepEqual(Array.from(filter.options, ([, title]) => title), [
    "所有狀態", "可合併", "草稿", "有衝突", "檢查失敗", "檢查中", "已合併", "已關閉",
  ]);
  assert.deepEqual(new Set(h.codes()), new Set(pulls.map(pull => pull.code)));
  assert.match(text(h.elements.counts), /PR 資料時間/);
  filter.value = "已合併"; filter.onchange();
  assert.deepEqual(h.codes(), ["merged"]);
  assert.match(text(h.elements.detail), /已合併/);
});

test("stale PR data reminds the user to update the board", () => {
  const old = new Date(Date.now() - 7 * 60 * 60 * 1000).toISOString();
  const h = host([row("stale", {kind:"pr", pr_state:"open", checks:"none", mergeable:"yes", repo_read_at:old})]);
  h.press("PR");
  assert.match(text(h.elements.counts), /超過 6 小時/);
  assert.match(text(h.elements.counts), /雙擊「更新看板.command」/);
});
