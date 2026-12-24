"use strict";
// Both views operate on the already deduplicated and time-classified DeskFocus rows.
(function (root) {
  const known = value => typeof value === "string" && !["","—","未知","unknown","null","undefined"].includes(value.trim().toLowerCase());
  const DAY_MS = 86400000;
  const asText = value => String(value ?? "").trim();
  const parseTimestamp = value => Number.isFinite(Date.parse(value)) ? Date.parse(value) : null;
  function parseDateBound(value, isEnd) {
    const text = asText(value);
    if (!text) return null;
    if (/^\d{4}-\d{2}-\d{2}$/.test(text)) {
      const suffix = isEnd ? "T23:59:59.999+08:00" : "T00:00:00.000+08:00";
      const ms = Date.parse(text + suffix);
      return Number.isFinite(ms) ? ms : null;
    }
    return parseTimestamp(text);
  }


  function select(rows, classified, options, now) {
    const {platform, executor, freshness, from, to, key, desc} = options;
    const start = parseDateBound(from, false), end = parseDateBound(to, true);
    const matches = (v, filter) => !filter || (filter === "未知" ? !known(v) : filter === v);
    const filtered = rows.filter(r => {
      if (!matches(r.provider, platform) || !matches(r.executor, executor)) return false;
      const at = parseTimestamp(r.observed), state = classified.get(r).state;
      if (start !== null && (at === null || at < start)) return false;
      if (end !== null && (at === null || at > end)) return false;
      if (freshness === "missing") return at === null;
      if (freshness === "last") return state === "last";
      if (freshness === "fresh") return at !== null && at <= now && state !== "last" && parseTimestamp(r.until) > now;
      if (freshness === "week") return at !== null && at <= now && now - at <= 7 * DAY_MS;
      return true;
    });
    if (!key) return filtered;
    const compare = new Intl.Collator("zh-Hant", {numeric:true, sensitivity:"base"}).compare;
    const value = r => key === "state" ? classified.get(r).state : r[key];
    return filtered.sort((a,b) => {
      const x=value(a), y=value(b);
      if (!known(x) || !known(y)) return Number(known(y))-Number(known(x));
      return (desc ? -1 : 1) * (key === "observed" ? Date.parse(x)-Date.parse(y) : compare(x,y));
    });
  }
  function metrics(rows, classified) {
    const totals = {count:0, accepted:0, historical_accepted:0, blocked:0, withdrawn:0, excluded:0, archived:0,
      by_current_state:{}, by_historical_state:{}};
    for (const r of rows) {
      if ((r.kind || "task") !== "task") { totals.excluded++; continue; }
      if (r.state === "withdrawn") { totals.withdrawn++; continue; }
      totals.count++;
      if (r.archived) totals.archived++;
      const item = classified.get(r);
      const state = item.state;
      const historical = item.original_state || item.raw_state || state;
      totals.by_current_state[state] = (totals.by_current_state[state] || 0) + 1;
      totals.by_historical_state[historical] = (totals.by_historical_state[historical] || 0) + 1;
      if (historical === "accepted" && (r.archived || state === "last")) totals.historical_accepted++;
      if (state === "accepted" && !r.archived) totals.accepted++;
      if (state === "blocked") totals.blocked++;
    }
    return totals;
  }
  function byKind(rows, classified) {
    const kinds = {task:[], plan:[], summary:[]};
    for (const row of rows) {
      const kind = row.kind || "task";
      if (Object.prototype.hasOwnProperty.call(kinds, kind)) kinds[kind].push(row);
    }
    return Object.fromEntries(Object.entries(kinds).map(([kind, items]) => {
      const counts = {count:0, withdrawn:0, by_current_state:{}, by_historical_state:{}};
      for (const row of items) {
        const item = classified.get(row);
        const current = item?.state || row.state || "unknown";
        const historical = item?.original_state || item?.raw_state || current;
        if (kind === "task" && current === "withdrawn") {
          counts.withdrawn++;
          continue;
        }
        counts.count++;
        counts.by_current_state[current] = (counts.by_current_state[current] || 0) + 1;
        counts.by_historical_state[historical] = (counts.by_historical_state[historical] || 0) + 1;
      }
      return [kind, counts];
    }));
  }
  function isPriority(item) {
    return Boolean(item && (item.owner_action_required || item.needs_attention ||
      ["running", "reported", "failed", "unverified", "refuted", "blocked", "incomplete", "conflict", "not_run"].includes(item.state)));
  }
  function byRepo(rows, classified) {
    const groups = new Map();
    for (const r of rows) {
      if (!groups.has(r.repo)) groups.set(r.repo, []);
      groups.get(r.repo).push(r);
    }
    return Array.from(groups, ([repo, items]) => [repo, metrics(items, classified)])
      .sort(([a],[b]) => a.localeCompare(b));
  }
  const api = {select, metrics, byKind, byRepo, known, isPriority};
  if (typeof module === "object" && module.exports) module.exports=api;
  else root.DeskList=api;
})(globalThis);
