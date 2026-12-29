// Inserted only by the local Mac host. Shared snapshots have no bridge.
const send = (op, params={}) => window.webkit.messageHandlers.desk.postMessage({op,...params});
let explicitReadPending=false;
window.DeskPrivate = Object.freeze({read:()=>{explicitReadPending=true;$("message").textContent="正在重新讀取本機來源。";send("read")}});
const sourceFileNames=["task-reports.jsonl","dashboard.json","progress-evidence.json","task-links.json"];
function readFeedback(next){
  const warnings=next.private?.handoffs?.warnings||[];
  const text=[next.error||"",...warnings].join(" ");
  const files=sourceFileNames.filter(name=>text.includes(name));
  if(text.includes("本機任務回報檔無法核對")&&!files.includes("task-reports.jsonl"))files.push("task-reports.jsonl");
  const failed=Boolean(next.error||warnings.length);
  return failed?"重新讀取本機來源失敗或部分來源異常"+(files.length?"："+files.join("、"):"。"):
    "已重新讀取本機來源。";
}
const providers=["claude1","claude2","codex","gemini"];
const reviewers=[...providers,"dot","muse"];
const managerNames={...names,claude1:"Claude1",claude2:"Claude2",claude:"Claude（舊版）",gemini:"Gemini／Antigravity",dot:"Dot · SK"};
const routeLabel=(p,id)=>suffix(p==="dot"?id.split(":")[0]:id);
let candidates=null;
let codexObservedAtOpen=false;
const groupLabel=g=>g.slice(0,8).toUpperCase();
const suffix=id=>"…"+id.slice(-5);
function identifiers(thread,info){
  const el=more("查看完整識別碼",small("固定對話 ID"),node("code",thread));
  if(info?.cli)el.append(small("Claude Code 接續 ID"),node("code",info.cli));
  return el;
}
titles.settings="總管設定";
const select=(items, label)=>{
  const el=node("select");el.setAttribute("aria-label",label);
  for(const [k,v] of items){const o=node("option",v);o.value=k;el.append(o)}
  return el;
};
const action=(label,op,build,cls="main")=>button(label,()=>{
  $("message").textContent="";
  const v=build();if(v)send(op,v);
},cls);
const partNames={question:"問題",options:"選項",scope:"範圍與依賴",evidence:"證據"};
const draft={};
const dispatchErrors={
  "dot-access":"Chrome 顯示目前方案無法使用 Dot，沒有傳送。請確認已開啟可使用 SK 的工作區。",
  inbox:"無法建立這題的私人收件目錄，未送出。",
  "invalid-reply":"回覆與請求、版本或格式不符，未採用。",
  permission:"請在系統設定的輔助使用中允許「任務與裁定」。",
  target:"未核對到可用的固定總管視窗。請確認原對話已開啟且閒置。",
  "busy-window":"正在輸入或視窗焦點改變，已暫停派送。",
  draft:"該總管已有草稿，沒有更動或傳送。",input:"輸入未確認，請核對原對話。",
  "check-draft":"送出前比對失敗，已停止。原輸入欄可能有未送出的題目。",
  "not-open":"請開啟指定平台的總管對話。",anchor:"沒有先前的總管回覆可核對，已停止。",
  account:"目前 CLI 登入的 Claude 群組與指定對話不同。請使用該總管所在的桌面帳號。",
  busy:"這個對話正由另一個程式使用。請到原對話處理。",
  "desktop-only":"CLI 找不到這個桌面對話。請使用原本的 Antigravity 總管。",
  "not-installed":"找不到平台命令列工具。",login:"平台尚未登入。",stale:"快照已過期。",
  "unknown-thread":"無法核對固定對話，請檢查總管設定。",identity:"對話識別碼不符。",
  timeout:"等候回覆逾時。",format:"回覆格式不符。",limit:"平台額度不足。",interrupted:"連線中斷。"
};
function delivery(box,job){
  if(job.delivery==="returned"){
    if(job.reply_source==="muse_ax"){
      if(job.native_result!=="submitted"){
        box.append(div("note","已從 Muse 自動收回這題。未確認由看板完成送出。"));
      }
      box.append(small("Muse 主聊天室已核對本題回覆　SHA-256 "+job.reply_sha256.slice(0,12)+"…"));
      return;
    }
    if(job.reply_source==="dot_file"){
      box.append(small("Dot · SK 收件檔已核對　SHA-256 "+job.reply_sha256.slice(0,12)+"…"));
      return;
    }
    box.append(small(job.reply_source==="local"?"已從指定對話核對回覆":"已收到平台回傳並核對對話"));
    return;
  }
  const error=dispatchErrors[job.delivery_error]||"";
  if(job.delivery==="uncertain"){
    box.append(div("note",error+"請先核對原對話。看板會繼續查找相符回覆，不會重送。"));
    return;
  }
  if(job.delivery==="reserved"){
    if(job.provider==="muse"&&job.native_result==="submitted"){
      box.append(small("已送往 Muse。請保留主聊天室，看板會自動核對回覆。"));return;
    }
    if(job.provider==="dot"&&job.native_result==="submitted"){
      box.append(small("已送往 SK，等待本題的回覆檔。離開試送頁後仍會自動收件。"));return;
    }
    box.append(small(job.native_result==="submitted"?"Swift AX 已按下送出，等待對話中的相符回覆。":
      "已交給桌面工具。尚未收到可核對的答案，請勿重送。"));
    return;
  }
  if(job.delivery!=="blocked")return;
  box.append(small(error||"平台尚未連接，未自動送出。"));
  if(["account","desktop-only","busy"].includes(job.delivery_error))
    box.append(small("連線中的 Codex 可接手傳送本題。看板不會自行啟動 Codex 或切換帳號。"));
  if(!job.prompt||!fresh())return;
  const field=node("textarea");field.readOnly=true;field.rows=5;field.value=job.prompt;
  field.setAttribute("aria-label","固定總管提問");
  const target=managerNames[job.provider]+" "+suffix(packet.private.routes[job.provider]);
  const fallback=more("改用原總管對話　"+target,
    small("確認對話未收到本題後，將下方全文貼到該對話一次。看板會自動比對本機紀錄中的回覆。"),
    field,button("複製指定總管提問",()=>{
      field.focus();field.select();$("message").textContent=document.execCommand("copy")?
        "已複製，請貼到 "+target+"。":"已選取，請按 ⌘C。";
    }));
  fallback.id="fallback";box.append(fallback);
}
function museSettings(){
  const current=packet.private.routes.muse, last=packet.private.muse_trial;
  const card=div("box pad stack",div("spread",node("h2","Muse · 主聊天室"),
    pill(current?"已配對 "+suffix(current):"尚未配對",current?"good":"warn")),
    small("請讓 Muse App 保持在已連結的主聊天室，留空輸入欄。送題會短暫切換焦點並暫存剪貼簿。"),
    small("只在對話收發文字。看板開啟時會自動核對回覆。隔離試題只更新測試看板。"));
  const params={provider:"muse",thread:current};
  const start=button("試送 Muse 一題並自動收回",()=>{
    start.disabled=true;$("message").textContent="正在核對 Muse 並準備隔離試題…";
    send("start_trial",params);
  },"main");
  const check=action("檢查 Muse 連線（不送題）","discover",()=>params,"");
  check.disabled=!packet.axTrusted||!current;
  start.disabled=check.disabled||!!last?.pending;
  const actions=div("row",check,start);
  if(last?.error)card.append(div("note","試送紀錄無法核對，已暫停新派送。"));
  else if(last){
    card.append(small("最近一次試送　"+(last.delivery==="blocked"?"未送出":phases[last.phase]||last.phase)));
    actions.append(button("查看上次 Muse 試送",()=>send("start_trial",{...params,previous:true})));
  }
  const name=node("input"), quote=node("input");
  for(const [e,label] of [[name,"Muse 助理名稱"],[quote,"主聊天室內一則完整的單行助理回覆"]]){
    e.setAttribute("aria-label",label);e.placeholder=label;e.autocomplete="off";
  }
  const save=action("核對並儲存 Muse 配對","pair",()=>({provider:"muse",name:name.value.trim(),
    quote:quote.value.trim(),previous:current||null}));
  save.disabled=!packet.axTrusted||!!last?.pending;
  const settings=more("設定 Muse 主聊天室",small("以已連結的助理名稱和可見的舊回覆識別對話。只儲存兩者的指紋。若舊訊息不再顯示，請重新配對。"),
    name,quote,save);
  if(current&&!last?.pending)settings.append(action("解除 Muse 配對","unpair",()=>({provider:"muse",previous:current}),""));
  card.append(actions,settings);
  return card;
}
let decisionRepo="",showEnded=false;
const decisionIn=(r,name)=>!name||r.repo===name||
  (name==="跨專案"&&!r.repo)||(r.target_repos||[]).some(v=>v.split("/").at(-1)===name);
const syncReady=()=>{
  const s=packet?.private?.sync, at=Date.now();
  return !s||(s.online===true&&Date.parse(s.completed_at||s.observed_at)<=at&&at<Date.parse(s.until));
};
const pullClock=s=>"GitHub "+(syncReady()?"查證":"最後已知")+" · "+date(s.observed_at);
const localCheck=id=>packet?.private?.rulings?.items[id];
const reviewCurrent=()=>{
  const v=packet.private.rulings, now=Date.now();
  return syncReady()&&Date.parse(v.completed_at)<=now&&now<Date.parse(v.stale_at);
};
const reviewReady=id=>reviewCurrent()&&localCheck(id)?.state==="ready";
function reviewCategory(row){
  if(!packet?.private?.rulings||row.status!=="pending")return row.status;
  if(localCheck(row.id)?.state==="ended")return "ended";
  if(["automatic","owner"].includes(getReview(row.id)?.phase))return "reviewed";
  return row.status;
}
function reviewStamp(){
  const v=packet.private.rulings, live=reviewCurrent();
  if(!reviewReady(selected))panel.expiry();
  $("stamp").textContent="本機裁定快照　"+date(v.updated_at)+"　·　有效至 "+date(v.stale_at)+"　·　台北時間";
  $("age").replaceChildren(pill(live?"本機已核對 · 逐題判定":"最後已知 · 暫停派送",live?"good":"warn"));
  syncStamp();
}
function syncStamp(){
  const s=packet?.private?.sync;
  if(!s)return;
  const info={reading:"正在核對",waiting:"等待首次核對",invalid:"版本或設定不符",offline:"讀取失敗",late:"核對逾時"};
  const ready=syncReady();
  const when=s.observed_at?date(s.observed_at)+" · "+Object.keys(s.repos).length+" 個 Repo":"";
  const label=ready?(s.state==="reading"?"更新中":"已核對"):(info[s.state]||"最後已知");
  $("stamp").append(small("GitHub "+label+"　"+when+(s.source?" · main "+s.source.slice(0,9):"")));
  if(s.observed_at)for(const n of document.querySelectorAll(".pull-clock"))n.textContent=pullClock(s);
  if(!ready&&tab==="tasks"&&scope==="repos")$("age").replaceChildren(pill("GitHub 最後已知","warn"));
}
function decisionFilters(bar){
  const names=new Set([...(packet.private.handoffs?.repos||[]),...Object.keys(packet.private.sync?.repos||{})]);
  for(const row of data.decisions){
    names.add(row.repo||"跨專案");
    for(const target of row.target_repos||[])names.add(target.split("/").at(-1));
  }
  if(!names.has(decisionRepo))decisionRepo="";
  const items=[...names].sort().map(name=>[name,name+" · 待裁定 "+
    data.decisions.filter(r=>reviewCategory(r)==="pending"&&decisionIn(r,name)).length]);
  const picker=select([["","所有 Repo"],...items],"依 Repo 篩選裁定");
  picker.value=decisionRepo;picker.style.maxWidth="100%";
  picker.onchange=()=>{decisionRepo=picker.value;query="";selected=null;draw()};
  bar.append(picker);
  if(packet.private.rulings){
    for(const [key,label] of [["ended","原題失效"],["reviewed","本機已裁定"]]){
      const n=data.decisions.filter(r=>reviewCategory(r)===key&&decisionIn(r,decisionRepo)).length;
      const b=button(label+" "+n,()=>{filter=key;selected=null;query="";draw()},filter===key?"main":"");
      bar.append(b);
    }
  }
}
function livePulls(box,refs){
  const s=packet?.private?.sync;
  if(!s?.observed_at||!refs?.length)return;
  const states={MERGED:"已合併",OPEN:"開啟",CLOSED:"已關閉未合併"};
  const block=div("subbox stack",node("small",pullClock(s),"pull-clock"));
  let ended=false;
  for(const [name,n] of refs){
    const p=s.repos[name]?.pulls[n];
    if(p&&p.state!=="OPEN")ended=true;
    block.append(div("spread",node("strong",name+" #"+n),
      small(p?states[p.state]+(p.draft?" · 草稿":"")+" · "+p.head.slice(0,10):"無法核對")));
  }
  if(ended&&tab==="decisions")block.append(small("有 PR 已結束，請重新核對原題。底冊裁定保持原狀。"));
  box.append(block);
}
function syncSources(){
  const s=packet.private.sync;
  if(!s)return;
  const block=div("box pad stack",node("h2","GitHub 與本機交接"),
    small("正式看板開啟期間定時唯讀查詢。PR 狀態和裁定、執行、驗收分開顯示。"));
  if(!s.source){
    block.append(div("note","目前未取得可核對的遠端版本。顯示本機底冊，請檢查連線與既有 gh 登入狀態。"));
    $("extra").append(block);return;
  }
  block.append(node("p","每 "+s.interval+" 秒核對 · 最近成功 "+date(s.completed_at)),
    node("code","main "+s.source),small("裁定陣列 SHA-256 "+s.decisions_sha),
    small("底冊原始期限 "+date(data.stale_at)+"。重新核對 GitHub 不延長裁定與任務回報的時效。"));
  if(s.overlay)block.append(div("note","偵測到舊版同步欄位。已比對原始指紋，僅由 decisions[] 計數。"));
  const local=packet.private.rulings;
  if(local){
    const rows=data.decisions.filter(d=>d.status==="pending");
    const list=rows.filter(d=>reviewCategory(d)==="pending");
    const missing=list.filter(d=>localCheck(d.id)?.state==="missing");
    block.append(node("strong","本機正式審核 · "+(reviewCurrent()?"有效":"最後已知")),
      small("上游原有 "+rows.length+" 題待裁定 · 本機待裁定 "+list.length+" 題 · 其中缺件 "+missing.length+" 題"),
      small("這份快照只用於收發審核，不授權執行、合併或寫入。"),
      node("code","本機快照 "+local.sha256));
    for(const d of list.filter(d=>reviewReady(d.id)))
      block.append(button("可送審　"+d.question,()=>navigate("decisions",d.id)));
  }
  const ended=data.decisions.filter(d=>d.status==="pending"&&s.refs?.[d.id]?.some(([repo,n])=>{
    const p=s.repos[repo]?.pulls[n];return p&&p.state!=="OPEN";
  }));
  if(ended.length){
    const related=more("待裁定中有 "+ended.length+" 題涉及已結束的 PR",
      ...ended.map(r=>button(r.question,()=>navigate("decisions",r.id))));
    related.open=showEnded;
    related.ontoggle=()=>{if(related.isConnected)showEnded=related.open};
    block.append(related);
  }
  if(!syncReady())block.append(div("note","無法確認最新狀態。下列為最後一次成功核對的紀錄。"));
  for(const w of s.warnings)block.append(small(w));
  const feed=packet.private.handoffs;
  for(const [name,r] of Object.entries(s.repos)){
    const jobs=feed?.rows.filter(t=>t.repo===name||t.members?.includes(name)).length;
    const pending=data.decisions.filter(t=>reviewCategory(t)==="pending"&&decisionIn(t,name)).length;
    const actions=div("row",button("待裁定 "+pending,()=>{decisionRepo=name;navigate("decisions")}));
    if(feed)actions.append(button("任務 "+jobs,()=>{panel.openRepo(name)}));
    block.append(div("spread",div("",node("strong",name),
      small(r.branch+" "+r.sha.slice(0,10)+" · 開啟 PR "+r.open)),actions));
  }
  block.append(small("跨 Repo 項目在各成員清單中可查到，總表只計一次。"));
  $("extra").append(block);
}
panel={
  syncReady,syncStamp,decisionFilters,reviewReady,reviewCurrent,reviewStamp,category:reviewCategory,
  codexRefresh(){send("codex_observe")},
  rank:r=>localCheck(r.id)?.state==="ready"?0:1,
  label(r){
    if(!packet.private.rulings||r.status!=="pending")return;
    if(reviewCategory(r)==="ended")return "原題失效";
    if(reviewCategory(r)==="reviewed")return "本機已裁定";
    if(getReview(r.id))return "本機審核";
    if(reviewCategory(r)==="reviewed")return "本機已裁定";
    return reviewReady(r.id)?"可送審":reviewCurrent()?"待補證據":"最後已知";
  },
  includeDecision:r=>decisionIn(r,decisionRepo),
  resetProject(){decisionRepo=""},
  header(){
    $("mode").textContent=packet.preview?"隔離預覽 · 唯讀":packet.private.trial_viewer?"隔離測試 · 自動更新":"本機操作區";
    if(packet.private.trial_viewer){
      $("tabs").replaceChildren();
      if(packet.canReturn)$("tabs").append(button("返回正式看板",()=>send("return_home")));
    }
    if(tab==="tasks"&&!packet.private.trial_viewer&&data.task_feed?.rows){
      $("tabs").append(button("關聯預覽",()=>panel.openLinkPreview()));
    }
    const pending=packet.private.outbox||[];
    if(pending.length){
      const field=node("textarea");field.readOnly=true;field.value=JSON.stringify(pending);
      field.setAttribute("aria-label","指定對話送審內容");
      const info=more("桌面待送內容（僅本機）",field);
      info.id="desktop-pending";
      $("counts").append(info);
    }
  },
  expiry(){
    if($("dispatch"))$("dispatch").disabled=true;
    if($("agree"))$("agree").disabled=true;
    if($("fallback"))$("fallback").hidden=true;
  },
  settings(){
    const {routes,profiles={}}=packet.private;
    if(typeof packet.axTrusted==="boolean"){
      const ready=providers.every(k=>routes[k]);
      const test=button("試送四題並自動收回",()=>{
        test.disabled=true;$("message").textContent="正在準備四筆隔離試題…";send("start_trial");
      },"main");
      test.disabled=!ready||!packet.axTrusted;
      const block=div("box pad stack",div("spread",node("h2","Swift AX 自動派送"),
        pill(packet.axTrusted?"輔助使用已允許":"尚未允許輔助使用",packet.axTrusted?"good":"warn")),
        small("Claude1、Codex 和 Antigravity 透過桌面操作，Claude2 使用 CLI。請保持登入，開啟原總管對話並保留空白輸入欄。"),
        small("試送會短暫切換視窗，請暫停打字。Antigravity 使用暫存剪貼簿。每位總管各一題，可能使用平台額度。"),
        small("試題只更新隔離看板。前次試送若有明確未送出的題目，再按一次可續送。送達不明的題目不重送。"),test);
      if(!packet.axTrusted)block.append(button("檢查輔助使用權限",()=>send("accessibility")));
      $("extra").append(block);
      const current=routes.dot, last=packet.private.dot_trial;
      const card=div("box pad stack",div("spread",node("h2","Dot · SK 固定對話"),
        pill(current?"已配對 "+routeLabel("dot",current):"尚未配對",current?"good":"warn")),
        small("使用已登入 ChatGPT 的 Chrome，會短暫切換焦點並暫存剪貼簿。請留空 SK 輸入欄並暫停打字。"),
        small("只送一題給 SK。Dot 需能連到這台 Mac 寫入專屬回覆檔。試送只更新隔離看板。"));
      const start=button("試送 Dot 一題並自動收回",()=>{
        start.disabled=true;$("message").textContent="正在核對 SK 並準備獨立試題…";
        send("start_trial",{provider:"dot",thread:current});
      },"main");
      start.disabled=!packet.axTrusted||!current||!!last?.pending;
      const check=button("檢查 SK 連線（不送題）",()=>{
        $("message").textContent="正在核對 Chrome、SK 固定連結與識別句…";
        send("discover",{provider:"dot",thread:current});
      });
      check.disabled=!packet.axTrusted||!current;
      const actions=div("row",check,start);
      if(last?.error)card.append(div("note","試送紀錄無法核對，已暫停新派送。"));
      else if(last){
        card.append(small("最近一次試送　"+(last.delivery==="blocked"?"未送出":phases[last.phase]||last.phase)));
        if(last.resume_id){
          const resume=button("續送原題 "+last.resume_id.slice(0,10),()=>{
            start.disabled=resume.disabled=true;
            $("message").textContent="正在核對原題、收件目錄及 SK 對話…";
            send("start_trial",{provider:"dot",thread:current,resume:last.resume_id});
          },"main");
          resume.disabled=!packet.axTrusted||!current;
          start.textContent="另開新試題";
          card.append(small("續送保留原請求編號、題目版本與未送出紀錄。只為這題重新計時一小時。"));
          actions.append(resume);
        }
        actions.append(button("查看上次 Dot 試送",()=>send("start_trial",{provider:"dot",thread:current,previous:true})));
      }
      const link=node("input"), quote=node("input");
      for(const [e,label] of [[link,"SK 固定訊息連結"],[quote,"該訊息完整識別句（包含 SK）"]]){
        e.setAttribute("aria-label",label);e.placeholder=label;e.autocomplete="off";
      }
      const settings=more("設定 SK 固定對話",small("貼上已確認的 chatgpt.com/dots 訊息連結與原文。原文只保留 SHA-256 指紋。"),
        link,quote,action("儲存 SK 配對","pair",()=>({provider:"dot",link:link.value.trim(),quote:quote.value.trim(),previous:current||null})));
      if(current)settings.append(action("解除 SK 配對","unpair",()=>({provider:"dot",previous:current}),""));
      card.append(actions,settings);
      $("extra").append(card,museSettings());
    }
    const scan=button(candidates?"重新搜尋本機總管":"搜尋本機總管",()=>{
      $("message").textContent="正在核對本機對話索引…";send("discover");
    },"main");
    $("extra").append(div("box pad stack",div("spread",node("h2","固定總管 · 所有 Repo 共用"),scan),
      small("只列出名稱為「總管」的本機對話。群組短碼用來區分 Claude 資料夾，無法證明登入帳號。"),
      small("儲存前請核對平台、群組及對話尾碼。設定不會登入帳號、建立對話或傳送訊息。")));
    if(routes.claude)$("extra").append(div("box pad stack",node("h3","Claude 舊版配對　"+suffix(routes.claude)),
      small("請先完成或撤回舊請求，解除舊配對後再設定 Claude1 和 Claude2。"),
      action("解除舊版配對","unpair",()=>({provider:"claude",previous:routes.claude}),"")));
    for(const p of providers){
      const claude=p.startsWith("claude"),name=managerNames[p],current=routes[p],info=profiles[p];
      const rows=candidates?.[claude?"claude":p]||[];
      const other=profiles[p==="claude1"?"claude2":"claude1"];
      const card=div("box pad stack",div("spread",node("h3",name),pill(current?"已綁定本機收件匣":"未連接",current?"good":"")));
      if(current){
        card.append(node("strong",(info?"群組 "+groupLabel(info.group)+"　":"")+"目前對話 "+suffix(current)),
          identifiers(current,info));
        if(candidates&&!rows.some(r=>r.thread===current&&(!claude||(r.group===info?.group&&r.cli===info?.cli))))
          card.append(small("這次未核對到現有配對，已保留設定，請重新確認。"));
      }
      const input=node("input");input.type="text";input.maxLength=180;input.autocomplete="off";
      input.placeholder="或輸入固定對話 ID";input.setAttribute("aria-label",names[p]+" 固定對話");
      const pick=select([["","請選擇總管對話"],...rows.map(r=>[r.thread,
        (r.group?"群組 "+groupLabel(r.group)+" · ":"")+suffix(r.thread)+" · "+date(r.updated)])],name+" 對話候選");
      if(claude)rows.forEach((r,i)=>{if(other?.group===r.group)pick.options[i+1].disabled=true});
      const detail=div("");
      const save=action(current?"驗證並更新":"驗證並儲存","pair",()=>{
        const active=rows.find(r=>r.thread===pick.value);
        const out={provider:p,previous:current||null,thread:pick.value||input.value.trim()};
        if(claude&&active)out.expected={group:active.group,cli:active.cli};
        return out;
      });
      const update=()=>{
        const active=rows.find(r=>r.thread===pick.value);
        detail.replaceChildren();
        if(active)detail.append(identifiers(active.thread,active));
        const target=pick.value||input.value.trim();
        save.disabled=!target||(current===target&&(!claude||active?.cli===info?.cli))||
          (claude&&(!active||!!routes.claude||active.group===other?.group));
      };
      pick.onchange=()=>{input.value="";update()};input.oninput=()=>{pick.value="";update()};update();
      if(rows.length)card.append(pick,detail);
      else card.append(small(candidates?"索引未找到可核對的總管。":"搜尋後可依尾碼與台北更新時間選擇對話。"));
      if(!claude)card.append(input);
      const actions=div("row",save);
      if(current)actions.append(action("解除配對","unpair",()=>({provider:p,previous:current}),""));
      card.append(actions);
      $("extra").append(card);
    }
    $("extra").append(small("綁定只指定對話，實際派送時另核對平台連線。重新搜尋不會更動現有配對。"));
  },
  sources(){
    syncSources();
    $("extra").append(div("box pad stack",node("h2","本機共用副本"),
      node("p","本機收件或裁定後會更新共用副本。核對內容後，將同一份 snapshot.json 及 sync.txt 的說明分別交給 Dot 和 Muse。"),
      button("顯示共用檔案",()=>send("show")),small("只開啟 Finder，不會上傳或分享。")));
  },
  openLinkPreview(){
    if(!taskSelection){
      $("message").textContent="請先在任務清單選取一筆任務，再開啟關聯預覽。";
      return;
    }
    const [repo,code]=taskSelection.split("\u001f");
    const host=div("subbox stack");
    this.link(host,{repo,code,task_id:code});
    $("extra").append(more("任務與裁定關聯預覽",
      small("只建立本機記憶體預覽，不寫關聯、不提交裁定。"),host));
  },
  link(box,r){
    const host=div("subbox stack");
    if(!window.DashPrivateDecisionLinkPicker||!data.task_feed?.rows){
      host.append(small("本機預覽尚無可核對的完整任務與裁定索引。"));
    }else{
      window.DashPrivateDecisionLinkPicker.mount({container:host,tasks:data.task_feed.rows,decisions:data.decisions,
        currentTask:r,associations:data.task_decisions||[],onPreview:view=>{window.dashDecisionLinkPreview=view}});
    }
    box.append(more("任務與裁定關聯預覽",small("只建立本機記憶體預覽，不寫關聯、不提交裁定。"),host));
  },
  decision(box,r){
    livePulls(box,packet.private.sync?.refs?.[r.id]);
    const check=localCheck(r.id);
    if(check&&r.status==="pending"){
      box.append(div("subbox stack",node("strong",panel.label(r)),small(check.note)));
      if(check.state==="ended")return;
    }
    const jobs=packet.private.jobs.filter(j=>j.subject.id===r.id);
    const job=jobs[jobs.length-1];
    if(packet.private.trial_viewer){
      if(["dot","muse"].includes(job?.provider))delivery(box,job);
      else if(job?.delivery_error&&job.delivery!=="returned")box.append(div("note",dispatchErrors[job.delivery_error]||"尚未核對到回覆"));
      if(job?.answer)box.append(more("查看回覆理由",node("p",job.answer.reason),small(date(job.answered))));
      return;
    }
    for(const old of jobs.filter(j=>["superseded","closed"].includes(j.phase))){
      box.append(more(phases[old.phase]+" · "+managerNames[old.provider]+" · "+old.subject.version.slice(0,10),
        small(old.subject.question),small(old.answer?old.answer.choice+" · "+old.answer.reason:"未回覆")));
    }
    if(r.status!=="pending")return;
    if(!job||["closed","superseded"].includes(job.phase)){
      if(packet.private.rulings&&check?.state!=="ready")return;
      const config=draft[r.id] ||= {provider:reviewers.find(p=>packet.private.routes[p])||"claude1",channel:"manager",manual:false};
      const who=select(reviewers.map(k=>[k,managerNames[k]]),"指定一方");
      const method=select([["manager","固定總管支線"],["mac","Mac 新對話"]],"入口");
      const manual=node("input");manual.type="checkbox";manual.checked=config.manual;
      who.value=config.provider;method.value=config.channel;
      const label=node("label");label.append(manual," 此題改為手動，需本人同意");
      const params=()=>({decision:r.id,version:r.version,...config,...(check?{review_scope:check.scope}:{})});
      const text=small(""), submit=action("","queue",params,"");
      const dispatch=action("立即派送並接收回覆","dispatch",()=>{
        dispatch.disabled=true;
        return {...params(),thread:packet.private.routes[who.value]};
      });
      dispatch.id="dispatch";
      const update=()=>{
        const dot=who.value==="dot", muse=who.value==="muse", nativeOnly=dot||muse;
        method.disabled=nativeOnly;submit.hidden=nativeOnly;
        if(nativeOnly)method.value="manager";
        Object.assign(config,{provider:who.value,channel:method.value,manual:manual.checked});
        const fixed=method.value==="manager", unpaired=fixed&&!packet.private.routes[who.value];
        submit.textContent=fixed?"排入總管收件匣":"產生新對話指令";submit.disabled=unpaired;
        const paused=nativeOnly&&(!packet.axTrusted||packet.private[who.value+"_trial"]?.pending);
        submit.disabled=unpaired||!!check&&!fresh(r.id);
        dispatch.hidden=!fixed;dispatch.disabled=unpaired||!fresh(r.id)||!!paused;
        text.textContent=unpaired?"尚未綁定 "+managerNames[who.value]+" 固定對話，可至總管設定。":
          paused?"請檢查輔助使用權限及 "+managerNames[who.value]+" 試送狀態。":
          fixed?"指定 "+managerNames[who.value]+" "+routeLabel(who.value,packet.private.routes[who.value])+"。"+
          (fresh(r.id)?(check?"僅送題目、選項和去識別核對摘要。":"立即派送會傳送本題、選項、限制、依賴與底冊證據。"):"快照已逾期，暫停立即派送。")+
          (muse?"請保留 Muse 主聊天室，回覆會自動更新本機裁定。":
           dot?"使用 Chrome 傳送，由 SK 寫回本機單題檔案。":"排入總管收件匣只供本機取件。"):"產生後由你在指定平台的新對話貼上。";
      };
      who.onchange=method.onchange=manual.onchange=update;update();
      const controls=div("subbox stack",node("h3","單一 Agent 審核"),div("row",who,method),label,text,div("row",dispatch,submit));
      if(job?.answer){
        const delta=Object.keys(partNames).filter(k=>job.subject.parts[k]!==r.parts[k]);
        if(delta.length)controls.prepend(small("只重審　"+delta.map(k=>partNames[k]).join("、")));
      }
      box.append(controls,small("預設自動採用有效回覆。逾期快照僅保存意見，等待新快照。"));
      return;
    }
    const controls=div("subbox stack",small(managerNames[job.provider]+" · "+(job.channel==="mac"?"Mac 新對話":"固定總管")+" · "+
      (job.manual?"手動":"自動")+" · "+job.id.slice(0,10)));
    const request=job.id;
    if(job.review_scope)controls.append(small(managerNames[job.provider]+" · 核對範圍 "+job.review_scope.slice(0,12)));
    if(job.auto_send)delivery(controls,job);
    if(job.answer)controls.append(node("strong","建議　"+option(r,job.answer.choice)),
      more("查看回覆理由",node("p",job.answer.reason),small(date(job.answered))));
    if(job.phase==="waiting"){
      const consent=action("本人同意此選項","agree",()=>({request}));
      consent.id="agree";consent.disabled=!fresh(r.id);controls.append(consent);
    }
    if(job.phase==="held")controls.append(small("現有快照已過期。相同實質內容重新核實後，才依選定模式裁定。"));
    if(job.phase==="prepared"){
      const text=node("textarea");text.readOnly=true;text.rows=5;text.value=job.prompt;
      text.setAttribute("aria-label","給 Agent 的指令");
      const choice=select([["","選擇帶回的建議"],...r.options.map(o=>[o.id,o.label]),["無法判定","無法判定"]],"建議選項");
      const reason=node("textarea");reason.placeholder="貼上簡短理由";reason.maxLength=360;
      reason.setAttribute("aria-label","簡短理由");
      controls.append(text,button("選取並複製指令",()=>{
        text.focus();text.select();$("message").textContent=document.execCommand("copy")?"已複製，請在指定平台的新對話貼上。":"已選取，請按 ⌘C 複製。";
      }),choice,reason,action("核對來源並帶回","paste",()=>{
        if(!choice.value||!reason.value.trim()){$("message").textContent="請選擇建議並填寫簡短理由。";return}
        return {request,choice:choice.value,reason:reason.value.trim()};
      }));
    }
    if(["prepared","queued","received"].includes(job.phase)){
      controls.append(more("撤回尚未回覆的請求",small("已取件者可能仍持有原問題，撤回後不再接受回傳。"),
        action("確認撤回","close",()=>({request}),"")));
    }
    box.append(controls);
  }
};
window.deliver=next=>{
  const readMessage=explicitReadPending?readFeedback(next):null;
  if(explicitReadPending)explicitReadPending=false;
  if(next.error){
    $("message").textContent=readMessage||next.error;
    if(tab==="decisions"&&packet)list();
    if(tab==="settings"&&packet)draw();
    return;
  }
  if(next.muse_check){
    $("message").textContent=next.muse_check==="verified"?"已核對 Muse 主聊天室、助理、識別句及空白輸入欄，未送題。":
      (dispatchErrors[next.muse_check]||"尚未核對到 Muse 主聊天室。")+"檢查連線未送題。";
    return;
  }
  if(next.sk_check){
    $("message").textContent=next.sk_check==="verified"?"已核對 SK 及空白輸入欄，未送題。":
      (dispatchErrors[next.sk_check]||"尚未核對到 SK 固定對話。")+"檢查連線未送題。";
    return;
  }
  if(next.candidates){
    candidates=next.candidates;
    $("message").textContent="已搜尋本機索引，設定尚未更動。";
    if(tab==="settings")draw();
    return;
  }
  if(next.saved){
    $("message").textContent=next.saved==="pair"?"已更新本機配對，未傳訊。":"已解除本機配對。";
    present(next);return;
  }
  if(readMessage)$("message").textContent=readMessage;
  if(packet&&packet.sha256===next.sha256&&packet.private.etag===next.private.etag&&
      packet.private.trial_viewer===next.private.trial_viewer&&packet.axTrusted===next.axTrusted){
    // An update to a local task file must not reset an open review or manager form.
    const prior=packet.private.sync, sync=next.private.sync;
    const changed=prior?.observed_at!==sync?.observed_at||prior?.state!==sync?.state;
    const tasksChanged=packet.private.handoff_sha!==next.private.handoff_sha;
    const queueChanged=packet.private.task_queue_sha!==next.private.task_queue_sha;
    if(!changed&&!tasksChanged&&!queueChanged)return;
    packet=next;
    if(panel.pages?.[tab]){
      if(queueChanged){const y=window.scrollY;draw();window.scrollTo(0,y)}
      return;
    }
    if(tab==="sources"){draw();return}
    if(changed)stamp();
    if(tasksChanged&&tab==="home"){draw();return}
    if(tasksChanged&&tab==="tasks"){
      if(scope==="repos"&&!next.private.handoffs)scope="reports";
      const input=document.activeElement,focus=input?.type==="search",at=input?.selectionStart;
      draw();
      if(focus){
        const field=$("filters").querySelector('input[type="search"]');
        if(field){field.focus();field.setSelectionRange(at,at)}
      }
    }
    return;
  }
  if(packet&&packet.private.trial_viewer!==next.private.trial_viewer){
    tab="decisions";selected=null;filter="pending";query="";
  }
  $("message").textContent=readMessage||"";
  present(next);
  if(!codexObservedAtOpen && data.codex_conversations){
    codexObservedAtOpen=true;
    send("codex_observe");
  }
};
send("read");
setInterval(()=>{if(!document.hidden)send("read")},7000);
