"use strict";

const names = {codex: "Codex", claude: "Claude", gemini: "Gemini", dot: "Dot", muse: "Muse"};
const labels = {ALL: "全部", IN_PROGRESS: "進行中", BLOCKED: "阻塞", REPORTED: "已回報待驗",
    ACCEPTED: "已驗收", HISTORY: "最後已知", UNKNOWN: "未知"};

function statusAt(event, policy, now) {
    const start = Date.parse(event.observed_at);
    const published = Date.parse(event.published_at);
    const end = Math.min(start + policy.ttl_seconds * 1000,
        event.stale_at ? Date.parse(event.stale_at) : Infinity);
    let reason = "";
    if (policy.offline) reason = "來源離線";
    else if (!(now >= published && published >= start && Number.isFinite(end))) reason = "時間未確認";
    else if (now >= end) reason = "已過期";
    else if (event.state === "UNKNOWN") reason = "訊號不明";
    return {state: reason ? "HISTORY" : event.state, reason, end};
}

function mountBoard(data, demoTime) {
    const byId = id => document.getElementById(id);
    const node = (tag, text = "", css = "") => {
        const el = document.createElement(tag);
        el.className = css;
        el.textContent = text;
        return el;
    };
    const formatter = new Intl.DateTimeFormat("sv-SE", {
        timeZone: "Asia/Taipei", year: "numeric", month: "2-digit", day: "2-digit",
        hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"
    });
    const time = value => formatter.format(new Date(value));
    const tasks = Object.values(data.tasks);
    const events = tasks.flat().sort((a, b) => Date.parse(b.observed_at) - Date.parse(a.observed_at));
    if (events.length) {
        byId("stamp").textContent = time(events.reduce((t, e) => Math.max(t, Date.parse(e.published_at)), 0));
    }
    if (demoTime) {
        byId("demo").hidden = false;
        byId("demo").textContent = "SYNTHETIC　合成試點 · 固定檢視時間 " + time(demoTime) + " · 不計入正式回報";
    } else if (data.local_only) {
        byId("demo").hidden = false;
        byId("demo").textContent = "本機驗收檢視 · 僅涵蓋所列版本與範圍，私人報告未公開";
    }
    byId("digest").textContent = "SHA-256  " + byId("digest").title.slice(0, 12);

    let selected = "ALL";
    const counters = {};
    for (const [key, title] of Object.entries(labels)) {
        if (key === "UNKNOWN") continue;
        const label = node("label");
        const input = node("input");
        input.type = "radio";
        input.name = "state";
        input.value = key;
        input.checked = key === selected;
        input.onchange = () => { selected = key; refresh(); };
        label.dataset.state = key;
        label.append(input);
        if (key !== "ALL") label.append(node("span", "", "dot"));
        counters[key] = node("b");
        label.append(title, counters[key]);
        byId("filters").append(label);
    }

    function trace(event) {
        const box = node("article");
        const title = names[event.source_provider] + " · 第 " + event.attempt + " 次 · 當時狀態　";
        box.append(node("strong", title + labels[event.last_known_state || event.state]));
        const fields = node("dl");
        function add(label, text) {
            if (text) fields.append(node("dt", label), node("dd", text));
        }
        function links(label, urls) {
            for (const url of urls) {
                if (url.startsWith("sha256:")) {
                    add(label, "已核對本機報告 · " + url);
                    continue;
                }
                if (demoTime) {
                    add(label, "合成範例 · " + url);
                    continue;
                }
                const link = node("a", url);
                link.href = url;
                link.rel = "noopener noreferrer";
                link.target = "_blank";
                const dd = node("dd");
                dd.append(link);
                fields.append(node("dt", label), dd);
            }
        }
        add("進度", event.summary);
        add("阻塞", event.blocker);
        add("下一步", event.next_step);
        add("未執行", event.not_run.join("、") || "未列出");
        add("觀測時間", event.observed_at);
        add("匯入時間", event.published_at);
        add("來源識別", event.source_ref);
        add("事件識別", event.event_id);
        add("回報者", event.actor || "未知");
        add("模型", event.model ? event.model + " · " + event.model_ref : "未知");
        add("工作版本", event.revision);
        add("範圍", event.scope);
        links("回報證據", event.evidence);
        for (const metric of event.metrics || []) {
            const base = metric.denominator ? " / " + metric.denominator : "";
            add(metric.name, metric.before + " → " + metric.after + base + " " + metric.unit
                + " · " + metric.scope + " · " + metric.source_pin);
        }
        const review = event.verification;
        const local = review && review.evidence.some(url => url.startsWith("sha256:"));
        add(local ? "本機驗收" : "正式驗收", review ? review.result + " · " + review.verifier : "尚無驗收證據");
        if (review) links("驗收證據", review.evidence);
        box.append(fields);
        return box;
    }

    function row(history, status, open) {
        const e = history[0];
        const details = node("details");
        details.open = open;
        details.dataset.task = e.task_id;
        const summary = node("summary", "", "grid");
        const left = node("div");
        const badge = node("span", "", "badge");
        badge.dataset.state = status.state;
        badge.append(node("i", "", "dot"), labels[status.state]);
        left.append(badge);
        if (status.reason) {
            const last = e.last_known_state || e.state;
            left.append(node("small", status.reason + " · 原為" + labels[last]));
        }
        const task = node("div", e.summary, "task");
        task.append(node("small", e.repo + " · " + e.task_id));
        const next = node("div", "", "next");
        if (e.blocker) next.append(node("div", e.blocker, "reason"));
        next.append(e.next_step || (e.blocker ? "" : "—"));
        if (e.verification) {
            const local = e.verification.evidence.some(url => url.startsWith("sha256:"));
            next.append(node("small", (local ? "本機驗收 " : "驗收 ") + e.verification.result + " · " + e.verification.verifier));
        }
        if (e.not_run.length) {
            const omissions = e.not_run.join("、");
            next.append(node("small", "未執行 · " + (omissions.length > 48
                ? e.not_run.length + " 項，展開查看" : omissions)));
        }
        const who = node("div", names[e.source_provider], "who");
        const previous = history.find(item => item.source_provider !== e.source_provider);
        if (previous) who.textContent = names[previous.source_provider] + " → " + who.textContent;
        who.append(node("small", (e.actor === "coordinator" ? "手動 · " : "") + "第 " + e.attempt + " 次"));
        const date = node("div", time(e.observed_at).slice(5, 16), "date");
        date.title = e.observed_at;
        date.append(node("small", "到期 " + time(status.end).slice(5, 16)));
        summary.append(left, task, next, who, date);
        const timeline = node("div", "", "timeline");
        timeline.append(...history.map(trace));
        details.append(summary, timeline);
        return details;
    }

    let timer;
    function refresh() {
        clearTimeout(timer);
        const now = demoTime ? Date.parse(demoTime) : Date.now();
        const status = e => statusAt(e, data.sources[e.source_provider], now);
        byId("sources").replaceChildren();
        for (const [provider, name] of Object.entries(names)) {
            const e = events.find(event => event.source_provider === provider && !event.verification);
            const tile = node("div", "", "source");
            const heading = node("strong", name);
            heading.append(node("span", "", "dot"));
            let line = "尚無回報";
            if (e) {
                const view = status(e);
                line = (view.reason || "回報") + " · " + time(e.observed_at).slice(5, 16);
                tile.title = e.observed_at;
                if (!view.reason) heading.dataset.state = "OBSERVED";
            } else if (data.sources[provider].offline) line = "離線 · 尚無回報";
            tile.append(heading, node("small", line));
            byId("sources").append(tile);
        }
        const rows = byId("rows");
        const opened = new Set([...rows.querySelectorAll("details[open]")].map(d => d.dataset.task));
        const query = byId("query").value.trim().toLowerCase();
        const counts = Object.fromEntries(Object.keys(counters).map(k => [k, 0]));
        const matches = [];
        const order = ["BLOCKED", "IN_PROGRESS", "REPORTED", "ACCEPTED", "HISTORY"];
        for (const history of tasks) {
            const e = history[0];
            if (!history.some(item => [item.task_id, item.repo, item.summary, item.source_provider,
                item.blocker, item.next_step, item.event_id, item.source_ref]
                .some(s => s && s.toLowerCase().includes(query)))) continue;
            const view = status(e);
            counts.ALL++;
            counts[view.state]++;
            if (selected === "ALL" || selected === view.state) matches.push({history, view});
        }
        for (const [key, count] of Object.entries(counts)) counters[key].textContent = count;
        matches.sort((a, b) => order.indexOf(a.view.state) - order.indexOf(b.view.state)
            || Date.parse(b.history[0].observed_at) - Date.parse(a.history[0].observed_at));
        rows.replaceChildren(...matches.map(({history, view}) => row(history, view, opened.has(history[0].task_id))));
        if (!matches.length) rows.append(node("p", tasks.length ? "沒有符合條件的任務" : "尚無任務回報", "empty"));
        if (!demoTime) {
            let delay = 60000;
            for (const e of events) {
                for (const t of [status(e).end, Date.parse(e.published_at)]) {
                    if (t > now) delay = Math.min(delay, t - now);
                }
            }
            timer = setTimeout(refresh, delay);
        }
    }
    byId("query").oninput = refresh;
    document.addEventListener("visibilitychange", refresh);
    refresh();
}

if (typeof module !== "undefined") module.exports = {statusAt};
