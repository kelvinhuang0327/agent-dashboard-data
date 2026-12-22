"use strict";
(function (root, factory) {
  const api = factory(root.DashDecisionLinkModel);
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.DashPrivateDecisionLinkPicker = api;
})(typeof window === "undefined" ? globalThis : window, function (model) {
  function mount(options) {
    const { container, tasks = [], decisions = [], currentTask = null, associations = [], document = globalThis.document } = options;
    if (!container || !document || !model) throw new Error("container, document and link model are required");
    container.replaceChildren();
    const heading = document.createElement("h3"); heading.textContent = "本機關聯預覽";
    const note = document.createElement("p");
    note.textContent = "只預覽明示的 Repo、代號、attempt、裁定版本與證據指紋；不寫入資料或提交裁定。";
    const taskPick = document.createElement("select"); taskPick.setAttribute("aria-label", "選擇任務與 attempt");
    const blankTask = document.createElement("option"); blankTask.value = ""; blankTask.textContent = "選擇 Repo／任務／attempt"; taskPick.append(blankTask);
    tasks.forEach((task, index) => {
      const option = document.createElement("option"); option.value = String(index);
      const identity = model.taskIdentity(task);
      option.textContent = identity ? `${identity.repo} · ${identity.code} · attempt ${identity.attempt}` :
        `${task.repo || "未知 Repo"} · ${task.code || task.task_id || "未知任務"} · attempt 未知（不可關聯）`;
      option.disabled = !identity; taskPick.append(option);
    });
    let currentTaskIndex = null;
    let currentTaskHint = "";
    if (currentTask) {
      const code = currentTask.code || currentTask.task_id;
      const hasAttempt = Number.isInteger(currentTask.attempt) && currentTask.attempt > 0;
      const matches = tasks.map((task, index) => ({ task, index })).filter(({ task }) =>
        task && task.repo === currentTask.repo && (task.code || task.task_id) === code &&
        (!hasAttempt || model.taskIdentity(task)?.attempt === currentTask.attempt));
      if (matches.length > 1) {
        currentTaskHint = "同一 Repo／任務有多筆候選，無法唯一確認 attempt；預覽已停用。";
      } else if (matches.length === 0) {
        currentTaskHint = "找不到唯一且完整的 task_feed 項目；預覽已停用。";
      } else if (!model.taskIdentity(matches[0].task)) {
        currentTaskHint = "目前任務缺少正整數 attempt；預覽已停用。";
      } else {
        currentTaskIndex = matches[0].index;
        currentTaskHint = "已預選唯一且具正整數 attempt 的目前任務。";
      }
    }
    if (currentTaskIndex !== null) taskPick.value = String(currentTaskIndex);
    else if (currentTask) taskPick.disabled = true;
    const taskHint = document.createElement("p"); taskHint.setAttribute("role", "status");
    taskHint.textContent = currentTaskHint;
    const decisionPick = document.createElement("select"); decisionPick.setAttribute("aria-label", "選擇裁定及版本");
    const blankDecision = document.createElement("option"); blankDecision.value = ""; blankDecision.textContent = "選擇裁定與版本"; decisionPick.append(blankDecision);
    decisions.forEach((decision, index) => {
      const option = document.createElement("option"); option.value = String(index);
      option.textContent = `${decision.id} · ${decision.version || "版本未知"}${model.ownerAction(decision) ? " · 需本人處理" : ""}`;
      option.disabled = !decision.version; decisionPick.append(option);
    });
    const evidence = document.createElement("input"); evidence.type = "text";
    evidence.setAttribute("aria-label", "公開證據 SHA-256 固定點");
    evidence.placeholder = "sha256: + 64 位小寫十六進位";
    const previewButton = document.createElement("button"); previewButton.type = "button"; previewButton.textContent = "產生本機預覽";
    previewButton.disabled = Boolean(currentTask && currentTaskIndex === null);
    const result = document.createElement("pre"); result.setAttribute("aria-live", "polite");
    previewButton.addEventListener("click", () => {
      if (!/^\d+$/.test(taskPick.value) || !/^\d+$/.test(decisionPick.value)) {
        result.textContent = JSON.stringify({ ok: false, reason: "task_and_decision_selection_required" }, null, 2);
        return;
      }
      const task = tasks[Number(taskPick.value)], decision = decisions[Number(decisionPick.value)];
      const candidate = model.previewAssociation(task, decision, evidence.value.trim(), tasks, decisions);
      const existing = task ? model.associationState(task, decisions, associations) : null;
      const view = { ...candidate, current_state: existing?.state || "unselected", current_reason: existing?.reason || null };
      result.textContent = JSON.stringify(view, null, 2);
      if (options.onPreview) options.onPreview(view);
    });
    container.append(heading, note, ...(currentTask ? [taskHint] : []), taskPick, decisionPick, evidence, previewButton, result);
    return { taskPick, decisionPick, evidence, previewButton, result };
  }
  return { mount };
});
