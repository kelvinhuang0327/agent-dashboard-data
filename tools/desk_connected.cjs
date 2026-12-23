// Connected Codex client adapters. No system automation, credentials, HTTP or timers.
// Supply handles from the active tool session only for the specific approved requests.
const freshRequest = row => /^[0-9a-f]{32}$/.test(row.request) &&
  row.text.includes('"request":"' + row.request + '"') && Date.now() < Date.parse(row.until);

const sentRequests = new Set();
async function sendCodex(row, sendMessage) {
  if (row.provider !== "codex" || !freshRequest(row) || sentRequests.has(row.request)) return "stopped";
  sentRequests.add(row.request);
  const result = await sendMessage({threadId: row.thread, prompt: row.text});
  return result && !result.isError ? "submitted" : "uncertain";
}

function desktopSender() {
  const taken = new Set();
  const ax = target => target.getAXState({emit: false, disableDiffing: true});
  const lines = state => state.split("\n").map(l => l.trim());
  const id = line => Number(line.split(" ")[0]);

  function current(state, row) {
    const windows = lines(state).filter(l => /^\d+ (HTML 內容|HTML content).*URL: /.test(l));
    if (windows.length !== 1 || !windows[0].includes("總管 - ")) return false;
    const url = windows[0].split("URL: ")[1];
    if(row.provider === "gemini")
      return /^127\.0\.0\.1:\d+\/c\//.test(url) && url.split("?")[0].endsWith("/c/"+row.thread);
    return url === "claude.ai/epitaxy/"+row.thread;
  }

  async function pending(desk) {
    let state = await ax(desk);
    const marker = "指定對話送審內容";
    if (!state.includes(marker)) {
      const control = lines(state).filter(l => /^\d+ summary 桌面待送內容（僅本機）, Value: off$/.test(l));
      if(control.length !== 1) return [];
      await desk.click(id(control[0]));
      state = await ax(desk);
    }
    const field = lines(state).filter(l => l.includes(marker) && l.includes("Value: ["));
    if(field.length !== 1) return [];
    return JSON.parse(field[0].slice(field[0].indexOf("Value: [")+7));
  }

  return async function send(desk, app, approved) {
    if(!["claude1","claude2","gemini"].includes(approved.provider) || !freshRequest(approved) ||
       taken.has(approved.request)) return "stopped";
    const same = r => ["request","provider","thread","text","until"].every(k=>r[k]===approved[k]);
    if((await pending(desk)).filter(same).length !== 1) return "stopped";
    const r = approved, ag = r.provider === "gemini";
    let focused = false;
    for(let attempt=0; attempt<2; attempt++) {
      const state = await ax(app);
      if(!current(state,r) || state.includes(r.request) || !freshRequest(r)) return "stopped";
      if(ag && !state.includes("Ask anything, @ to mention, / for actions")) return "draft";
      const input = lines(state).filter(l => ag ? /^\d+ .*\(settable\) Message input$/.test(l) :
        /^\d+ .*\(settable\) Prompt, .*Value:$/.test(l));
      if(input.length !== 1) return "draft";
      await app.click(id(input[0]));
      const next = await ax(app);
      if(!current(next,r) || next.includes(r.request)) return "stopped";
      if(lines(next).some(l => l.startsWith("The focused UI element is ") && l.includes("(settable)") &&
         (ag ? l.endsWith("Message input") && next.includes("Ask anything, @ to mention, / for actions") :
                /Prompt, .*Value:$/.test(l)))) {focused=true;break}
    }
    if(!focused || !freshRequest(r)) return "stopped";
    taken.add(r.request);
    await app.paste(r.text);
    const after = await ax(app);
    const buttons = lines(after).filter(l => /^\d+ (?:按鈕|button) Send(?: message)?$/.test(l));
    const exact = after.split("\n").some((line,index,all) => line.includes("(settable)") &&
      all.slice(index,index + r.text.split("\n").length).join("\n").trimEnd().endsWith("Value: "+r.text));
    if(!current(after,r) || !exact || buttons.length!==1 || !freshRequest(r)) return "draft";
    await app.click(id(buttons[0]));
    const final = await ax(app);
    return current(final,r) && final.includes(r.request) &&
      !lines(final).some(l=>l.includes("(settable)") && l.includes(r.request)) ? "submitted" : "uncertain";
  };
}

if(typeof module !== "undefined") module.exports={desktopSender,sendCodex};
