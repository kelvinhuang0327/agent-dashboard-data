const test = require("node:test");
const assert = require("node:assert/strict");
const DeskAttention = require("../tools/desk-attention.js");
const DeskFocus = require("../tools/desk-focus.js").create(DeskAttention);
const DeskList = require("../tools/desk-list.js");
const {install} = require("../tools/desk-pr-private.js");

test("private PR filter stays visible while task metrics ignore PR rows", () => {
  const kinds = {task:"逐項任務"};
  let redraws = 0;
  const root = {DeskFocus,DeskList};
  install({root,focus:DeskFocus,list:DeskList,kinds,redraw:()=>redraws++});
  const task = {repo:"SyntheticRepo",code:"T1",kind:"task",state:"blocked",blocker:"waiting",next:"retry"};
  const pr = {repo:"SyntheticRepo",code:"pr-4",kind:"pr",state:"unknown",
    metadata_gaps:[{field:"執行者"}]};
  const rows = [task,pr], view = root.DeskFocus.partition(rows,Date.now());
  const classified = new Map(view.all.map(item=>[item.row,item]));
  const taskOnly = root.DeskFocus.partition([task],Date.now());
  const taskIndex = new Map(taskOnly.all.map(item=>[item.row,item]));

  assert.equal(kinds.pr,"PR");
  assert.equal(redraws,1);
  assert.deepEqual(root.DeskFocus.listRows(view,{kind:"pr"}),[pr]);
  assert.equal(view.counts.pr,1);
  assert.deepEqual(Object.fromEntries(Object.entries(view.counts).filter(([key])=>key!=="pr")),
    Object.fromEntries(Object.entries(taskOnly.counts).filter(([key])=>key!=="pr")));
  assert.deepEqual(root.DeskList.metrics(rows,classified),root.DeskList.metrics([task],taskIndex));
  assert.deepEqual(root.DeskList.byRepo(rows,classified),root.DeskList.byRepo([task],taskIndex));
});

test("merged PR rows stay out of reported counts and never become accepted", () => {
  const root = {DeskFocus,DeskList};
  install({root,focus:DeskFocus,list:DeskList,kinds:{},redraw:()=>{}});
  const merged = {repo:"SyntheticRepo",code:"pr-5",title:"Merged",kind:"pr",state:"unknown",
    pr_state:"merged",checks:"none",mergeable:"unknown",owner_action_required:false};
  const ready = {repo:"SyntheticRepo",code:"pr-6",title:"Ready",kind:"pr",state:"reported",
    pr_state:"open",checks:"pass",mergeable:"yes",owner_action_required:true};
  const view = root.DeskFocus.partition([merged,ready],Date.now());
  const reported = root.DeskFocus.listRows(view,{state:"reported"});

  assert.deepEqual(reported.map(item=>item.code),["pr-6"]);
  assert.equal(view.all.find(item=>item.row===merged).state,"unknown");
  assert.notEqual(view.all.find(item=>item.row===merged).state,"accepted");
  assert.deepEqual(view.categories.pr.map(item=>item.row.code).sort(),["pr-5","pr-6"]);
});
