"use strict";

const $ = (id) => document.getElementById(id);
const el = (tag, attrs = {}, text) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (text !== undefined) n.textContent = text;
  return n;
};
const SVG = "http://www.w3.org/2000/svg";
const svg = (tag, attrs = {}) => {
  const n = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  return n;
};

function fmt(v, col = "") {
  if (typeof v !== "number") return v ?? "";
  if (/pct|rate/.test(col)) return v.toFixed(2) + "%";
  if (/revenue|value|price|sales/.test(col)) return "₹" + Math.round(v).toLocaleString("en-IN");
  return Number.isInteger(v) ? v.toLocaleString("en-IN") : v.toFixed(2);
}
function short(v, col) {
  if (/pct|rate/.test(col)) return v.toFixed(1) + "%";
  const a = Math.abs(v);
  const s = a >= 1e7 ? (v / 1e7).toFixed(1) + "Cr" : a >= 1e5 ? (v / 1e5).toFixed(1) + "L" : a >= 1e3 ? (v / 1e3).toFixed(1) + "k" : String(Math.round(v));
  return (/revenue|value|price|sales/.test(col) ? "₹" : "") + s;
}

// ---- status, guide, examples ----
fetch("/api/status").then((r) => r.json()).then((s) => {
  const b = $("status");
  b.textContent = s.ai ? "AI on" : "AI off · standard questions only";
  b.title = s.ai ? "Questions are understood by a language model." : "No AI key is set, so only the standard question types are understood.";
  b.classList.toggle("ai", s.ai);
  $("rulesToggle").hidden = !s.ai;
});

fetch("/api/guide").then((r) => r.json()).then((d) => {
  const box = $("guide");
  const group = (title, items, cls = "") => {
    box.append(el("h3", {}, title));
    const ul = el("ul", { class: cls });
    items.forEach((i) => ul.append(el("li", {}, i)));
    box.append(ul);
  };
  box.append(el("p", { class: "period" }, `Sales from ${d.period}.`));
  group("Measure", d.measures);
  group("Break down by", d.breakdowns);
  group("Cities", d.cities, "inline");
  group("Categories", d.categories, "inline");
  for (const q of d.examples) {
    const b = el("button", { type: "button" }, q);
    b.onclick = () => { $("q").value = q; submit(); };
    $("examples").append(b);
  }
});

// ---- asking ----
async function call(url, body) {
  $("error").hidden = true;
  $("loading").hidden = false;
  document.querySelectorAll("button").forEach((b) => (b.disabled = true));
  try {
    const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await r.json();
    if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : "The request was not valid.");
    render(data);
  } catch (e) {
    $("error").textContent = e.message || "Something went wrong.";
    $("error").hidden = false;
  } finally {
    $("loading").hidden = true;
    document.querySelectorAll("button").forEach((b) => (b.disabled = false));
  }
}
function submit() {
  const q = $("q").value.trim();
  if (!q) { $("q").focus(); return; }
  call("/api/ask", { question: q, mode: $("rulesOnly").checked ? "rules" : "auto" });
}
$("ask").addEventListener("submit", (e) => { e.preventDefault(); submit(); });
$("runSql").onclick = () => call("/api/sql", { sql: $("sql").value });

// ---- rendering ----
function render(a) {
  $("result").hidden = false;
  const eng = { ai: "Answered by AI", rules: "Standard answer", manual: "Your query" }[a.engine];
  $("engine").textContent = eng;
  $("engine").classList.toggle("ai", a.engine === "ai");
  $("meta").textContent = `${a.rows.length} row${a.rows.length === 1 ? "" : "s"} · ${a.elapsed_ms} ms`;
  $("explanation").textContent = a.explanation;
  $("summary").hidden = !a.summary;
  $("summary").textContent = a.summary || "";
  $("insights").replaceChildren(...a.insights.map((t) => el("li", {}, t)));
  $("notes").replaceChildren(...a.notes.map((t) => el("p", {}, t)));
  $("sql").value = a.sql;
  renderChart(a);
  renderTable(a);
}

function renderTable(a) {
  const t = $("table");
  const head = el("tr");
  a.columns.forEach((c, i) => head.append(el("th", { scope: "col" }, (a.labels || a.columns)[i])));
  const thead = el("thead"); thead.append(head);
  const tbody = el("tbody");
  for (const row of a.rows) {
    const tr = el("tr");
    row.forEach((v, i) => tr.append(el("td", typeof v === "number" ? { class: "num" } : {}, fmt(v, a.columns[i]))));
    tbody.append(tr);
  }
  t.replaceChildren(thead, tbody);
}

const tip = el("div", { class: "tip", hidden: "" });
document.body.append(tip);
function hover(node, text) {
  node.addEventListener("mousemove", (e) => { tip.hidden = false; tip.textContent = text; tip.style.left = e.clientX + 12 + "px"; tip.style.top = e.clientY + 12 + "px"; });
  node.addEventListener("mouseleave", () => (tip.hidden = true));
}

function renderChart(a) {
  const box = $("chart");
  box.replaceChildren();
  const c = a.chart;
  if (c.type === "stat") {
    box.hidden = false;
    const yi = a.columns.indexOf(c.y);
    const caption = c.x ? `${a.rows[0][a.columns.indexOf(c.x)]} · ${a.labels[yi]}` : a.labels[yi];
    box.append(el("div", { class: "stat" }, fmt(a.rows[0][yi], c.y)), el("div", { class: "muted" }, caption));
    return;
  }
  if (c.type !== "bar" && c.type !== "line") { box.hidden = true; return; }
  box.hidden = false;
  const xi = a.columns.indexOf(c.x), yi = a.columns.indexOf(c.y);
  const x2 = c.x2 ? a.columns.indexOf(c.x2) : -1;
  const pts = a.rows.filter((r) => r[yi] !== null).map((r) => ({ x: String(r[xi]) + (x2 >= 0 ? " " + r[x2] : ""), y: Number(r[yi]) }));
  const W = 760, H = 300, L = 64, R = 12, T = 16, B = c.type === "bar" ? 70 : 40;
  const max = Math.max(...pts.map((p) => p.y), 0) * 1.08 || 1;
  const min = Math.min(0, ...pts.map((p) => p.y));
  const yPos = (v) => T + (H - T - B) * (1 - (v - min) / (max - min));
  const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${c.type} chart of ${a.labels[yi]} by ${a.labels[xi]}` });

  for (let i = 0; i <= 4; i++) {
    const v = min + ((max - min) * i) / 4, y = yPos(v);
    s.append(svg("line", { x1: L, x2: W - R, y1: y, y2: y, stroke: "#24272b" }));
    const t = svg("text", { x: L - 8, y: y + 4, "text-anchor": "end" }); t.textContent = short(v, c.y); s.append(t);
  }
  const step = (W - L - R) / pts.length;
  if (c.type === "bar") {
    const bw = Math.max(4, Math.min(48, step - 6));
    pts.forEach((p, i) => {
      const x = L + i * step + (step - bw) / 2, y = yPos(Math.max(p.y, 0)), h = Math.abs(yPos(p.y) - yPos(0));
      const r = svg("rect", { x, y: p.y >= 0 ? y : yPos(0), width: bw, height: Math.max(h, 1), fill: i === 0 ? "#c5ff43" : "#5b6a3a", rx: 2 });
      hover(r, `${p.x}: ${fmt(p.y, c.y)}`); s.append(r);
      const lab = svg("text", { x: x + bw / 2, y: H - B + 14, "text-anchor": "end", transform: `rotate(-35 ${x + bw / 2} ${H - B + 14})` });
      lab.textContent = p.x.length > 16 ? p.x.slice(0, 15) + "…" : p.x; s.append(lab);
    });
  } else {
    const xPos = (i) => L + step * i + step / 2;
    const d = pts.map((p, i) => `${i ? "L" : "M"}${xPos(i).toFixed(1)},${yPos(p.y).toFixed(1)}`).join(" ");
    s.append(svg("path", { d, fill: "none", stroke: "#c5ff43", "stroke-width": 2 }));
    const every = Math.ceil(pts.length / 12);
    pts.forEach((p, i) => {
      const dot = svg("circle", { cx: xPos(i), cy: yPos(p.y), r: 4, fill: "#08090a", stroke: "#c5ff43", "stroke-width": 2 });
      hover(dot, `${p.x}: ${fmt(p.y, c.y)}`); s.append(dot);
      if (i % every === 0 || i === pts.length - 1) {
        const t = svg("text", { x: xPos(i), y: H - B + 18, "text-anchor": "middle" }); t.textContent = p.x; s.append(t);
      }
    });
  }
  box.append(s);
}
