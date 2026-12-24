const test = require("node:test");
const assert = require("node:assert/strict");
const {desktopSender, sendCodex} = require("../tools/desk_connected.cjs");

function request(provider) {
  const key="f".repeat(32);
  return {provider, thread:provider+"-synthetic", request:key, text:'synthetic\n{"request":"'+key+'"}',
    until:"2099-12-28T00:00:00Z"};
}
function fixture(row, mode="") {
  const gemini=row.provider==="gemini", thread=mode==="wrong"?"other":row.thread;
  const name=gemini?"Planner - Antigravity, URL: 127.0.0.1:1/c/"+thread+"?project=abc":
    "Claude Code, URL: claude.ai/epitaxy/"+thread;
  const desk={getAXState:async()=>"12 text entry area 指定對話送審內容, Value: "+
    JSON.stringify([{...row, ...(mode==="changed"?{text:"other"}:{})}])};
  const state={writes:0,submitted:0,focus:0};
  const app={
    async getAXState() {
      const top="4 HTML 內容 總管 - "+name+"\n";
      if(state.submitted) return top+"9 文字 "+row.text;
      const label=gemini?"Message input":"Prompt, Value:";
      if(state.writes||mode==="draft")return top+"7 文字項目區域 (settable) Prompt, Value: "+
        (mode==="draft"||mode==="modified"?"different":row.text)+"\n14 按鈕 Send message";
      let s=top+"7 文字項目區域 (settable) "+label+"\n";
      if(gemini)s+="8 文字 Ask anything, @ to mention, / for actions\n";
      if(state.focus>=(gemini?2:1))s+="The focused UI element is 7 文字項目區域 (settable) "+label;
      return s;
    },
    async click(index){if(index===7)state.focus++;else if(index===14)state.submitted++;else assert.fail()},
    async paste(text){assert.equal(text,row.text);state.writes++}
  };
  return {desk,app,state};
}

for(const provider of ["claude1","gemini"]){
  test(provider+" single send with matching desk and empty focused original input", async()=>{
    const row=request(provider), {desk,app,state}=fixture(row), send=desktopSender();
    assert.equal(await send(desk,app,row),"submitted");
    assert.equal(await send(desk,app,row),"stopped");
    assert.equal(state.writes,1);assert.equal(state.submitted,1);
  });
  test(provider+" blocks wrong target, changed payload, drafts and expired work",async()=>{
    for(const mode of ["wrong","changed","draft","modified","expired"]){
      const row=request(provider);
      if(mode==="expired")row.until="2000-01-01T00:00:00Z";
      const {desk,app,state}=fixture(row,mode);
      assert.notEqual(await desktopSender()(desk,app,row),"submitted");
      assert.equal(state.submitted,0);
      if(mode!=="modified")assert.equal(state.writes,0);
    }
  });
}
test("Codex plugin receives the exact question once, acceptance is separate",async()=>{
  const r=request("codex"), calls=[];
  const connector=async msg=>{calls.push(msg);return {isError:false}};
  assert.equal(await sendCodex(r,connector),"submitted");
  assert.equal(await sendCodex(r,connector),"stopped");
  assert.deepEqual(calls,[{threadId:r.thread,prompt:r.text}]);
});

// Exercise private Mac controls without a web view, platform session or AX access.
function privateDesk({pending=false,stale=false,resume_id=null,muse=false,trialJob=null}={}){
  const fs=require("node:fs"),vm=require("node:vm");
  const nodes=[],calls=[];
  const element=tag=>{
    const n={tag,value:"",textContent:"",children:[],style:{},append(...items){this.children.push(...items)},
      setAttribute(k,v){this[k]=v},replaceChildren(...items){this.children=items}};
    nodes.push(n);return n;
  };
  const ids={packet:{textContent:"null"},extra:element("section"),message:element("div")};
  const document={getElementById:id=>ids[id],createElement:element,
    querySelectorAll:selector=>nodes.filter(n=>"."+n.className===selector)};
  const window={webkit:{messageHandlers:{desk:{postMessage:m=>calls.push(JSON.parse(JSON.stringify(m)))}}}};
  const source=["desk.js","desk-private.js"].map(s=>fs.readFileSync(require.resolve("../tools/"+s),"utf8")).join("\n");
  const mock={axTrusted:true,private:{routes:{dot:"test-thread:test-message:test-proof"},jobs:[],
    dot_trial:{phase:"queued",delivery:resume_id?"blocked":"reserved",pending,resume_id}},
    snapshot:{updated_at:"2020-01-01T00:00:00Z",stale_at:(stale?"2021":"2099")+"-01-01T00:00:00Z"}};
  if(muse){
    mock.private.routes={muse:"main:name:proof"};
    mock.private.muse_trial={phase:"queued",delivery:"reserved",pending};
  }
  if(trialJob){
    mock.private.trial_viewer=true;
    mock.private.jobs=[trialJob];
  }
  const panel=vm.runInNewContext(source+"\npacket=mock;data=packet.snapshot;panel;",{document,window,setInterval(){},mock});
  return {panel,calls,nodes,mock,window,ids,element,button:title=>nodes.find(n=>n.tag==="button"&&n.textContent===title)};
}
test("same content with a later observation updates clocks without resetting the open form",()=>{
  const {panel,nodes,mock,window,ids,element}=privateDesk();
  ids.stamp=element("div");ids.age=element("div");
  mock.private.sync={state:"ok",online:true,observed_at:"2020-01-01T00:00:00Z",until:"2099-01-01T00:00:00Z",
    repos:{Alpha:{pulls:{7:{state:"CLOSED",head:"abcde"}}}},refs:{demo:[["Alpha",7]]}};
  panel.decision({append(){}},{id:"demo",version:"1",status:"pending"});
  const clock=nodes.find(n=>n.className==="pull-clock");
  const manual=nodes.find(n=>n.type==="checkbox");manual.checked=true;
  const next=JSON.parse(JSON.stringify(mock));
  next.private.sync.observed_at="2020-01-02T00:00:00Z";
  window.deliver(next);
  assert.ok(clock.textContent.includes("2020-01-02"));
  assert.ok(ids.stamp.children.at(-1).textContent.includes("2020-01-02"));
  assert.equal(nodes.filter(n=>n.type==="checkbox").length,1);
  assert.equal(manual.checked,true);
});
test("GitHub checks cannot renew expired rulings and offline observations disable live dispatch",()=>{
  for(const [stale,online,timeout] of [[false,true,false],[true,true,false],[false,false,false],[false,true,true]]){
    const {panel,calls,nodes,button,mock}=privateDesk({stale});
    mock.private.sync={online,observed_at:"2020-01-01T00:00:00Z",until:(timeout?"2021":"2099")+"-01-01T00:00:00Z",
      repos:{Alpha:{pulls:{7:{state:"CLOSED",head:"abcde"},8:{state:"MERGED",head:"fffff"}}}},
      refs:{demo:[["Alpha",7],["Alpha",8]]}};
    panel.decision({append(){}},{id:"demo",version:"1",status:"pending"});
    assert.equal(button("立即派送並接收回覆").disabled,stale||!online||timeout);
    assert.ok(nodes.some(n=>n.textContent.startsWith("已關閉未合併")));
    assert.ok(nodes.some(n=>n.textContent.startsWith("已合併")));
    assert.deepEqual(calls,[{op:"read"}]);
  }
});
test("repo filter counts a targeted shared decision once and distinguishes absent reports",()=>{
  const {panel,nodes,mock}=privateDesk();
  mock.private.handoffs={repos:["Alpha","Beta","Gamma"]};
  mock.snapshot.decisions=[{repo:"Alpha",target_repos:["owner/Alpha","owner/Beta"],status:"pending"},
    {repo:"Alpha",status:"decided"},{repo:null,status:"pending"}];
  panel.decisionFilters({append(){}});
  const select=nodes.find(n=>n["aria-label"]==="依 Repo 篩選裁定");
  const labels=select.children.map(n=>n.textContent);
  assert.ok(labels.includes("Alpha · 待裁定 1"));
  assert.ok(labels.includes("Beta · 待裁定 1"));
  assert.ok(labels.includes("Gamma · 待裁定 0"));
  assert.ok(labels.includes("跨專案 · 待裁定 1"));
});
test("SK preflight, isolated trial and history use distinct native messages",()=>{
  const {panel,calls,button}=privateDesk();
  panel.settings();
  assert.deepEqual(calls,[{op:"read"}]);
  assert.equal(button("試送四題並自動收回").disabled,true);
  const start=button("試送 Dot 一題並自動收回");
  assert.equal(start.disabled,false);
  button("檢查 SK 連線（不送題）").onclick();
  button("查看上次 Dot 試送").onclick();
  start.onclick();
  assert.equal(start.disabled,true);
  const target={provider:"dot",thread:"test-thread:test-message:test-proof"};
  assert.deepEqual(calls.slice(1),[{op:"discover",...target},{op:"start_trial",...target,previous:true},
    {op:"start_trial",...target}]);
});
test("explicit continuation pins the unsent request and is separate from starting a new question",()=>{
  const id="f".repeat(32);
  const {panel,calls,button}=privateDesk({resume_id:id});
  panel.settings();
  const resume=button("續送原題 "+id.slice(0,10));
  assert.equal(resume.disabled,false);
  resume.onclick();
  assert.equal(button("另開新試題").disabled,true);
  assert.deepEqual(calls[1],{op:"start_trial",provider:"dot",thread:"test-thread:test-message:test-proof",resume:id});
});
test("Dot uses only the fixed manager, respects manual mode and disables stale or overlapping dispatch",()=>{
  for(const state of [{},{stale:true},{pending:true}]){
    const {panel,calls,nodes,button}=privateDesk(state);
    panel.decision({append(){}},{id:"demo",version:"1",status:"pending"});
    const method=nodes.find(n=>n["aria-label"]==="入口");
    assert.equal(method.value,"manager");assert.equal(method.disabled,true);
    const who=nodes.find(n=>n["aria-label"]==="指定一方");
    assert.equal(who.value,"dot");
    assert.equal(who.children.some(n=>n.value==="muse"),true);
    assert.equal(button("排入總管收件匣").hidden,true);
    const send=button("立即派送並接收回覆");
    assert.equal(send.disabled,!!(state.stale||state.pending));
    if(!send.disabled){
      const manual=nodes.find(n=>n.type==="checkbox");
      manual.checked=true;manual.onchange();send.onclick();
      assert.deepEqual(calls[1],{op:"dispatch",provider:"dot",thread:"test-thread:test-message:test-proof",
        channel:"manager",manual:true,decision:"demo",version:"1"});
    }
    if(state.pending){panel.settings();assert.equal(button("試送 Dot 一題並自動收回").disabled,true)}
  }
});
test("Muse uses the native main chat only and separates checks, history and dispatch",()=>{
  for(const state of [{},{stale:true},{pending:true}]){
    const {panel,calls,nodes,button}=privateDesk({...state,muse:true});
    panel.settings();
    const start=button("試送 Muse 一題並自動收回");
    assert.equal(start.disabled,!!state.pending);
    button("檢查 Muse 連線（不送題）").onclick();
    button("查看上次 Muse 試送").onclick();
    const target={provider:"muse",thread:"main:name:proof"};
    assert.deepEqual(calls.slice(1),[{op:"discover",...target},{op:"start_trial",...target,previous:true}]);
    if(!start.disabled){
      start.onclick();assert.equal(start.disabled,true);
      assert.deepEqual(calls.at(-1),{op:"start_trial",...target});
    }
    panel.decision({append(){}},{id:"demo",version:"1",status:"pending"});
    assert.equal(nodes.find(n=>n["aria-label"]==="指定一方").value,"muse");
    assert.equal(nodes.find(n=>n["aria-label"]==="入口").disabled,true);
    assert.equal(button("排入總管收件匣").hidden,true);
    const send=button("立即派送並接收回覆");
    assert.equal(send.disabled,!!(state.stale||state.pending));
    if(!send.disabled){
      send.onclick();
      assert.deepEqual(calls.at(-1),{op:"dispatch",...target,channel:"manager",manual:false,decision:"demo",version:"1"});
    }
  }
});
test("Muse reports a verified answer separately from a verified send",()=>{
  for(const native_result of ["submitted","unknown","check-draft"]){
    const trialJob={provider:"muse",subject:{id:"fixture"},delivery:"returned",reply_source:"muse_ax",
      native_result,reply_sha256:"f".repeat(64)};
    const {panel,nodes,calls}=privateDesk({muse:true,trialJob});
    panel.decision({append(){}},{id:"fixture"});
    const warning=nodes.some(n=>n.className==="note"&&n.children.some(v=>String(v).includes("未確認由看板完成送出")));
    assert.equal(warning,native_result!=="submitted");
    assert.ok(nodes.some(n=>String(n.textContent).includes("主聊天室已核對本題回覆")));
    assert.deepEqual(calls,[{op:"read"}]);
  }
});

test("private scoped checks enable only a freshly observed question, never the entire old ledger",()=>{
  for(const [state,online,late] of [["ready",true,false],["ready",false,false],["ready",true,true],
      ["missing",true,false],["ended",true,false]]){
    const {panel,mock,calls,button}=privateDesk({stale:true});
    const row={id:"demo",status:"pending",version:"v1"};
    mock.private.sync={online,observed_at:"2020-01-01T00:00:00Z",until:"2099-01-01T00:00:00Z",repos:{}};
    mock.private.rulings={completed_at:"2020-01-01T00:00:00Z",stale_at:(late?"2021":"2099")+"-01-01T00:00:00Z",
      items:{demo:{state,scope:"s1",note:"aggregate only"}}};
    panel.decision({append(){}},row);
    const send=button("立即派送並接收回覆");
    if(state==="ready"){
      assert.equal(send.disabled,!online||late);
      if(!send.disabled){
        send.onclick();
        assert.equal(calls[1].review_scope,"s1");
        assert.equal(calls[1].version,"v1");
      }
    }else assert.equal(send,undefined);
    assert.equal(panel.category(row),state==="ended"?"ended":"pending");
    assert.equal(row.status,"pending");
  }
});
test("a returned local review appears in its own category and is not sent again",()=>{
  const {mock,panel,calls,button}=privateDesk({stale:true});
  const row={id:"demo",status:"pending",version:"v1",options:[{id:"x",label:"sample"}]};
  mock.snapshot.local_reviews=[{decision:"demo",phase:"automatic",version:"v1"}];
  mock.private.rulings={items:{demo:{state:"missing",note:"offline"}}};
  mock.private.jobs=[{subject:row,provider:"claude2",phase:"automatic",answer:{choice:"x",reason:"ok"},
    answered:"2026-12-18T09:00:00Z",id:"example",channel:"manager"}];
  panel.decision({append(){}},row);
  assert.equal(panel.category(row),"reviewed");
  assert.equal(button("立即派送並接收回覆"),undefined);
  assert.deepEqual(calls,[{op:"read"}]);
});

test('explicit source refresh reports success and a safe filename on failure',()=>{
  const {window,ids,mock}=privateDesk();
  window.DeskPrivate.read();
  window.deliver(mock);
  assert.match(ids.message.textContent,/已重新讀取/);
  window.DeskPrivate.read();
  window.deliver({error:'invalid /private/path/task-reports.jsonl'});
  assert.match(ids.message.textContent,/task-reports\.jsonl/);
  assert.doesNotMatch(ids.message.textContent,/private\/path/);
  window.DeskPrivate.read();
  const next=JSON.parse(JSON.stringify(mock)); next.private.handoffs={warnings:['本機任務回報檔無法核對，未採用。']};
  window.deliver(next); assert.match(ids.message.textContent,/task-reports\.jsonl/);
});
