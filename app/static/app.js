"use strict";

const el = id => document.getElementById(id);
const node = (tag, text, cls = "") => {
  const item = document.createElement(tag);
  item.textContent = text;
  item.className = cls;
  return item;
};

let docs = [], token = "", busy = false, ready = false, indexing = false;
let generation = 0;

function notify(message, error = false) {
  el("notice").textContent = message;
  el("notice").className = error ? "error" : "";
  el("notice").hidden = !message;
}

async function request(url, options = {}) {
  const headers = new Headers(options.headers);
  if (token) headers.set("Authorization", "Bearer " + token);
  const response = await fetch(url, { ...options, headers, cache: "no-store" });
  const data = await response.json().catch(() => ({}));
  if (response.status === 401) el("auth").hidden = false;
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Request failed.");
  return data;
}

function controls() {
  el("ask").disabled = busy || !ready || !docs.length;
  el("index").disabled = indexing || !ready || !el("file").files.length;
  el("file").disabled = indexing;
  el("scope").disabled = busy || !docs.length;
  el("question").disabled = !ready || !docs.length;
}

function intro() {
  const selected = docs.filter(d => !el("scope").value || d.id === Number(el("scope").value));
  el("welcome").textContent = docs.length ? "Ask about your documents" : "Start with a document";
  el("hint").textContent = docs.length
    ? "Ask a specific question or explore a document below. Each verified claim links to a passage."
    : "Index a file to ask questions, inspect cited passages and follow the agent’s decisions.";
  el("starters").replaceChildren();
  for (const doc of selected.slice(0, 3)) {
    const button = node("button", "Summarize excerpts from " + doc.filename + " · #" + doc.id, "starter");
    button.onclick = () => {
      el("scope").value = String(doc.id);
      el("question").value = "What are the main points in the retrieved excerpts of this document?";
      intro();
      el("question").focus();
    };
    el("starters").append(button);
  }
}

function renderDocs() {
  const scope = el("scope").value;
  el("scope").replaceChildren(new Option("All documents", ""));
  el("files").replaceChildren();
  if (!docs.length) el("files").append(node("li", "No documents indexed."));
  for (const doc of docs) {
    el("scope").append(new Option(doc.filename + " · #" + doc.id, doc.id));
    const item = node("li", "", "row spread");
    const info = node("div", "");
    info.append(node("strong", doc.filename), node("small",
      "#" + doc.id + " · " + doc.chunk_count + (doc.chunk_count === 1 ? " chunk" : " chunks")));
    const remove = node("button", "Delete", "link");
    remove.setAttribute("aria-label", "Delete " + doc.filename + " #" + doc.id);
    remove.onclick = async () => {
      if (!confirm("Delete " + doc.filename + " (#" + doc.id + ") and all its chunks?")) return;
      remove.disabled = true;
      try {
        await request("/documents/" + doc.id, { method: "DELETE" });
        await load();
      } catch (error) { notify(error.message, true); }
      finally { remove.disabled = false; }
    };
    item.append(info, remove);
    el("files").append(item);
  }
  if (docs.some(d => d.id === Number(scope))) el("scope").value = scope;
  else if (scope) el("question").value = "";
  el("count").textContent = docs.length + (el("more").hidden ? "" : "+");
  intro();
  controls();
}

async function load(append = false) {
  const version = ++generation;
  const page = append ? "?before_id=" + docs.at(-1).id : "";
  el("more").disabled = true;
  el("state").textContent = "Checking index…";
  try {
    const [health, files] = await Promise.all([request("/health"), request("/documents" + page)]);
    if (version !== generation) return;
    docs = append ? docs.concat(files) : files;
    ready = health.model_configured;
    el("auth").hidden = true;
    el("more").hidden = files.length < 100;
    el("state").textContent = !ready ? "Model key missing" : docs.length ? "Index ready" : "Index empty";
    el("state").className = ready ? "good" : "error";
    notify(ready ? "" : "Set GEMINI_API_KEY and restart the server to index files and ask questions.", !ready);
    renderDocs();
  } catch (error) {
    if (version !== generation) return;
    ready = false;
    el("state").textContent = el("auth").hidden ? "Index unavailable" : "Locked";
    el("state").className = "error";
    notify(error.message, true);
    controls();
  } finally { el("more").disabled = false; }
}

el("auth").onsubmit = event => {
  event.preventDefault();
  token = el("token").value.trim();
  el("token").value = "";
  load();
};
el("scope").onchange = intro;
el("more").onclick = () => load(true);
el("reload").onclick = () => load();
el("file").onchange = () => {
  el("picked").textContent = el("file").files[0]?.name || "Choose a file or drop it here";
  controls();
};
el("drop").ondragover = event => {
  event.preventDefault();
  el("drop").classList.add("over");
};
el("drop").ondragleave = () => el("drop").classList.remove("over");
el("drop").ondrop = event => {
  event.preventDefault();
  el("drop").classList.remove("over");
  if (indexing) return;
  if (event.dataTransfer.files.length !== 1) return notify("Choose one file at a time.", true);
  el("file").files = event.dataTransfer.files;
  el("file").onchange();
};
el("upload").onsubmit = async event => {
  event.preventDefault();
  if (el("index").disabled) return;
  const form = new FormData();
  form.append("file", el("file").files[0]);
  indexing = true;
  controls();
  notify("Extracting text and indexing passages…");
  try {
    const doc = await request("/ingest", { method: "POST", body: form });
    el("file").value = "";
    el("file").onchange();
    await load();
    if (ready) notify("Indexed " + doc.filename + ".");
  } catch (error) { notify(error.message, true); }
  finally { indexing = false; controls(); }
};

function quantity(count, singular, plural = singular + "s") {
  return count + " " + (count === 1 ? singular : plural);
}

function responseCard(card, result) {
  const ok = result.groundedness === "verified";
  card.replaceChildren(node("small", (ok ? "Verified" : "Abstained") + " · " +
    Math.round(result.latency_ms) + " ms", ok ? "good" : "meta"));
  const citations = node("details", "");
  citations.append(node("summary", "Cited passages (" + result.sources.length + ")"));
  const quotes = new Map();
  for (const source of result.sources) {
    const quote = node("blockquote", "");
    quote.tabIndex = -1;
    quote.append(node("strong", "[Source " + source.source_id + "] " + source.filename),
      node("div", "Document " + source.document_id + " · Chunk " + source.chunk_index +
        " · Cosine " + source.similarity.toFixed(3), "meta"),
      node("p", source.excerpt));
    quotes.set(source.source_id, quote);
    citations.append(quote);
  }
  for (const line of result.answer.split("\n")) {
    const paragraph = node("p", "");
    for (const part of line.split(/(\[Source \d+\])/g)) {
      const id = Number(part.match(/^\[Source (\d+)\]$/)?.[1]);
      if (!quotes.has(id)) { paragraph.append(part); continue; }
      const badge = node("button", part, "badge");
      badge.onclick = () => { citations.open = true; quotes.get(id).focus(); };
      paragraph.append(badge);
    }
    card.append(paragraph);
  }
  if (quotes.size) card.append(citations);
  const trace = node("details", "");
  trace.append(node("summary", "Agent Execution Trace"),
    node("p", quantity(result.retry_count, "retry", "retries") + " · " +
      quantity(result.retrieved.length, "final match", "final matches") + " · " +
      quantity(quotes.size, "citation"), "meta"));
  for (const step of result.trace) {
    const row = node("div", "", "step");
    row.append(node("span", step.attempt + " / " + step.node.replaceAll("_", " ")),
      node("span", (step.count == null ? "" : quantity(step.count, "item") + " · ") +
        step.latency_ms.toFixed(2) + " ms"));
    trace.append(row);
  }
  trace.ontoggle = () => { if (trace.open) trace.scrollIntoView({ block: "nearest" }); };
  card.append(trace);
}

el("chat").onsubmit = async event => {
  event.preventDefault();
  const question = el("question").value.trim();
  if (!question || el("ask").disabled) return;
  const scope = el("scope");
  const body = { question, top_k: Number(el("top").value) };
  if (scope.value) body.document_ids = [Number(scope.value)];
  busy = true;
  controls();
  el("question").value = "";
  el("intro").hidden = true;
  const history = el("history");
  const card = node("article", "Searching and checking evidence…");
  const user = node("div", "", "question");
  user.append(node("div", scope.selectedOptions[0].text, "meta"), node("p", question));
  history.append(user, card);
  history.scrollTop = history.scrollHeight;
  try {
    responseCard(card, await request("/chat", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
    }));
  } catch (error) {
    card.replaceChildren(node("p", error.message, "error"));
    if (!el("question").value) el("question").value = question;
  } finally {
    busy = false;
    controls();
    card.scrollIntoView({ block: "nearest" });
  }
};
load();
