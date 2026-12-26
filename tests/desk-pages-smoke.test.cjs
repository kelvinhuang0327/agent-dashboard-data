const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

class Element {
  constructor(tag) { this.tag=tag; this.children=[]; this.textContent=''; this.style={}; this.dataset={}; this.value=''; this.className=''; this.classList={add(){},remove(){}}; }
  append(...items) { this.children.push(...items); }
  prepend(...items) { this.children.unshift(...items); }
  replaceChildren(...items) { this.children=items; }
  setAttribute(k,v) { this[k]=v; }
  addEventListener(k,v) { this['on'+k]=v; }
  querySelectorAll() { return []; }
  querySelector() { return null; }
  closest() { return null; }
}
const flat = e => typeof e==='string' ? e : [e.textContent,...e.children.map(flat)].join('\n');
function setup() {
  const ids={}; const document={getElementById:id=>ids[id] ||= new Element('div'),createElement:tag=>new Element(tag),activeElement:new Element('body')};
  document.getElementById('packet').textContent='null';
  const ctx=vm.createContext({document,setInterval(){},clearInterval(){},Date,console}); ctx.window=ctx;
  for(const file of ['desk-attention.js','desk-focus.js','desk-list.js','desk-task-attention-details.js','desk-decision-link-model.js','desk-shared-decision-links.js','desk-task-detail.js','desk.js'])
    vm.runInContext(fs.readFileSync(file==='desk.js' && process.env.D23A_DESK_JS ? process.env.D23A_DESK_JS : path.join(__dirname,'../tools',file),'utf8'),ctx,{filename:file});
  const rows=[{repo:'Example',code:'T1',attempt:1,title:'任務一',kind:'task',state:'running',owner_action_required:true,provider:'codex'},
    {repo:'Example',code:'PR1',attempt:1,title:'PR 列',kind:'task',state:'reported'},
    {repo:'Example',code:'OLD',attempt:1,title:'封存',kind:'task',state:'accepted',archived:true},
    {repo:'Example',code:'MISSING',attempt:1,title:'缺欄位',kind:'task'}];
  const decisions=[{id:'D1',repo:'Example',question:'需要裁定',version:'v1',status:'pending',owner_action_required:true,options:[],depends_on:[],evidence:[]}];
  const intake={codex:{last_success_at:'2026-12-21T01:00:00Z',loaded:0,skipped:2},claude:{last_success_at:'2026-12-22T01:00:00Z',loaded:1,skipped:0}};
  ctx.fixture={sha256:'a'.repeat(64),snapshot:{updated_at:'2026-12-20T00:00:00Z',stale_at:'2099-01-01T00:00:00Z',decisions,ledgers:[],reports:{tasks:{},sources:{}},task_feed:{rows,repos:['Example'],intake}},private:{source_intake:{codex:{last_success_at:'2026-12-21T01:00:00Z',skipped:2,reasons:[]},
    claude:{last_success_at:'2026-12-22T01:00:00Z',skipped:0,reasons:[]}},
    handoffs:{rows:['codex','claude','gemini','dot'].map((provider,i)=>({provider,observed:'2026-12-22T00:00:00Z',state:'reported',code:'T'+i,title:'匯入任務 '+i}))}}};
  vm.runInContext('packet=fixture; data=packet.snapshot',ctx);
  return {ctx,ids,rows};
}
test('synthetic home, tasks, decisions, sources and every task detail render',()=>{
  const {ctx,ids,rows}=setup();
  for(const page of ['home','tasks','decisions','sources']) vm.runInContext(`tab=${JSON.stringify(page)}; draw()`,ctx);
  for(const row of rows) { ctx.row=row; vm.runInContext('tab="tasks"; taskState=""; taskKind=""; taskSelection=taskKey(row); draw()',ctx); }
  assert.ok(ids.detail);
});
test('sources use imported row status and per-provider intake values',()=>{
  const {ctx,ids}=setup(); vm.runInContext('tab="sources"; draw()',ctx);
  const output=flat(ids.extra); assert.match(output,/有效匯出 0/); assert.match(output,/拒收 2/); assert.match(output,/2026-12-21/); assert.match(output,/2026-12-22/);
});
test('home owner action lists tasks and decisions with matching count',()=>{
  const {ctx,ids}=setup(); vm.runInContext('tab="home"; draw()',ctx);
  const output=flat(ids.extra); assert.match(output,/待本人處理 · 2 筆/); assert.match(output,/任務一/); const owner=ids.extra.children.find(e=>flat(e).includes('待本人處理 · 2 筆')); assert.match(flat(owner),/需要裁定/); assert.match(flat(owner),/裁定需要本人/);
});

test('four imported platform reports remain distinguishable on sources',()=>{
  const {ctx,ids}=setup(); vm.runInContext('tab="sources"; draw()',ctx);
  const output=flat(ids.extra); for(let i=0;i<4;i++) assert.match(output,new RegExp('匯入任務 '+i));
});
test('source read times come from each provider even without imports',()=>{
  const {ctx,ids}=setup(); ctx.fixture.private.handoffs.rows=[];
  vm.runInContext('tab="sources"; draw()',ctx);
  const cards=ids.extra.children[0].children;
  const codex=cards.find(card=>flat(card).includes('Codex'));
  const claude=cards.find(card=>flat(card).includes('Claude'));
  assert.match(flat(codex),/2026-12-21/); assert.match(flat(claude),/2026-12-22/);
  assert.doesNotMatch(flat(codex),/2026-12-22/);
});
