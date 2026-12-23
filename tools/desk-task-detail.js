"use strict";
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.DashTaskDetail = api;
})(typeof window === "undefined" ? globalThis : window, function () {
  const UNKNOWN = "未提供";
  const safeEvidence = (value) => {
    if (typeof value !== "string") return null;
    if (/^(?:sha256:)?[a-f0-9]{64}$/.test(value)) return value;
    if (/^https:\/\/github\.com\/kelvinhuang0327\/agent-dashboard-data\/(?:commit\/[a-f0-9]{40}|(?:pull|issues)\/[1-9][0-9]*|actions\/runs\/[1-9][0-9]*|blob\/[a-f0-9]{40}\/[\w.-]+(?:\/[\w.-]+)*(?:#L\d+(?:-L\d+)?)?)$/.test(value))
      return value;
    return null;
  };
  const evidenceFor = (event) => {
    const values = Array.isArray(event.evidence) ? event.evidence.map((item) =>
      typeof item === "string" ? item : item && (item.ref || item.url)) : [];
    const safe = values.map(safeEvidence).filter(Boolean);
    if (!safe.length && typeof event.pin === "string") {
      const pin = safeEvidence(event.pin);
      if (pin) safe.push(pin);
    }
    return [...new Set(safe)];
  };
  const providers = {codex:"Codex",claude:"Claude",gemini:"Gemini",dot:"Dot",muse:"Muse","copilot-daemon":"Copilot Daemon"};
  function renderTimeline(container, events, options = {}) {
    const document = options.document || globalThis.document;
    const create = (tag, text, cls = "") => {
      const element = document.createElement(tag);
      element.className = cls;
      element.textContent = text;
      return element;
    };
    const stateLabel = options.stateLabel || ((value) => value || UNKNOWN);
    const ordered = [...(Array.isArray(events) ? events : [])].sort((a, b) => {
      const ta = Date.parse(a.observed_at || a.observed || "");
      const tb = Date.parse(b.observed_at || b.observed || "");
      return (Number.isFinite(ta) ? ta : 0) - (Number.isFinite(tb) ? tb : 0);
    });
    if (!ordered.length) {
      if (options.archived) {
        container.append(create("p", "歷史封存缺少逐次時間線；缺少時間、嘗試次數、平台、執行者、狀態變化、版本與公開證據。"));
        container.append(create("p", `最後已知狀態：${options.lastState || UNKNOWN} · 時間：${options.lastObserved || UNKNOWN}`));
      } else {
        container.append(create("p", "沒有可用的逐次時間線；缺少時間、嘗試次數、平台、執行者、狀態變化、版本與公開證據。"));
      }
      return;
    }
    let previous = null;
    for (const event of ordered) {
      const current = event.state || event.status || null;
      const observed = event.observed_at || event.observed;
      const provider = event.source_provider || event.provider;
      const attempt = Number.isInteger(event.attempt) && event.attempt > 0 ? String(event.attempt) : UNKNOWN;
      const evidence = evidenceFor(event);
      const item = document.createElement("div");
      item.className = "subbox";
      item.append(create("small", `時間：${observed ? (options.formatDate || ((x) => x))(observed) : UNKNOWN} · 第 ${attempt} 次 · 平台：${providers[provider] || provider || UNKNOWN}`));
      item.append(create("small", `執行者：${event.executor || UNKNOWN} · 狀態：${previous ? stateLabel(previous) : UNKNOWN} → ${stateLabel(current)}`));
      item.append(create("small", `版本：${event.revision || event.version || UNKNOWN}`));
      if (event.summary) item.append(create("p", `摘要：${event.summary}`));
      if (Array.isArray(event.not_run) && event.not_run.length) item.append(create("small", `未執行：${event.not_run.join("、")}`));
      const allEvidence = Array.isArray(event.evidence) ? event.evidence : [];
      const withheld = allEvidence.filter(value => !safeEvidence(typeof value === "string" ? value : value && (value.ref || value.url))).length;
      if (evidence.length) item.append(create("small", `可公開證據：${evidence.join("、")}`));
      if (withheld) item.append(create("small", `另有 ${withheld} 項未公開`));
      if (!evidence.length && !withheld) item.append(create("small", `可公開證據：${UNKNOWN}`));
      container.append(item);
      previous = current;
    }
  }
  return { renderTimeline, evidenceFor };
});
