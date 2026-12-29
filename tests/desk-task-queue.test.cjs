"use strict";
const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm"),path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../tools/desk-task-queue.js"),"utf8");
class El{constructor(tag){Object.assign(this,{tag,children:[],attributes:{},textContent:"",value:"",className:"",scrollTop:0});this.classList={add(){},remove(){}}}
  append(...x){this.children.push(...x)}replaceChildren(...x){this.children=x}setAttribute(k,v){this.attributes[k]=v}querySelectorAll(){return[]}focus(){}setSelectionRange(){}}
const text=e=>typeof e==="string"?e:e.textContent+" "+e.children.map(text).join(" ");
const walk=(e,out=[])=>{if(e instanceof El){out.push(e);e.children.forEach(x=>walk(x,out))}return out};
const row=(code,state,who,extra={})=>({code,run:code,state,who,issuer:"甲",title:code+" 題目",topic:"",why:"原因"+code,goal:"",action:"動作"+code,
  reason:"",also:[],content:"",draft:"",moment:"2026-01-03T00:00:00Z",...extra});
const rows=[row("A","partial","owner"),row("B","unstarted","owner",{content:"/fable-method 全文",run:""}),row("C","running",""),
  row("D","blocked","agent",{issuer:"乙"}),row("E","quiet","check"),row("F","claimed","planner"),row("G","done",""),row("H","superseded","",{successor:"A"})];
function host(queue){
  const ids={};const $=id=>ids[id]||=new El("div");
  const node=(tag,t="",cls="")=>Object.assign(new El(tag),{textContent:String(t),className:cls});
  const div=(cls,...x)=>{const e=node("div","",cls);e.append(...x);return e};
  const ctx={$,node,div,small:t=>node("small",t),pill:t=>node("span",t),button:(t,f,c="")=>Object.assign(node("button",t,c),{onclick:f}),
    more:(t,...x)=>{const e=node("details");e.append(node("summary",t),...x);return e},date:String,panel:{},document:{activeElement:null,body:new El("body")},
    titles:{home:"首頁",tasks:"任務清單",sources:"來源",settings:"設定"},packet:{private:{task_queue:queue}}};
  ctx.draw=()=>{$("counts").replaceChildren();ctx.panel.pages.queue()};
  vm.createContext(ctx);vm.runInContext(source,ctx);ctx.draw();
  const press=t=>walk($("counts")).concat(walk($("filters"))).find(e=>e.tag==="button"&&e.textContent.startsWith(t)).onclick();
  return {ctx,$,press};
}
const queue={rows,days:7,repo:"Example",main:"abc",warnings:[],notices:{file:"x",rows:[{title:"公告一",body:"內容一"}]}};
test("every task is in exactly one group",()=>{
  const {$}=host(queue);const n=$("counts").children[0].children.map(b=>Number(b.children[0].textContent));
  assert.deepEqual(n,[1,1,1,3,2]);assert.equal(n.reduce((a,b)=>a+b),rows.length);
});
test("the tab sits after the task list and before sources",()=>{
  assert.deepEqual(Object.keys(host(queue).ctx.titles),["home","tasks","queue","sources","settings"]);
});
test("a task shows issuer, content and next action; only a ready prompt can be copied",()=>{
  const {$,press}=host(queue);$("list").children[0].onclick();
  let shown=text($("detail"));for(const part of ["甲","原因A","動作A","下一步 · 你"])assert.ok(shown.includes(part),part);
  assert.ok(!shown.includes("複製整份稿"));press("可以開工");$("list").children[0].onclick();
  shown=text($("detail"));assert.ok(shown.includes("複製整份稿")&&shown.includes("/fable-method 全文"));
});
test("search narrows every group and notices open their text",()=>{
  const {$,press}=host(queue);const box=walk($("filters")).find(e=>e.id==="queue-search");box.value="乙";box.oninput();
  assert.equal($("counts").children[0].children[3].children[0].textContent,"1");
  press("清除篩選");press("規劃公告");$("list").children[0].onclick();assert.ok(text($("detail")).includes("內容一"));
});
test("a refresh keeps the reading position and the open text",()=>{
  const {ctx,$,press}=host(queue);press("可以開工");$("list").children[0].onclick();
  const first=$("detail").children[0];$("list").scrollTop=40;ctx.draw();
  assert.equal($("list").scrollTop,40);assert.equal($("detail").children[0],first);
  const next=structuredClone(queue);next.rows[1].action="新的下一步";ctx.packet={private:{task_queue:next}};ctx.draw();
  assert.ok(text($("detail")).includes("新的下一步"));
  press("進行中");assert.equal($("list").scrollTop,0);
  press("規劃公告");$("list").children[0].onclick();const open=$("detail").children[0];ctx.draw();
  assert.equal($("detail").children[0],open);
});
test("a damaged or missing source explains itself",()=>{
  assert.ok(text(host({error:"無法核對"}).$("counts")).includes("無法核對"));
  assert.ok(text(host(undefined).$("counts")).includes("沒有設定"));
});
test("the page never sends a command or builds markup from data",()=>{assert.doesNotMatch(source,/innerHTML|\bsend\(|postMessage/)});
