"use strict";
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.DashDecisionLinkModel = api;
})(typeof window === "undefined" ? globalThis : window, function () {
  const PIN = /^sha256:[0-9a-f]{64}$/;
  const SHA_HEX = /^[0-9a-f]{64}$/;
  const verified = (link) => link && link.state === "linked" && link.evidence_verified === true &&
    typeof link.evidence_ref === "string" && PIN.test(link.evidence_ref) &&
    typeof link.evidence_summary_sha256 === "string" && SHA_HEX.test(link.evidence_summary_sha256) &&
    link.evidence_ref.slice(7) === link.evidence_summary_sha256;
  const taskKey = (row) => {
    if (!row || row.kind && row.kind !== "task") return null;
    if (typeof row.repo !== "string" || !row.repo.trim() || row.repo.trim() !== row.repo) return null;
    const code = row.code || row.task_id;
    if (typeof code !== "string" || !code.trim() || code.trim() !== code) return null;
    if (!Number.isInteger(row.attempt) || row.attempt < 1) return null;
    return `${row.repo}\u001f${code}\u001f${row.attempt}`;
  };
  const taskIdentity = (row) => {
    const code = row && (row.code || row.task_id);
    return taskKey(row) ? { repo: row.repo, code, attempt: row.attempt } : null;
  };
  const matchingForTask = (task, associations) => {
    const key = taskKey(task);
    return key ? (associations || []).filter((a) => taskKey(a) === key) : [];
  };
  const matchingForDecision = (decision, associations) =>
    (associations || []).filter((a) => verified(a) && a.decision_id === decision.id &&
      a.ruling_version === decision.version && taskKey(a));
  const associationState = (task, decisions, associations) => {
    const key = taskKey(task);
    if (!key) return { state: "missing", reason: "task_attempt_missing" };
    const candidates = matchingForTask(task, associations);
    if (!candidates.length) return { state: "missing", reason: "no_explicit_current_link" };
    if (candidates.length !== 1) return { state: "ambiguous", reason: "multiple_links_for_task" };
    const link = candidates[0];
    if (link.state !== "linked") return { state: link.state || "unmatched", reason: link.reason || "link_not_current" };
    if (!verified(link)) return { state: "unverified", reason: "independent_evidence_not_verified" };
    const decision = (decisions || []).filter((d) => d && d.id === link.decision_id);
    if (decision.length !== 1) return { state: "unmatched", reason: "decision_missing_or_ambiguous" };
    if (decision[0].version !== link.ruling_version) return { state: "stale", reason: "ruling_version_mismatch" };
    return { state: "linked", link, decision: decision[0] };
  };
  const previewAssociation = (task, decision, evidenceRef, allTasks, allDecisions) => {
    const key = taskKey(task);
    if (!key) return { ok: false, reason: "task_repo_code_positive_attempt_required" };
    if ((allTasks || []).filter((row) => taskKey(row) === key).length !== 1)
      return { ok: false, reason: "task_identity_missing_or_ambiguous" };
    if (!decision || typeof decision.id !== "string" || !decision.id || typeof decision.version !== "string" || !decision.version)
      return { ok: false, reason: "decision_id_and_version_required" };
    if ((allDecisions || []).filter((row) => row && row.id === decision.id).length !== 1)
      return { ok: false, reason: "decision_missing_or_ambiguous" };
    if (typeof evidenceRef !== "string" || !PIN.test(evidenceRef)) return { ok: false, reason: "pinned_evidence_required" };
    return { ok: true, preview_only: true, evidence_verified: false,
      repo: task.repo, code: task.code || task.task_id, attempt: task.attempt,
      decision_id: decision.id, ruling_version: decision.version, evidence_ref: evidenceRef };
  };
  const ownerAction = (decision) => decision && decision.owner_action_required === true;
  return { taskKey, taskIdentity, matchingForTask, matchingForDecision, associationState,
    previewAssociation, ownerAction };
});
