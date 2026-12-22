"use strict";

(function attach(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.DashTaskAttentionDetails = api;
})(globalThis, function createDashTaskAttentionDetails() {
  const text = value => typeof value === "string" ? value.trim() : "";
  const present = value => !["", "—", "未知", "unknown", "null", "undefined"].includes(text(value).toLowerCase());

  function ownerActionRows(focus) {
    return Array.isArray(focus?.categories?.owner_action_required)
      ? focus.categories.owner_action_required.map(item => item.row) : [];
  }

  function detailSections(row, classification) {
    if (!row || typeof row !== "object" || !classification || typeof classification !== "object") {
      throw new TypeError("detailSections expects a task row and its classification");
    }
    const sections = [];
    const state = text(classification.state) || "unknown";
    const original = text(classification.original_state || classification.raw_state || row.state) || "unknown";

    if (row.observed_date && row.date_precision === "day") {
      sections.push({
        key: "date_only",
        label: "來源日期",
        detail: `${text(row.observed_date)}（台北時間，未記錄時分）`,
        next: "這是日期精度資料，不代表已知精確回報時間。",
      });
    }

    if (state === "last") {
      const flags = classification.reason_flags || {};
      const causes = [];
      if (flags.offline) causes.push("來源離線");
      if (flags.expired) causes.push("回報已逾期");
      if (flags.time_anomaly) causes.push("時間異常");
      if (flags.missing_ttl) causes.push("缺少有效期限");
      if (flags.missing_observation) causes.push("缺少精確觀測時間");
      sections.push({
        key: "last_known",
        label: "最後已知狀態",
        detail: `原狀態：${original}；${causes.length ? causes.join("、") : "沒有新狀態證據"}`,
        next: "重新取得來源回報前，保留原時間與狀態，不顯示為正在執行。",
      });
    }

    const gaps = [
      ...(Array.isArray(classification.evidence_gaps) ? classification.evidence_gaps : []),
      ...(Array.isArray(classification.information_gaps) ? classification.information_gaps : []),
    ];
    for (const gap of gaps) {
      if (!gap || typeof gap !== "object") continue;
      const field = text(gap.field) || "待補資訊";
      sections.push({
        key: "metadata_gap",
        label: `缺少欄位：${field}`,
        detail: text(gap.reason) || "來源未提供可核對資料。",
        next: text(gap.next) || "向原來源補上此欄位及可追溯固定點。",
      });
    }

    const flags = classification.reason_flags || {};
    if (flags.blocker_incomplete) {
      const missing = [];
      if (!present(row.blocker)) missing.push("阻塞原因");
      if (!present(row.next)) missing.push("解除條件或下一步");
      sections.push({
        key: "blocker_incomplete",
        label: "阻塞缺件",
        detail: `缺少：${missing.join("、") || "阻塞證據"}。`,
        next: "由原回報者補明阻塞原因及可檢查的解除條件。",
      });
    }

    if (flags.owner_action_required === true || row.owner_action_required === true) {
      sections.push({
        key: "owner_action_required",
        label: "待本人處理",
        detail: "來源明確標記需要本人處理。",
        next: "由本人查看任務證據及所需裁定。",
      });
    }
    return sections;
  }

  const filterOptions = Object.freeze([
    { value: "owner_action_required", label: "待本人處理" },
    { value: "information_gaps", label: "一般資訊缺欄" },
    { value: "needs_verification", label: "狀態或驗收待查" },
    { value: "history", label: "歷史紀錄" },
  ]);

  return Object.freeze({ ownerActionRows, detailSections, filterOptions });
});
