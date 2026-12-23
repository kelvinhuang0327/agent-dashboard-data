"use strict";

(function attach(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.DeskPrivatePR = api;
})(typeof globalThis === "object" ? globalThis : this, function createDeskPrivatePR() {
  function install({root, focus, list, kinds, redraw}) {
    if (!root || !focus || typeof focus.partition !== "function" || !list || typeof list.metrics !== "function" ||
        !list.byRepo || !kinds || typeof redraw !== "function") {
      throw new TypeError("DeskPrivatePR.install expects dashboard helpers");
    }
    kinds.pr = "PR";

    const partition = focus.partition;
    root.DeskFocus = {...focus, partition:(rows, now) => {
      const result = partition(rows, now);
      for (const [name, items] of Object.entries(result.categories)) {
        if (name === "unflagged") continue;
        const keep = items.filter(item => item.row?.kind !== "pr");
        const prs = items.filter(item => item.row?.kind === "pr");
        result.categories.pr = [...(result.categories.pr || []), ...prs];
        result.counts.pr = result.categories.pr.length;
        result.counts[name] -= prs.length;
        result.categories[name] = keep;
      }
      result.focus_count = result.counts.owner_action_required + result.counts.needs_verification;
      return result;
    }};

    const metrics = list.metrics;
    const byRepo = list.byRepo;
    root.DeskList = {...list,
      metrics:(rows, classified) => metrics(rows.filter(row => row.kind !== "pr"), classified),
      byRepo:(rows, classified) => byRepo(rows.filter(row => row.kind !== "pr"), classified)};
    redraw();
  }

  return Object.freeze({install});
});
