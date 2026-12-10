// app.js - all browser logic in plain JavaScript (no framework, no build step).
// Sections: state -> helpers -> upload -> sidebar -> asking -> rendering answers -> charts -> extras

// ===================== STATE =====================
let sessionId = null;          // returned by /api/upload
let lastQuestion = "";         // used when the user clicks a clarification option
const $ = (id) => document.getElementById(id);

// ===================== SMALL HELPERS =====================
function el(tag, attrs = {}, ...children) {
  // tiny helper: el("div", {class: "x"}, "text") -> <div class="x">text</div>
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const c of children) if (c !== null && c !== undefined) node.append(c);
  return node;
}

function fmt(v) {
  // numbers -> "1,234.56"; everything else as text
  if (v === null || v === undefined) return "";
  if (typeof v === "number") {
    return Number.isInteger(v) ? v.toLocaleString() : v.toLocaleString(undefined, { maximumFractionDigits: 2 });
  }
  return String(v);
}

async function api(path, body) {
  const res = await fetch(path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({ error: "Unexpected server reply." }));
  if (!res.ok) throw new Error(data.error || "Request failed");
  return data;
}

function renderTable(payload) {
  if (!payload) return null;
  const table = el("table");
  const head = el("tr");
  payload.columns.forEach((c) => head.append(el("th", { scope: "col" }, c)));
  table.append(el("thead", {}, head));
  const body = el("tbody");
  payload.rows.forEach((row) => {
    const tr = el("tr");
    row.forEach((v) => tr.append(el("td", { class: typeof v === "number" ? "num" : "" }, fmt(v))));
    body.append(tr);
  });
  table.append(body);
  const wrap = el("div", { class: "table-wrap" }, table);
  if (payload.truncated) {
    wrap.append(el("p", { class: "muted" }, `Showing the first ${payload.rows.length} of ${payload.total_rows.toLocaleString()} rows. Download for the full result.`));
  }
  return wrap;
}

function scrollDown() { $("messages").scrollTop = $("messages").scrollHeight; }

// ===================== UPLOAD =====================
function setupUpload() {
  const dz = $("dropzone"), input = $("fileInput");
  dz.addEventListener("click", () => input.click());
  dz.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") input.click(); });
  dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("drag"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("drag"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault(); dz.classList.remove("drag");
    if (e.dataTransfer.files.length) uploadFile(e.dataTransfer.files[0]);
  });
  input.addEventListener("change", () => { if (input.files.length) uploadFile(input.files[0]); });
}

function uploadFile(file) {
  // XMLHttpRequest (instead of fetch) because it reports upload progress
  const form = new FormData();
  form.append("file", file);
  const xhr = new XMLHttpRequest();
  $("progress").hidden = false;
  xhr.upload.onprogress = (e) => { if (e.lengthComputable) $("progressBar").style.width = `${(e.loaded / e.total) * 100}%`; };
  xhr.onload = () => {
    $("progress").hidden = true;
    $("progressBar").style.width = "0";
    let data = {};
    try { data = JSON.parse(xhr.responseText); } catch { data = { error: "Upload failed." }; }
    if (xhr.status !== 200) { addBotError(data.error || "Upload failed."); return; }
    $("messages").innerHTML = "";
    showSummary(data);
    addBotText(`Loaded **${data.filename}**: ${data.rows.toLocaleString()} rows and ${data.columns.length} columns. Ask me anything about it!`);
  };
  xhr.onerror = () => { $("progress").hidden = true; addBotError("Upload failed. Is the server running?"); };
  xhr.open("POST", "/api/upload");
  xhr.send(form);
}

// ===================== SIDEBAR =====================
function showSummary(s) {
  sessionId = s.session_id;
  $("fileInfo").hidden = false;
  $("fileName").textContent = s.filename;
  $("fileStats").textContent = `${s.rows.toLocaleString()} rows · ${s.columns.length} columns` +
    (s.flagged_rows ? ` · ${s.flagged_rows} total row(s) set aside` : "");
  const modeText = s.llm_mode === "offline" ? "built-in (verified)" : `LLM (${s.llm_mode})`;
  $("modeBadge").innerHTML = `<span class="badge-dot"></span><span>${modeText}</span>`;

  const sel = $("sheetSelect");
  sel.innerHTML = "";
  s.sheets.forEach((n) => sel.append(el("option", { value: n }, n)));
  sel.value = s.active_sheet;
  sel.hidden = $("sheetLabel").hidden = s.sheets.length < 2;

  $("columnList").innerHTML = "";
  s.columns.forEach((c) => {
    $("columnList").append(el("li", { title: `original name: ${c.original}` },
      el("span", {}, c.name), el("span", { class: "type" }, `${c.type}${c.missing_pct ? ` · ${c.missing_pct}% missing` : ""}`)));
  });
  $("preview").innerHTML = "";
  $("preview").append(renderTable(s.preview));
  $("prepLog").innerHTML = "";
  s.prep_log.forEach((line) => $("prepLog").append(el("li", {}, line)));

  $("dateQuestion").hidden = !s.date_order_question;
  $("spellingBox").innerHTML = "";
  for (const [col, groups] of Object.entries(s.spelling_suggestions || {})) {
    const text = Object.entries(groups).map(([canon, vars]) => `${vars.map((v) => `"${v}"`).join(", ")} → "${canon}"`).join("; ");
    $("spellingBox").append(el("div", { class: "notice" },
      el("p", {}, `Inconsistent spellings in ${col}: ${text}`),
      el("button", { onclick: () => normalizeColumn(col) }, "Apply (merge them)")));
  }
  $("warningBox").innerHTML = "";
  (s.warnings || []).forEach((w) => $("warningBox").append(el("p", { class: "warning" }, "⚠ " + w)));

  $("question").disabled = $("sendBtn").disabled = false;
  $("question").placeholder = "e.g. " + (s.starter_questions[1] || "total sales");
  $("starters").innerHTML = "";
  s.starter_questions.forEach((q) => $("starters").append(el("button", { onclick: () => ask(q) }, q)));
  renderChips(s.context);
}

async function normalizeColumn(col) {
  try {
    const s = await api("/api/normalize", { session_id: sessionId, column: col });
    showSummary(s);
    addBotText(`Merged ${s.changed} cell(s) in ${col}. You can see the change in the Data preparation log.`);
  } catch (e) { addBotError(e.message); }
}

function renderChips(ctx) {
  const box = $("chips");
  box.innerHTML = "";
  if (!ctx || !ctx.filters || !ctx.filters.length) return;
  box.append(el("span", { class: "muted" }, "Active filters:"));
  ctx.filters.forEach((label) => {
    box.append(el("span", { class: "chip" }, label,
      el("button", { "aria-label": `Remove filter ${label}`, onclick: () => removeFilter(label) }, "×")));
  });
  box.append(el("button", { class: "chip", onclick: clearContext }, "Clear all"));
}

async function removeFilter(label) {
  renderChips(await api("/api/context", { session_id: sessionId, action: "remove_filter", label }));
}
async function clearContext() {
  renderChips(await api("/api/context", { session_id: sessionId, action: "clear" }));
}

// ===================== ASKING =====================
async function ask(question, clarification = null) {
  if (!sessionId || !question.trim()) return;
  lastQuestion = question;
  if (!clarification) addUser(question);
  else addUser(clarification.label || question);
  $("question").value = "";
  const thinking = el("div", { class: "msg bot" }, el("div", { class: "bubble thinking" }, "Understanding your question…"));
  $("messages").append(thinking);
  scrollDown();
  try {
    // streaming endpoint: progress events, then the final answer
    const res = await fetch("/api/ask_stream", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, question, clarification }),
    });
    if (!res.ok) { const d = await res.json(); throw new Error(d.error || "Request failed"); }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "", answer = null;
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop();
      for (const part of parts) {
        const event = (part.match(/^event: (.*)$/m) || [])[1];
        const data = JSON.parse((part.match(/^data: (.*)$/m) || [])[1] || "{}");
        if (event === "progress") thinking.firstChild.textContent = data.text + "…";
        if (event === "answer") answer = data;
      }
    }
    thinking.remove();
    renderAnswer(answer || { type: "error", explanation: "No answer received." }, question);
  } catch (e) {
    thinking.remove();
    addBotError(e.message);
  }
}

// ===================== RENDERING =====================
function addUser(text) {
  $("messages").append(el("div", { class: "msg user" }, el("div", { class: "bubble" }, text)));
  scrollDown();
}
function addBotText(text) {
  const p = el("p", { class: "explanation" });
  p.innerHTML = text.replace(/[<>&]/g, (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;" }[c]))
    .replace(/\*\*(.*?)\*\*/g, "<strong>$1</strong>");
  $("messages").append(el("div", { class: "msg bot" }, el("div", { class: "bubble" }, p)));
  scrollDown();
}
function addBotError(text) {
  $("messages").append(el("div", { class: "msg bot" }, el("div", { class: "bubble warning" }, "⚠ " + text)));
  scrollDown();
}

function renderAnswer(r, question) {
  const card = el("div", { class: "bubble" });
  if (r.headline) card.append(el("p", { class: "headline" }, r.headline));
  if (r.explanation) card.append(el("p", { class: "explanation" }, r.explanation));

  if (r.type === "answer") {
    if (r.assumptions && r.assumptions.length) {
      const ul = el("ul", { class: "assumptions", "aria-label": "Assumptions" });
      r.assumptions.forEach((a) => ul.append(el("li", {}, a)));
      card.append(ul);
    }
    (r.warnings || []).forEach((w) => card.append(el("p", { class: "warning" }, "⚠ " + w)));
    const canChart = r.chart && typeof Plotly !== "undefined";
    if (canChart) card.append(renderChart(r.chart));
    if (!canChart && r.table && r.table.rows.length <= 25) card.append(renderTable(r.table));
    if (r.chart && !canChart) card.append(el("p", { class: "muted" }, "(Charts need an internet connection to load Plotly; showing the table instead.)"));
    card.append(renderHowTo(r));
    card.append(renderActions(r, question));
  }
  if (r.type === "clarify" && r.options.length) {
    const box = el("div", { class: "options" });
    r.options.forEach((opt) => box.append(el("button", {
      onclick: () => ask(r.question || lastQuestion, { term: r.clarify_term, column: opt, label: `I mean ${opt}` }),
    }, opt)));
    card.append(box);
  }
  if (r.type === "not_found" && r.options.length) {
    card.append(el("p", { class: "muted" }, "Tip: rephrase your question using one of these column names."));
  }
  if (r.type === "uncertain" && r.options.length) {
    const box = el("div", { class: "options" });
    r.options.forEach((opt) => box.append(el("button", {
      onclick: () => ask(r.question || lastQuestion, { engine: opt.startsWith("AI") ? "llm" : "rules", label: opt }),
    }, opt)));
    card.append(box);
  }
  if (r.suggestions && r.suggestions.length) {
    const box = el("div", { class: "suggestions" });
    r.suggestions.forEach((s) => box.append(el("button", { onclick: () => ask(s) }, s)));
    card.append(box);
  }
  $("messages").append(el("div", { class: "msg bot" }, card));
  if (r.context) renderChips(r.context);
  scrollDown();
}

function renderHowTo(r) {
  const d = el("details", { class: "howto" }, el("summary", {}, "How I got this"));
  if (r.confidence) {
    d.append(el("p", {}, el("span", { class: `conf ${r.confidence}` }, `Confidence: ${r.confidence}`),
      el("span", { class: "muted" }, ` engine: ${r.engine}, attempts: ${r.attempts}`)));
  }
  if (r.interpretation) d.append(el("p", {}, el("strong", {}, "What I computed: "), r.interpretation));
  if (r.rows_used !== null && r.rows_used !== undefined) {
    d.append(el("p", {}, `Based on ${r.rows_used.toLocaleString()} of ${r.rows_total.toLocaleString()} rows.`));
  }
  if (r.filters && r.filters.length) d.append(el("p", {}, el("strong", {}, "Filters: "), r.filters.join("; ")));
  if (r.checks && r.checks.length) {
    const ul = el("ul", { class: "assumptions" });
    r.checks.forEach((c) => ul.append(el("li", {}, "✔ " + c)));
    d.append(el("strong", {}, "Checks"), ul);
  }
  d.append(el("strong", {}, "Code that was run"), el("pre", { class: "code" }, r.code));
  if (r.table) d.append(el("strong", {}, "Result table"), renderTable(r.table));
  if (r.support_table) d.append(el("strong", {}, "Supporting table"), renderTable(r.support_table));
  return d;
}

function renderActions(r, question) {
  const copyText = `${r.headline}\n${r.explanation}`;
  const box = el("div", { class: "actions" },
    el("button", { onclick: (e) => { navigator.clipboard.writeText(copyText); const b = e.target; b.textContent = "Copied ✓"; setTimeout(() => b.textContent = "Copy answer", 2000); } }, "Copy answer"),
    el("button", { onclick: () => window.open(`/api/download/${sessionId}/${r.id}?format=csv`) }, "Download CSV"),
    el("button", { onclick: () => window.open(`/api/download/${sessionId}/${r.id}?format=xlsx`) }, "Download XLSX"),
    el("button", { "aria-label": "Good answer", onclick: (e) => sendFeedback(r.id, "up", question, e.target) }, "👍"),
    el("button", { "aria-label": "Bad answer", onclick: (e) => sendFeedback(r.id, "down", question, e.target) }, "👎"));
  return box;
}

async function sendFeedback(id, rating, question, button) {
  await api("/api/feedback", { session_id: sessionId, message_id: id, rating, question });
  button.textContent = rating === "up" ? "👍 thanks" : "👎 noted";
}

// ===================== CHARTS (Plotly) =====================
function renderChart(spec) {
  const wrap = el("div");
  const div = el("div", { class: "chart", role: "img", "aria-label": `Chart: ${spec.title}` });
  wrap.append(div);
  if (typeof Plotly === "undefined") {
    wrap.append(el("p", { class: "muted" }, "(Charts need an internet connection to load Plotly. The table is under 'How I got this'.)"));
    return wrap;
  }
  const draw = (type) => {
    const dark = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim().startsWith("#12");
    const color = dark ? "#e7eaf0" : "#1d2330";
    let traces;
    if (type === "heatmap") {
      traces = [{ type: "heatmap", x: spec.x, y: spec.y, z: spec.z, colorscale: "Blues" }];
    } else if (type === "pie") {
      traces = [{ type: "pie", labels: spec.x, values: spec.series[0].y, hole: 0.45, textinfo: "label+percent" }];
    } else {
      traces = spec.series.map((s) => ({
        type: type === "line" ? "scatter" : "bar", mode: type === "line" ? "lines+markers" : undefined,
        name: s.name, x: s.x || spec.x, y: s.y, line: s.dash ? { dash: "dash" } : undefined,
      }));
    }
    const layout = {
      title: { text: spec.title, font: { size: 15 } }, paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
      font: { color }, margin: { t: 50, l: 60, r: 20, b: 80 }, bargap: spec.bargap ?? 0.2,
      xaxis: { title: spec.x_label, automargin: true, type: "category" }, yaxis: { title: spec.y_label, automargin: true },
      showlegend: (spec.series && spec.series.length > 1) || type === "pie",
    };
    Plotly.newPlot(div, traces, layout, { responsive: true, displaylogo: false });
  };
  draw(spec.type);
  if (spec.type !== "heatmap") {
    const tools = el("div", { class: "chart-tools" }, el("span", { class: "muted" }, "Chart type:"));
    ["bar", "line", "pie"].forEach((t) => tools.append(el("button", { onclick: () => draw(t) }, t)));
    tools.append(el("button", { onclick: () => Plotly.downloadImage(div, { format: "png", filename: "chart" }) }, "Download PNG"));
    wrap.append(tools);
  }
  return wrap;
}

// ===================== EXTRAS: theme, mobile menu, voice, sheet switch =====================
function setupExtras() {
  $("askForm").addEventListener("submit", (e) => { e.preventDefault(); ask($("question").value); });
  $("themeBtn").addEventListener("click", () => {
    const root = document.documentElement;
    const isDark = getComputedStyle(root).getPropertyValue("--bg").trim().startsWith("#12");
    root.setAttribute("data-theme", isDark ? "light" : "dark");
  });
  $("menuBtn").addEventListener("click", () => $("sidebar").classList.toggle("open"));
  $("sheetSelect").addEventListener("change", async (e) => {
    try { showSummary(await api("/api/sheet", { session_id: sessionId, sheet: e.target.value })); addBotText(`Switched to sheet **${e.target.value}**.`); }
    catch (err) { addBotError(err.message); }
  });
  document.querySelectorAll("#dateQuestion button").forEach((b) => b.addEventListener("click", async () => {
    showSummary(await api("/api/date_order", { session_id: sessionId, order: b.dataset.order }));
    addBotText("Thanks, I re-read the dates with that format.");
  }));
  $("deleteBtn").addEventListener("click", async () => {
    if (!sessionId) return;
    await fetch(`/api/session/${sessionId}`, { method: "DELETE" });
    location.reload();
  });
  // optional voice input (Chrome / Edge)
  const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (Speech) {
    $("micBtn").hidden = false;
    $("micBtn").addEventListener("click", () => {
      const rec = new Speech();
      rec.lang = "en-IN";
      rec.onresult = (e) => { $("question").value = e.results[0][0].transcript; };
      rec.start();
    });
  }
}

setupUpload();
setupExtras();
