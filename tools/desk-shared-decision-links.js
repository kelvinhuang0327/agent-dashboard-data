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
      message.textContent = state.state === "stale" ? "裁定版本已變更，關聯待重新核對。" :
        state.state === "unverified" ? "證據原件尚未核實，只能預覽關聯。" : "沒有可核對的同版裁定關聯。";
      container.append(message); return state;
    }
    const button = document.createElement("button"); button.type = "button";
    button.textContent = `關聯裁定 ${state.decision.id} · ${state.link.ruling_version}`;
    button.addEventListener("click", () => navigateDecision({ tab: "decisions", decision_id: state.decision.id }));
    container.append(button); return state;
  }
  function renderDecisionLinks(container, decision, taskRows, associations, navigateTask, document = globalThis.document) {
    container.replaceChildren();
    const linked = model.matchingForDecision(decision, associations).filter((link) =>
      taskRows.filter((task) => model.taskKey(task) === model.taskKey(link)).length === 1);
    if (!linked.length) {
      const message = document.createElement("p"); message.textContent = "沒有可核對的同版任務關聯。";
      container.append(message); return [];
    }
    linked.forEach((link) => {
      const button = document.createElement("button"); button.type = "button";
      button.textContent = `相關任務 ${link.repo} · ${link.code} · attempt ${link.attempt}`;
      button.addEventListener("click", () => navigateTask({ tab: "tasks", task: { repo: link.repo, code: link.code, attempt: link.attempt } }));
      container.append(button);
    });
    return linked;
  }
  return { renderTaskLinks, renderDecisionLinks };
});
