const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = process.env.DASH14_SOURCE_ROOT || path.resolve(__dirname, '..');
const source = (name) => fs.readFileSync(path.join(ROOT, 'tools', name), 'utf8');

class FakeElement {
  constructor(tag) {
    this.tag = tag; this.children = []; this.listeners = {}; this.attributes = {};
    this.textContent = ''; this.value = ''; this.disabled = false; this.hidden = false;
  }
  replaceChildren(...children) { this.children = [...children]; }
  append(...children) { this.children.push(...children); }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  click() {
    if (this.disabled) return;
    this.listeners.click?.(); this.onclick?.();
  }
}
const find = (root, predicate) => {
  if (predicate(root)) return root;
  for (const child of root.children || []) {
    const match = find(child, predicate);
    if (match) return match;
  }
  return null;
};
const task = { kind: 'task', repo: 'SyntheticRepo', code: 'SYNTHETIC-P2', attempt: 2, revision: 'c'.repeat(40) };
const decision = { id: 'SYNTHETIC-D1', version: 'synthetic-v1' };
const evidence = `sha256:${'a'.repeat(64)}`;

function privateHost(rows) {
  const sent = [];
  const elements = new Map(['mode', 'tabs', 'counts', 'extra', 'message'].map((id) => [id, new FakeElement('div')]));
  const window = { webkit: { messageHandlers: { desk: { postMessage: (message) => sent.push(message) } } } };
  const document = { createElement: (tag) => new FakeElement(tag), getElementById: (id) => elements.get(id) };
  const data = { task_feed: { rows }, decisions: [decision], task_decisions: [] };
  const packet = { preview: false, private: { trial_viewer: false, outbox: [] } };
  const ctx = {
    window, document, data, packet, tab: 'tasks', taskSelection: 'SyntheticRepo\u001fSYNTHETIC-P2',
    taskFeed: () => data.task_feed,
    titles: { settings: '總管設定', tasks: '任務清單' },
    names: { claude: 'Claude', codex: 'Codex', gemini: 'Gemini', dot: 'Dot', muse: 'Muse' },
    node: (tag, text = '', cls = '') => { const el = document.createElement(tag); el.textContent = text; el.className = cls; return el; },
    div: (cls, ...items) => { const el = document.createElement('div'); el.className = cls; el.append(...items); return el; },
    small: (text) => { const el = document.createElement('small'); el.textContent = text; return el; },
    button: (text, action, cls = '') => { const el = document.createElement('button'); el.textContent = text; el.className = cls; el.onclick = action; return el; },
    more: (title, ...items) => { const el = document.createElement('details'); const summary = document.createElement('summary'); summary.textContent = title; el.append(summary, ...items); return el; },
    $: (id) => elements.get(id),
    setInterval: () => 0,
  };
  vm.createContext(ctx);
  vm.runInContext(source('desk-decision-link-model.js'), ctx, { filename: 'desk-decision-link-model.js' });
  vm.runInContext(source('desk-private-decision-link-picker.js'), ctx, { filename: 'desk-private-decision-link-picker.js' });
  vm.runInContext(source('desk-private.js'), ctx, { filename: 'desk-private.js' });
  return { ctx, elements, sent, window };
}

test('private task tab exposes a reachable preview entry and returns a memory-only exact preview', () => {
  const host = privateHost([task]);
  host.ctx.panel.header();
  const entry = host.elements.get('tabs').children.find((item) => item.textContent === '關聯預覽');
  assert.ok(entry, 'local task tab exposes the preview entry');
  entry.click();
  const extra = host.elements.get('extra');
  const taskPick = find(extra, (item) => item.attributes?.['aria-label'] === '選擇任務與 attempt');
  const decisionPick = find(extra, (item) => item.attributes?.['aria-label'] === '選擇裁定及版本');
  const evidenceInput = find(extra, (item) => item.attributes?.['aria-label'] === '公開證據 SHA-256 固定點');
  const preview = find(extra, (item) => item.textContent === '產生本機預覽');
  assert.ok(taskPick && decisionPick && evidenceInput && preview);
  assert.equal(taskPick.value, '0');
  decisionPick.value = '0'; evidenceInput.value = evidence;
  preview.click();
  assert.equal(host.window.dashDecisionLinkPreview.ok, true);
  assert.equal(host.window.dashDecisionLinkPreview.revision, task.revision);
  assert.equal(host.window.dashDecisionLinkPreview.preview_only, true);
  assert.deepEqual(host.sent.map((message) => message.op), ['read']);
});

test('duplicate attempts and missing attempt disable preview with a reason', () => {
  for (const rows of [
    [task, { ...task, attempt: 3 }],
    [{ ...task, attempt: null }],
    [{ ...task, revision: null }],
  ]) {
    const host = privateHost(rows);
    host.ctx.panel.header();
    host.elements.get('tabs').children.find((item) => item.textContent === '關聯預覽').click();
    const taskPick = find(host.elements.get('extra'), (item) => item.attributes?.['aria-label'] === '選擇任務與 attempt');
    const preview = find(host.elements.get('extra'), (item) => item.textContent === '產生本機預覽');
    const reason = find(host.elements.get('extra'), (item) => item.attributes?.role === 'status');
    assert.equal(taskPick.disabled, true);
    assert.equal(preview.disabled, true);
    assert.match(reason.textContent, /attempt|候選/);
    assert.equal(host.sent.some((message) => message.op === 'link'), false);
  }
});

test('old short-code links remain historical text and do not navigate', () => {
  const repos = source('desk-repos.js');
  assert.doesNotThrow(() => new vm.Script(repos, { filename: 'desk-repos.js' }));
  assert.match(repos, /舊關聯紀錄（僅歷史文字/);
  assert.doesNotMatch(repos, /button\("關聯裁定\s*"\+data\.links/);
  assert.doesNotMatch(repos, /navigate\("decisions",data\.links/);
  const privateSource = source('desk-private.js');
  assert.doesNotMatch(privateSource, /send\(["']link["']/);
});
