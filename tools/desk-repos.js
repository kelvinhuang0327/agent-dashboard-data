// Loaded only by the native host. Local files never enter the shareable snapshot.
let repoName="",repoState="",repoGroup="",repoPage="all",repoDay="";
// Every row is on exactly one of the last three pages; "all" is their sum.
const repoPages={all:"全部",task:"任務",finish:"完成紀錄",pr:"PR"};
const pageOf=r=>r.kind==="pr"?"pr":r._run_guard_private?"finish":"task";
const inPage=(r,page)=>page==="all"||pageOf(r)===page;
const finishDay=r=>r.observed?date(r.observed).slice(0,10):"none";
const inDay=r=>repoPage!=="finish"||!repoDay||finishDay(r)===repoDay;
const pageRows=page=>packet.private.handoffs.rows.filter(r=>inPage(r,page));
function openPage(page){
  repoPage=page;repoName="";repoState="";repoGroup="";repoDay="";query="";selected=null;scope="repos";commonTasks=false;draw();
}
const pageButton=page=>button(repoPages[page]+"　"+pageRows(page).length+" 筆",()=>openPage(page),
  scope==="repos"&&!commonTasks&&repoPage===page?"main":"");
const usedPages=()=>Object.keys(repoPages).filter(page=>page==="all"||pageRows(page).length);
panel.pageTabs=()=>usedPages().map(pageButton);
panel.pageShortcuts=()=>packet.private?.handoffs?usedPages().filter(page=>["finish","pr"].includes(page)).map(pageButton):[];
panel.openRepo=name=>{
  repoName=name;repoState="";repoGroup="";repoPage="all";repoDay="";
  if(taskFeed()?.repos.includes(name))openTasks("","",name);
  else {commonTasks=false;navigate("tasks")}
};
const inProject=(r,name)=>!name||r.repo===name||r.members?.includes(name);
const handoffLabels={
  refuted:"驗收未通過",unverified:"驗收證據不足",
  running:"進行中",blocked:"阻塞",incomplete:"阻塞原因待補",failed:"回報失敗",reported:"已回報待驗",
  accepted:"已驗收",pending:"待開工",registered:"已登記 · 無執行回報",unknown:"尚無回報",
  last:"最後已知",conflict:"需核對",not_run:"未執行",withdrawn:"已撤回或取代",skipped:"已略過"
};
const prFilterLabels=["可合併","草稿","有衝突","檢查失敗","檢查中","已合併","已關閉"];
function prLabels(r){
  if(r.pr_state==="merged")return ["已合併"];
  if(r.pr_state==="closed")return ["已關閉"];
  const labels=r.pr_state==="draft"?["草稿"]:[];
  if(r.mergeable==="conflict")labels.push("有衝突");
  if(r.checks==="fail")labels.push("檢查失敗");
  if(r.checks==="pending"||r.checks==="unknown")labels.push("檢查中");
  if(r.mergeable==="yes"&&["pass","none"].includes(r.checks))labels.push("可合併");
  if(!labels.length)labels.push("檢查中");
  return labels;
}
const prLabelColor=label=>label==="可合併"?"good":label==="有衝突"||label==="檢查失敗"?"bad":label==="已合併"?"good":"warn";
const prReadDate=r=>typeof r.repo_read_at==="string"&&Number.isFinite(Date.parse(r.repo_read_at))?r.repo_read_at:null;
function prTimes(rows){
  const byRepo=new Map();
  for(const row of rows)if(!byRepo.has(row.repo))byRepo.set(row.repo,prReadDate(row));
  return [...byRepo].sort(([a],[b])=>a.localeCompare(b));
}
const handoffKey=r=>r.repo+"/"+(r.root||r.code);
function handoffState(r,now=Date.now()){
  if(r.refs?.some(ref=>ref.remote)&&!syncReady())return "last";
  return taskView(r,now);
}
function handoffColor(k){
  return ["blocked","failed","conflict","refuted"].includes(k)?"bad":["running","accepted"].includes(k)?"good":
    ["incomplete","reported","pending","unverified"].includes(k)?"warn":"";
}
function handoffRef(ref){
  return div("choice",node("code",ref.file+(ref.line?" · L"+ref.line:"")),
    small([ref.event,ref.modified?"檔案更新 "+date(ref.modified):"",ref.sha?"SHA-256 "+ref.sha:""].filter(Boolean).join(" · ")));
}
function projectNotes(repo,box){
  const observed=packet.private.sync?.repos[repo];
  if(observed){
    const n=data.decisions.filter(d=>reviewCategory(d)==="pending"&&decisionIn(d,repo)).length;
    box.append(div("spread",small("GitHub · "+observed.branch+" "+observed.sha.slice(0,10)+" · 開啟 PR "+observed.open),
      button("查看待裁定 "+n,()=>{decisionRepo=repo;navigate("decisions")})));
  }
  const cards=packet.private.handoffs.cards.filter(c=>c.repo===repo);
  if(!cards.length)return;
  box.append(more("專案交接摘要 · 不計入任務數",...cards.map(c=>div("stack",node("strong",c.name),
    ...(c.note?[node("p",c.note)]:[]),handoffRef(c.ref)))));
}
const inRepoGroup=(r,key)=>!key||(key==="judged"?Boolean(r.acceptance):r.group===key);
panel.repoFilters=bar=>{
  const feed=packet.private.handoffs, page=pageRows(repoPage);
  const count=name=>page.filter(r=>inProject(r,name)&&inRepoGroup(r,repoGroup)).length;
  const repos=feed.repos.filter(name=>repoPage==="all"||page.some(r=>inProject(r,name)));
  if(!repos.includes(repoName))repoName="";
  const project=select([["","所有 Repo"],...repos.map(name=>{
    const latest=repoPage==="pr"?prTimes(page.filter(r=>r.repo===name))[0]?.[1]:null;
    return [name,name+"　"+count(name)+" 筆"+(latest?" · "+date(latest):"")];
  })],"選擇 Repo");
  project.value=repoName;project.style.maxWidth="100%";
  const stateOptions=repoPage==="pr"?prFilterLabels.map(label=>[label,label]):Object.entries(handoffLabels);
  const state=select([["","所有狀態"],...stateOptions],repoPage==="pr"?"PR 狀態":"交接狀態");
  state.value=repoState;
  project.onchange=()=>{repoName=project.value;selected=null;query="";repoState="";draw()};
  state.onchange=()=>{repoState=state.value;selected=null;list()};
  const q=node("input");q.type="search";q.placeholder="搜尋代號或任務";q.value=query;q.setAttribute("aria-label","搜尋交接任務");
  q.oninput=()=>{query=q.value;selected=null;list()};
  const stats=div("spread");stats.id="repo-stats";
  const groups=[["","全部清單"],["judged","獨立驗收"],["review","登記核對結果"],["plan","跨專案編號清單"]].filter(([key])=>
    !key||page.some(r=>inRepoGroup(r,key)));
  if(!groups.some(([key])=>key===repoGroup))repoGroup="";
  if(groups.length>1){
    const group=select(groups.map(([key,title])=>[key,key?title+" · "+page.filter(r=>inRepoGroup(r,key)).length:title]),"核對範圍");
    group.value=repoGroup;
    group.onchange=()=>{repoGroup=group.value;repoState="";query="";repoName="";selected=null;draw()};
    bar.append(group);
  }
  if(repoPage==="finish"){
    const days=new Map();
    for(const r of page)days.set(finishDay(r),(days.get(finishDay(r))||0)+1);
    if(!days.has(repoDay))repoDay="";
    const day=select([["","所有收尾日期"],...[...days].sort(([a],[b])=>a==="none"?1:b==="none"?-1:b.localeCompare(a))
      .map(([key,n])=>[key,(key==="none"?"尚無收尾":key)+" · "+n+" 筆"])],"收尾日期");
    day.value=repoDay;
    day.onchange=()=>{repoDay=day.value;selected=null;list()};
    bar.append(day);
  }
  bar.append(...(repoPage==="finish"&&repos.length<2?[]:[project]),state,q);
  $("counts").append(stats);
  $("foot").textContent=repoPage==="pr"?"PR 狀態是唯讀快照；資料時間依 Repo 顯示。":"清單與防重登記不代表已開工。檔案更新時間不延長回報時效。";
  if(feed.warnings.length)$("extra").append(more("來源提示 · "+feed.warnings.length+" 項",...feed.warnings.map(small)));
  list();
};
panel.repoList=()=>{
  const feed=packet.private.handoffs, now=Date.now();
  const group=pageRows(repoPage).filter(r=>inProject(r,repoName)&&inRepoGroup(r,repoGroup)&&inDay(r));
  const statusOf=r=>repoPage==="pr"?prLabels(r):[handoffState(r,now)];
  const rows=group.filter(r=>(!repoState||statusOf(r).includes(repoState))&&
    [r.repo,r.code,r.title,r.blocker,r.plan,r.next,r.note,r.acceptance?.summary,r.acceptance?.revision,...(r.members||[]),...(r.changes||[]),...(r.previous||[]).map(p=>p.code)].join(" ").toLowerCase().includes(query.trim().toLowerCase()));
  const priority=repoPage==="pr"?prFilterLabels:Object.keys(handoffLabels);
  rows.sort((a,b)=>priority.indexOf(statusOf(a)[0])-priority.indexOf(statusOf(b)[0])||
    (repoPage==="finish"?(Date.parse(b.observed)||0)-(Date.parse(a.observed)||0):0)||a.repo.localeCompare(b.repo)||a.code.localeCompare(b.code,undefined,{numeric:true}));
  const stats=$("repo-stats");
  if(!stats)return;
  const counts=priority.map(k=>[k,group.filter(r=>statusOf(r).includes(k)).length]).filter(([,v])=>v);
  stats.replaceChildren(node("strong",(repoPage==="all"?"":repoPages[repoPage]+" · ")+(repoName||"全部專案")+" · "+rows.length+" / "+group.length+" 筆"),
    small(counts.map(([k,v])=>(repoPage==="pr"?k:handoffLabels[k])+" "+v).join("　")));
  if(repoPage==="pr"){
    const times=prTimes(group), oldest=times.filter(([,value])=>value).sort((a,b)=>Date.parse(a[1])-Date.parse(b[1]))[0];
    if(times.length)stats.append(small("PR 資料時間 · "+times.map(([name,value])=>name+" "+(value?date(value):"未知")).join("　")));
    const stale=times.filter(([,value])=>value&&now-Date.parse(value)>6*60*60*1000);
    if(stale.length)stats.append(div("note","PR 資料已超過 6 小時（"+stale.map(([name])=>name).join("、")+
      "）· 請雙擊「更新看板.command」。"));
    else if(times.length&&!oldest)stats.append(small("PR 資料時間未知。"));
  }
  const box=$("list"), detail=$("detail"), prev=box.scrollTop;
  const expanded=new Set(Array.from(detail.querySelectorAll("details[open]"),d=>d.querySelector("summary").textContent.split(" · ")[0]));
  const oldKey=detail.dataset.handoff;
  box.replaceChildren();detail.replaceChildren();
  const active=rows.find(r=>handoffKey(r)===selected)||rows[0];
  if(!active){
    box.append(div("pad",small(group.length?"沒有符合條件的任務。":"尚無逐項任務或可核實回報。")));
    detail.append(node("h2",repoName||"本機交接"),small("專案摘要或總數不作為逐項狀態。"));
    const availability=feed.coverage?.[repoName]?.source;
    detail.append(small(availability==="missing"?"尚未找到可核對的逐項任務帳本或狀態回報。":
      availability==="individual_report"?"目前只找到個別任務回報，尚無持續更新的逐項任務帳本。":
      availability==="plan_only"?"目前只有計畫，尚無逐項執行回報。":
      availability==="summary_only"?"目前只有專案交付摘要，尚無逐項任務代號。":"目前沒有符合條件的列。"));
    projectNotes(repoName,detail);
    const notes=detail.querySelector("details");if(notes)notes.open=true;
    return;
  }
  const keep=selected===handoffKey(active);selected=handoffKey(active);
  for(const r of rows){
    const k=handoffState(r,now),btn=button("",()=>{selected=handoffKey(r);list()},"item"+(r===active?" selected":""));
    const label=r.plan_no?(r.list_name||"下一輪")+" · "+r.plan_no:r.code.startsWith("delivery-")?"本輪實作":r.code;
    const badges=repoPage==="pr"?statusOf(r).map(name=>pill(name,prLabelColor(name))):[pill(handoffLabels[k],handoffColor(k))];
    btn.append(div("spread",small(r.members?.join("、")||r.repo),div("row",...badges)),
      r.title.length>68?r.title.slice(0,66)+"…":r.title,
      small(label+(r.observed?" · "+date(r.observed):"")+(repoPage==="pr"&&prReadDate(r)?" · 資料 "+date(prReadDate(r)):"")));
    box.append(btn);
  }
  box.scrollTop=keep?prev:0;
  const r=active,k=handoffState(r,now);
  const availability=feed.coverage?.[repoName]?.source;
  if(availability==="individual_report")detail.append(small("來源範圍　目前只有個別任務回報，尚無持續更新的逐項任務帳本。"));
  if(availability==="plan_only")detail.append(small("來源範圍　目前只有逐項計畫，沒有可核對的執行回報。"));
  if(availability==="summary_only")detail.append(small("來源範圍　目前只有交付摘要，尚無逐項任務代號。"));
  detail.append(div("spread",small(r.repo),repoPage==="pr"?div("row",...prLabels(r).map(name=>pill(name,prLabelColor(name)))):pill(handoffLabels[k],handoffColor(k))),
    node(r.title.length>80?"p":"h2",r.title),node("code",r.code+(r.versions>1?" · "+r.versions+" 版稿件":"")));
  if(repoPage==="pr"){
    detail.append(small("GitHub 狀態 · "+(r.pr_state||"未知")+" · 檢查 "+(r.checks||"未知")+" · 合併狀態 "+(r.mergeable||"未知")),
      small("PR 資料時間 · "+(prReadDate(r)?date(prReadDate(r)):"未知")));
  }
  if(k==="last")detail.append(div("note",(r.offline?"來源離線":"已過期或時間無法核對")+" · 原為"+
    priorLabel(r)));
  if(names[r.provider]||r.attempt)detail.append(small((names[r.provider]||"未知平台")+" · 嘗試 "+taskAttemptValue(r)));
  if(r.members)detail.append(small(r.list_name+" · 第 "+r.plan_no+" 項 · "+r.members.join("、")+
    (r.members.length>1?" · 各 Repo 共用，全表只計一次":"")));
  if(r.metric)detail.append(div("subbox",node("strong",r.metric)));
  if(r.observed)detail.append(small((r._run_guard_private?"收尾時間　":"來源觀測　")+date(r.observed)+(r.until?"　有效至 "+date(r.until):"")));
  if(r.registered)detail.append(small("防重登記　"+date(r.registered)+(r.state==="registered"?" · 登記不代表已開工":"")));
  if(r.checked_at)detail.append(small("本機核對　"+date(r.checked_at)+" · 核對時間不延長回報時效"));
  if(r.changes){
    const refs=r.changes.map(s=>s.match(/^([A-Za-z0-9_.-]+) #(\d+) · /)).filter(Boolean);
    livePulls(detail,refs.map(m=>[m[1],Number(m[2])]));
    detail.append(more("原核對紀錄",...r.changes.map(s=>div("choice",node("code",s)))));
  }
  if(r.acceptance){
    const a=r.acceptance;
    detail.append(div("subbox",small(a.by+" · "+date(a.at)+" · 第 "+a.ordinal+" 筆"),
      node("p",a.summary),small((a.revision.length===40?"交付提交　":"交付證據　")+a.revision)));
  }
  if(r.blocker)detail.append(div("note",r.blocker));
  if(r.next||(!r.acceptance&&r.plan))detail.append(node("p","下一步　"+(r.next||r.plan)));
  else if(r.state==="blocked")detail.append(small("未提供解鎖條件。"));
  if(r.note)detail.append(small((r.acceptance?"原回報　":"")+r.note));
  if(r._run_guard_private&&r.timeline?.length)detail.append(more("較早收尾紀錄 · "+r.timeline.length+" 筆",
    ...r.timeline.map(e=>div("subbox",small(date(e.observed)),small(e.state)))));
  if(r.previous)detail.append(more("較早嘗試 · "+r.previous.length+" 筆",...r.previous.map(p=>
    div("stack",node("strong",p.code+"　"+handoffLabels[handoffState(p,now)]),small(p.blocker||p.title),...p.refs.map(handoffRef)))));
  if(r.not_run?.length)detail.append(small((r.acceptance?"驗收範圍　":"未執行　")+r.not_run.join("、")));
  if(data.links[r.code]&&data.reports.tasks[r.code]?.[0]?.repo===r.repo)
    detail.append(small("舊關聯紀錄（僅歷史文字，未核對版本）　"+data.links[r.code]));
  detail.append(more("逐筆來源 · "+r.refs.length+" 筆",...r.refs.map(handoffRef)));
  projectNotes(repoName||r.repo,detail);
  detail.dataset.handoff=selected;
  if(oldKey===selected)for(const d of detail.querySelectorAll("details"))
    d.open=expanded.has(d.querySelector("summary").textContent.split(" · ")[0]);
};
