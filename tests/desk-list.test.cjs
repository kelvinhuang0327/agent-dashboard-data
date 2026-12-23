const test = require("node:test");
const assert = require("node:assert/strict");
const {partition} = require("../tools/desk-focus.js");
const {select,metrics,byRepo,isPriority} = require("../tools/desk-list.js");
const now = Date.parse("2026-12-20T01:00:00Z");
const rows = [
  {repo:"a",code:"R2",state:"blocked",provider:"codex",observed:"2026-12-19T16:00:00Z",executor:"eng"},
  {repo:"a",code:"R1",state:"last",last_state:"reported",provider:"未知",archived:true},
  {repo:"a",code:"R3",state:"withdrawn"},
  {repo:"b",code:"P",kind:"plan",state:"unknown"},
  {repo:"a",code:"R4",state:"accepted"},
  {repo:"b",code:"R5",state:"last",last_state:"failed",archived:true}
];
const view=partition(rows, now), classified=new Map(view.all.map(i=>[i.row,i]));
test("Taipei dates and filters use source time and keep unknowns last",()=>{
  const pick=opts=>select(rows,classified,opts,now).map(r=>r.code);
  assert.deepEqual(pick({from:"2026-12-20",to:"2026-12-20",platform:"codex",executor:"eng"}),["R2"]);
  assert.deepEqual(pick({to:"2026-12-19"}),[]);
  assert.deepEqual(pick({freshness:"last",platform:"未知",key:"code",desc:true}),["R5","R1"]);
  assert.equal(pick({key:"observed"})[0],"R2");
});
test("exclude plans and withdrawals, and keep historical failure visible",()=>{
  assert.deepEqual(metrics(rows,classified),{
    count:4,blocked:1,accepted:1,historical_accepted:0,withdrawn:1,excluded:1,archived:2,
    by_current_state:{blocked:1,last:2,accepted:1},
    by_historical_state:{blocked:1,reported:1,accepted:1,failed:1}
  });
  assert.deepEqual(byRepo(rows,classified).map(([repo,r])=>[repo,r.count]),[["a",3],["b",1]]);
  assert.equal(classified.get(rows[1]).category,"history");
  assert.equal(classified.get(rows[5]).needs_attention,true);
});
test("priority list includes stale tasks that need verification",()=>{
  const stale=classified.get(rows[5]);
  assert.equal(stale.state,"last");
  assert.equal(stale.needs_attention,true);
  assert.equal(isPriority(stale),true);
  assert.equal(isPriority(classified.get(rows[4])),false);
});
