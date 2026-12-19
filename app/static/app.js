"use strict";

const el = id => document.getElementById(id);
function node(tag, text = "", cls = "") {
  const item = document.createElement(tag);
  item.textContent = text;
  item.className = cls;
  return item;
}
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", "/static/icons.svg#" + name);
  svg.append(use);
  return svg;
}
function action(name, label, onClick) {
  const button = node("button", "", "icon-btn");
  button.type = "button";
  button.setAttribute("aria-label", label);
  button.title = label;
  button.append(icon(name));
  button.onclick = onClick;
  return button;
}
const quantity = (n, unit, plural = unit + "s") => n + " " + (n === 1 ? unit : plural);
const time = ms => ms < 1000 ? Math.round(ms) + " ms" : (ms / 1000).toFixed(2) + " s";
const compact = matchMedia("(max-width: 810px)");
const composer = document.querySelector(".composer");
let demo = false, uploadLimit = 8;
let docs = [], token = "", ready = false, busy = false, indexing = false, deleting = false;
let selectedFile = null, generation = 0, lastNotice, sampleId = null;

function theme() {
  const dark = document.documentElement.dataset.theme === "dark";
  el("theme").replaceChildren(icon(dark ? "sun" : "moon"));
  el("theme").title = "Switch to " + (dark ? "light" : "dark") + " theme";
  el("theme").setAttribute("aria-label", el("theme").title);
}
el("theme").onclick = () => {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem("citetrail-theme", next); } catch { /* Private session. */ }
  theme();
};
theme();

function panel(open, focus = true) {
  document.body.classList.toggle("panel-open", open);
  el("toggle").setAttribute("aria-expanded", String(open));
  el("sidebar").inert = !open;
  el("workspace").inert = compact.matches && open;
  if (focus) (open ? el(compact.matches ? "dismiss" : "reload") : el("toggle")).focus();
}
function revealPanel() {
  if (el("sidebar").inert) panel(true, false);
}
panel(!compact.matches, false);
compact.onchange = () => panel(!compact.matches, false);
el("toggle").onclick = () => panel(el("sidebar").inert);
el("scrim").onclick = el("dismiss").onclick = () => panel(false);
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && !el("dialog").open && compact.matches && !el("sidebar").inert) panel(false);
});

function modal(title, content, confirmText, execute, danger = false) {
  el("dialog-title").textContent = title;
  el("dialog-body").replaceChildren(...content);
  el("confirm").textContent = confirmText;
  el("confirm").classList.toggle("danger", danger);
  el("cancel").hidden = !execute;
  el("confirm").onclick = () => {
    el("dialog").close();
    execute?.();
  };
  el("dialog").showModal();
  el(danger ? "cancel" : "confirm").focus();
}
el("close").onclick = el("cancel").onclick = () => el("dialog").close();
el("about").onclick = () => {
  if (demo) return modal("CiteTrail public demo", [
    node("p", "Built by Hamza Bin Maqsood. Try the sample questions to inspect retrieval, retries and cited answers."),
    node("p", "The demo runs LangGraph over three fictional files using local word matching and exact quotes. Only the private workspace uses Neon and Gemini.")
  ], "Got it");
  const link = node("a", "View the project on GitHub", "text-btn row");
  link.append(icon("arrow-up-right"));
  link.href = "https://github.com/Hamzabinmaqsood/LangGraph-Agentic-Workflow";
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  modal("How CiteTrail works", [
    node("p", "Built by Hamza Bin Maqsood with LangGraph, Gemini and PostgreSQL."),
    node("strong", "1. Index a document"),
    node("p", "CiteTrail sends extracted text to Gemini for embedding and stores the passages in pgvector. Only upload material you can share."),
    node("strong", "2. Ask a specific question"),
    node("p", "Choose a document or search the whole index. Top K sets how many passages the agent can retrieve per search. It rewrites the query once if evidence is weak."),
    node("strong", "3. Check the evidence"),
    node("p", "Open a citation to read the original quote. If the agent cannot verify a claim, it withholds the answer. Expand the execution trace to inspect every step."), link,
  ], "Got it");
};

function notify(message, error = false) {
  clearTimeout(lastNotice);
  el("notice").textContent = message;
  el("notice").className = error ? "error" : "";
  el("notice").hidden = !message;
  if (message && !error && !indexing) lastNotice = setTimeout(() => notify(""), 5000);
}
async function request(url, options = {}) {
  const headers = new Headers(options.headers);
  if (token) headers.set("Authorization", "Bearer " + token);
  let response;
  try {
    response = await fetch(url, { ...options, headers, cache: "no-store" });
  } catch {
    throw new Error("Could not reach CiteTrail. Check your connection and try again.");
  }
  const data = await response.json().catch(() => ({}));
  if (response.status === 401) {
    ready = false;
    token = "";
    el("auth").hidden = false;
    statusLabel("Locked", "error");
    controls();
    revealPanel();
    el("token").focus();
  }
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Request failed.");
  return data;
}
function statusLabel(text, cls) {
  el("state").textContent = text;
  el("state").className = cls;
}
function controls() {
  const working = busy || indexing || deleting;
  el("ask").disabled = working || !ready || !docs.length || !el("question").value.trim();
  el("index").disabled = working || !ready || !selectedFile;
  el("cancel-file").disabled = el("file").disabled = working || !ready;
  el("scope").disabled = working || !docs.length;
  el("top").disabled = busy;
  el("switch").disabled = working;
  el("clear").disabled = busy;
  el("question").disabled = !ready || !docs.length;
  el("pick-file").disabled = !ready || working;
  el("example").disabled = !ready || working || Boolean(selectedFile);
  el("reload").disabled = el("more").disabled = working || el("reload").classList.contains("spinning");
  el("upload-actions").hidden = !selectedFile;
  for (const button of document.querySelectorAll(".source, .delete, .starter")) button.disabled = working;
}
function draft(question) {
  el("question").value = question;
  controls();
  el("question").focus();
}
function intro() {
  const started = !el("history").hidden;
  el("intro").hidden = started;
  composer.hidden = !started && (!ready || !docs.length);
  el("clear").hidden = el("session-note").hidden = !started;
  el("starters").hidden = started || !docs.length || !ready;
  el("entry-actions").hidden = !ready || docs.length > 0;
  if (started) return;
  if (!ready) {
    const locked = !el("auth").hidden;
    el("welcome").textContent = locked ? "Unlock your documents" : "Welcome to CiteTrail";
    el("hint").textContent = locked ? "Enter your API token in the knowledge base to continue." : el("notice").textContent;
    return;
  }
  el("welcome").textContent = docs.length ? "Ask your documents" : "Start with a document";
  el("hint").textContent = demo ? "Explore fictional files with LangGraph and local text matching. Choose a question below." : docs.length
    ? "Get answers with citations you can trace back to the source."
    : "Upload a document or try a sample to explore answers with verified citations.";
  el("starters").replaceChildren();
  if (!docs.length) return;
  const scoped = Boolean(el("scope").value);
  const one = scoped || docs.length === 1;
  const sample = sampleId && (scoped ? Number(el("scope").value) === sampleId : docs.length === 1);
  const prompts = demo ? [
    ["scan-search", "Find a fact", ({"2":"What is the RTO?", "3":"What is the overnight escalation channel?"})[el("scope").value] || "How long are backups retained?"],
    ["scale", scoped ? "Check details" : "Compare sources", ({"1":"What is the backup region?", "2":"When is the disaster drill?", "3":"What is the response deadline for priority one incidents?"})[el("scope").value] || "What is the backup region and the recovery time objective?"],
    ["quote", "Test abstention", "What is the insurance premium?"]
  ] : [
    ["align-left", "Summarize", "What are the main points in the retrieved passages?"],
    ["scan-search", "Find key facts", sample ? "How long are backups retained?" : "What key facts and figures are stated in the retrieved passages?"],
    one ? ["quote", "Extract quotes", "Which passages best explain the main topic? Quote the relevant statements."]
        : ["scale", "Compare sources", "What do the retrieved documents agree or disagree on? Cite each source."],
  ];
  for (const [symbol, title, question] of prompts) {
    const button = node("button", "", "starter");
    const row = node("span", "", "row spread");
    row.append(icon(symbol), icon("arrow-up-right"));
    button.append(row, node("span", title));
    button.title = question;
    button.onclick = () => {
      if (docs.length === 1) setScope(String(docs[0].id));
      draft(question);
    };
    el("starters").append(button);
  }
}
function setScope(id) {
  el("scope").value = id;
  const name = el("scope").selectedOptions[0]?.text || "All documents";
  el("scope-name").textContent = name;
  el("scope-name").parentElement.title = name;
  for (const button of document.querySelectorAll(".source")) {
    button.setAttribute("aria-pressed", String((button.dataset.id || "") === id));
  }
  intro();
}
function choose(id) {
  setScope(id);
  if (compact.matches) panel(false);
  if (!el("question").disabled) el("question").focus();
}
el("all-docs").onclick = () => choose("");
el("scope").onchange = () => setScope(el("scope").value);
for (let k = 1; k <= 10; k++) el("top").append(new Option(quantity(k, "passage"), k, k === 4, k === 4));
el("top").onchange = () => { el("top-name").textContent = "Top K · " + el("top").value; };
function removeDocument(doc) {
  modal("Delete document?", [
    node("p", doc.filename + " · #" + doc.id, "file-label"),
    node("p", "This permanently removes the file and its indexed passages. " + (docs.length === 1
      ? "Removing the last document also clears the chat in this tab."
      : "Existing answers will remain in this tab until you start a new chat.")),
  ], "Delete", async () => {
    deleting = true;
    controls();
    try {
      await request("/documents/" + doc.id, { method: "DELETE" });
      if (doc.id === sampleId) sampleId = null;
      await load();
    } catch (error) { notify(error.message, true); }
    finally { deleting = false; controls(); }
  }, true);
}
function renderDocs(preferred) {
  const previous = el("scope").value;
  el("scope").replaceChildren(new Option("All documents", ""));
  el("files").replaceChildren();
  if (!docs.length) el("files").append(node("li", "No documents indexed yet.", "empty-list"));
  for (const doc of docs) {
    const name = doc.filename + " · #" + doc.id;
    el("scope").append(new Option(name, doc.id));
    const item = node("li");
    const button = node("button", "", "source row");
    button.dataset.id = String(doc.id);
    button.title = name;
    button.onclick = () => choose(String(doc.id));
    const ext = doc.filename.split(".").pop().toLowerCase();
    const badge = node("span", "", "filetype " + (["md", "pdf"].includes(ext) ? ext : "txt"));
    badge.append(icon("file-text"));
    const info = node("span", "", "file-info");
    info.append(node("strong", doc.filename), node("small", "#" + doc.id + " · " + quantity(doc.chunk_count, "chunk")));
    button.append(badge, info);
    const remove = action("trash-2", "Delete " + name, () => removeDocument(doc));
    remove.classList.add("delete");
    item.append(button);
    if (!demo) item.append(remove);
    el("files").append(item);
  }
  el("count").textContent = docs.length + (el("more").hidden ? "" : "+");
  const desired = preferred || previous;
  const available = docs.some(d => String(d.id) === desired);
  if (desired && !available) el("question").value = "";
  setScope(available ? desired : "");
  controls();
}

async function load(append = false, preferred = "") {
  const version = ++generation;
  const page = append && docs.length ? "?before_id=" + docs.at(-1).id : "";
  el("reload").classList.add("spinning");
  controls();
  statusLabel("Checking index", "");
  try {
    const health = await request("/health");
    if (version !== generation) return;
    demo = health.public_demo && !token;
    uploadLimit = health.max_upload_mib || 8;
    el("upload").hidden = demo;
    if (!selectedFile) el("file-hint").textContent = "Drop a PDF, MD or TXT here · " + uploadLimit + " MiB max";
    el("switch").hidden = !health.public_demo || !health.workspace_available;
    el("switch").textContent = demo ? "Unlock private workspace" : "Lock and return to demo";
    const files = await request((demo ? "/demo" : "") + "/documents" + page);
    if (version !== generation) return;
    docs = append ? docs.concat(files) : files;
    if (!docs.length) resetChat();
    ready = demo || health.model_configured;
    el("auth").hidden = true;
    el("more").hidden = files.length < 100;
    statusLabel(demo ? "Public demo" : !ready ? "Model key missing" : docs.length ? "Index ready" : "Index empty", ready ? "good" : "error");
    notify(ready ? "" : "Set GEMINI_API_KEY in .env and restart CiteTrail to index documents and ask questions.", !ready);
    renderDocs(preferred);
    return true;
  } catch (error) {
    if (version !== generation) return;
    ready = false;
    statusLabel(el("auth").hidden ? "Index unavailable" : "Locked", "error");
    notify(error.message, true);
    controls();
    intro();
    return false;
  } finally {
    if (version === generation) {
      el("reload").classList.remove("spinning");
      controls();
    }
  }
}

el("switch").onclick = () => {
  if (!demo) return location.reload();
  el("auth").hidden = !el("auth").hidden;
  if (!el("auth").hidden) el("token").focus();
};
el("auth").onsubmit = event => {
  if (busy) { event.preventDefault(); return; }
  resetChat();
  ready = false;
  el("scope").value = "";
  event.preventDefault();
  token = el("token").value.trim();
  el("token").value = "";
  load().then(ok => { if (ok && compact.matches) panel(false); });
};
el("more").onclick = () => load(true);
el("reload").onclick = () => load();
function selectFile(file) {
  if (file && el("file").disabled) return;
  selectedFile = null;
  el("file").value = "";
  notify("");
  if (file) {
    if (!/\.(pdf|md|txt)$/i.test(file.name)) notify("Select a PDF, Markdown or text file.", true);
    else if (!file.size || file.size > uploadLimit * 1024 * 1024) notify("Choose a nonempty file up to " + uploadLimit + " MiB.", true);
    else selectedFile = file;
  }
  el("picked").textContent = selectedFile?.name || "Upload a document";
  el("file-hint").textContent = selectedFile ? Math.ceil(file.size / 1024) + " KB · Click to replace" : "Drop a PDF, MD or TXT here · " + uploadLimit + " MiB max";
  controls();
}
el("cancel-file").onclick = () => selectFile(null);
el("pick-file").onclick = () => { revealPanel(); el("file").click(); };
el("file").onchange = () => {
  if (el("file").files.length) selectFile(el("file").files[0]);
};
el("drop").ondragover = event => {
  event.preventDefault();
  el("drop").classList.add("over");
};
el("drop").ondragleave = () => el("drop").classList.remove("over");
el("drop").ondrop = event => {
  event.preventDefault();
  el("drop").classList.remove("over");
  if (event.dataTransfer.files.length !== 1) return notify("Choose one file at a time.", true);
  selectFile(event.dataTransfer.files[0]);
};
el("upload").onsubmit = event => {
  event.preventDefault();
  if (selectedFile && !el("index").disabled) upload(selectedFile);
};
async function upload(file, sample = false) {
  if (!ready || indexing) return;
  const form = new FormData();
  form.append("file", file);
  indexing = true;
  controls();
  el("index").textContent = "Indexing…";
  el("example").textContent = "Indexing…";
  notify("Preparing passages and generating embeddings…");
  try {
    const doc = await request("/ingest", { method: "POST", body: form });
    if (sample) sampleId = doc.id;
    selectFile(null);
    if (await load(false, String(doc.id))) {
      indexing = false;
      notify("Indexed " + quantity(doc.chunk_count, "passage") + ".");
      if (compact.matches) panel(false);
      if (sample) draft("How long are backups retained?");
    }
  } catch (error) {
    revealPanel();
    notify(error.message, true);
  } finally {
    indexing = false;
    el("index").textContent = "Index document";
    el("example").replaceChildren(icon("book-open"), "Try a sample");
    controls();
  }
}
el("example").onclick = () => {
  const sample = "Backups are retained for 21 days. The backup region is Dublin. The recovery time objective is 45 minutes.";
  modal("Try a sample document", [
    node("p", "CiteTrail will send this fictional policy to Gemini for embedding and add it to your index as sample-policy.txt. Your usual API rates apply."),
    node("blockquote", sample),
  ], "Index sample", () => upload(new File([sample], "sample-policy.txt", { type: "text/plain" }), true));
};

function fold(label, symbol, extra) {
  const details = node("details");
  const header = node("summary", "", "row");
  header.append(icon(symbol), node("span", label), node("small", extra), icon("chevron-down"));
  details.append(header);
  details.ontoggle = () => {
    if (details.open) details.scrollIntoView({ block: "nearest" });
  };
  return details;
}

function traceView(result) {
  const trace = fold("Agent Execution Trace", "workflow", time(result.latency_ms));
  trace.append(node("p", [
    quantity(result.retry_count, "retry", "retries"),
    quantity(result.retrieved.length, "final match", "final matches"),
    quantity(result.sources.length, "citation"),
  ].join(" · "), "meta"));
  const steps = node("ol", "", "steps");
  const names = {
    query_rewriter: "Prepare query", retriever: "Retrieve passages", relevance_grader: "Grade relevance",
    synthesizer: "Compose answer", citation_verifier: "Verify citations",
  };
  for (const step of result.trace) {
    const row = node("li", "", "row step");
    const label = step.node === "retry_or_abstain" ? (step.attempt === 1 ? "Retry with a new query" : "Withhold answer")
      : step.node === "query_rewriter" && step.attempt === 2 ? "Rewrite query" : names[step.node] || step.node;
    const description = node("span", label);
    description.title = step.node + " · Attempt " + step.attempt;
    row.append(description, node("small", step.count == null ? "" : quantity(step.count, "item")), node("span", step.latency_ms.toFixed(2) + " ms"));
    steps.append(row);
  }
  trace.append(steps);
  return trace;
}
function responseCard(card, result) {
  const ok = result.groundedness === "verified";
  const header = node("div", "", "row answer-head");
  const mark = node("img");
  mark.src = "/static/mark.svg";
  mark.alt = "";
  const status = node("span", "", "row outcome" + (ok ? "" : " caution"));
  status.append(icon(ok ? "shield-check" : "shield-question"), ok ? "Verified" : "Insufficient evidence");
  if (result.reason === "citation_check_failed") status.lastChild.textContent = "Unverified claims";
  header.append(mark, node("strong", "CiteTrail"), status);
  if (ok) {
    const copy = action("copy", "Copy answer with citations", async () => {
      const quotes = result.sources.map(s => "[Source " + s.source_id + "] " + s.filename + " · Chunk " + s.chunk_index + "\n" + s.excerpt);
      try {
        await navigator.clipboard.writeText([result.answer, ...quotes].join("\n\n"));
        copy.replaceChildren(icon("check"));
        copy.title = "Copied";
        setTimeout(() => { copy.replaceChildren(icon("copy")); copy.title = "Copy answer with citations"; }, 1800);
      } catch {
        modal("Copy answer", [node("p", [result.answer, ...quotes].join("\n\n"), "copy-text")], "Close");
      }
    });
    header.append(copy);
  }
  card.replaceChildren(header);
  const citations = fold("Cited passages", "book-open-text", String(result.sources.length));
  const quotes = new Map();
  for (const source of result.sources) {
    const quote = node("blockquote");
    quote.tabIndex = -1;
    const title = node("div", "", "row");
    title.append(node("span", String(source.source_id), "ref"), node("strong", source.filename));
    quote.append(title, node("p", source.excerpt),
      node("small", "Document " + source.document_id + " · Chunk " + source.chunk_index +
        " · Cosine similarity " + source.similarity.toFixed(3)));
    quotes.set(source.source_id, quote);
    citations.append(quote);
  }
  for (const line of result.answer.split("\n")) {
    const paragraph = node("p", "", "answer-text");
    for (const part of line.split(/(\[Source \d+\])/g)) {
      const id = Number(part.match(/^\[Source (\d+)\]$/)?.[1]);
      if (!quotes.has(id)) { paragraph.append(part); continue; }
      const badge = node("button", String(id), "ref badge");
      badge.setAttribute("aria-label", "Read source " + id);
      badge.title = quotes.get(id).querySelector("strong").textContent;
      badge.onclick = () => {
        citations.open = true;
        quotes.get(id).focus();
        quotes.get(id).scrollIntoView({ block: "nearest" });
      };
      paragraph.append(badge);
    }
    card.append(paragraph);
  }
  if (quotes.size) card.append(citations);
  card.append(traceView(result));
}

function resetChat() {
  if (busy) return;
  el("history").replaceChildren();
  el("history").hidden = true;
  el("question").value = "";
  el("room").classList.remove("chatting");
  intro();
  controls();
}
el("clear").onclick = () => {
  modal("Start a new chat?", [node("p", "This clears the messages in this tab. Your indexed documents stay available.")], "New chat", resetChat);
};
el("question").oninput = controls;
el("question").onkeydown = event => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    if (!el("ask").disabled) el("chat").requestSubmit();
  }
};
el("chat").onsubmit = async event => {
  event.preventDefault();
  const question = el("question").value.trim();
  if (!question || el("ask").disabled) return;
  const scope = el("scope");
  const body = { question, top_k: Number(el("top").value) };
  if (scope.value) body.document_ids = [Number(scope.value)];
  busy = true;
  el("question").value = "";
  controls();
  el("ask").replaceChildren(icon("loader-circle"));
  el("ask").classList.add("spinning");
  const history = el("history");
  history.hidden = false;
  el("room").classList.add("chatting");
  intro();
  const card = node("article");
  const pending = node("div", "", "row spinning pending");
  pending.append(icon("loader-circle"), "Searching and checking evidence…");
  card.append(pending);
  const turn = node("div", "", "turn");
  const user = node("div", "", "question");
  user.append(node("div", scope.selectedOptions[0].text, "meta"), node("p", question));
  turn.append(user, card);
  history.append(turn);
  history.scrollTop = history.scrollHeight;
  try {
    responseCard(card, await request(demo ? "/demo/chat" : "/chat", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
    }));
  } catch (error) {
    card.replaceChildren(node("p", error.message, "error"));
    if (!el("question").value) el("question").value = question;
  } finally {
    busy = false;
    el("ask").classList.remove("spinning");
    el("ask").replaceChildren(icon("arrow-up"));
    controls();
    if (turn.getBoundingClientRect().top <= history.getBoundingClientRect().bottom) {
      turn.scrollIntoView({ block: "start" });
    }
  }
};
load();
