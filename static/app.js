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

// Formats come from the server ("money", "pct", "num", "text"), so uploaded files with any column names show correctly.
function fmt(v, kind = "num") {
  if (typeof v !== "number") return v ?? "";
  if (kind === "pct") return v.toFixed(2) + "%";
  if (kind === "money") return "₹" + Math.round(v).toLocaleString("en-IN");
  return Number.isInteger(v) ? v.toLocaleString("en-IN") : v.toLocaleString("en-IN", { maximumFractionDigits: 2 });
}
function short(v, kind) {
  if (kind === "pct") return v.toFixed(1) + "%";
  const a = Math.abs(v);
  const s = a >= 1e7 ? (v / 1e7).toFixed(1) + "Cr" : a >= 1e5 ? (v / 1e5).toFixed(1) + "L" : a >= 1e3 ? (v / 1e3).toFixed(1) + "k" : String(Math.round(v * 100) / 100);
  return (kind === "money" ? "₹" : "") + s;
}
const kindOf = (a, col) => (a.formats || [])[a.columns.indexOf(col)] || "num";

async function api(url, opts = {}) {
  const r = await fetch(url, opts);
  let data = {};
  try { data = await r.json(); } catch { /* empty body */ }
  if (!r.ok) {
    const e = new Error(typeof data.detail === "string" ? data.detail : "The request was not valid.");
    e.status = r.status;
    throw e;
  }
  return data;
}

// ---- state: which data is in use ----
const STORE_KEY = "bi.dataset";
let dataset = localStorage.getItem(STORE_KEY) || "sample";
let aiOn = false;
let pending = null; // an upload whose columns are being checked

function show(panel) {
  $("uploadPanel").hidden = panel !== "upload";
  $("columnsPanel").hidden = panel !== "columns";
  $("askArea").hidden = panel !== "ask";
}
function notice(text) {
  $("notice").textContent = text || "";
  $("notice").hidden = !text;
}

api("/api/status").then((s) => {
  aiOn = s.ai;
  const b = $("status");
  b.textContent = s.ai ? "AI on" : "AI off · standard questions only";
  b.title = s.ai ? "Questions are understood by a language model." : "No AI key is set, so only the standard question types are understood.";
  b.classList.toggle("ai", s.ai);
  $("rulesToggle").hidden = !s.ai;
  $("aiPrivacy").hidden = !s.ai;
});

async function useDataset(id, { quiet = false } = {}) {
  let g;
  try {
    g = await api(`/api/guide?dataset=${encodeURIComponent(id)}`);
  } catch (e) {
    if (id !== "sample") {
      localStorage.removeItem(STORE_KEY);
      if (!quiet) notice("");
      notice(e.message + " Showing the sample data.");
      return useDataset("sample", { quiet: true });
    }
    throw e;
  }
  dataset = id;
  if (id === "sample") localStorage.removeItem(STORE_KEY); else localStorage.setItem(STORE_KEY, id);
  const ds = g.dataset;
  $("dsName").textContent = ds.sample ? "Sample shop data (made up)" : ds.name;
  $("dsMeta").textContent = ds.sample ? "" : `${ds.rows.toLocaleString("en-IN")} rows · deleted automatically ${new Date(ds.expires).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}`;
  $("checkBtn").hidden = $("sampleBtn").hidden = $("deleteBtn").hidden = ds.sample;
  $("foot").textContent = ds.sample
    ? "Sample data is made up (fixed seed): orders from Jan 2024 to Dec 2025 across five Indian cities."
    : `Answering from your file “${ds.name}”. It stays on this server and is deleted automatically.`;
  renderGuide(g);
  $("result").hidden = true;
  $("error").hidden = true;
  show("ask");
}

function renderGuide(d) {
  const box = $("guide");
  box.replaceChildren();
  const group = (title, items, cls = "") => {
    if (!items || !items.length) return;
    box.append(el("h3", {}, title));
    const ul = el("ul", { class: cls });
    items.forEach((i) => ul.append(el("li", {}, i)));
    box.append(ul);
  };
  if (d.period) box.append(el("p", { class: "period" }, `Sales from ${d.period}.`));
  group("Measure", d.measures);
  group("Break down by", d.breakdowns);
  (d.lists || []).forEach((l) => group(l.title, l.values, "inline"));
  const ex = $("examples");
  ex.replaceChildren();
  for (const q of d.examples) {
    const b = el("button", { type: "button" }, q);
    b.onclick = () => { $("q").value = q; submit(); };
    ex.append(b);
  }
}

// ---- upload ----
$("uploadBtn").onclick = () => { notice(""); show("upload"); $("file").value = ""; $("file").focus(); };
$("cancelUpload").onclick = () => show("ask");
$("sampleBtn").onclick = () => { notice(""); useDataset("sample"); };
$("checkBtn").onclick = async () => {
  try { openColumns(await api(`/api/datasets/${dataset}`)); } catch (e) { notice(e.message); }
};
$("deleteBtn").onclick = async () => {
  if (!confirm("Delete your uploaded file from the server now? You can upload it again later.")) return;
  try { await api(`/api/datasets/${dataset}`, { method: "DELETE" }); } catch { /* already gone */ }
  notice("Your file was deleted from the server. Showing the sample data.");
  useDataset("sample", { quiet: true });
};

async function uploadFile(file) {
  if (!file) return;
  if (!/\.csv$/i.test(file.name) && file.type !== "text/csv") {
    notice("Please choose a .csv file. In Excel: File › Save As › CSV.");
    return;
  }
  if (file.size > 10 * 1024 * 1024) { notice("The file is larger than 10 MB."); return; }
  notice(`Reading ${file.name}…`);
  const form = new FormData();
  form.append("file", file);
  try {
    const d = await api("/api/datasets", { method: "POST", body: form });
    notice("");
    openColumns(d);
  } catch (e) {
    notice(e.message);
  }
}
$("file").addEventListener("change", (e) => uploadFile(e.target.files[0]));
const drop = $("drop");
["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => uploadFile(e.dataTransfer.files[0]));

// ---- check columns ----
const TYPE_WORDS = { date: "Dates", number: "Numbers", text: "Text" };
function openColumns(d) {
  pending = d;
  show("columns");
  $("colsError").hidden = true;
  $("colsSummary").textContent = `${d.name}: ${d.rows.toLocaleString("en-IN")} rows and ${d.columns.length} columns. Check what each column means, then start asking. Only “Used as” can be changed.`;
  const notes = [...d.notes];
  d.columns.forEach((c) => {
    if (c.type === "date") notes.push(`Dates in “${c.header}” were read as ${c.date_format_words}.`);
    if (c.unreadable) notes.push(`${c.unreadable} value${c.unreadable === 1 ? "" : "s"} in “${c.header}” couldn't be read and will be left out of totals.`);
  });
  if (!d.columns.some((c) => c.role === "revenue")) notes.push("No sales amount column was recognised. Pick one under “Used as” to ask about revenue.");
  $("colsNotes").replaceChildren(...notes.map((t) => el("li", {}, t)));

  const body = $("colsBody");
  body.replaceChildren();
  for (const c of d.columns) {
    const tr = el("tr");
    tr.append(el("th", { scope: "row" }, c.header));
    tr.append(el("td", {}, TYPE_WORDS[c.type] + (c.empty ? ` · ${c.empty} empty` : "")));
    tr.append(el("td", { class: "examples" }, (c.examples || []).join(", ")));
    const sel = el("select", { "data-col": c.name, "aria-label": `Use of ${c.header}` });
    sel.append(el("option", { value: "" }, "Not used for anything special"));
    for (const [role, label] of Object.entries(d.roles)) {
      const fits = { date: ["date"], revenue: ["number"], quantity: ["number"], price: ["number"], order_id: ["text", "number"] }[role] || ["text"];
      if (fits.includes(c.type)) sel.append(el("option", { value: role }, label));
    }
    sel.value = c.role || "";
    const td = el("td"); td.append(sel); tr.append(td);
    body.append(tr);
  }

  const pv = $("previewTable");
  const head = el("tr");
  d.columns.forEach((c) => head.append(el("th", { scope: "col" }, c.header)));
  const thead = el("thead"); thead.append(head);
  const tb = el("tbody");
  d.preview.forEach((row) => {
    const tr = el("tr");
    row.forEach((v, i) => tr.append(el("td", typeof v === "number" ? { class: "num" } : {}, fmt(v, d.columns[i].role === "revenue" || d.columns[i].role === "price" ? "money" : "num"))));
    tb.append(tr);
  });
  pv.replaceChildren(thead, tb);
  $("colsTitle").focus?.();
}

$("confirmCols").onclick = async () => {
  const roles = {};
  document.querySelectorAll("#colsBody select").forEach((s) => (roles[s.dataset.col] = s.value || null));
  try {
    const d = await api(`/api/datasets/${pending.id}/roles`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ roles }) });
    pending = null;
    notice(`Now answering from ${d.name}.`);
    await useDataset(d.id, { quiet: true });
    $("q").focus();
  } catch (e) {
    $("colsError").textContent = e.message;
    $("colsError").hidden = false;
  }
};
$("cancelCols").onclick = async () => {
  // A new upload that was never confirmed is removed; an existing one is left as it was.
  if (pending && !pending.confirmed) {
    try { await api(`/api/datasets/${pending.id}`, { method: "DELETE" }); } catch { /* ignore */ }
  }
  pending = null;
  show("ask");
};

// ---- asking ----
async function call(url, body) {
  $("error").hidden = true;
  $("loading").hidden = false;
  const buttons = [...document.querySelectorAll("#askArea button")];
  buttons.forEach((b) => (b.disabled = true));
  try {
    const data = await api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...body, dataset }) });
    render(data);
  } catch (e) {
    if (e.status === 404 && dataset !== "sample") {
      notice(e.message);
      useDataset("sample", { quiet: true });
      return;
    }
    $("error").textContent = e.message || "Something went wrong.";
    $("error").hidden = false;
  } finally {
    $("loading").hidden = true;
    buttons.forEach((b) => (b.disabled = false));
  }
}
function submit() {
  const q = $("q").value.trim();
  if (!q) { $("q").focus(); return; }
  call("/api/ask", { question: q, mode: $("rulesOnly").checked ? "rules" : "auto" });
}
$("ask").addEventListener("submit", (e) => { e.preventDefault(); submit(); });
$("runSql").onclick = () => call("/api/sql", { sql: $("sql").value });

useDataset(dataset, { quiet: true });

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
    row.forEach((v, i) => tr.append(el("td", typeof v === "number" ? { class: "num" } : {}, fmt(v, (a.formats || [])[i]))));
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
    box.append(el("div", { class: "stat" }, fmt(a.rows[0][yi], kindOf(a, c.y))), el("div", { class: "muted" }, caption));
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
    const t = svg("text", { x: L - 8, y: y + 4, "text-anchor": "end" }); t.textContent = short(v, kindOf(a, c.y)); s.append(t);
  }
  const step = (W - L - R) / pts.length;
  if (c.type === "bar") {
    const bw = Math.max(4, Math.min(48, step - 6));
    pts.forEach((p, i) => {
      const x = L + i * step + (step - bw) / 2, y = yPos(Math.max(p.y, 0)), h = Math.abs(yPos(p.y) - yPos(0));
      const r = svg("rect", { x, y: p.y >= 0 ? y : yPos(0), width: bw, height: Math.max(h, 1), fill: i === 0 ? "#c5ff43" : "#5b6a3a", rx: 2 });
      hover(r, `${p.x}: ${fmt(p.y, kindOf(a, c.y))}`); s.append(r);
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
      hover(dot, `${p.x}: ${fmt(p.y, kindOf(a, c.y))}`); s.append(dot);
      if (i % every === 0 || i === pts.length - 1) {
        const t = svg("text", { x: xPos(i), y: H - B + 18, "text-anchor": "middle" }); t.textContent = p.x; s.append(t);
      }
    });
  }
  box.append(s);
}
