const test = require('node:test');
const assert = require('node:assert/strict');
const model = require('../tools/desk-decision-link-model.js');
const picker = require('../tools/desk-private-decision-link-picker.js');
const shared = require('../tools/desk-shared-decision-links.js');

class FakeElement {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.textContent = ''; this.value = ''; }
  replaceChildren(...children) { this.children = [...children]; }
  append(...children) { this.children.push(...children); }
  setAttribute() {}
  addEventListener(name, callback) { this.listeners[name] = callback; }
  click() { this.listeners.click?.(); }
}
const fakeDocument = { createElement: (tag) => new FakeElement(tag) };
const task = { kind: 'task', repo: 'RepoA', code: 'T7', attempt: 2, revision: 'c'.repeat(40) };
const decision = { id: 'D7', version: 'v3', owner_action_required: false };
const link = { repo: 'RepoA', code: 'T7', attempt: 2, revision: task.revision, decision_id: 'D7',
  ruling_version: 'v3', evidence_ref: `sha256:${'a'.repeat(64)}`, evidence_summary_sha256: 'a'.repeat(64),
  evidence_verified: true, state: 'linked' };

test('private preview is format-only and cannot be treated as verified evidence', () => {
  const preview = model.previewAssociation(task, decision, link.evidence_ref, [task], [decision]);
  assert.equal(preview.ok, true);
  assert.equal(preview.preview_only, true);
  assert.equal(preview.evidence_verified, false);
  assert.equal(preview.attempt, 2);
  assert.equal(model.previewAssociation({ ...task, attempt: null }, decision, link.evidence_ref, [task], [decision]).ok, false);
  assert.equal(model.previewAssociation(task, decision, 'private-url', [task], [decision]).reason, 'pinned_evidence_required');
});

test('verified forward and reverse navigation preserve the same Repo/code/attempt identity', () => {
  const taskBox = new FakeElement('div');
  const decisionBox = new FakeElement('div');
  let decisionTarget = null, taskTarget = null;
  const state = shared.renderTaskLinks(taskBox, task, [decision], [link], (target) => { decisionTarget = target; }, fakeDocument);
  assert.equal(state.state, 'linked');
  taskBox.children[0].click();
  assert.deepEqual(decisionTarget, { tab: 'decisions', decision_id: 'D7' });
  const returned = shared.renderDecisionLinks(decisionBox, decision, [task], [link], (target) => { taskTarget = target; }, fakeDocument);
  assert.equal(returned.length, 1);
  decisionBox.children[0].click();
  assert.deepEqual(taskTarget, { tab: 'tasks', task: { repo: 'RepoA', code: 'T7', attempt: 2, revision: task.revision } });
});

test('neither direction accepts absent, changed or ambiguous task revisions', () => {
  for (const revision of [null, undefined, 'unknown', 'c'.repeat(7), 'b'.repeat(40)]) {
    const mismatch = {...task, revision};
    const box = new FakeElement('div');
    const state = shared.renderTaskLinks(box, mismatch, [decision], [link], assert.fail, fakeDocument);
    assert.notEqual(state.state, 'linked');
    assert.ok(!box.children.some(item=>item.tag === 'button'));
    assert.deepEqual(shared.renderDecisionLinks(box, decision, [mismatch], [link], assert.fail, fakeDocument), []);
    assert.equal(model.previewAssociation(mismatch, decision, link.evidence_ref, [task], [decision]).ok, false);
    assert.notEqual(model.associationState(task, [decision], [{...link,revision}]).state, 'linked');
  }
  const box = new FakeElement('div');
  assert.deepEqual(shared.renderDecisionLinks(box, decision, [task], [link,link], assert.fail, fakeDocument), []);
  assert.deepEqual(shared.renderDecisionLinks(box, decision, [task,task], [link], assert.fail, fakeDocument), []);
  const noVersion = {...decision, version: undefined}, noPin = {...link, ruling_version: undefined};
  assert.notEqual(model.associationState(task, [noVersion], [noPin]).state, 'linked');
  assert.deepEqual(shared.renderDecisionLinks(box, noVersion, [task], [noPin], assert.fail, fakeDocument), []);
  assert.equal(model.previewAssociation(task, {...decision,version:'old'}, link.evidence_ref, [task], [decision]).ok, false);
});

test('format-valid but unverified evidence never renders navigation', () => {
  const box = new FakeElement('div');
  const unverified = { ...link, evidence_verified: false };
  const state = shared.renderTaskLinks(box, task, [decision], [unverified], () => {}, fakeDocument);
  assert.equal(state.state, 'unverified');
  assert.match(box.children[0].textContent, /原件尚未核實/);
  assert.deepEqual(model.matchingForDecision(decision, [unverified]), []);
  const badPin = { ...link, evidence_summary_sha256: 'b'.repeat(64) };
  assert.equal(model.associationState(task, [decision], [badPin]).state, 'unverified');
});

test('same short code in another Repo does not cross-link; stale links show a hint', () => {
  const box = new FakeElement('div');
  const otherRepo = { ...task, repo: 'RepoB' };
  const state = shared.renderTaskLinks(box, otherRepo, [decision], [link], () => {}, fakeDocument);
  assert.equal(state.state, 'missing');
  assert.match(box.children[0].textContent, /沒有可核對/);
  const stale = { ...link, ruling_version: 'v2' };
  const staleState = model.associationState(task, [{ ...decision, version: 'v3' }], [stale]);
  assert.equal(staleState.state, 'stale');
});

test('owner action requires an explicit true marker', () => {
  assert.equal(model.ownerAction({}), false);
  assert.equal(model.ownerAction({ owner_action_required: 'true' }), false);
  assert.equal(model.ownerAction({ owner_action_required: true }), true);
});

test('private picker keeps the default empty selection from silently choosing row zero', () => {
  const container = new FakeElement('div');
  const controls = picker.mount({ container, tasks: [task], decisions: [decision], associations: [], document: fakeDocument });
  controls.previewButton.click();
  assert.match(controls.result.textContent, /task_and_decision_selection_required/);
});
