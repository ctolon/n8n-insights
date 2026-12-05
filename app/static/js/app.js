/* n8n Insights front end. Every widget is declared in the template (data-widget / data-src) and
   rendered from /api/data/<dataset>. Text only ever enters the DOM through textContent. */
(() => {
  "use strict";
  const BASE = document.body.dataset.base || "";
  const CARRY = ["range", "from", "to"];
  const SVG = "http://www.w3.org/2000/svg";
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  };
  const store = {
    get(k, d) { try { return localStorage.getItem(k) ?? d; } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* storage blocked */ } },
  };

  // ---------------------------------------------------------------- formatting
  const nf = new Intl.NumberFormat("en-US");
  const nf1 = new Intl.NumberFormat("en-US", { maximumFractionDigits: 1 });
  const nf2 = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });
  const compact = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });
  function ms(v) {
    if (v === null || v === undefined) return "—";
    if (v < 1000) return nf.format(Math.round(v)) + " ms";
    const s = v / 1000;
    if (s < 60) return nf1.format(s) + " s";
    const m = s / 60;
    if (m < 60) return nf1.format(m) + " min";
    const h = m / 60;
    if (h < 48) return nf1.format(h) + " h";
    return nf1.format(h / 24) + " d";
  }
  function bytes(v) {
    if (v === null || v === undefined) return "—";
    const u = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    while (Math.abs(v) >= 1024 && i < u.length - 1) { v /= 1024; i++; }
    return (i ? nf1.format(v) : nf.format(Math.round(v))) + " " + u[i];
  }
  function fmt(type, v) {
    if (v === null || v === undefined || v === "") return "—";
    switch (type) {
      case "int": return nf.format(v);
      case "num": return nf2.format(v);
      case "pct": return nf1.format(v) + "%";
      case "ms": return ms(v);
      case "bytes": return bytes(v);
      case "bool": return v ? "Yes" : "No";
      case "datetime": return String(v).slice(0, 19);
      default: return String(v);
    }
  }
  const NUMERIC = new Set(["int", "num", "pct", "ms", "bytes"]);
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  // time buckets arrive as "2026-11", "2026-11-27" or "2026-11-27 14:00"
  function parseBucket(v) {
    const m = /^(\d{4})-(\d{2})(?:-(\d{2})(?:[ T](\d{2}):(\d{2}))?)?/.exec(String(v));
    if (!m) return null;
    return { year: m[1], month: MONTHS[Number(m[2]) - 1], day: m[3] && Number(m[3]), time: m[4] && `${m[4]}:${m[5]}` };
  }
  function bucketLabel(v, tick) {
    const b = parseBucket(v);
    if (!b) return String(v);
    if (!b.day) return `${b.month} ${b.year}`;
    const date = `${b.month} ${b.day}`;
    if (!b.time) return date;
    return tick ? (b.time === "00:00" ? date : b.time) : `${date}, ${b.time}`;
  }

  // ---------------------------------------------------------------- urls + data
  function params(extra) {
    const p = new URLSearchParams(location.search);
    for (const [k, v] of new URLSearchParams(extra || "")) p.set(k, v);
    return p;
  }
  const dataUrl = (src, extra) => `${BASE}/api/data/${src}?${params(extra)}`;
  const exportUrl = (src, f, extra) => {
    const p = params(extra);
    ["page", "size"].forEach((k) => p.delete(k));
    return `${BASE}/export/${src}/${f}?${p}`;
  };
  function carry(path) {
    const [p, q] = path.split("?");
    const out = new URLSearchParams(q || "");
    const cur = new URLSearchParams(location.search);
    CARRY.forEach((k) => { if (cur.get(k) && !out.has(k)) out.set(k, cur.get(k)); });
    const s = out.toString();
    return BASE + p + (s ? "?" + s : "");
  }
  const linkFor = (template, row) => carry(template.replace(/\{(\w+)\}/g, (_, k) => encodeURIComponent(row[k] ?? "")));

  const inflight = new Map(); // several widgets often share one dataset: fetch it once
  function fetchData(src, extra, fresh) {
    const key = dataUrl(src, extra) + (fresh ? "#fresh" : "");
    if (!inflight.has(key)) {
      inflight.set(key, fetchOnce(src, extra, fresh));
      setTimeout(() => inflight.delete(key), 2000);
    }
    return inflight.get(key);
  }
  async function fetchOnce(src, extra, fresh) {
    const headers = { Accept: "application/json" };
    if (fresh) headers["Cache-Control"] = "no-cache"; // a manual or timed refresh skips the server's short cache
    const r = await fetch(dataUrl(src, extra), { headers, credentials: "same-origin" });
    if (r.status === 401) {
      location.href = `${BASE}/login?next=${encodeURIComponent(location.pathname + location.search)}`;
      throw new Error("signed out");
    }
    const body = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(body.error || body.detail || `HTTP ${r.status}`);
    return body;
  }

  // ---------------------------------------------------------------- card chrome
  function chrome(card, data, src, state, rerender) {
    let head = card.querySelector(":scope > header");
    if (!head) { head = el("header"); card.prepend(head); }
    const hadFocus = head.contains(document.activeElement);
    head.replaceChildren(el("h2", null, card.dataset.title || (data && data.meta && data.meta.title) || ""));
    if (data && data.meta && data.meta.info) head.append(infoButton(card, data, src, false));
    const tools = el("div", "tools");
    if (card.dataset.cap) tools.append(el("span", "cap", card.dataset.cap));
    if (data && data.rows && card.dataset.export !== "0") {
      const isTable = card.dataset.widget === "table";
      const paged = !!(data.meta && data.meta.paged);
      if (isTable) tools.append(el("span", "rows", `${nf.format(paged ? data.meta.total : data.rows.length)} rows`));
      if (isTable && !paged && data.rows.length > 8) {
        const q = el("input", "tfilter");
        q.type = "search"; q.placeholder = "Filter rows"; q.value = state.q || "";
        q.setAttribute("aria-label", `Filter rows in ${card.dataset.title || "table"}`);
        q.addEventListener("input", () => { state.q = q.value; state.page = 1; rerender(); });
        tools.append(q);
        if (hadFocus) requestAnimationFrame(() => q.focus());
      }
      const extra = state.extra.toString();
      [["csv", "CSV"], ["xlsx", "XLSX"], ["pdf", "PDF"]].forEach(([f, label]) => {
        const a = el("a", "exp", label);
        a.href = exportUrl(src, f, extra);
        a.title = `Export as ${label} with the current filters`;
        tools.append(a);
      });
    }
    if (data && data.meta && data.meta.sql) tools.append(sqlButton(card.dataset.title || data.meta.title, data.meta));
    if (tools.childElementCount) head.append(tools);
    card.querySelectorAll(":scope > .note, :scope > .empty, :scope > .error").forEach((n) => n.remove());
    if (data && data.meta && data.meta.note) card.append(el("p", "note", data.meta.note));
  }
  // ---------------------------------------------------------------- SQL viewer (only when the server sends meta.sql)
  function sqlButton(title, meta) {
    const b = el("button", "sqlbtn", "SQL");
    b.type = "button";
    b.title = "Show the SQL behind this card, with the current filters";
    b.addEventListener("click", () => openSql(title, meta));
    return b;
  }
  function sqlLine(card, data, src) { // widgets without a header get a small line below them
    if (card._sql) card._sql.remove();
    card._sql = null;
    const meta = data && data.meta;
    if (!(meta && (meta.sql || meta.info))) return;
    card._sql = el("div", "sql-line");
    if (meta.info) card._sql.append(infoButton(card, data, src, true));
    if (meta.sql) card._sql.append(sqlButton(meta.title, meta));
    card.after(card._sql);
  }
  // ---------------------------------------------------------------- "about this card": what the data is and why it matters
  function infoButton(card, data, src, labelled) {
    const title = card.dataset.title || data.meta.title || "";
    const b = el("button", labelled ? "sqlbtn" : "infobtn", labelled ? "About these numbers" : "i");
    b.type = "button";
    b.title = "What this shows and why it matters";
    b.setAttribute("aria-label", `About: ${title}`);
    b.setAttribute("aria-haspopup", "dialog");
    b.addEventListener("click", () => openInfo(title, card, data, src));
    return b;
  }
  function dialogBox(cls) {
    let box = document.querySelector("dialog." + cls);
    if (!box) {
      box = el("dialog", "sqlbox " + cls);
      box.addEventListener("click", (e) => { if (e.target === box) box.close(); });
      document.body.append(box);
    }
    return box;
  }
  function openInfo(title, card, data, src) {
    const box = dialogBox("infobox");
    if (!box.showModal) return;
    const info = data.meta.info;
    const head = el("div", "sqlbox-head");
    const close = el("button", "btn ghost", "Close");
    close.type = "button";
    close.addEventListener("click", () => box.close());
    head.append(el("b", null, title), el("span", "muted", "About this card"), close);
    const body = el("div", "sqlbox-body");
    const section = (label, text) => {
      if (!text) return;
      const s = el("section", "info-sec");
      s.append(el("h3", null, label), el("p", null, text));
      body.append(s);
    };
    section("What it shows", info.what);
    section("How to read it", info.read);
    section("Why it matters", info.why);
    const hint = card.querySelector(":scope > .hint");
    section("On this card", hint && hint.textContent);
    section("About these numbers", data.meta.note);
    const foot = el("p", "info-foot");
    foot.append("Dataset ", el("code", null, src), data.meta.redacted ? " · sensitive values are masked" : " · values are shown as stored",
      " · exports and reports hold the same rows");
    body.append(foot);
    box.replaceChildren(head, body);
    box.showModal();
  }
  function openSql(title, meta) {
    const box = dialogBox("sqlview");
    if (!box.showModal) return;
    const n = meta.sql.length;
    const head = el("div", "sqlbox-head");
    const close = el("button", "btn ghost", "Close");
    close.type = "button";
    close.addEventListener("click", () => box.close());
    head.append(el("b", null, title || "SQL"), el("span", "muted", `${n} ${n === 1 ? "query" : "queries"} · ${meta.sql_dialect}`), close);
    const body = el("div", "sqlbox-body");
    body.append(el("p", "sqlbox-note", n
      ? "The statements this card ran, with the current filters written in. They return the stored values: masking, and "
        + "work done after the query (error fingerprints, sampling, name lookups), happen in the application. Cached "
        + "lookups shared by all cards (workflow names, users, limits) are not listed."
      : "This card ran no query of its own: it is built from lookups that are cached and shared by all cards."));
    if (meta.sql_capped) body.append(el("p", "sqlbox-note", `Only the first ${n} statements are shown.`));
    meta.sql.forEach((q, i) => {
      const bar = el("div", "sqlq-bar");
      const copy = el("button", "btn ghost", "Copy");
      copy.type = "button";
      copy.addEventListener("click", async () => {
        try { await navigator.clipboard.writeText(q); copy.textContent = "Copied"; } catch (e) { copy.textContent = "Select the text to copy"; }
        setTimeout(() => { copy.textContent = "Copy"; }, 1500);
      });
      bar.append(el("span", "cap", `Query ${i + 1}`), copy);
      const pre = el("pre", "sql", q);
      pre.tabIndex = 0;
      body.append(bar, pre);
    });
    box.replaceChildren(head, body);
    box.showModal();
  }
  function message(card, cls, text) {
    card.querySelectorAll(":scope > .body").forEach((n) => n.remove());
    card.append(el("div", cls, text));
  }
  function body(card) {
    let b = card.querySelector(":scope > .body");
    if (!b) {
      b = el("div", "body");
      const note = card.querySelector(":scope > .note");
      if (note) card.insertBefore(b, note); else card.append(b);
    }
    b.replaceChildren();
    return b;
  }
  function skeleton(card, kind) {
    const b = body(card);
    const s = el("div", "skel " + (kind === "table" ? "lines" : "block"));
    if (kind === "table") for (let i = 0; i < 5; i++) s.append(el("i"));
    s.setAttribute("aria-label", "Loading");
    b.append(s);
  }

  // ---------------------------------------------------------------- "needs attention" strip
  function renderAttention(card, data, src, state) {
    card.replaceChildren();
    // a strip that is scoped to one owner or project keeps that scope in the pages it links to
    const scope = state ? state.extra.toString() : "";
    const to = (href) => {
      if (!scope) return href.startsWith("#") ? href : carry(href);
      const [path, hash] = (href.startsWith("#") ? "/" + href : href).split("#");
      return carry(path + (path.includes("?") ? "&" : "?") + scope) + (hash ? "#" + hash : "");
    };
    data.rows.forEach((r) => {
      const item = el("div", "attn-item " + r.level);
      item.title = r.hint;
      const top = el("div", "attn-top");
      const label = el("a", "attn-label", r.label);
      label.href = to(r.href);
      top.append(el("i", "attn-dot"), label);
      const sub = el("div", "attn-sub");
      if (r.value && r.workflow) {
        const a = el("a", null, r.workflow);
        a.href = linkFor("/workflows/{workflow_id}", r);
        sub.append(r.value > 1 ? "Worst: " : "", a);
      } else sub.textContent = r.value ? r.hint : "All clear";
      item.append(top, el("div", "attn-val", nf.format(r.value)), sub);
      card.append(item);
    });
  }

  // ---------------------------------------------------------------- KPI tiles
  const SPARK = { total: "total", failed: "failed", error_rate: "error_rate", avg_ms: "avg_ms", p50_ms: "p50_ms", p95_ms: "p95_ms",
    success_rate: (r) => (r.total ? 100 - r.error_rate : null) };
  function sparkline(values) {
    const pts = values.map((v, i) => [i, v]).filter((p) => p[1] !== null && p[1] !== undefined);
    if (pts.length < 3) return null;
    const max = Math.max(...pts.map((p) => p[1])), min = Math.min(...pts.map((p) => p[1]));
    const span = max - min || 1, last = values.length - 1 || 1;
    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("class", "spark");
    svg.setAttribute("viewBox", "0 0 100 30");
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("aria-hidden", "true");
    const line = document.createElementNS(SVG, "polyline");
    line.setAttribute("points", pts.map(([i, v]) => `${((i / last) * 100).toFixed(1)},${(27 - ((v - min) / span) * 24).toFixed(1)}`).join(" "));
    line.setAttribute("vector-effect", "non-scaling-stroke");
    svg.append(line);
    return svg;
  }
  // a small pictogram per tile, picked from the key of the number (first match wins)
  const GLYPHS = {
    activity: "M22 12h-4l-3 9L9 3l-3 9H2",
    alert: "M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z M12 9v4 M12 17h.01",
    percent: "M19 5 5 19 M6.5 9a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z M17.5 20a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z",
    clock: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z M12 6v6l4 2",
    check: "M22 11.1V12a10 10 0 1 1-5.9-9.1 M22 4 12 14l-3-3",
    coin: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z M15 9.5a3 3 0 0 0-3-1.5c-1.7 0-3 .9-3 2s1.3 2 3 2 3 .9 3 2-1.3 2-3 2a3 3 0 0 1-3-1.5 M12 6v2 M12 16v2",
    zap: "M13 2 3 14h9l-1 8 10-12h-9z",
    gauge: "M12 14l4-4 M3.3 19a10 10 0 1 1 17.4 0",
    calendar: "M8 2v4 M16 2v4 M3 10h18 M5 4h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z",
    bot: "M12 8V4H8 M6 8h12a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2z M2 14h2 M20 14h2 M15 13v2 M9 13v2",
    key: "M15 7a2 2 0 0 1 2 2 M21 9a6 6 0 0 1-7.7 5.7L11 17H9v2H7v2H3v-4l6.3-6.3A6 6 0 1 1 21 9z",
    users: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M22 21v-2a4 4 0 0 0-3-3.9 M16 3.1a4 4 0 0 1 0 7.8",
    flow: "M6 3v12 M18 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M18 9a9 9 0 0 1-9 9",
    layers: "M12 2 2 7l10 5 10-5z M2 17l10 5 10-5 M2 12l10 5 10-5",
    hash: "M4 9h16 M4 15h16 M10 3 8 21 M16 3l-2 18",
  };
  const GLYPH_RULES = [[/cost/, "coin"], [/token/, "zap"], [/rate|pct|budget|share/, "percent"], [/ms$|duration|runtime|mttr|longest|lag|p\d\d|avg/, "clock"],
    [/day|period|projected|burn/, "calendar"], [/limit|quota/, "gauge"], [/fail|error|incident|blocked|crash/, "alert"], [/recover|success/, "check"],
    [/agent/, "bot"], [/credential|key/, "key"], [/user|member|seat|people/, "users"], [/workflow/, "flow"],
    [/project|table|variable|package|folder|resource/, "layers"], [/run|total|exec|used|count/, "activity"]];
  function glyph(key) {
    const hit = GLYPH_RULES.find(([rx]) => rx.test(key));
    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("class", "kpi-ico");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(SVG, "path");
    path.setAttribute("d", GLYPHS[hit ? hit[1] : "hash"]);
    svg.append(path);
    return svg;
  }
  // a percentage gets a thin meter; its colour says whether a high value is good, bad, or close to a limit
  function meter(k) {
    const m = el("div", "meter"), fill = el("i");
    const v = Math.max(0, Math.min(100, Number(k.value)));
    fill.style.width = v + "%";
    if (/used|budget|quota/.test(k.key)) fill.className = v >= 100 ? "bad" : v >= 75 ? "warn" : "";
    else if (k.better === "up") fill.className = "good";
    else if (k.better === "down") fill.className = "bad";
    m.append(fill);
    return m;
  }
  function renderKpis(card, data, src, state, load, fresh) {
    card.replaceChildren();
    const tiles = {};
    data.rows.forEach((k) => {
      const t = el("div", "kpi");
      const row = el("div", "row");
      row.append(el("div", "v", fmt(k.type, k.value)));
      const d = el("div", "d");
      if (k.value !== null && k.prev !== null && k.prev !== undefined) {
        const diff = k.value - k.prev;
        const rel = k.prev ? (diff / Math.abs(k.prev)) * 100 : null;
        const arrow = diff > 0 ? "▲" : diff < 0 ? "▼" : "–";
        const txt = k.type === "pct" ? `${nf1.format(Math.abs(diff))} pts` : rel === null ? "new" : `${nf1.format(Math.abs(rel))}%`;
        const pill = el("span", "delta", `${arrow} ${txt}`);
        // a change too small to act on is amber, whichever way it points
        const slight = k.type === "pct" ? Math.abs(diff) < 1 : rel !== null && Math.abs(rel) < 5;
        if (k.better && diff !== 0) pill.classList.add(slight ? "slight" : (diff > 0) === (k.better === "up") ? "good" : "bad");
        pill.title = "Change against the previous period of equal length" + (k.better && diff !== 0 && slight ? " (small)" : "");
        row.append(pill);
        d.textContent = `Previous period: ${fmt(k.type, k.prev)}`;
      } else d.textContent = k.note || "No data in the previous period";
      t.title = k.label;
      const label = el("div", "l");
      label.append(glyph(k.key), el("span", null, k.label));
      t.append(label, row);
      if (k.type === "pct" && k.value !== null && k.value !== undefined) t.append(meter(k));
      t.append(d);
      tiles[k.key] = t;
      card.append(t);
    });
    if (!card.dataset.spark) return;
    fetchData(card.dataset.spark, state.extra.toString(), fresh).then((tl) => {
      Object.entries(SPARK).forEach(([key, pick]) => {
        const svg = tiles[key] && sparkline(tl.rows.map(typeof pick === "function" ? pick : (r) => r[pick]));
        if (svg) tiles[key].append(svg);
      });
    }).catch(() => { /* the tiles stand on their own */ });
  }

  // ---------------------------------------------------------------- charts
  const charts = new WeakMap();
  function alpha(hex, a) {
    const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex);
    return m ? `rgba(${parseInt(m[1], 16)}, ${parseInt(m[2], 16)}, ${parseInt(m[3], 16)}, ${a})` : hex;
  }
  const AUTO = ["s1", "s2", "s3", "s4"]; // a fixed order; anything beyond four arrives folded into "other"
  function seriesSpec(card, data) {
    if (card.dataset.series === "auto") {
      return ((data.meta && data.meta.series) || []).map((s, i) => ({ key: s.key, label: s.label, color: css("--" + (s.key === "other" ? "neutral" : AUTO[i % 4])) }));
    }
    return (card.dataset.series || "").split(",").filter(Boolean).map((s) => {
      const [key, label, color] = s.split(":");
      return { key, label, color: css("--" + (color || "s1")) };
    });
  }
  // "2026-11-27 14:00" + grain -> the [from, to) pair the filter form understands (local wall-clock time)
  function bucketRange(key, grain) {
    const m = /^(\d{4})-(\d{2})-(\d{2})(?: (\d{2}):\d{2})?/.exec(String(key));
    if (!m) return null;
    const from = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +(m[4] || 0)));
    const to = new Date(from);
    if (grain === "hour") to.setUTCHours(to.getUTCHours() + 1);
    else if (grain === "week") to.setUTCDate(to.getUTCDate() + 7);
    else if (grain === "month") to.setUTCMonth(to.getUTCMonth() + 1);
    else to.setUTCDate(to.getUTCDate() + 1);
    return [from, to].map((d) => d.toISOString().slice(0, 16));
  }
  // where a click on a chart mark leads: the executions behind a time bucket, or a link built from the row
  function drillUrl(card, data, row, seriesKey, state) {
    const spec = card.dataset.click;
    if (!spec.startsWith("bucket")) return linkFor(spec, row);
    const range = bucketRange(row[card.dataset.x], data.meta && data.meta.grain);
    if (!range) return null;
    const p = params(state.extra.toString());
    ["page", "size", "sort", "dir", "fp", "grain", "all"].forEach((k) => p.delete(k));
    p.set("range", "custom"); p.set("from", range[0]); p.set("to", range[1]);
    if (spec === "bucket:failed" || seriesKey === "failed" || seriesKey === "error_rate") p.set("status", "failed");
    else if (seriesKey === "success") p.set("status", "success");
    return `${BASE}/executions?${p}`;
  }
  // shares of a whole, at most five slices: a ring, with every slice named and counted beside it
  const STATE_COLOR = { success: "good", error: "critical", failed: "critical", crashed: "serious", canceled: "neutral", cancelled: "neutral",
    waiting: "warning", awaiting: "warning", running: "s1", new: "s2", interrupted: "s4", unknown: "neutral" };
  function renderDonut(card, data, b, s, xKey, type) {
    let rows = data.rows.filter((r) => r[s.key] > 0).sort((x, y) => y[s.key] - x[s.key]);
    if (!rows.length) { b.append(el("div", "empty", "No data for these filters.")); return; }
    const total = rows.reduce((sum, r) => sum + r[s.key], 0);
    if (rows.length > 5) rows = [...rows.slice(0, 4), { [xKey]: "Other", [s.key]: rows.slice(4).reduce((sum, r) => sum + r[s.key], 0), other: true }];
    const byState = card.dataset.palette === "state";
    let next = 0;
    const colors = rows.map((r) => css("--" + (r.other ? "neutral" : (byState && STATE_COLOR[String(r[xKey]).toLowerCase()]) || AUTO[next++ % 4])));
    const wrap = el("div", "donut"), box = el("div", "donut-box"), canvas = el("canvas"), list = el("ul", "donut-legend");
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", card.dataset.title || "chart");
    const mid = el("div", "donut-mid");
    mid.append(el("b", null, type === "int" && total >= 10000 ? compact.format(total) : fmt(type, total)), el("span", null, s.label));
    box.append(canvas, mid);
    rows.forEach((r, i) => {
      const li = el("li"), sw = el("i");
      sw.style.background = colors[i];
      li.append(sw, el("span", "name", String(r[xKey])), el("span", "val", fmt(type, r[s.key])), el("span", "pct", fmt("pct", (r[s.key] / total) * 100)));
      list.append(li);
    });
    wrap.append(box, list);
    b.append(wrap);
    const prev = charts.get(card);
    if (prev) prev.destroy();
    charts.set(card, new Chart(canvas, {
      type: "doughnut",
      data: { labels: rows.map((r) => String(r[xKey])), datasets: [{ data: rows.map((r) => r[s.key]), backgroundColor: colors, borderColor: css("--surface"), borderWidth: 2, hoverOffset: 0 }] },
      options: { responsive: true, maintainAspectRatio: false, animation: false, cutout: "70%",
        plugins: { legend: { display: false },
          tooltip: { backgroundColor: css("--raised"), titleColor: css("--ink"), bodyColor: css("--ink-2"), borderColor: css("--axis"), borderWidth: 1, padding: 10, cornerRadius: 8,
            boxWidth: 8, boxHeight: 8, usePointStyle: true, callbacks: { label: (c) => `${fmt(type, c.raw)} · ${fmt("pct", (c.raw / total) * 100)}` } } } },
    }));
  }
  function renderChart(card, data, src, state) {
    const kind = card.dataset.kind || "line";
    const xKey = card.dataset.x;
    const type = card.dataset.fmt || "int";
    const series = seriesSpec(card, data);
    const [prevKey, prevLabel = "Previous period"] = (card.dataset.prev || "").split(":"); // "key" or "key:Legend label"
    const b = body(card);
    if (kind === "donut") return renderDonut(card, data, b, series[0], xKey, type);
    const horizontal = kind === "hbar";
    let rows = data.rows;
    if (card.dataset.sort) {
      const k = card.dataset.sort;
      rows = rows.filter((r) => r[k] !== null && r[k] !== undefined).sort((x, y) => y[k] - x[k]);
    }
    if (horizontal) {
      rows = rows.filter((r) => series.some((s) => r[s.key]));
      const top = card.querySelector(':scope > .controls [data-ctl="~top"]'); // nothing to choose when everything fits
      if (top) top.hidden = rows.length <= 5;
      rows = rows.slice(0, Number((state.ui && state.ui.top) || card.dataset.top || 12));
    }
    if (!rows.length || !rows.some((r) => series.some((s) => r[s.key]))) { b.append(el("div", "empty", "No data for these filters.")); return; }
    const labels = rows.map((r) => r[xKey]);
    const marks = {}; // bucket index -> versions saved in that bucket
    if (card.dataset.markers) ((data.meta && data.meta.markers) || []).forEach((m) => { const i = labels.indexOf(m.bucket); if (i >= 0) marks[i] = m; });
    const hasMarks = Object.keys(marks).length > 0;
    const hasPrev = !!prevKey && rows.some((r) => r[prevKey] !== null && r[prevKey] !== undefined);
    if (series.length + (hasPrev ? 1 : 0) + (hasMarks ? 1 : 0) > 1) {
      const lg = el("div", "legend");
      series.forEach((s) => { const item = el("span"); const sw = el("i"); sw.style.background = s.color; item.append(sw, s.label); lg.append(item); });
      if (hasPrev) { const item = el("span"); item.append(el("i", "dash"), prevLabel); lg.append(item); }
      if (hasMarks) { const item = el("span"); item.append(el("i", "mark"), "Version saved"); lg.append(item); }
      b.append(lg);
    }
    const box = el("div", "chart-box" + (card.dataset.short ? " short" : ""));
    const canvas = el("canvas");
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", card.dataset.title || "chart");
    box.append(canvas);
    b.append(box);
    if (horizontal) box.style.height = Math.max(120, rows.length * 30 + 44) + "px";
    const ink2 = css("--ink-2"), grid = css("--grid"), surface = css("--surface"), neutral = css("--neutral");
    const bar = kind !== "line";
    const area = !bar && series.length === 1;
    const timeAxis = !horizontal && parseBucket(rows[0][xKey]) !== null;
    const narrow = window.matchMedia("(max-width: 640px)").matches;
    const fade = (color) => (c) => {
      const a = c.chart.chartArea;
      if (!a) return "transparent";
      const g = c.chart.ctx.createLinearGradient(0, a.top, 0, a.bottom);
      g.addColorStop(0, alpha(color, 0.12)); g.addColorStop(1, alpha(color, 0));
      return g;
    };
    const datasets = series.map((s) => ({
      label: s.label, data: rows.map((r) => r[s.key]), fill: area, pointBackgroundColor: s.color,
      backgroundColor: area ? fade(s.color) : s.color, borderColor: bar ? surface : s.color,
      borderWidth: bar ? (kind === "stacked" ? { top: 2 } : 0) : 2, borderRadius: bar ? 2 : 0, maxBarThickness: 22,
      pointRadius: rows.length > 60 ? 0 : 2.5, pointHoverRadius: 5, tension: 0.3, spanGaps: true,
    }));
    if (hasPrev) datasets.push({ label: prevLabel, data: rows.map((r) => r[prevKey]), fill: false, borderColor: neutral,
      backgroundColor: neutral, pointBackgroundColor: neutral, borderWidth: 1.5, borderDash: [5, 4], pointRadius: 0, pointHoverRadius: 4,
      tension: 0.3, spanGaps: true, order: 1 });
    const markerLines = { id: "versionMarkers", afterDatasetsDraw(chart) {
      const a = chart.chartArea, c = chart.ctx;
      Object.keys(marks).forEach((i) => {
        const x = chart.scales.x.getPixelForValue(Number(i));
        c.save();
        c.strokeStyle = ink2; c.fillStyle = ink2; c.lineWidth = 1; c.setLineDash([3, 3]);
        c.beginPath(); c.moveTo(x, a.top); c.lineTo(x, a.bottom); c.stroke();
        c.setLineDash([]); c.beginPath(); c.moveTo(x - 4, a.top); c.lineTo(x + 4, a.top); c.lineTo(x, a.top + 6); c.closePath(); c.fill();
        c.restore();
      });
    } };
    const click = card.dataset.click;
    if (click) canvas.title = click.startsWith("bucket") ? "Click to open the executions behind a point" : "Click a bar to open it";
    const valueAxis = { beginAtZero: true, stacked: kind === "stacked", grid: { color: grid }, border: { display: false, dash: [3, 3] },
      ticks: { color: ink2, maxTicksLimit: 6, callback: (v) => (type === "int" && Math.abs(v) >= 10000 ? compact.format(v) : fmt(type, v)) } };
    const catAxis = { stacked: kind === "stacked", grid: { display: false }, border: { color: css("--axis") },
      ticks: { color: ink2, maxRotation: 0, autoSkip: true, autoSkipPadding: 12, maxTicksLimit: horizontal ? 40 : narrow ? 5 : 9,
        callback(v) {
          const l = String(this.getLabelForValue(v));
          if (timeAxis) return bucketLabel(l, true);
          const cap = horizontal ? (narrow ? 18 : 26) : 14;
          return l.length > cap ? l.slice(0, cap - 1) + "…" : l;
        } } };
    const prev = charts.get(card);
    if (prev) prev.destroy();
    charts.set(card, new Chart(canvas, {
      type: bar ? "bar" : "line",
      data: { labels, datasets },
      plugins: hasMarks && !horizontal ? [markerLines] : [],
      options: {
        indexAxis: horizontal ? "y" : "x", responsive: true, maintainAspectRatio: false, animation: false,
        onHover: click ? (evt, active) => { evt.native.target.style.cursor = active.length ? "pointer" : "default"; } : undefined,
        onClick: click ? (evt, active, chart) => {
          if (!active.length) return;
          const exact = chart.getElementsAtEventForMode(evt, "nearest", { intersect: true }, false)[0];
          const hit = exact ? series[exact.datasetIndex] : series.length === 1 ? series[0] : null;
          const url = drillUrl(card, data, rows[active[0].index], hit && hit.key, state);
          if (url) location.href = url;
        } : undefined,
        interaction: { mode: "index", intersect: false, axis: horizontal ? "y" : "x" },
        scales: horizontal ? { x: valueAxis, y: catAxis } : { x: catAxis, y: valueAxis },
        plugins: { legend: { display: false },
          tooltip: { backgroundColor: css("--raised"), titleColor: css("--ink"), bodyColor: css("--ink-2"), footerColor: css("--ink-2"), footerFont: { weight: "normal" }, borderColor: css("--axis"), borderWidth: 1,
            padding: 10, cornerRadius: 8, boxWidth: 8, boxHeight: 8, usePointStyle: true, callbacks: {
              title: (items) => (timeAxis ? bucketLabel(items[0].label, false) : items[0].label),
              footer: (items) => {
                const m = marks[items[0].dataIndex];
                if (!m) return "";
                const more = m.count - m.workflows.length;
                return "Version saved: " + m.workflows.join(", ") + (more > 0 ? ` +${more} more` : "");
              },
              label: (c) => `${c.dataset.label}: ${fmt(type, c.raw)}` } } },
      },
    }));
  }

  // ---------------------------------------------------------------- heatmap (sequential, one hue)
  let tip = null;
  function tooltip() {
    if (!tip) { tip = el("div", "tip hidden"); document.body.append(tip); }
    return tip;
  }
  function renderHeatmap(card, data) {
    const b = body(card);
    const max = Math.max(1, ...data.rows.map((r) => r.total));
    if (!data.rows.some((r) => r.total)) { b.append(el("div", "empty", "No data for these filters.")); return; }
    const g = el("div", "heat");
    const t = tooltip();
    g.append(el("div"));
    for (let h = 0; h < 24; h++) g.append(el("div", "h", h % 3 === 0 ? String(h).padStart(2, "0") : ""));
    let day = null;
    data.rows.forEach((r) => {
      if (r.day !== day) { day = r.day; g.append(el("div", "dl", r.day)); }
      const c = el("div", "c");
      if (r.total) c.style.background = `rgba(${css("--seq-rgb")}, ${0.12 + 0.88 * (r.total / max)})`;
      c.tabIndex = 0;
      const text = `${r.day} ${String(r.hour).padStart(2, "0")}:00 — ${nf.format(r.total)} executions, ${nf.format(r.failed)} failed` + (r.total ? ` (${fmt("pct", r.error_rate)})` : "");
      c.setAttribute("aria-label", text);
      const show = (x, y) => { t.textContent = text; t.classList.remove("hidden"); t.style.left = Math.max(8, Math.min(x + 12, innerWidth - t.offsetWidth - 8)) + "px"; t.style.top = y + 14 + "px"; };
      c.addEventListener("mousemove", (e) => show(e.clientX, e.clientY));
      c.addEventListener("focus", () => { const q = c.getBoundingClientRect(); show(q.left, q.bottom); });
      ["mouseleave", "blur"].forEach((ev) => c.addEventListener(ev, () => t.classList.add("hidden")));
      g.append(c);
    });
    const scroll = el("div", "heat-scroll");
    scroll.append(g);
    const ramp = el("div", "ramp");
    ramp.append(el("span", null, "0"), el("i"), el("span", null, `${nf.format(max)} executions / hour`));
    b.append(scroll, ramp);
  }

  // ---------------------------------------------------------------- tables
  const RATES = { error_rate: "err", eff_error_rate: "err", prev_error_rate: "err", success_rate: "ok", share: "" };
  function cell(col, row) {
    const td = el("td");
    const v = row[col.key];
    if (NUMERIC.has(col.type)) td.className = "num";
    if (v === null || v === undefined || v === "" || (Array.isArray(v) && !v.length)) { td.textContent = "—"; td.classList.add("no"); return td; }
    if (col.type === "list") { // a long list shows its first entries; the rest open on demand, so a row stays one line
      td.className = "nowrap";
      const pills = (items) => items.forEach((x) => td.append(el("span", "pill", x)));
      if (v.length <= LIST_MAX) { pills(v); return td; }
      pills(v.slice(0, LIST_MAX));
      const more = el("button", "pill more", `+${v.length - LIST_MAX}`);
      more.type = "button";
      more.title = v.slice(LIST_MAX).join(", ");
      more.setAttribute("aria-label", `Show ${v.length - LIST_MAX} more`);
      more.addEventListener("click", () => { td.replaceChildren(); td.className = "listall"; pills(v); });
      td.append(more);
      return td;
    }
    if (col.type === "json") { td.append(el("pre", "json", JSON.stringify(v, null, 1))); td.classList.add("wide"); return td; }
    if (col.type === "bool") { td.textContent = v ? "Yes" : "No"; td.className = v ? "yes" : "no"; return td; }
    if (col.type === "pct" && col.key in RATES) {
      const r = el("span", "rate " + RATES[col.key]), bar = el("span", "bar"), fill = el("i");
      fill.style.width = Math.max(0, Math.min(100, Number(v))) + "%";
      bar.append(fill); r.append(bar, el("span", null, fmt("pct", v))); td.append(r); return td;
    }
    const text = fmt(col.type, v);
    if (col.key === "status" || col.key === "state") { td.append(el("span", `st ${col.key === "state" ? "seen " : ""}${String(v).replace(/[^a-z]/g, "")}`, text)); return td; }
    // a link whose id is missing (a workflow without a project, a deleted owner) stays plain text
    const linked = col.link && (col.link.match(/\{(\w+)\}/g) || []).every((k) => row[k.slice(1, -1)] !== undefined && row[k.slice(1, -1)] !== null && row[k.slice(1, -1)] !== "");
    if (linked) { const a = el("a", null, text); a.href = linkFor(col.link, row); td.append(a); }
    else td.textContent = text;
    if (col.type === "text" && text.length > 60) td.classList.add("wide");
    else if (col.type === "text" && text.length > 3) { td.classList.add("clip"); td.title = text; }  // one line per row
    if (col.type === "datetime") td.classList.add("nowrap");
    return td;
  }
  const PAGE_SIZES = [25, 50, 100];
  const LIST_MAX = 3;
  // Columns worth a drop-down: text, yes/no and list columns that hold a handful of distinct values.
  const NONE = "\u0000", ANY = "\u0001";
  const items = (v) => (Array.isArray(v) ? v : v === null || v === undefined || v === "" ? [] : [v]);
  function facetCols(cols, rows) {
    const out = [];
    if (rows.length < 6) return out;
    for (const c of cols) {
      if (out.length === 5) break;
      if ((c.type !== "text" && c.type !== "bool" && c.type !== "list") || c.sens === "email" || c.sens === "person") continue;
      const counts = new Map();
      let empty = 0;
      rows.forEach((r) => { const it = items(r[c.key]); if (!it.length) empty++; it.forEach((x) => counts.set(String(x), (counts.get(String(x)) || 0) + 1)); });
      if (counts.size < 2 && !(counts.size === 1 && empty)) continue;
      // values have to repeat to be worth a filter; a list of flags is worth one as soon as some rows have none
      if (counts.size > 12 || (counts.size > (rows.length - empty) / 2 && !(c.type === "list" && empty))) continue;
      if ([...counts.keys()].some((k) => k.length > 48)) continue;
      out.push({ col: c, empty, values: [...counts.entries()].sort((x, y) => y[1] - x[1] || x[0].localeCompare(y[0])) });
    }
    return out;
  }
  function facetBar(card, data, cols, state, rerender, shown) {
    if (state.facetFor !== data) { state.facetFor = data; state.facetDefs = facetCols(cols, data.rows); }
    const defs = state.facetDefs;
    if (!defs.length) return null;
    const bar = el("div", "facets");
    bar.title = "Narrows the rows shown here. Exports hold every row.";
    defs.forEach((d) => {
      const wrap = el("label", "facet" + (state.facets[d.col.key] ? " on" : ""));
      const pick = el("select");
      pick.dataset.facet = d.col.key;
      pick.append(new Option("Any", ""));
      if (d.col.type === "list") pick.append(new Option(`Has any (${data.rows.length - d.empty})`, ANY));
      d.values.forEach(([v, n]) => pick.append(new Option(`${d.col.type === "bool" ? (v === "true" ? "Yes" : "No") : v} (${n})`, v)));
      if (d.empty) pick.append(new Option(`None (${d.empty})`, NONE));
      pick.value = state.facets[d.col.key] || "";
      pick.addEventListener("change", () => {
        if (pick.value) state.facets[d.col.key] = pick.value; else delete state.facets[d.col.key];
        state.page = 1; state.refocus = d.col.key; rerender();
      });
      wrap.append(el("span", null, d.col.label), pick);
      bar.append(wrap);
    });
    if (Object.keys(state.facets).length || state.q) {
      const clear = el("button", "facet-clear", "Clear");
      clear.type = "button";
      clear.addEventListener("click", () => { state.facets = {}; state.q = ""; state.page = 1; const q = card.querySelector(".tfilter"); if (q) q.value = ""; rerender(); });
      bar.append(clear, el("span", "facet-count", `${nf.format(shown)} of ${nf.format(data.rows.length)} rows`));
    }
    if (state.refocus) { const key = state.refocus; state.refocus = null; requestAnimationFrame(() => { const s = bar.querySelector(`select[data-facet="${key}"]`); if (s) s.focus(); }); }
    return bar;
  }
  const facetMatch = (row, facets) => Object.entries(facets).every(([k, want]) => {
    const it = items(row[k]).map(String);
    return want === NONE ? !it.length : want === ANY ? it.length > 0 : it.includes(want);
  });
  const rowText = (row, cols) => cols.map((c) => { const v = row[c.key]; return Array.isArray(v) ? v.join(" ") : v ?? ""; }).join(" ").toLowerCase();
  function renderTable(card, data, src, state, reload) {
    const b = body(card);
    let cols = data.columns;
    if (card.dataset.cols) { const want = card.dataset.cols.split(","); cols = want.map((k) => cols.find((c) => c.key === k)).filter(Boolean); }
    if (!data.rows.length) { b.append(el("div", "empty", card.dataset.empty || "No records match these filters.")); return; }
    const paged = !!(data.meta && data.meta.paged);
    const sortKeys = (data.meta && data.meta.sort_keys) || {};
    const firstSize = Number(card.dataset.pageSize || 25); // what the card opens with; offered next to the standard sizes
    const pageSize = paged ? data.meta.size : state.size === "all" ? Infinity : state.size || firstSize;
    const rerender = () => renderTable(card, data, src, state, reload);
    let rows = data.rows;
    if (!paged) {
      if (Object.keys(state.facets).length) rows = rows.filter((r) => facetMatch(r, state.facets));
      const needle = (state.q || "").trim().toLowerCase();
      if (needle) rows = rows.filter((r) => rowText(r, cols).includes(needle));
      const bar = facetBar(card, data, cols, state, rerender, rows.length);
      if (bar) b.append(bar);
      if (!rows.length) { b.append(el("div", "empty", needle && !Object.keys(state.facets).length ? `No rows contain “${state.q.trim()}”.` : "No rows match these table filters.")); return; }
    }
    if (!paged && state.sort) {
      const { key, dir } = state.sort;
      rows = [...rows].sort((a, c) => {
        const x = a[key], y = c[key];
        if (x === null || x === undefined) return 1;
        if (y === null || y === undefined) return -1;
        const r = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), "en", { numeric: true });
        return dir === "asc" ? r : -r;
      });
    }
    const total = paged ? data.meta.total : rows.length;
    const pages = Math.max(1, Math.ceil(total / pageSize));
    const page = paged ? data.meta.page : Math.min(state.page || 1, pages);
    if (!paged && pages > 1) rows = rows.slice((page - 1) * pageSize, page * pageSize);

    const wrap = el("div", "table-wrap");
    const table = el("table");
    const trh = el("tr");
    cols.forEach((c) => {
      const th = el("th", NUMERIC.has(c.type) ? "num" : null, c.label);
      th.scope = "col";
      const sortable = paged ? !!sortKeys[c.key] : c.type !== "list" && c.type !== "json";
      if (sortable) {
        th.classList.add("sortable");
        th.tabIndex = 0;
        const activeKey = paged ? Object.keys(sortKeys).find((k) => sortKeys[k] === data.meta.sort) : state.sort && state.sort.key;
        const dir = paged ? data.meta.dir : state.sort && state.sort.dir;
        th.append(el("span", "sort-ind")); // both arrows, the active one lit
        th.setAttribute("aria-sort", activeKey !== c.key ? "none" : dir === "asc" ? "ascending" : "descending");
        th.title = "Sort by " + c.label;
        const go = () => {
          // numbers and dates start with the largest / newest, text starts at A; a second click turns it round
          const first = NUMERIC.has(c.type) || c.type === "datetime" || c.type === "bool" ? "desc" : "asc";
          const next = activeKey === c.key ? (dir === "desc" ? "asc" : "desc") : first;
          if (paged) { state.extra.set("sort", sortKeys[c.key]); state.extra.set("dir", next); state.extra.set("page", "1"); reload(); }
          else { state.sort = { key: c.key, dir: next }; state.page = 1; rerender(); }
        };
        th.addEventListener("click", go);
        th.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } });
      }
      trh.append(th);
    });
    const thead = el("thead"); thead.append(trh);
    const tbody = el("tbody");
    rows.forEach((r) => { const tr = el("tr"); cols.forEach((c) => tr.append(cell(c, r))); tbody.append(tr); });
    table.append(thead, tbody);
    wrap.append(table);
    b.append(wrap);
    // a server-paged list has no "All": it can hold millions of rows (the exports carry the full set)
    const sizes = [...new Set([...(paged ? [] : [firstSize]), ...PAGE_SIZES])].sort((x, y) => x - y);
    if (total > sizes[0]) {
      const pager = el("div", "pager");
      const pick = el("select");
      pick.setAttribute("aria-label", "Rows per page");
      sizes.forEach((n) => pick.append(new Option(String(n), String(n))));
      if (!paged) pick.append(new Option("All", "all"));
      pick.value = pageSize === Infinity ? "all" : String(pageSize);
      pick.addEventListener("change", () => {
        if (paged) { state.extra.set("size", pick.value); state.extra.set("page", "1"); reload(); }
        else { state.size = pick.value === "all" ? "all" : Number(pick.value); state.page = 1; rerender(); }
      });
      const from = (page - 1) * (pageSize === Infinity ? 0 : pageSize) + 1;
      const per = el("label", "per");
      per.append("Rows per page", pick);
      pager.append(per, el("span", "range", `${nf.format(from)}–${nf.format(Math.min(total, from + rows.length - 1))} of ${nf.format(total)}`));
      const mk = (label, target, off) => {
        const btn = el("button", null, label);
        btn.type = "button"; btn.disabled = off;
        btn.addEventListener("click", () => { if (paged) { state.extra.set("page", String(target)); reload(); } else { state.page = target; rerender(); } });
        return btn;
      };
      if (pages > 1) pager.append(mk("‹ Prev", page - 1, page <= 1), el("span", null, `Page ${nf.format(page)} of ${nf.format(pages)}`), mk("Next ›", page + 1, page >= pages));
      b.append(pager);
    }
  }

  // ---------------------------------------------------------------- per-card controls
  // data-controls="param|Label|options;…" puts drop-downs on a card that change what this card alone asks for.
  // options: "value:Text,value:Text" (the first is the default), or a list the page or another dataset provides:
  // @modes, @statuses, @ds:<dataset>:<value key>:<label key>. A param that starts with "~" stays in the browser.
  const STATUS_OPTS = [["failed", "failed (error + crashed)"], ["success", "success"], ["error", "error"], ["crashed", "crashed"], ["canceled", "canceled"], ["running", "running"], ["waiting", "waiting"], ["new", "new"]];
  async function controlOptions(spec, param) {
    const inherited = new URLSearchParams(location.search).get(param) ? "As filtered above" : "Any";
    if (spec === "@modes") return [["", inherited], ...(document.body.dataset.modes || "").split(",").filter(Boolean).map((m) => [m, m])];
    if (spec === "@statuses") return [["", inherited], ...STATUS_OPTS];
    if (spec.startsWith("@ds:")) {
      const [, name, vk, lk] = spec.split(":");
      const seen = new Set(), out = [["", "Any"]];
      try {
        (await fetchData(name, "", false)).rows.forEach((r) => { const v = r[vk]; if (v !== null && v !== undefined && v !== "" && !seen.has(v)) { seen.add(v); out.push([String(v), String(r[lk] ?? v)]); } });
      } catch (e) { /* the card still works without this control */ }
      return out;
    }
    return spec.split(",").map((o) => { const i = o.indexOf(":"); return [o.slice(0, i), o.slice(i + 1)]; });
  }
  function setupControls(card, state, kind, reload, redraw) {
    const specs = (card.dataset.controls || "").split(";").filter(Boolean).map((s) => s.split("|"));
    if (kind === "chart" && card.dataset.kind === "hbar") {
      const top = Number(card.dataset.top || 12);
      specs.push(["~top", "Show", [...new Set([5, 10, 20, 30, top])].sort((x, y) => x - y).map((n) => `${n === top ? "" : n}:Top ${n}`).join(",")]);
    }
    if (!specs.length) return;
    const bar = el("div", "facets controls");
    bar.title = "Applies to this card only, on top of the page filters. Its exports follow it.";
    specs.forEach(([param, label, source]) => {
      const wrap = el("label", "facet");
      wrap.dataset.ctl = param;
      const pick = el("select");
      pick.setAttribute("aria-label", `${label} (${card.dataset.title || "card"})`);
      wrap.append(el("span", null, label), pick);
      bar.append(wrap);
      controlOptions(source, param).then((options) => {
        if (options.length < 2) { wrap.remove(); if (!bar.childElementCount) bar.remove(); return; }
        options.forEach(([v, text]) => pick.append(new Option(text, v)));
        const first = options.some(([v]) => v === "") ? "" : options[0][0]; // choosing the default takes the parameter away again
        pick.value = first;
        pick.addEventListener("change", () => {
          const on = pick.value !== first && pick.value !== "";
          wrap.classList.toggle("on", on);
          if (param.startsWith("~")) { state.ui[param.slice(1)] = pick.value; redraw(); return; }
          if (on) state.extra.set(param, pick.value); else state.extra.delete(param);
          state.extra.delete("page"); state.page = 1;
          reload();
        });
      });
    });
    const after = card.querySelector(":scope > .hint") || card.querySelector(":scope > header");
    if (after) after.after(bar); else card.prepend(bar);
  }

  // ---------------------------------------------------------------- mounting + refresh
  const RENDER = { attention: renderAttention, kpis: renderKpis, chart: renderChart, heatmap: renderHeatmap, table: renderTable };
  const BARE = new Set(["kpis", "attention"]); // widgets without a card header
  const mounted = [];
  let updatedAt = null;
  function stamp() {
    updatedAt = new Date();
    const out = document.querySelector("[data-updated]");
    if (out) out.textContent = "Updated " + updatedAt.toLocaleTimeString("en-GB");
  }
  function mount(card) {
    const src = card.dataset.src, kind = card.dataset.widget;
    const state = { extra: new URLSearchParams(card.dataset.params || ""), page: 1, size: null, sort: null, q: "", facets: {}, ui: {} };
    let last = null;
    const draw = (fresh) => RENDER[kind](card, last, src, state, () => load(false), fresh);
    async function load(fresh) {
      card.setAttribute("aria-busy", "true");
      try {
        last = await fetchData(src, state.extra.toString(), fresh);
        if (!BARE.has(kind)) chrome(card, last, src, state, () => draw(false));
        if (last.meta && last.meta.unavailable) message(card, "empty", last.meta.unavailable);
        else draw(fresh);
        if (BARE.has(kind)) sqlLine(card, last, src);
        stamp();
      } catch (err) {
        if (!BARE.has(kind)) { chrome(card, null, src, state); message(card, "error", "Could not load: " + err.message); }
      }
      card.removeAttribute("aria-busy");
    }
    if (!BARE.has(kind)) { chrome(card, null, src, state); skeleton(card, kind); setupControls(card, state, kind, () => load(false), () => { if (last) draw(false); }); }
    mounted.push(load);
    load(false);
  }
  const refreshAll = () => mounted.forEach((load) => load(true));

  function setupRefresh() {
    const box = document.querySelector("[data-refresh-box]");
    if (!box || !document.querySelector("[data-widget]")) return;
    box.hidden = false;
    const select = box.querySelector("[data-auto]");
    let timer = null;
    const arm = () => {
      clearInterval(timer);
      const s = Number(select.value);
      if (s) timer = setInterval(() => { if (!document.hidden) refreshAll(); }, s * 1000);
    };
    select.value = store.get("ni-auto", "0");
    if (!select.value) select.value = "0";
    select.addEventListener("change", () => { store.set("ni-auto", select.value); arm(); });
    arm();
    const btn = box.querySelector("[data-refresh]");
    btn.addEventListener("click", () => { btn.classList.add("spin"); refreshAll(); setTimeout(() => btn.classList.remove("spin"), 700); });
    // coming back to a tab that sat in the background: catch up once
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden && Number(select.value) && updatedAt && Date.now() - updatedAt > Number(select.value) * 1000) refreshAll();
    });
  }

  // ---------------------------------------------------------------- filters
  const FILTER_LABELS = { workflow: "Workflow", q: "Search", status: "Status", mode: "Trigger", tag: "Tag", project: "Project", owner: "Owner", folder: "Folder",
    active: "State", retry: "Retries", min_ms: "Min ms", max_ms: "Max ms", grain: "Bucket", fp: "Fingerprint" };
  function activeFilters(form) {
    const box = document.querySelector("[data-active-filters]");
    if (!box) return;
    const cur = new URLSearchParams(location.search);
    const without = (keys) => { const p = new URLSearchParams(cur); keys.forEach((k) => p.delete(k)); const s = p.toString(); return location.pathname + (s ? "?" + s : ""); };
    const on = Object.keys(FILTER_LABELS).filter((k) => cur.get(k) && !(k === "grain" && cur.get(k) === "auto"));
    on.forEach((k) => {
      const field = form.elements[k];
      const opt = field && field.tagName === "SELECT" ? field.selectedOptions[0] : null;
      const a = el("a", "fchip");
      a.href = without([k]);
      a.title = "Remove this filter";
      a.append(el("span", null, FILTER_LABELS[k] + ":"), el("b", null, opt ? opt.textContent.trim() : cur.get(k)), el("i", null, "×"));
      box.append(a);
    });
    if (on.length > 1) { const all = el("a", "fchip clear", "Clear all"); all.href = without(on); box.append(all); }
  }
  function setupFilters() {
    const form = document.querySelector("form.filters");
    if (!form) return;
    const radios = [...form.querySelectorAll("[name=range]")];
    const custom = form.querySelector(".custom");
    const isCustom = () => radios.some((r) => r.checked && r.value === "custom");
    const sync = () => { if (!custom) return; custom.classList.toggle("hidden", !isCustom()); custom.querySelectorAll("input").forEach((i) => { i.disabled = !isCustom(); }); };
    radios.forEach((r) => r.addEventListener("change", () => { sync(); if (!isCustom()) form.requestSubmit(); }));
    sync();
    form.querySelectorAll("select").forEach((sel) => sel.addEventListener("change", () => form.requestSubmit()));
    const toggle = form.querySelector("[data-toggle]");
    if (toggle) toggle.addEventListener("click", () => {
      form.dataset.collapsed = form.dataset.collapsed === "1" ? "0" : "1";
      toggle.setAttribute("aria-expanded", String(form.dataset.collapsed === "0"));
    });
    form.addEventListener("submit", () => form.querySelectorAll("input, select").forEach((i) => { if (!i.value) i.disabled = true; }));
    const checked = form.querySelector(".seg input:checked");
    if (checked) checked.parentElement.scrollIntoView({ block: "nearest", inline: "center" });
    activeFilters(form);
    document.addEventListener("keydown", (e) => { // "/" jumps to the workflow search
      const typing = /^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement.tagName);
      if (e.key === "/" && !typing && form.elements.q) { e.preventDefault(); form.elements.q.focus(); }
    });
  }

  // ---------------------------------------------------------------- shell: menu, theme, links
  function setupShell() {
    // one button: on phones it opens the off-canvas menu, on wider screens it collapses the sidebar to an icon rail
    const root = document.documentElement, toggle = document.querySelector("[data-nav-toggle]");
    const phone = window.matchMedia("(max-width: 860px)");
    const setNav = (open) => document.body.classList.toggle("nav-open", open);
    const expanded = () => (phone.matches ? document.body.classList.contains("nav-open") : root.dataset.side !== "collapsed");
    const syncToggle = () => { if (toggle) toggle.setAttribute("aria-expanded", String(expanded())); };
    if (toggle) toggle.addEventListener("click", () => {
      if (phone.matches) setNav(!document.body.classList.contains("nav-open"));
      else {
        const collapse = root.dataset.side !== "collapsed";
        if (collapse) root.dataset.side = "collapsed"; else delete root.dataset.side;
        store.set("ni-side", collapse ? "collapsed" : "expanded");
      }
      syncToggle();
    });
    syncToggle();
    document.querySelectorAll("[data-nav-close]").forEach((n) => n.addEventListener("click", () => { setNav(false); syncToggle(); }));
    const menus = document.querySelectorAll("details[data-menu]");
    document.addEventListener("click", (e) => menus.forEach((m) => { if (!m.contains(e.target)) m.open = false; }));
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") { setNav(false); syncToggle(); menus.forEach((m) => { m.open = false; }); } });
    document.querySelectorAll("[data-theme-toggle]").forEach((btn) => btn.addEventListener("click", () => {
      store.set("ni-theme", document.documentElement.dataset.theme === "light" ? "dark" : "light");
      location.reload(); // charts read their colours from CSS variables when they are drawn
    }));
    document.querySelectorAll("a[data-keep]").forEach((a) => {
      const cur = new URLSearchParams(location.search), out = new URLSearchParams();
      CARRY.forEach((k) => { if (cur.get(k)) out.set(k, cur.get(k)); });
      const s = out.toString();
      if (s) a.href += (a.href.includes("?") ? "&" : "?") + s;
    });
    const sync = document.querySelector("[data-etl-sync]");
    if (sync) sync.addEventListener("click", async () => {
      const out = document.querySelector("[data-etl-out]");
      sync.disabled = true; out.textContent = "Syncing…";
      try {
        const r = await fetch(`${BASE}/api/etl/sync`, { method: "POST", headers: { "X-CSRF-Token": document.body.dataset.csrf }, credentials: "same-origin" });
        const res = await r.json();
        out.textContent = r.ok ? "Done: " + JSON.stringify(res) : "Failed: " + (res.detail || r.status);
        if (r.ok) refreshAll();
      } catch (e) { out.textContent = "Failed: " + e.message; }
      sync.disabled = false;
    });
  }

  // ---------------------------------------------------------------- searchable selects
  // A <select data-combo> keeps carrying the value; a text input in front of it filters the options by typing.
  let comboSeq = 0;
  function combo(select) {
    const LIMIT = 80;
    const options = [...select.options].map((o) => ({ value: o.value, label: o.textContent.trim() }));
    const blank = options.find((o) => o.value === "") || { value: "", label: "" };
    const id = `combo-${++comboSeq}`;
    const wrap = el("span", "combo"), input = el("input"), list = el("div", "combo-list hidden");
    const clear = el("button", "combo-clear", "×");
    clear.type = "button"; clear.tabIndex = -1; clear.title = "Clear"; clear.setAttribute("aria-label", `Clear: back to ${blank.label}`);
    input.type = "text"; input.autocomplete = "off"; input.spellcheck = false; input.placeholder = blank.label;
    input.setAttribute("role", "combobox"); input.setAttribute("aria-expanded", "false");
    input.setAttribute("aria-autocomplete", "list"); input.setAttribute("aria-controls", id);
    list.id = id; list.setAttribute("role", "listbox");
    select.classList.add("hidden"); select.before(wrap); wrap.append(input, clear, list); // before: the label then focuses the input
    let active = -1, shown = [];
    const current = () => options.find((o) => o.value === select.value) || blank;
    const settle = () => { input.value = select.value ? current().label : ""; wrap.classList.toggle("has-value", !!select.value); };
    const close = () => { list.classList.add("hidden"); input.setAttribute("aria-expanded", "false"); input.removeAttribute("aria-activedescendant"); active = -1; };
    const mark = () => {
      list.querySelectorAll(".combo-opt").forEach((n, i) => {
        n.classList.toggle("on", i === active);
        if (i === active) { n.scrollIntoView({ block: "nearest" }); input.setAttribute("aria-activedescendant", n.id); }
      });
      if (active < 0) input.removeAttribute("aria-activedescendant");
    };
    const choose = (o) => { select.value = o.value; settle(); close(); };
    const labelNode = (label, needle) => { // the typed part stands out
      const item = el("div", "combo-opt");
      const at = needle ? label.toLowerCase().indexOf(needle) : -1;
      if (at < 0) item.textContent = label;
      else item.append(label.slice(0, at), el("mark", null, label.slice(at, at + needle.length)), label.slice(at + needle.length));
      item.title = label;
      return item;
    };
    const open = (q) => {
      const needle = q.trim().toLowerCase();
      const all = options.filter((o) => !needle || (o.value !== "" && o.label.toLowerCase().includes(needle))); // "All …" is not a search hit
      // names that start with what was typed come first
      if (needle) all.sort((x, y) => x.label.toLowerCase().indexOf(needle) - y.label.toLowerCase().indexOf(needle));
      shown = all.slice(0, LIMIT);
      list.replaceChildren(...shown.map((o, i) => {
        const item = labelNode(o.label, needle);
        item.id = `${id}-${i}`;
        item.setAttribute("role", "option");
        item.setAttribute("aria-selected", String(o.value === select.value));
        if (o.value === select.value) item.classList.add("sel");
        item.addEventListener("mousedown", (e) => { e.preventDefault(); choose(o); });
        return item;
      }));
      if (!shown.length) list.append(el("div", "combo-none", `Nothing matches “${q.trim()}”`));
      else if (all.length > LIMIT) list.append(el("div", "combo-none", `First ${LIMIT} of ${nf.format(all.length)} — type to narrow down`));
      active = needle && shown.length ? 0 : shown.findIndex((o) => o.value === select.value && o.value !== "");
      list.classList.remove("hidden"); input.setAttribute("aria-expanded", "true");
      list.classList.remove("flip"); // keep the list inside the window
      if (list.getBoundingClientRect().right > window.innerWidth - 8) list.classList.add("flip");
      mark();
    };
    input.addEventListener("focus", () => { input.select(); open(""); });
    input.addEventListener("click", () => { if (list.classList.contains("hidden")) open(""); });
    input.addEventListener("input", () => open(input.value));
    input.addEventListener("blur", () => { if (!input.value.trim()) select.value = ""; settle(); close(); });
    clear.addEventListener("mousedown", (e) => { e.preventDefault(); select.value = ""; settle(); input.focus(); open(""); });
    input.addEventListener("keydown", (e) => {
      const isOpen = !list.classList.contains("hidden");
      const move = { ArrowDown: 1, ArrowUp: -1, PageDown: 8, PageUp: -8 }[e.key];
      if (move) {
        e.preventDefault();
        if (!isOpen) return open("");
        active = Math.max(0, Math.min(shown.length - 1, active + move));
        mark();
      } else if ((e.key === "Home" || e.key === "End") && isOpen && shown.length && active >= 0) {
        e.preventDefault(); active = e.key === "Home" ? 0 : shown.length - 1; mark();
      } else if (e.key === "Enter" && isOpen && active >= 0) { e.preventDefault(); choose(shown[active]); }
      else if (e.key === "Escape" && isOpen) { e.stopPropagation(); settle(); close(); }
    });
    settle();
  }

  // ---------------------------------------------------------------- jump-to search (Ctrl/Cmd + K)
  function setupSearch() {
    const dialog = document.querySelector("dialog[data-palette]");
    if (!dialog || !dialog.showModal) return;
    const input = dialog.querySelector("input"), out = dialog.querySelector(".palette-out");
    let items = [], active = 0, timer = null, seq = 0;
    const mark = () => items.forEach((n, i) => { n.classList.toggle("on", i === active); n.setAttribute("aria-selected", String(i === active)); if (i === active) n.scrollIntoView({ block: "nearest" }); });
    const count = dialog.querySelector("[data-palette-count]");
    const hint = (title, text) => {
      items = []; count.textContent = "";
      const box = el("div", "palette-hint");
      box.append(el("b", null, title), el("span", null, text));
      out.replaceChildren(box);
    };
    const emphasised = (label, needle) => { // the typed part stands out
      const b = el("b");
      const at = needle ? label.toLowerCase().indexOf(needle.toLowerCase()) : -1;
      if (at < 0) b.textContent = label;
      else b.append(label.slice(0, at), el("mark", null, label.slice(at, at + needle.length)), label.slice(at + needle.length));
      return b;
    };
    const render = (results, q) => {
      if (!results.length) return hint(`Nothing matches “${q}”`, "Try part of a workflow, project or user name, or a full execution id.");
      out.replaceChildren();
      let kind = null;
      items = results.map((r) => {
        if (r.kind !== kind) { kind = r.kind; out.append(el("div", "palette-kind", kind + "s")); }
        const a = el("a", "palette-item");
        a.href = carry(r.href); a.setAttribute("role", "option");
        a.append(el("i", "palette-badge " + r.kind.toLowerCase(), r.kind === "Execution" ? "#" : r.kind[0]), emphasised(r.label, q), el("span", null, r.sub || ""));
        a.addEventListener("mousemove", () => { const i = items.indexOf(a); if (i !== active) { active = i; mark(); } });
        out.append(a);
        return a;
      });
      count.textContent = `${results.length} ${results.length === 1 ? "result" : "results"}`;
      active = 0; mark();
    };
    const run = async () => {
      const q = input.value.trim(), mine = ++seq;
      if (!q) return hint("Jump to anything", "Type part of a workflow, project or user name, or an execution id.");
      try {
        const r = await fetch(`${BASE}/api/search?q=${encodeURIComponent(q)}`, { credentials: "same-origin" });
        if (!r.ok) throw new Error(String(r.status));
        const data = await r.json();
        if (mine === seq) render(data.results, q);
      } catch (e) { if (mine === seq) hint("Search is unavailable right now", "Try again in a moment."); }
    };
    const open = () => { if (dialog.open) return; dialog.showModal(); input.value = ""; run(); input.focus(); };
    document.querySelectorAll("[data-search-open]").forEach((b) => b.addEventListener("click", open));
    dialog.querySelectorAll("[data-palette-close]").forEach((b) => b.addEventListener("click", () => dialog.close()));
    document.addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); open(); } });
    dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); }); // a click on the backdrop
    input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(run, 120); });
    input.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (items.length) { active = (active + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length; mark(); }
      } else if (e.key === "Enter" && items[active]) { e.preventDefault(); location.href = items[active].href; }
    });
  }

  function paginateStatic(table) {
    const rows = [...table.tBodies[0].rows];
    if (rows.length <= PAGE_SIZES[0]) return;
    let size = PAGE_SIZES[0], page = 1;
    const pager = el("div", "pager");
    table.closest(".report-table, .table-wrap, div").after(pager);
    const draw = () => {
      const per = size === "all" ? rows.length : size, pages = Math.max(1, Math.ceil(rows.length / per));
      page = Math.min(page, pages);
      rows.forEach((r, i) => { r.hidden = i < (page - 1) * per || i >= page * per; });
      const pick = el("select");
      pick.setAttribute("aria-label", "Rows per page");
      PAGE_SIZES.forEach((n) => pick.append(new Option(String(n), String(n))));
      pick.append(new Option("All", "all"));
      pick.value = String(size);
      pick.addEventListener("change", () => { size = pick.value === "all" ? "all" : Number(pick.value); page = 1; draw(); });
      const label = el("label", "per");
      label.append("Rows per page", pick);
      const from = (page - 1) * per + 1;
      pager.replaceChildren(label, el("span", "range", `${nf.format(from)}–${nf.format(Math.min(rows.length, page * per))} of ${nf.format(rows.length)}`));
      if (pages > 1) {
        const mk = (text, target, off) => { const b = el("button", null, text); b.type = "button"; b.disabled = off; b.addEventListener("click", () => { page = target; draw(); }); return b; };
        pager.append(mk("‹ Prev", page - 1, page <= 1), el("span", null, `Page ${page} of ${pages}`), mk("Next ›", page + 1, page >= pages));
      }
    };
    draw();
  }

  function boot() {
    if (window.Chart) {
      Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
      Chart.defaults.font.size = 11;
    }
    setupShell();
    setupSearch();
    document.querySelectorAll("select[data-combo]").forEach(combo);
    document.querySelectorAll("table[data-paged]").forEach(paginateStatic);
    setupFilters();
    setupRefresh();
    const widgets = document.querySelectorAll("[data-widget]");
    if ("IntersectionObserver" in window) { // below-the-fold widgets load when they come near the viewport
      const io = new IntersectionObserver((entries) => entries.forEach((e) => { if (e.isIntersecting) { io.unobserve(e.target); mount(e.target); } }), { rootMargin: "400px" });
      widgets.forEach((w) => io.observe(w));
    } else widgets.forEach(mount);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();
