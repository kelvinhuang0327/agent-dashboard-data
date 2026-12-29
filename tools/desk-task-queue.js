"use strict";
// Local page only: who issued each task, what it does, its state and the next action.
(function(){
const TAB="queue";
const labels={unstarted:"可以開工",claimed:"已認領 · 稿子未出",running:"進行中",quiet:"久未更新",
  merged:"PR 已合併 · 沒有結案",done:"已完成",partial:"部分完成",blocked:"受阻",failed:"失敗",
  superseded:"已有接手",withdrawn:"已撤回",unknown:"結果不明"};
const tones={unstarted:"good",running:"good",done:"good",blocked:"bad",failed:"bad",partial:"warn",quiet:"warn",claimed:"warn"};
const actors={owner:"你",agent:"等新對話接手",planner:"出題者",check:"先確認原對話"};
const groupOf=r=>r.state==="unstarted"?"ready":r.state==="running"?"running":
  r.who==="owner"?"owner":["agent","check","planner"].includes(r.who)?"waiting":"ended";
const groups={owner:"需要你處理",ready:"可以開工",running:"進行中",waiting:"停住 · 沒人接",ended:"已結束"};
const empty={owner:"目前沒有需要你處理的任務。",ready:"目前沒有等著開工的任務。",running:"目前沒有進行中的任務。",
  waiting:"目前沒有停住的任務。",ended:"最近沒有結束的任務。",notices:"目前沒有規劃公告。"};
let view="owner", issuer="", text="", selected="", notice="", listed="", shown={};
const feed=()=>packet?.private?.task_queue;
const keyOf=r=>r.run||r.code;
const when=value=>value?date(value):"未記錄";
const who=r=>r.issuer||"未記錄";
const issuedBy=r=>who(r)+(r.inherited?"（沿用前一棒）":"");

function copyText(value){
  const area=node("textarea");
  area.value=value;area.readOnly=true;area.style.position="fixed";area.style.top="0";area.style.opacity="0";
  document.body.append(area);area.focus();area.select();
  let done=false;
  try{done=document.execCommand("copy")}catch{done=false}
  area.remove();
  return done;
}
function matches(r){
  return (!issuer||who(r)===issuer)&&(!text.trim()||
    [r.code,r.run,r.title,r.topic,r.why,r.goal,r.action,r.reason,who(r),...(r.also||[])]
      .join(" ").toLowerCase().includes(text.trim().toLowerCase()));
}
function openRow(code){
  const row=feed().rows.find(r=>keyOf(r)===code);
  if(!row){$("message").textContent="「"+code+"」不在最近 "+feed().days+" 天的清單內。";return}
  $("message").textContent="";
  view=groupOf(row);issuer="";text="";selected=keyOf(row);draw();
}
// A refresh keeps the detail that is being read, unless its own record changed.
function keep(key){
  const box=$("detail"), same=shown.key===key&&shown.first&&box.children[0]===shown.first;
  if(!same)shown={key};
  return same;
}
const drawn=()=>{shown.first=$("detail").children[0]};
function detail(r){
  const box=$("detail");
  if(keep(r?JSON.stringify(r):""))return;
  if(!r){box.replaceChildren(small("選擇一筆任務查看內容與下一步。"));drawn();return}
  const next=div("subbox stack",node("strong","下一步"+(actors[r.who]?" · "+actors[r.who]:"")),
    node("p",r.action||"沒有待辦動作。"));
  const source=div("subbox stack",
    small("出題者　"+issuedBy(r)+(r.issued?"　·　認領 "+when(r.issued):"")),
    small("執行者　"+(r.run?(r.platform||"未記錄")+(r.conversation?" · 對話 "+r.conversation:""):"還沒開工")+
      (r.started?"　·　開始 "+when(r.started):"")),
    small(r.finished?"結案　"+when(r.finished):r.last?"最後寫入進度　"+when(r.last):"尚無執行紀錄"),
    ...(r.pr?[small("PR　#"+r.pr)]:[]));
  const items=[div("spread",pill(labels[r.state]||r.state,tones[r.state]||""),small(r.code)),node("h2",r.title||r.code),next,source];
  if(r.reason&&r.reason!==r.action)items.push(div("subbox stack",node("strong","停止原因"),node("p",r.reason)));
  if(r.why||r.topic||r.goal)items.push(div("stack",node("h3","執行內容"),
    ...(r.why?[node("p",r.why)]:[]),...(r.topic&&r.topic!==r.title?[small("題目　"+r.topic)]:[]),
    ...(r.goal?[small("目標代號　"+r.goal)]:[])));
  const chain=[["前一棒",r.parent],["接手",r.successor]].filter(([,code])=>code);
  if(chain.length)items.push(div("row",...chain.map(([name,code])=>button(name+"　"+code,()=>openRow(code)))));
  if(r.also?.length)items.push(small("同一件工作的其他題號　"+r.also.join("、")));
  if(r.content){
    const note=small("");
    items.push(div("row",...(r.state==="unstarted"?[button("複製整份稿",()=>{
      note.textContent=copyText(r.content)?"已複製，請貼到新對話。":"無法自動複製，請展開全文後手動選取。";
    },"main"),note]:[])),more("完整稿 · "+r.content.length+" 字",node("pre",r.content)));
  }
  if(r.draft)items.push(small("稿子檔案　"+r.draft));
  box.replaceChildren(...items);drawn();
}
function noticeView(list,q){
  const rows=q.notices?.rows||[];
  const keyFor=n=>JSON.stringify([n.title,n.body]);
  const show=(n,b)=>{for(const x of list.querySelectorAll(".selected"))x.classList.remove("selected");
    b.classList.add("selected");notice=n.title;
    if(!keep(keyFor(n))){$("detail").replaceChildren(node("h2",n.title),node("pre",n.body));drawn()}};
  let open=null;
  list.replaceChildren(...rows.filter(n=>!text.trim()||(n.title+" "+n.body).toLowerCase().includes(text.trim().toLowerCase()))
    .map(n=>{const b=button("",()=>show(n,b),"item");b.append(node("strong",n.title));if(n.title===notice)open=[n,b];return b}));
  if(!list.children.length)list.append(div("pad",small(empty.notices)));
  if(open)return show(...open);
  if(!keep("notices")){$("detail").replaceChildren(small("公告來自 "+(q.notices?.file||"共用清單")+"，選擇一則查看全文。"));drawn()}
}
function rowsView(list,rows){
  const buttons=rows.map(r=>{
    const b=button("",()=>{selected=keyOf(r);
      for(const x of list.querySelectorAll(".selected"))x.classList.remove("selected");
      b.classList.add("selected");detail(r)},"item"+(keyOf(r)===selected?" selected":""));
    b.append(div("spread",pill(labels[r.state]||r.state,tones[r.state]||""),small(when(r.moment))),
      node("strong",r.title||r.code),small(r.code+" · 出題 "+who(r)+(r.platform?" · 執行 "+r.platform:"")),
      ...(r.action&&!["running","superseded"].includes(r.state)?[small("下一步"+(actors[r.who]?" · "+actors[r.who]:"")+"："+
        (r.action.length>70?r.action.slice(0,68)+"…":r.action))]:[]));
    return b;
  });
  list.replaceChildren(...buttons);
  if(!rows.length)list.append(div("pad",small(issuer||text.trim()?"沒有符合條件的任務。":empty[view])));
  detail(rows.find(r=>keyOf(r)===selected));
}
function page(){
  const q=feed(), bar=$("filters"), list=$("list");
  const active=document.activeElement, focused=active?.id==="queue-search", at=focused?active.selectionStart:0;
  const place=JSON.stringify([view,issuer,text]), scroll=place===listed?list.scrollTop:0;
  listed=place;
  $("work").hidden=!q||Boolean(q.error);
  if(!q||q.error){
    $("counts").append(div("box pad",node("p",q?.error||"這個看板沒有設定共用清單來源。")));return;
  }
  const visible=q.rows.filter(matches), counts={};
  for(const r of visible)counts[groupOf(r)]=(counts[groupOf(r)]||0)+1;
  const cards=div("stats");
  for(const [key,label] of Object.entries(groups)){
    const b=button(label,()=>{view=key;selected="";draw()},view===key?"active":"");
    b.append(node("b",counts[key]||0));cards.append(b);
  }
  $("counts").append(cards,small("最近 "+q.days+" 天 · 專案 "+(q.repo||"未記錄")+" · 主線 "+(q.main||"無法讀取")+
    " · 狀態取自認領、稿子與結案紀錄，看板只讀不改。"),...(q.warnings||[]).map(small));
  const pick=node("select");pick.setAttribute("aria-label","出題者");
  const issuers=[...new Set(q.rows.map(who))].sort((a,b)=>a.localeCompare(b,"zh-Hant"));
  if(issuer&&!issuers.includes(issuer))issuers.push(issuer);
  for(const name of ["",...issuers]){const o=node("option",name||"所有出題者");o.value=name;pick.append(o)}
  pick.value=issuer;pick.onchange=()=>{issuer=pick.value;selected="";draw()};
  const search=node("input");search.type="search";search.id="queue-search";search.value=text;
  search.placeholder="搜尋題號、內容或下一步";search.setAttribute("aria-label","搜尋共用清單");
  search.oninput=()=>{text=search.value;draw()};
  const notices=button("規劃公告 "+(q.notices?.rows?.length||0),()=>{view=view==="notices"?"owner":"notices";selected="";notice="";draw()},
    view==="notices"?"active":"");
  bar.replaceChildren(pick,search,notices,
    ...(issuer||text?[button("清除篩選",()=>{issuer="";text="";draw()})]:[]));
  if(view==="notices")noticeView(list,q);
  else rowsView(list,visible.filter(r=>groupOf(r)===view));
  list.scrollTop=scroll;
  if(focused){search.focus();search.setSelectionRange(at,at)}
}
panel.pages={...panel.pages,[TAB]:page};
panel.pageStamp=name=>{
  if(name!==TAB)return false;
  $("stamp").textContent="本機紀錄 · 看板開啟時自動更新 · 台北時間";
  $("age").replaceChildren(pill("僅本機 · 唯讀","good"));
  return true;
};
// Keep this page next to the task list; object order is the tab order.
titles[TAB]="共用清單";
for(const key of ["sources","settings"])if(titles[key]){const label=titles[key];delete titles[key];titles[key]=label}
})();
