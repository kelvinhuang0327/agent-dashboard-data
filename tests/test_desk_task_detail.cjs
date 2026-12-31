const test = require('node:test');
const assert = require('node:assert/strict');
const detail = require('../tools/desk-task-detail.js');
require('../tools/desk-decision-link-model.js');
const links = require('../tools/desk-shared-decision-links.js');

class FakeElement {
  constructor(tag) { this.tag = tag; this.children = []; this.textContent = ''; this.listeners = {}; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = [...children]; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  click() { this.listeners.click?.(); }
}
const doc = { createElement: (tag) => new FakeElement(tag) };
const flatten = (root) => [root, ...root.children.flatMap((child) => child.children ? flatten(child) : [child])];

test('retry timeline shows both attempts, executor, state transition, version and public evidence', () => {
  const box = new FakeElement('details');
  detail.renderTimeline(box, [
    { attempt: 2, observed_at: '2026-12-18T12:00:00Z', source_provider: 'codex', executor: 'Kelvin',
      state: 'ACCEPTED', revision: 'b'.repeat(40), evidence: ['https://github.com/kelvinhuang0327/agent-dashboard-data/commit/' + 'b'.repeat(40)] },
    { attempt: 1, observed_at: '2026-12-18T11:00:00Z', source_provider: 'claude', executor: 'Worker',
      state: 'BLOCKED', revision: 'a'.repeat(40), evidence: ['/Users/private/report.md'] },
  ], { document: doc, stateLabel: (value) => ({ BLOCKED: '阻塞', ACCEPTED: '已驗收' }[value] || value) });
  const text = flatten(box).map((item) => item.textContent).join('\n');
  assert.match(text, /第 1 次/);
  assert.match(text, /第 2 次/);
  assert.match(text, /Worker/);
  assert.match(text, /阻塞 → 已驗收/);
  assert.match(text, new RegExp('b'.repeat(40)));
  assert.match(text, /github\.com/);
  assert.doesNotMatch(text, /Users\/private/);
});

test('archived task without events explains missing timeline and keeps last known state and time', () => {
  const box = new FakeElement('details');
  detail.renderTimeline(box, [], { document: doc, archived: true, lastState: '已驗收', lastObserved: '未提供' });
  const text = flatten(box).map((item) => item.textContent).join('\n');
  assert.match(text, /缺少逐次時間線/);
  assert.match(text, /最後已知狀態：已驗收 · 時間：未提供/);
});

test('linked task shows decision question, recommendation, reason, status and version inline', () => {
  const box = new FakeElement('div');
  const task = { kind: 'task', repo: 'RepoA', code: 'T7', attempt: 2, revision: 'c'.repeat(40) };
  const ruling = { id: 'D7', version: 'v3', question: '如何處理？', recommendation: '採方案 A',
    evidence: ['因為風險較低。'], status: 'pending' };
  const link = { repo: 'RepoA', code: 'T7', attempt: 2, revision: 'c'.repeat(40), decision_id: 'D7', ruling_version: 'v3',
    evidence_ref: `sha256:${'a'.repeat(64)}`, evidence_summary_sha256: 'a'.repeat(64), evidence_verified: true, state: 'linked' };
  const state = links.renderTaskLinks(box, task, [ruling], [link], () => {}, doc);
  assert.equal(state.state, 'linked');
  const text = flatten(box).map((item) => item.textContent).join('\n');
  for (const expected of ['如何處理？', '採方案 A', '因為風險較低。', 'pending', 'v3']) assert.ok(text.includes(expected));
});

test('changed ruling version shows current decision and asks for recheck; missing attempt names condition', () => {
  const task = { kind: 'task', repo: 'RepoA', code: 'T7', attempt: 2, revision: 'c'.repeat(40) };
  const ruling = { id: 'D7', version: 'v4', question: '問題', recommendation: '建議', detail: '理由', status: 'decided' };
  const link = { repo: 'RepoA', code: 'T7', attempt: 2, revision: 'c'.repeat(40), decision_id: 'D7', ruling_version: 'v3',
    evidence_ref: `sha256:${'a'.repeat(64)}`, evidence_summary_sha256: 'a'.repeat(64), evidence_verified: true, state: 'linked' };
  const stale = new FakeElement('div');
  assert.equal(links.renderTaskLinks(stale, task, [ruling], [link], () => {}, doc).state, 'stale');
  assert.match(flatten(stale).map((item) => item.textContent).join('\n'), /需重新核對/);
  assert.match(flatten(stale).map((item) => item.textContent).join('\n'), /版本：v4/);
  const missing = new FakeElement('div');
  links.renderTaskLinks(missing, { repo: 'RepoA', code: 'T7', attempt: null }, [ruling], [], () => {}, doc);
  assert.match(flatten(missing).map((item) => item.textContent).join('\n'), /正整數嘗試次數/);
});

test('timeline retains summary, not run, provider name and withheld evidence count', () => {
  const box = new FakeElement('div');
  detail.renderTimeline(box, [{source_provider:'codex', summary:'交付摘要', not_run:['整合測試'], evidence:['/private/hidden']}], {document:doc});
  const text = flatten(box).map(x=>x.textContent).join('\n');
  for (const value of ['Codex','交付摘要','整合測試','另有 1 項未公開']) assert.ok(text.includes(value), value);
  assert.doesNotMatch(text, /private/);
});

test('linked decision displays option labels, result, evidence and next step separately', () => {
  const box = new FakeElement('div');
  const task = {repo:'Example',code:'T1',attempt:1,revision:'c'.repeat(40)};
  const decision = {id:'D1',version:'v1',question:'問題',recommendation:'apply',result:'reject',options:[{id:'apply',label:'採用'},{id:'reject',label:'拒絕'}],evidence:['證據一'],next_step:'後續'};
  const link = {repo:'Example',code:'T1',attempt:1,revision:'c'.repeat(40),decision_id:'D1',ruling_version:'v1',evidence_ref:`sha256:${'a'.repeat(64)}`,evidence_summary_sha256:'a'.repeat(64),evidence_verified:true,state:'linked'};
  links.renderTaskLinks(box, task, [decision], [link], ()=>{}, doc);
  let text=flatten(box).map(x=>x.textContent).join('\n');
  for(const value of ['建議：採用','結果：拒絕','依據：證據一','下一步：後續']) assert.ok(text.includes(value),value);
  decision.recommendation=null; links.renderTaskLinks(box, task, [decision], [link], ()=>{}, doc);
  text=flatten(box).map(x=>x.textContent).join('\n'); assert.match(text,/建議：未提供/);
});
