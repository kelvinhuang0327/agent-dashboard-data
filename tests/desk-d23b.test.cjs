"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const focus = require("../tools/desk-focus.js");
const list = require("../tools/desk-list.js");
const now = Date.parse("2026-12-23T00:00:00Z");
const base = {repo:"sample",kind:"task",observed:"2026-12-20T00:00:00Z",until:"2027-01-01T00:00:00Z",model:"verified"};
test("verification collects every reason once and includes not run in priority",()=>{
  const rows = [
    {...base,code:"expired",state:"running",until:"2026-12-21T00:00:00Z"},
    {...base,code:"offline",state:"running",offline:true},
    {...base,code:"gap",state:"running",metadata_gaps:[{field:"來源",reason:"缺件"}]},
    {...base,code:"acceptance",state:"unverified"},
    {...base,code:"notrun",state:"not_run"},
    {...base,code:"multi",state:"not_run",offline:true,until:"2026-12-21T00:00:00Z",metadata_gaps:[{field:"來源",reason:"缺件"}]},
  ];
  const view=focus.partition(rows,now);
  const result=focus.listRows(view,{state:"attention"});
  assert.equal(result.length,6);
  assert.equal(new Set(result).size,6);
  const item=view.all.find(x=>x.row.code==="multi");
  assert.ok(item.reason_tags.includes("未執行"));
  assert.ok(item.reason_tags.includes("來源離線"));
  assert.ok(item.reason_tags.includes("回報已逾期"));
  assert.ok(item.reason_tags.includes("缺少來源或驗收證據"));
  assert.ok(list.isPriority(view.all.find(x=>x.row.code==="notrun")));
});
test("historical accepted stays separate and PRs do not count",()=>{
  const rows=[{...base,code:"new",state:"accepted"},{...base,code:"old",state:"last",last_state:"accepted",archived:true},
    {...base,code:"PR",kind:"pr",state:"accepted"}];
  const view=focus.partition(rows,now), m=list.metrics(rows,new Map(view.all.map(x=>[x.row,x])));
  assert.equal(m.count,2); assert.equal(m.accepted,1); assert.equal(m.historical_accepted,1);
});
