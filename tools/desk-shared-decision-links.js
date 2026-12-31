"use strict";
(function (root, factory) {
  const api = factory(root.DashDecisionLinkModel);
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.DashSharedDecisionLinks = api;
})(typeof window === "undefined" ? globalThis : window, function (model) {
  function renderTaskLinks(container, task, decisions, associations, navigateDecision, document = globalThis.document) {
    container.replaceChildren();
    const state = model.associationState(task, decisions, associations);
    if (state.state !== "linked") {
      const message = document.createElement("p");
      message.textContent = state.reason === "task_revision_required" ? "任務版本缺件，關聯待重新核對。" :
        state.reason === "task_revision_mismatch" ? "任務版本已變更，關聯待重新核對。" :
        state.state === "stale" ? "裁定版本已變更，關聯待重新核對。" :
        state.state === "unverified" ? "證據原件尚未核實，只能預覽關聯。" : "沒有可核對的同版裁定關聯。";
      container.append(message);
      if (state.state === "missing") {
        const missing = !model.taskKey(task) ? "建立關聯缺少任務 Repo、代號或正整數嘗試次數。" :
          "建立關聯缺少已核實的裁定版本與公開證據固定點。";
        const note = document.createElement("p"); note.textContent = missing; container.append(note);
      }
      const staleLink = model.matchingForTask(task, associations)[0];
      const staleDecision = staleLink && (decisions || []).find((item) => item.id === staleLink.decision_id);
      if (staleDecision && state.reason === "ruling_version_mismatch")
        appendDecision(container, staleDecision, staleLink, document);
      return state;
    }
    const button = document.createElement("button"); button.type = "button";
    button.textContent = `關聯裁定 ${state.decision.id} · ${state.link.ruling_version}`;
    button.addEventListener("click", () => navigateDecision({ tab: "decisions", decision_id: state.decision.id }));
    container.append(button);
    appendDecision(container, state.decision, state.link, document);
    return state;
  }
  function appendDecision(container, decision, link, document) {
    const option = value => {
      if (!value) return null;
      const match = (decision.options || []).find(item => item.id === value);
      return match?.label || value;
    };
    const fields = [
      ["問題", decision.question],
      ["建議", option(decision.recommendation)],
      ["結果", option(decision.result)],
      ["依據", Array.isArray(decision.evidence) ? decision.evidence.join("、") : decision.evidence],
      ["下一步", decision.next_step],
      ["狀態", decision.status],
      ["版本", decision.version],
    ];
    for (const [label, value] of fields) {
      const line = document.createElement("p");
      line.textContent = `${label}：${typeof value === "string" && value.trim() ? value : "未提供"}`;
      container.append(line);
    }
    if (link?.ruling_version && link.ruling_version !== decision.version) {
      const stale = document.createElement("p");
      stale.textContent = `關聯版本 ${link.ruling_version} 與目前裁定版本不符，需重新核對。`;
      container.append(stale);
    }
  }
  function renderDecisionLinks(container, decision, taskRows, associations, navigateTask, document = globalThis.document) {
    container.replaceChildren();
    const linked = model.matchingForDecision(decision, associations).filter((link) => {
      const matches = taskRows.filter((task) => model.taskKey(task) === model.taskKey(link));
      return matches.length === 1 && matches[0].revision === link.revision;
    });
    if (!linked.length) {
      const message = document.createElement("p"); message.textContent = "沒有可核對的同版任務關聯。";
      container.append(message); return [];
    }
    linked.forEach((link) => {
      const button = document.createElement("button"); button.type = "button";
      button.textContent = `相關任務 ${link.repo} · ${link.code} · attempt ${link.attempt}`;
      button.addEventListener("click", () => navigateTask({ tab: "tasks", task: model.taskIdentity(link) }));
      container.append(button);
    });
    return linked;
  }
  return { renderTaskLinks, renderDecisionLinks };
});
