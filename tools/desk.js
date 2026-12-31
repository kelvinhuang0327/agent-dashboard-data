"use strict";
const $ = id => document.getElementById(id);
const node = (tag, text="", cls="") => {
  const el = document.createElement(tag);
  el.className=cls; el.textContent=text; return el;
};
const div = (cls,...items) => {const el=node("div","",cls); el.append(...items); return el};
const small = t => node("small",t);
const pill = (t,cls="") => node("span",t,"pill "+cls);
const button = (title,action,cls="") => {const el=node("button",title,cls);el.onclick=action;return el};
const more = (title,...items) => {const el=node("details");el.append(node("summary",title),...items);return el};
const date = t => new Date(t).toLocaleString("sv-SE",{timeZone:"Asia/Taipei"});
const names = {"copilot-daemon":"Copilot Daemon",claude:"Claude",codex:"Codex",gemini:"Gemini",dot:"Dot",muse:"Muse"};
const states = {pending:"待裁定",pending_acceptance:"待驗收",blocked:"受阻",decided:"已裁定",superseded:"被取代"};
const phases = {queued:"本機排隊中",received:"總管已確認",prepared:"待帶回",held:"已回覆 · 等待新快照",waiting:"待本人同意",
  automatic:"本機自動裁定",owner:"本人已同意",missing:"回覆缺件",superseded:"舊版",closed:"已撤回"};
const reportStates={IN_PROGRESS:"進行中",BLOCKED:"阻塞",REPORTED:"已回報待驗",ACCEPTED:"已驗收",UNKNOWN:"未知"};
const memberStates={not_started:"待開工",pending:"尚無回報",done:"底冊已完成",unknown:"尚無回報",blocked:"底冊受阻",
  skipped:"已略過",superseded:"已取代",failed:"底冊失敗"};
const ledgers={"seven-repo-88":"階段任務","formal-acceptance-gates":"正式驗收關卡",reports:"回報清單"};
const titles={home:"首頁",decisions:"裁定中心",tasks:"任務清單",sources:"來源與同步"};
let packet, data, panel=null, tab="home", filter="pending", scope="reports", query="", selected=null;
let decisionOwnerOnly=false;
let taskState="work", taskKind="task";
let commonTasks=true;
// Outlives redraws so that an automatic update keeps the view; openTasks() resets it.
const freshTaskLayout=()=>({options:{},grouped:false,collapsed:new Set(),currentOnly:false});
let taskLayout=freshTaskLayout();
let focusTimer=null, taskRepo="", taskQuery="", taskSelection=null, taskSelectionHint="";
const taskFeed=()=>data.task_feed;
const taskAttemptValue=r=>Number.isInteger(r?.attempt)&&r.attempt>0?String(r.attempt):"未知";
const taskKey=r=>r&&typeof r.repo==="string"&&r.repo&&typeof r.code==="string"&&r.code
  ? r.repo+"\u001f"+r.code+"\u001f"+taskAttemptValue(r) : "";
const selectionKey=r=>taskKey(r)+"\u001f"+(r.revision||"");
function uniqueTask(row){
  const key=taskKey(row);
  if(!key)return null;
  const matches=(taskFeed()?.rows||[]).filter(r=>taskKey(r)===key);
  return matches.length===1?matches[0]:null;
}
function taskClassification(r, nowMs=Date.now()) {
  return window.DeskAttention?.classify(r,nowMs)||null;
}
function taskView(r, nowMs=Date.now()) {
  const classified=taskClassification(r,nowMs);
  if(classified)return classified.state;
  const now=Date.now();
  if(r.offline || (r.until && Date.parse(r.until)<=now) ||
     (r.observed && Date.parse(r.observed)>now) || (r.published && Date.parse(r.published)>now) ||
     (r.state==="running" && (!r.observed || !r.until))) return "last";
  return r.state;
}
const taskNames={replan:"需重新規劃",running:"進行中",blocked:"阻塞",reported:"已回報待驗",accepted:"已驗收",
  unverified:"驗收證據不足",refuted:"驗收未通過",pending:"待開工",registered:"已登記",
  unknown:"尚無回報",last:"最後已知",withdrawn:"已撤回或取代",conflict:"需核對",failed:"回報失敗",
  incomplete:"阻塞原因或解除條件待補",not_run:"未執行",skipped:"已略過"};
const kindNames={task:"逐項任務",plan:"計畫",summary:"交付摘要"};
function priorLabel(r,now){
  const state=taskClassification(r,now)?.original_state;
  return state==="last"?"未知":taskNames[state]||"未知";
}
function taskLabel(r,now){
  const state=taskView(r,now);
  return state==="last"?"最後已知 · 原為"+priorLabel(r,now):taskNames[state]||"未知";
}
const taskScope=r=>r.members?.length>1?r.repo+"（"+r.members.join("、")+"）":r.repo;
function openTasks(state="",kind="",repo="",row=null,currentOnly=false){
  commonTasks=true;taskState=state;taskKind=kind;taskRepo=repo;taskQuery="";taskLayout=freshTaskLayout();taskLayout.currentOnly=currentOnly;
  const target=row?uniqueTask(row):null;
  taskSelection=target?selectionKey(target):null;
  taskSelectionHint=row&&!target?"返回任務前重新核對失敗：Repo、代號與 attempt 不是唯一組合，未選取任務。":"";
  navigate("tasks");
}
function ownerDecisionRequired(row){
  return category(row)==="pending"&&
    (row.owner_action_required===true||packet.private?.rulings?.items?.[row.id]?.owner_action_required===true);
}
function openOwnerDecisions(){
  tab="decisions";selected=null;query="";filter="pending";decisionOwnerOnly=true;draw();
}
function taskLine(r,now) {
  const item=window.DeskFocus?.partition([r],now).all[0];
  const association=window.DashDecisionLinkModel?.associationState(r,data.decisions,data.task_decisions||[]);
  const flags=item?.reason_flags||{};
  const freshness=flags.offline?"來源離線":flags.expired?"回報已逾期":flags.time_anomaly?"時間異常":
    flags.missing_ttl||flags.missing_observation?"時效未知":item&&item.next_boundary_ms!==null?"時效內":"時效未知";
  const gapFields=[...new Set((item?.gaps||[]).map(g=>g.field).filter(Boolean))];
  const decisionMarker=!association||association.state==="missing"?"無關聯裁定":
    association.state==="linked"?"裁定 · 關聯裁定":"裁定 · 關聯待核對";
  const markers=[pill("主狀態 · "+taskLabel(item?.row||r,now)),pill("時效 · "+freshness),
    pill(gapFields.length?"缺件 · "+gapFields.join("、"):"無缺件"),pill(decisionMarker)];
  const extra=[...new Set(item?.reason_tags||[])];
  return div("stack",div("spread",small(kindNames[r.kind||"task"]),small(taskScope(r))),
    div("row",...markers),...(extra.length?[div("row",...extra.map(t=>pill(t)))]:[]),
    node("strong",r.title),small(taskScope(r)+" · "+r.code+" · attempt "+taskAttemptValue(r)+
    " · 平台 "+(names[r.provider]||r.provider||"未知")+
    " · 執行者 "+(r.executor||"未知")+" · 回報者 "+(r.actor||"未知")+" · 模型 "+(r.model||"未知")+
    " · 來源觀測 "+(r.observed?date(r.observed):"未知")));
}
const timestampOrUnknown=value=>typeof value==="string"&&Number.isFinite(Date.parse(value))?date(value):"未知";
function sourceSummary(feed){
  const info=feed.comparison, details=[];
  if(info?.baseline)details.push(small("相較 "+info.before+" 筆基準 · 新增 "+info.added+
    " · 移除 "+info.removed+" · 原任務狀態變更 "+info.changed));
  else details.push(small("比較基準與差異：未知（快照未提供比較基準）。"));
  if(info?.baseline)details.push(small("狀態變更分項：未知（快照未提供前後狀態配對）。"));
  const ledgerInfo=info?.ledgers||[];
  const ledgerSummary=l=>{
    const reported=l?.reported;
    if(["seven-repo-88","formal-acceptance-gates"].includes(l?.id)&&l.status!=="reconciled"&&
       Number.isInteger(reported?.done)&&Number.isInteger(reported?.total)&&reported.total>0){
      return l.id+"　來源自報 "+reported.done+"／"+reported.total+"（"+
        (100*reported.done/reported.total).toFixed(1)+"%），截至 "+(l.as_of||"日期未知")+
        "，沒有逐項清單，未經核算。";
    }
    return l.id+"　缺逐項底冊，無法核算分母。";
  };
  for(const l of ledgerInfo){
    const rate=n=>l.denominator?n+"/"+l.denominator+" ("+(100*n/l.denominator).toFixed(1)+"%)":"無分母";
    if(l.complete)details.push(small(l.id+"　完成 "+rate(l.states.done||0)+" · 阻塞 "+rate(l.states.blocked||0)+
      " · 排除 "+l.excluded+" · 各狀態 "+Object.entries(l.states).map(([k,n])=>k+" "+n+
      (l.delta?"（變化 "+l.delta[k]+"）":"")).join("、")));
    else details.push(small(ledgerSummary(data.ledgers.find(item=>item.id===l.id)||{id:l.id})));
  }
  for(const l of data.ledgers||[])if(!ledgerInfo.some(item=>item.id===l.id)){
    if(l.status==="reconciled" && Array.isArray(l.members)){
      const members=l.members.filter(m=>!["skipped","superseded"].includes(m.state));
      details.push(small(l.id+"　分母 "+members.length+" · 完成 "+members.filter(m=>m.state==="done").length));
    }else details.push(small(ledgerSummary(l)));
  }
  const intake=Object.entries(feed.intake||{}).map(([k,raw])=>{
    const v=raw&&typeof raw==="object"?raw:{};
    const local=packet.private?.source_intake?.[k]||{};
    const reasons=Array.isArray(local.reasons)?local.reasons:[];
    return (names[k]||k)+" 最近成功讀取 "+timestampOrUnknown(local.last_success_at)+
      " · "+(v.loaded?"有效匯出 "+v.loaded:"待來源匯出")+
      (Number.isInteger(local.skipped)&&local.skipped>0?" · 拒收 "+local.skipped:"")+
      (reasons.length?" · 原因 "+reasons.join("、"):"");
  });
  const readSummary=intake.length?intake.join("　"):"來源讀取／匯入統計：未知（快照未提供 intake）。";
  const refresh=packet.private?.refresh_meta||{};
  const lastSuccess=refresh.last_success;
  return div("stack",small("本機程式建置 "+(refresh.program_build_id||"未知")),
    small("任務清單版次 "+timestampOrUnknown(feed.edition_at)),
    small("來源最近輪詢 "+timestampOrUnknown(refresh.polled_at)+" · 最後成功讀取 "+timestampOrUnknown(lastSuccess)),
    small("來源觀測時間 "+timestampOrUnknown(refresh.source_observed_at)),
    small("裁定快照產生 "+timestampOrUnknown(refresh.snapshot_updated_at??data.updated_at)+
      " · 時效期限 "+timestampOrUnknown(data.stale_at)),
    more("清單變化與各清冊分母",...details,small(readSummary),
      small("來源匯出只計本機檢查通過的檔案。重讀不會更新任務來源觀測時間。")));
}
function homeView(){
  const feed=taskFeed(), rows=feed?.rows||[], box=$("extra");
  const pending=data.decisions.filter(r=>category(r)==="pending");
  const now=Date.now(), focus=window.DeskFocus.partition(rows,now);
  const list=(state="",kind="task")=>window.DeskFocus.listRows(focus,{state,kind,mode:"current"});
  const attention=window.DeskFocus.listRows(focus,{state:"attention",mode:"all"});
  const ownerTasks=window.DeskFocus.listRows(focus,{state:"owner_action_required",mode:"all"});
  const ownerDecisions=data.decisions.filter(ownerDecisionRequired);
  // Same filter the task list applies on open, history included.
  const opened=(state="",kind="")=>window.DeskFocus.listRows(focus,{state,kind}).length;
  const entry=r=>{
    const b=button("",()=>openTasks("","","",r),"item");
    b.append(taskLine(r,now));return b;
  };
  const cats=[["running","進行中"],["blocked","阻塞"],["reported","已回報待驗"]];
  const stats=div("stats");
  // Status buttons and headings count current rows only, so they open the same.
  const openCurrent=state=>openTasks(state,"task","",null,true);
  if(feed)for(const [key,label] of cats){
    const b=button(label,()=>openCurrent(key));b.append(node("b",list(key).length));stats.append(b);
  }
  box.append(div("box pad stack",node("h2","待本人處理 · "+(ownerTasks.length+ownerDecisions.length)+" 筆"),
    node("h3","任務 · "+ownerTasks.length+" 筆"),
    ...ownerTasks.slice(0,5).map(row=>div("choice",small("任務明確標記"),entry(row))),
    button("查看全部 "+ownerTasks.length+" 筆",()=>openTasks("owner_action_required")),
    node("h3","裁定 · "+ownerDecisions.length+" 筆"),
    ...ownerDecisions.slice(0,5).map(row=>div("choice",small("裁定需要本人"),button(row.question,()=>navigate("decisions",row.id)))),
    button("查看全部 "+ownerDecisions.length+" 筆",openOwnerDecisions),
    ...(!ownerTasks.length&&!ownerDecisions.length?[small("目前沒有明確標記待本人處理的項目。")]:[])));
  const decisionLabel=(packet.private?.rulings?panel.reviewCurrent?.():fresh())?"待裁定":"待裁定（最後已知）";
  const b=button(decisionLabel,()=>navigate("decisions"));b.append(node("b",pending.length));stats.append(b);
  $("counts").append(stats);
  if(feed)$("counts").append(sourceSummary(feed));
  if(feed){
    $("counts").append(small("上方執行狀態只計逐項任務，未回報不代表沒有工作。下方按鈕含歷史紀錄。跨專案項目在總表只計一次。"),
      div("row",...Object.entries(kindNames).map(([key,label])=>
        button(label+" "+opened("",key),()=>openTasks("",key))),
        button("阻塞缺件 "+opened("incomplete","task"),()=>openTasks("incomplete","task")),
        button("最後已知 "+opened("last"),()=>openTasks("last"))));
    if(feed.warnings?.length)$("counts").append(small(feed.warnings.join(" · ")));
  }else{
    $("counts").append(small("此版本未附跨 Repo 任務清單。回報與清冊分開顯示，無法由總數推算任務。"),
      button("查看回報與清冊",()=>navigate("tasks")));
  }
  if(feed)for(const [key,label] of cats){
    const rowsHere=list(key);
    box.append(div("box pad stack",node("h2",label+" · "+rowsHere.length+" 筆"),
      ...(rowsHere.length?rowsHere.slice(0,5).map(entry):[small("目前沒有可核對的回報，可能有尚未回報的工作。")]),
      ...(rowsHere.length>5?[button("查看全部 "+rowsHere.length+" 筆",()=>openCurrent(key))]:[])));
  }
  if(feed)box.append(div("box pad stack",node("h2","需要核對 · "+attention.length+" 筆"),
    ...(focus?[small("待本人處理 "+focus.counts.owner_action_required+" · 狀態或驗收待查 "+focus.counts.needs_verification+
      " · 一般資訊缺欄 "+focus.counts.information_gaps+" · 歷史 "+focus.counts.history)]:[]),
    ...(attention.length?attention.slice(0,5).map(entry):[small("目前沒有需核對的任務。")]),
    ...(attention.length>5?[button("查看全部 "+attention.length+" 筆",()=>openTasks("attention"))]:[])));
  box.append(div("box pad stack",node("h2",decisionLabel+" · "+pending.length+" 筆"),
    ...pending.slice(0,5).map(r=>button(r.question,()=>navigate("decisions",r.id))),
    ...(pending.length>5?[button("查看全部 "+pending.length+" 筆",()=>navigate("decisions"))]:[])));
  const conversations=data.codex_conversations;
  if(conversations){
    const labels={started:"最近記錄回合開始，未見結束",completed:"最近記錄回合結束",
      interrupted:"最近記錄回合中斷",unknown:"無法核對"};
    const contents=[node("h2","Codex 對話最近紀錄"),
      small("與逐項任務分開顯示。非即時狀態，開始未結束不代表目前仍在執行。"),
      small(conversations.checked_at?"最近核對 "+date(conversations.checked_at):"無法核對")];
    if(panel?.codexRefresh)contents.push(button("重新核對 Codex 對話",()=>panel.codexRefresh()));
    for(const r of conversations.rows||[])contents.push(div("choice",node("strong",r.label),
      small((labels[r.state]||"未知")+(r.event_at?" · "+date(r.event_at):""))));
    if(conversations.error)contents.push(small(conversations.error));
    box.prepend(div("box pad stack",...contents));
  }
}
function unifiedTasks(){
  const feed=taskFeed(), rows=feed.rows, bar=$("filters"), listBox=$("list"), detail=$("detail");
  const select=document.createElement("select");select.id="task-state";select.setAttribute("aria-label","任務狀態");
  for(const [value,label] of [["","全部狀態"],["work","優先處理"],["attention","需要核對"],["owner_action_required","待本人處理"],["information_gaps","一般資訊缺欄"],
    ["history","歷史紀錄"],...Object.entries(taskNames)]){
    const o=node("option",label);o.value=value;select.append(o);
  }
  select.value=taskState;
  const kind=document.createElement("select");kind.setAttribute("aria-label","清單類型");
  for(const [key,label] of [["","所有類型"],...Object.entries(kindNames)]){
    const o=node("option",label);o.value=key;kind.append(o);
  }
  kind.value=taskKind;
  const repo=document.createElement("select");repo.setAttribute("aria-label","選擇 Repo");
  for(const name of ["",...taskFeed().repos]){const o=node("option",name||"所有 Repo");o.value=name;repo.append(o)}
  const q=node("input");q.type="search";q.placeholder="搜尋任務、Repo 或來源";q.setAttribute("aria-label","搜尋任務");
  repo.value=taskRepo;q.value=taskQuery;
  const {options,collapsed}=taskLayout;
  const controls=[];
  function addFilter(key,title,entries){
    const el=node("select");el.setAttribute("aria-label",title);
    for(const [value,label] of [["",title],...entries]){
      const o=node("option",label);o.value=value;el.append(o);
    }
    // Keep a chosen value selectable after it leaves the data, so it never filters unseen.
    if(options[key]&&!entries.some(([value])=>value===options[key])){
      const o=node("option",options[key]);o.value=options[key];el.append(o);
    }
    el.value=options[key]||"";
    el.onchange=()=>{options[key]=el.value;show()};controls.push(el);
  }
  const choices=key=>[...new Set(rows.map(r=>window.DeskList.known(r[key])?r[key]:"未知"))].sort()
    .map(v=>[v,key==="provider"?(names[v]||v):v]);
  addFilter("platform","所有平台",choices("provider"));
  addFilter("executor","所有執行者",choices("executor"));
  addFilter("freshness","所有時效",[["fresh","時效內"],["last","最後已知"],["week","近七天"],["missing","時間未知"]]);
  for(const [key,label] of [["from","回報起日"],["to","回報迄日"]]){
    const el=node("input");el.type="date";el.setAttribute("aria-label",label);el.value=options[key]||"";
    el.onchange=()=>{options[key]=el.value;show()};
    const wrap=node("label",label+" ");wrap.append(el);controls.push(wrap);
  }
  const group=node("input");group.type="checkbox";group.checked=taskLayout.grouped;
  group.onchange=()=>{taskLayout.grouped=group.checked;show()};
  const toggle=node("label");toggle.append(group," 依 Repo 分組");
  const headings=div("row task-sort");
  bar.replaceChildren(repo,kind,select,q,...controls,toggle,headings);
  function show(){
    const now=Date.now(), focus=window.DeskFocus.partition(rows,now);
    const categories=new Map(focus.all.map(item=>[item.row,item]));
    const urgent=select.value==="work";
    const subset=window.DeskFocus.listRows(focus,{state:urgent?"":select.value,kind:kind.value,repo:repo.value,query:q.value,
      mode:taskLayout.currentOnly?"current":"all"})
      .filter(r=>!urgent||window.DeskList.isPriority(categories.get(r)));
    const matches=window.DeskList.select(subset,categories,options,now);
    headings.replaceChildren();
    for(const [key,label] of Object.entries({title:"任務",code:"代號",repo:"Repo",state:"狀態",provider:"平台",
      executor:"執行者",actor:"回報者",model:"模型",observed:"回報時間"})){
      const active=key===options.key;
      headings.append(button(label+(active?(options.desc?" ↓":" ↑"):""),()=>{
        options.desc=active?!options.desc:key==="observed";options.key=key;show();
      },active?"active":""));
    }
    const tally=window.DeskList.metrics(matches,categories);
    const rate=(n,total=tally.count)=>total?n+" / "+total+"（"+(100*n/total).toFixed(2)+"%）":"無分母";
    const repos=more("各 Repo 全部任務進度",small("依主 Repo 各計一次，排除撤回、計畫、摘要與 PR。"),
      ...window.DeskList.byRepo(rows,categories).map(([name,m])=>small(
        name+"　目前已驗收 "+rate(m.accepted,m.count)+" · 歷史已驗收 "+rate(m.historical_accepted,m.count)+" · 阻塞 "+rate(m.blocked,m.count))));
    const refresh=button(panel?"重新讀取本機來源":"重載唯讀頁",()=>{
      if(panel)window.DeskPrivate.read();
      else window.location.reload();
    });
    const kinds=Object.entries(kindNames).map(([key,label])=>label+" "+matches.filter(r=>(r.kind||"task")===key).length);
    $("counts").replaceChildren(small("清單 "+matches.length+" / "+rows.length+" 筆 · "+kinds.join(" · ")),
      small("目前篩選 · 已驗收 "+rate(tally.accepted)+" · 有效阻塞 "+rate(tally.blocked)+
        " · 分母含歷史任務 "+tally.archived+" 筆，排除撤回 "+tally.withdrawn+" 筆及非任務列 "+tally.excluded+" 筆"),
      ...(taskLayout.currentOnly?[small("只列目前紀錄，不含歷史；改選任務狀態即包含歷史。")]:[]),
      ...(options.from && options.to && options.from>options.to?[small("起日不可晚於迄日。")]:[]),
      sourceSummary(feed),
      ...(taskSelectionHint?[small(taskSelectionHint)]:[]),repos,div("row",refresh,small(panel?"依原始回報判斷時效":"重載只讀取已提供的快照，不延長時效。")),
      ...(taskFeed().warnings||[]).map(small),
      ...(select.value||repo.value||kind.value||q.value||group.checked||Object.values(options).some(Boolean)?[button("清除篩選",()=>openTasks())]:[]),
      ...(panel?[button("查看本機清冊與詳細來源",()=>{commonTasks=false;draw()}),...(panel.pageShortcuts?.()||[])]:[]));
    listBox.replaceChildren();detail.replaceChildren(small("選擇一筆任務查看詳情。"));
    const buckets=new Map();
    for(const r of matches){
      const key=group.checked?r.repo:"";
      if(!buckets.has(key))buckets.set(key,[]);
      buckets.get(key).push(r);
    }
    for(const [label,items] of buckets){
      if(label){
        const header=button((collapsed.has(label)?"▸ ":"▾ ")+label+" · "+items.length,()=>{
          if(collapsed.has(label))collapsed.delete(label);else collapsed.add(label);
          show();
        },"item repo-header");
        header.setAttribute("aria-expanded",String(!collapsed.has(label)));listBox.append(header);
        if(collapsed.has(label))continue;
      }
      for(const r of items){
      const selectTask=()=>{
        for(const b of listBox.querySelectorAll(".selected"))b.classList.remove("selected");
        btn.classList.add("selected");
        const unique=uniqueTask(r);
        if(!unique){
          taskSelection=null;
          taskSelectionHint="此 Repo、代號與 attempt 不是唯一組合；請核對來源後再選取。";
          show();
          return;
        }
        taskSelection=selectionKey(unique);taskSelectionHint="";
        const privateRow=packet.private?.task_details?.rows.find(x=>x.repo===r.repo&&x.code===r.code);
        detail.replaceChildren(node("h2",r.title),small(taskScope(r)+" · "+r.code+" · attempt "+taskAttemptValue(r)),pill(taskLabel(r,now)),
          small("平台 "+(names[r.provider]||r.provider||"未知")+" · 執行者 "+(r.executor||"未知")+
                " · 回報者 "+(r.actor||"未知")+" · 模型 "+(r.model||"未知")),
          small("來源觀測 "+(r.observed?date(r.observed):"未知")+(r.until?" · 來源時效至 "+date(r.until):" · 時效期限未知")),
          ...(r.blocker?[node("p","阻塞 "+r.blocker)]:[]),...(r.next?[node("p","下一步 "+r.next)]:[]));
        const classification=categories.get(r);
        const detailSections=window.DashTaskAttentionDetails?.detailSections(r,classification)||[];
        for(const section of detailSections){
          if(section.key==="date_only")continue;
          detail.append(div("subbox",node("strong",section.label),small(section.detail),small("下一步　"+section.next)));
        }
        if(r.kind==="plan")detail.append(small("計畫尚無執行回報，未計入逐項任務。"));
        if(r.kind==="summary")detail.append(small("專案交付摘要，待補逐項代號，未計入逐項任務。"));
        const sourceRepo=repo.value||r.repo, sourceKind=taskFeed().coverage?.[sourceRepo]?.source;
        if(sourceKind==="individual_report")detail.append(small("來源範圍　目前只有個別任務回報，尚無持續更新的逐項任務帳本。"));
        if(sourceKind==="plan_only"&&repo.value)detail.append(small("來源範圍　此 Repo 目前只有逐項計畫，沒有可核對的執行回報。"));
        if(sourceKind==="summary_only"&&repo.value)detail.append(small("來源範圍　此 Repo 目前只有交付摘要，尚無逐項任務代號。"));
        if(r.observed_date)detail.append(small("來源日期 "+r.observed_date+"（台北時間，未記錄時分）"));
        if(r.observed_date && privateRow)detail.append(more("本機阻塞紀錄",small(privateRow.blocker),small(privateRow.next)));
        if(r.archived)detail.append(small("歷史帳本 · 未提供回報時間。來源閘門通過不代表獨立驗收。"));
        if(r.completed_at)detail.append(small("來源記錄完成時間 "+date(r.completed_at)+" · 不作為狀態觀測時間"));
        if(r.previous_codes?.length)detail.append(small("較早嘗試 "+r.previous_codes.join("、")));
        const history=(data.reports.tasks[r.code]||[]).filter(e=>e.repo===r.repo);
        const timeline=history.length?history:(r.timeline||[]);
        const timelineBox=more("逐次更新紀錄 · "+timeline.length+" 筆");
        if(window.DashTaskDetail)window.DashTaskDetail.renderTimeline(timelineBox,timeline,{
          archived:r.archived===true,lastState:r.last_state||taskNames[r.state]||r.state,
          lastObserved:r.observed?date(r.observed):r.observed_date||"未提供",
          formatDate:value=>date(value),
          stateLabel:value=>reportStates[value]||taskNames[value]||value||"未提供"
        });
        else timelineBox.append(small("逐次更新紀錄呈現功能未提供。"));
        detail.append(timelineBox);
        if(r.verdict_ref)detail.append(small("獨立驗收 "+date(r.verdict_at)+" · "+r.verdict_ref));
        if(r.revision)detail.append(small("交付版本 "+r.revision));
        if(privateRow?.version&&!r.revision)detail.append(small("本機交付版本 "+privateRow.version));
        if(r.verifier&&r.verifier!=="未知")detail.append(small("驗收者 "+r.verifier));
        if(window.DashSharedDecisionLinks){
          const links=div("subbox");
          const linkState=window.DashSharedDecisionLinks.renderTaskLinks(links,r,data.decisions,data.task_decisions||[],
            target=>navigate("decisions",target.decision_id));
          detail.append(links);
          if(linkState.state==="linked"){
            const review=getReview(linkState.decision.id);
            if(review?.suggestion)detail.append(small("審核建議 "+option(linkState.decision,review.suggestion)));
          }
        }
        if(classification?.reason_tags?.length)detail.append(more("狀態標記 · "+classification.reason_tags.length+" 項",
          ...classification.reason_tags.map(reason=>small(reason))));
        if(r.note)detail.append(node("p",r.note));
        if(r.metadata_gaps?.length)detail.append(more("缺少欄位與補件原因",
          ...r.metadata_gaps.flatMap(g=>[small(g.field+" · "+g.reason),small("下一步　"+g.next)])));
        if(privateRow?.acceptance){const a=privateRow.acceptance;
          detail.append(more("本機驗收",small(a.by+" · "+date(a.at)),node("p",a.summary),small(a.revision)))}
        if(privateRow?.not_run?.length)detail.append(small("未執行 "+privateRow.not_run.join("、")));
        if(privateRow?.refs?.length)detail.append(more("本機來源",...privateRow.refs.map(x=>small(x.file+" · "+x.sha))));
      };
      const btn=button("",selectTask,"item");
      btn.dataset.taskKey=taskKey(r);
      btn.append(taskLine(r,now));listBox.append(btn);
      if(taskSelection===selectionKey(r)&&uniqueTask(r)===r)selectTask();
    }
    }
    if(!matches.length)listBox.append(small("沒有符合條件的任務。"));
  }
  select.onchange=()=>{taskState=select.value;taskLayout.currentOnly=false;show()};repo.onchange=()=>{taskRepo=repo.value;show()};
  kind.onchange=()=>{taskKind=kind.value;show()};
  q.oninput=()=>{taskQuery=q.value;show()};show();
  if(window.DeskFocus){
    focusTimer=window.DeskFocus.createExpiryController({getRows:()=>taskFeed()?.rows||[],onBoundary:()=>{
      const active=document.activeElement, focused=active===q, start=focused?q.selectionStart:null;
      const focusedKey=active?.dataset?.taskKey;
      const listScroll=listBox.scrollTop, detailScroll=detail.scrollTop;
      show();listBox.scrollTop=listScroll;detail.scrollTop=detailScroll;
      if(focused){q.focus();q.setSelectionRange(start,start)}
      else if(focusedKey)[...listBox.querySelectorAll("button")].find(b=>b.dataset.taskKey===focusedKey)?.focus();
    }});focusTimer.start();
  }
}
const getReview=id=>(data.local_reviews||[]).find(j=>j.decision===id);
const category=r=>panel?.category?.(r)||data.decision_states?.[r.id]||r.status;
const fresh=(id=selected)=>packet?.private?.rulings?panel.reviewReady(id):
  Date.now()>=Date.parse(data.updated_at)&&Date.now()<Date.parse(data.stale_at)&&
  (!panel?.syncReady||panel.syncReady());
const deliveryStates={ready:"準備派送",checking:"核對連線中",sending:"派送中 · 等待回覆",
  blocked:"自動派送受阻",uncertain:"送達狀態待確認",reserved:"桌面已取件 · 等待回覆"};
const returnPaths={cli:"CLI 自動派送與回覆",local:"桌面協助派送 · 自動收回",swift_ax:"Swift AX 派送 · 自動收回",
  codex_app:"Codex App 傳訊 · 自動收回",cua_repl:"桌面自動操作 · 自動收回"};
const reviewState=j=>deliveryStates[j.delivery]||phases[j.phase];
const reviewColor=j=>j.delivery==="blocked"?"bad":j.delivery==="uncertain"?"warn":color(j.phase);
const trialName=r=>r.id.replace(/^synthetic-/,"").replace(/^./,letter=>letter.toUpperCase());
const option=(r,key)=>r.options.find(o=>o.id===key)?.label || key || "—";
const color=s=>["automatic","owner","decided","ACCEPTED"].includes(s)?"good":
  ["blocked","BLOCKED","missing"].includes(s)?"bad":["waiting","pending","held","REPORTED"].includes(s)?"warn":"";
function navigate(next, id=null){
  tab=next; selected=id; query="";
  if(tab==="decisions"){
    decisionOwnerOnly=false;
    if(id)panel?.resetProject?.();
    filter=id ? category(data.decisions.find(r=>r.id===id)) : "pending";
  }
  if(tab==="tasks" && id){
    scope=data.reports.tasks[id]?"reports":data.ledgers.find(m=>m.members.some(t=>t.task_id===id))?.id || "reports";
    const candidates=(taskFeed()?.rows||[]).filter(r=>r.code===id&&r.repo===data.reports.tasks[id]?.[0]?.repo);
    const target=candidates.length===1?uniqueTask(candidates[0]):null;
    if(target){
      commonTasks=true;taskState="";taskKind="";taskRepo="";taskQuery="";
      taskSelection=selectionKey(target);taskSelectionHint="";taskLayout=freshTaskLayout();
    }else{
      commonTasks=true;taskSelection=null;
      taskSelectionHint=candidates.length?"返回任務前重新核對失敗：Repo、代號與 attempt 不是唯一組合，未選取任務。":"找不到唯一且完整的任務識別，未選取任務。";
    }
  }
  if(tab==="tasks" && !id && packet.private?.handoffs)scope="repos";
  draw();
}
function stamp(){
  if(panel?.pageStamp?.(tab))return;
  if(tab==="tasks"&&scope==="repos"&&packet.private?.handoffs){
    $("stamp").textContent="本機交接 · 看板開啟時自動更新 · 台北時間";
    $("age").replaceChildren(pill("僅本機 · 唯讀","good"));
    panel?.syncStamp?.();
    return;
  }
  if(packet.private?.rulings)return panel.reviewStamp();
  const live=fresh();
  if(!live&&panel)panel.expiry();
  $("stamp").textContent="裁定快照觀測　"+timestampOrUnknown(data.updated_at)+"　·　台北時間";
  $("age").replaceChildren(live?pill("快照時效內","good"):node("span",
    panel?.syncReady&&!panel.syncReady()?"最後已知 · 來源待核對":"最後已知 · 快照逾期或時間異常","note"));
  panel?.syncStamp?.();
}
function reportStatus(e){
  if(!e)return null;
  const p=data.reports.sources[e.source_provider], now=Date.now(), at=Date.parse(e.observed_at);
  const until=Math.min(at+p.ttl_seconds*1000,e.stale_at?Date.parse(e.stale_at):Infinity);
  const reason=p.offline?"離線":now>=until?"過期":now<Date.parse(e.published_at)||now<at?"時間異常":e.state==="UNKNOWN"?"未知":"";
  return {label:reason?"最後已知":reportStates[e.state],tone:reason?"":color(e.state),
    note:(reason?reason+" · 原為"+reportStates[e.last_known_state||e.state]+" · ":"")+date(e.observed_at)};
}
function draw(){
  if(focusTimer){focusTimer.stop();focusTimer=null}
  $("tabs").replaceChildren();
  for(const [id,t] of Object.entries(titles)){
    const b=button(t,()=>navigate(id));b.setAttribute("aria-current",String(tab===id));$("tabs").append(b);
  }
  $("title").textContent=(data.synthetic?"SYNTHETIC 隔離測試 · ":"")+titles[tab];stamp();
  $("foot").textContent="唯讀快照指紋　"+packet.sha256.slice(0,16)+"　·　裁定、執行授權與驗收分開記錄";
  $("extra").replaceChildren();$("counts").replaceChildren();
  $("work").hidden=!["tasks","decisions"].includes(tab)&&!panel?.pages?.[tab];
  if(panel)panel.header();
  if(tab==="home"){homeView();return}
  if(tab==="sources")return sources();
  if(tab==="settings")return panel.settings();
  if(panel?.pages?.[tab])return panel.pages[tab]();
  const bar=$("filters");bar.replaceChildren();
  if(tab==="tasks"&&taskFeed()&&commonTasks){unifiedTasks();return}
  if(tab==="decisions"){
    if(!data.synthetic)panel?.decisionFilters?.(bar);
    const cards=div("stats");
    for(const key of ["pending","blocked","pending_acceptance","decided","superseded"]){
      const count=data.decisions.filter(r=>category(r)===key&&(!decisionOwnerOnly||ownerDecisionRequired(r))&&
        (!panel?.includeDecision||panel.includeDecision(r))).length;
      const b=button(states[key],()=>{filter=key;selected=null;query="";draw()},filter===key?"active":"");
      b.append(node("b",count));cards.append(b);
    }
    if(!data.synthetic)$("counts").append(cards);
    const local=data.local_reviews||[], final=local.filter(j=>["owner","automatic"].includes(j.phase));
    if(data.synthetic)$("counts").prepend(div("subbox stack",node("strong","測試題已裁定 "+final.length+" / "+data.decisions.length),
      ...data.decisions.map(r=>{
        const j=getReview(r.id);
        return div("spread",node("strong",trialName(r)),node("span",option(r,j?.result)),
          small(j?.delivery==="returned"?returnPaths[j.return_path]||"已回覆":j?reviewState(j):"等候回覆"));
      }),small("結果僅供測試，未寫入正式底冊。請從下方選擇試題查看選項與回覆時間。")));
    else $("counts").append(small("底冊共 "+data.decisions.length+" 筆 · "+(local.length?
      "本機送審 "+local.length+" 筆，其中已裁定 "+final.length+" 筆，未改寫底冊。":"本機裁定另列，未改寫底冊。")));
    $("counts").className="smallgap";
  } else {
    const group=div("row smallgap");
    if(taskFeed())group.append(button("返回共用任務清單",()=>{commonTasks=true;draw()}));
    if(packet.private?.handoffs){
      group.append(...panel.pageTabs());
    }
    for(const key of Object.keys(ledgers)){
      const m=data.ledgers.find(v=>v.id===key);
      const label=m?m.reported.done+"/"+m.reported.total+" · 底冊 "+m.members.length+" 筆":Object.keys(data.reports.tasks).length+" 筆";
      group.append(button(ledgers[key]+"　"+label,()=>{scope=key;query="";selected=null;draw()},scope===key?"main":""));
    }
    $("counts").append(group);
    if(scope==="repos"&&packet.private?.handoffs)return panel.repoFilters(bar);
    $("counts").append(small("兩份清冊分開計算。只有底冊明示未開始才列待開工。"));
    if(data.reports.local_only)$("counts").append(small("含本機獨立驗收，私人驗收結果不會寫入共讀檔。"));
  }
  const q=node("input");q.type="search";q.placeholder="搜尋問題、專案或識別碼";q.value=query;q.setAttribute("aria-label","搜尋");
  q.oninput=()=>{query=q.value;selected=null;list()};bar.append(q);
  list();
}
function list(){
  if(tab==="tasks"&&scope==="repos"&&packet.private?.handoffs)return panel.repoList();
  const tasks=tab==="tasks", reports=data.reports.tasks;
  const member=scope==="reports"?Object.keys(reports).map(task_id=>({task_id,repo:reports[task_id][0].repo})):
    data.ledgers.find(m=>m.id===scope)?.members || [];
  const base=tasks?member:data.decisions.filter(r=>data.synthetic||
    (category(r)===filter&&(!decisionOwnerOnly||ownerDecisionRequired(r))&&
     (!panel?.includeDecision||panel.includeDecision(r))));
  if(!tasks&&panel?.rank)base.sort((a,b)=>panel.rank(a)-panel.rank(b));
  const rows=base.filter(r=>[r.id,r.repo,r.question,r.task_id,...(r.target_repos||[]),reports[r.task_id]?.[0]?.summary]
    .join(" ").toLowerCase().includes(query.toLowerCase().trim()));
  const key=r=>tasks?r.task_id:r.id;
  const current=rows.find(r=>key(r)===selected)||rows[0];
  const box=$("list");box.replaceChildren();$("detail").replaceChildren();
  if(!current){
    const empty=tasks&&!member.length?"缺逐項底冊，暫無可列任務。":"沒有符合條件的項目。";
    box.append(div("pad",small(empty)));$("detail").append(small("可切換清單或搜尋其他項目。"));return;
  }
  selected=key(current);
  for(const r of rows){
    const e=reports[r.task_id]?.[0], observed=reportStatus(e);
    const j=getReview(r.id);
    const status=tasks?(observed?.label||memberStates[r.state]):j?reviewState(j):panel?.label?.(r)||states[r.status];
    const item=button("",()=>{selected=key(r);list()},"item"+(r===current?" selected":""));
    const line=tasks?(e?.summary||r.id):r.question;
    item.append(div("spread",small(r.repo||"跨專案"),pill(status,tasks?observed?.tone:j?reviewColor(j):color(r.status))),
      line.length>90?line.slice(0,88)+"…":line,small(tasks?(observed?.note||r.task_id):r.id+(j?" · "+names[j.provider]:"")));
    box.append(item);
  }
  if(tasks)task(current);else decision(current);
}
function task(r){
  const box=$("detail"), events=data.reports.tasks[r.task_id]||[], e=events[0], s=reportStatus(e);
  box.append(div("spread",pill(s?.label||memberStates[r.state],s?.tone),small(r.repo)),
    node("h2",e?.summary||r.id),small(r.task_id));
  if(s)box.append(small(s.note));
  if(e?.blocker)box.append(div("note",e.blocker));
  if(e?.next_step)box.append(node("p","下一步　"+e.next_step));
  const binding=(data.task_decisions||[]).find(x=>x.repo===r.repo&&x.code===r.task_id&&
    String(x.attempt??"")===String(e?.attempt??""));
  if(binding){
    const decision=data.decisions.find(x=>x.id===binding.decision_id&&x.version===binding.ruling_version);
    if(decision)box.append(button("關聯裁定　"+decision.id,()=>navigate("decisions",decision.id)));
    else box.append(small("裁定版本已變更，關聯待重新核對。"));
  }else box.append(small("沒有可核對的同版任務關聯。"));
  for(const event of events){
    const lines=[node("p",event.summary),small(event.event_id+" · "+event.source_ref),
      small("嘗試 "+event.attempt+" · 模型 "+(event.model||"未知"))];
    if(event.verification)lines.push(small("驗收者 "+event.verification.verifier+" · "+event.verification.result));
    if(event.not_run.length)lines.push(small("未執行　"+event.not_run.join("、")));
    box.append(more(date(event.observed_at)+"　"+names[event.source_provider]+" · "+reportStates[event.state],...lines));
  }
}
function decision(r){
  const box=$("detail"), j=getReview(r.id);
  const badge=data.synthetic?pill("隔離試題"):pill((j?"底冊 · ":"")+states[r.status],color(r.status));
  box.append(div("spread",badge,small(r.repo||"跨專案")),node("h2",r.question));
  const block=data.review_blocks?.[r.id];
  if(block)box.append(small("上次依賴核對 · "+({expired_no_send:"已過期",missing_no_send:"缺證據",
    closed_no_send:"已結束"})[block]+" · 不派送"));
  if(window.DashSharedDecisionLinks&&taskFeed()?.rows){
    const related=div("subbox");
    window.DashSharedDecisionLinks.renderDecisionLinks(related,r,taskFeed().rows,data.task_decisions||[],
        target=>openTasks("","","",taskFeed().rows.find(t=>t.repo===target.task.repo&&t.code===target.task.code&&
        t.attempt===target.task.attempt&&t.revision===target.task.revision)));
    box.append(related);
  }
  const choices=div("");
  for(const o of r.options)choices.append(div("choice",node("code",o.id),node("span",o.label)));
  box.append(choices);
  if(j)box.append(div("subbox stack",div("spread",node("strong",data.synthetic?trialName(r):names[j.provider]),pill(reviewState(j),reviewColor(j))),
    small((j.result?"裁定　"+option(r,j.result)+"　·　":j.suggestion?"建議　"+option(r,j.suggestion)+"　·　":"")
      +date(j.final_at||j.answered||j.received||j.created))));
  if(r.result)box.append(node("p","底冊結果　"+option(r,r.result)));
  if(r.recommendation)box.append(small("底冊建議　"+option(r,r.recommendation)+"（未視為 Agent 回覆）"));
  if(panel)panel.decision(box,r);
  const detail=more("檢視版本、依賴與下一步",small(r.id+" · "+r.version.slice(0,16)),
    node("p",r.detail||r.next_step||"沒有補充資料"));
  for(const dep of r.depends_on)detail.append(button(dep,()=>navigate("decisions",dep)));
  box.append(detail);
  if(r.evidence.length)box.append(more("底冊證據 · "+r.evidence.length+" 筆",...r.evidence.map(small)));
}
function sources(){
  const grid=div("sources");
  for(const [provider,name] of Object.entries({...names,...Object.fromEntries(Object.keys(taskFeed()?.intake||{}).map(key=>[key,names[key]||key]))})){
    const tasks=Object.values(data.reports.tasks).flat().filter(t=>t.source_provider===provider);
    const imported=packet.private?.handoffs?.rows?.filter(t=>t.provider===provider)||[];
    const events=[...tasks.map(row=>({row,imported:false,at:row.observed_at})),
      ...imported.map(row=>({row,imported:true,at:row.observed}))];
    const latest=events.sort((a,b)=>(Date.parse(b.at)||0)-(Date.parse(a.at)||0))[0];
    const intake=taskFeed()?.intake?.[provider]||{};
    const local=packet.private?.source_intake?.[provider]||{};
    const count=value=>Number.isInteger(value)&&value>=0?String(value):"未知";
    const note=latest?(latest.imported
      ? (latest.row.title||latest.row.code||"未知")+" · "+(taskNames[latest.row.state]||latest.row.state||"未知")+" · "+timestampOrUnknown(latest.at)
      : reportStatus(latest.row)?.note||"未知"):"尚無回報";
    const lastRead=timestampOrUnknown(local.last_success_at);
    const reasons=Array.isArray(local.reasons)?local.reasons:[];
    grid.append(div("stack",node("h3",name),small(note),
      small("最後成功讀取 "+lastRead+(reasons.length?" · 原因 "+reasons.join("、"):
        lastRead==="未知"?" · 原因 來源讀取時間無法核對":"")),
      small("有效匯出 "+count(intake.loaded)+" · 拒收 "+count(local.skipped??intake.skipped))));
  }
  $("extra").append(grid, div("box pad stack",node("h2","Dot 與 Muse 共讀同一版"),
    node("p","使用同一份 snapshot.json 的 SHA-256 比對版本。匯入時按照原始時效顯示，不會延長觀測。"),
    node("code",packet.sha256),small("共讀檔不會連線至外部平台，不包含私人回覆理由、對話識別碼或操作權限。"),
    small("裁定有效至 "+date(data.stale_at)+"　·　平台有歷史回報不代表在線。")));
  if(panel)panel.sources();
}
function present(next){
  packet=next;data={...packet.snapshot,reports:packet.private?.reports||packet.snapshot.reports};
  if(tab==="decisions"&&packet.private?.rulings&&selected){
    const row=data.decisions.find(r=>r.id===selected);
    if(row)filter=category(row);
  }
  draw();
}
const initial=JSON.parse($("packet").textContent);
if(initial)present(initial);
setInterval(()=>{if(data){stamp();if(tab==="tasks"&&(!taskFeed()||!commonTasks)&&!document.activeElement.closest("#detail"))list();
  if(tab==="sources"||tab==="home")draw()}},15000);
