// Context: topics, the work they produced, and the conversations behind them, from /api/topics.
// Prose links: data-topic jumps to another topic, data-thing opens something made,
// data-moment="<agent id>:<index>" scrolls the conversation to that exact message.

let TOPICS = [];
let current = null;

const appEl = document.getElementById("app");
const $ = (id) => document.getElementById(id);

function toast(text) {
  const t = document.querySelector(".toast") || document.body.appendChild(Object.assign(document.createElement("div"), { className: "toast" }));
  t.textContent = text;
  t.classList.add("show");
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.remove("show"), 2200);
}

const DAY = 86400000;
function relative(iso) {
  if (!iso) return "";
  const d = new Date(iso), now = new Date();
  const days = Math.floor((now.setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / DAY);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days < 14) return `${days} days ago`;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
// The sidebar's dates: always "Oct 7", whatever the browser's language.
function monthDay(iso) {
  return iso ? new Date(iso).toLocaleDateString("en-US", { month: "short", day: "numeric" }) : "";
}
function dividerDate(iso) {
  const d = new Date(iso);
  const rel = relative(iso);
  const time = d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  if (rel === "Today" || rel === "Yesterday") return `${rel}, ${time}`;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: d.getFullYear() === new Date().getFullYear() ? undefined : "numeric" });
}

// Just enough markdown to show messages the way the chat showed them.
function escapeHtml(s) {
  return s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
}
function markdown(src) {
  const inline = (s) => escapeHtml(s)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  const out = [];
  let list = null, ordered = false, code = null, para = null, table = null;
  const flush = () => { if (para) { out.push(`<p>${inline(para.join(" "))}</p>`); para = null; } };
  const endList = () => { if (list) { out.push(ordered ? `<ol>${list.join("")}</ol>` : `<ul>${list.join("")}</ul>`); list = null; } };
  const cells = (row) => row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
  const endTable = () => {
    if (!table) return;
    const [head, ...body] = table.filter((r) => !/^\s*\|?\s*:?-{2,}/.test(r));
    const row = (r, tag) => `<tr>${cells(r).map((c) => `<${tag}>${inline(c)}</${tag}>`).join("")}</tr>`;
    out.push(`<div class="table-wrap"><table class="md"><thead>${row(head, "th")}</thead><tbody>${body.map((r) => row(r, "td")).join("")}</tbody></table></div>`);
    table = null;
  };
  for (const line of src.split("\n")) {
    if (line.startsWith("```")) {
      flush();
      if (code) { out.push(`<pre>${escapeHtml(code.join("\n"))}</pre>`); code = null; } else code = [];
      continue;
    }
    if (code) { code.push(line); continue; }
    if (/^\s*\|.*\|\s*$/.test(line)) { flush(); endList(); (table ||= []).push(line); continue; }
    endTable();
    const item = line.match(/^\s*([-*]|\d+\.)\s+(.*)/);
    if (item) {
      flush();
      if (list && ordered !== /\d/.test(item[1])) endList();
      if (!list) { list = []; ordered = /\d/.test(item[1]); }
      list.push(`<li>${inline(item[2])}</li>`);
      continue;
    }
    if (list && line.trim() && /^\s{2,}/.test(line)) { list[list.length - 1] = list[list.length - 1].replace("</li>", ` ${inline(line.trim())}</li>`); continue; }
    endList();
    const h = line.match(/^#{1,6}\s+(.*)/);
    if (h) { flush(); out.push(`<p><strong>${inline(h[1])}</strong></p>`); }
    else if (line.trim()) (para ||= []).push(line.trim());
    else flush();
  }
  flush();
  endList();
  endTable();
  if (code) out.push(`<pre>${escapeHtml(code.join("\n"))}</pre>`);
  return out.join("");
}

// Unread: the assistant wrote in a topic since the person last looked at it. Remembered in this
// browser as the time of the newest assistant message seen in each topic. Internal notes are
// the assistant's own work, so they never count as unread.
const SEEN_KEY = "context.seen";
let seen = JSON.parse(localStorage.getItem(SEEN_KEY) || "null");
function lastAiAt(t) {
  for (let n = t.thread.length - 1; n >= 0; n--) {
    const i = t.thread[n];
    if ((i.kind === "message" || i.kind === "permission") && i.who === "ai" && i.at) return Date.parse(i.at);
  }
  return 0;
}
function saveSeen() { localStorage.setItem(SEEN_KEY, JSON.stringify(seen)); }
function startSeen() {
  if (seen) return;
  seen = {}; // first visit: everything already there counts as read
  for (const t of TOPICS) seen[t.id] = lastAiAt(t);
  saveSeen();
}
function looking() { return !document.hidden; }
function markSeen(t) {
  if (!t || !looking()) return;
  const at = lastAiAt(t);
  if ((seen[t.id] || 0) < at) { seen[t.id] = at; saveSeen(); }
}
function isUnread(t) {
  return t.kind !== "internal" && t !== current && lastAiAt(t) > (seen?.[t.id] || 0);
}
document.addEventListener("visibilitychange", () => {
  if (!current || document.hidden) return;
  markSeen(current);
  renderTopics();
});
window.addEventListener("storage", (e) => {
  if (e.key !== SEEN_KEY || !TOPICS.length) return;
  seen = JSON.parse(e.newValue || "{}");
  renderTopics();
});

function renderTopics() {
  startSeen();
  markSeen(current);
  const nav = $("topics");
  nav.querySelectorAll(".topic-link").forEach((n) => n.remove());
  for (const t of TOPICS) {
    const b = document.createElement("button");
    const unread = isUnread(t);
    b.className = "topic-link" + (t === current ? " selected" : "") + (t.kind !== "topic" ? " other" : "") + (t.kind === "internal" ? " internal" : "") + (t.kind === "data" ? " data" : "") + (unread ? " unread" : "");
    b.dataset.topicId = t.id;
    b.innerHTML = `${unread ? `<span class="unread-dot" title="New messages"></span>` : ""}${escapeHtml(t.name)}${t.last_at ? `<span class="when">\u2003${monthDay(t.last_at)}</span>` : ""}`;
    b.onclick = () => select(t);
    nav.append(b);
  }
}

let shown = null;

// An app's address as this browser reaches it: the app's own label on the same workspace
// host this page is served from (the shell's rule: app labels lead, the workspace coordinate follows).
const WORKSPACE_COORDINATE_LABEL = /^(?:(?:host|agent)-[a-f0-9]+|[a-f0-9]{32})$/i;
function appAddress(link) {
  if (!link) return null;
  const label = new URL(link).hostname.split(".")[0];
  const labels = location.host.split(".");
  const at = labels.findIndex((l) => WORKSPACE_COORDINATE_LABEL.test(l));
  if (at < 0) return link;
  return `${location.protocol}//${label}.${labels.slice(at).join(".")}/`;
}

// A topic is one subject; New and other topics and Internal notes are collections, so they are not "this topic".
function moreLabel(t) {
  return t.kind === "topic" ? "More about this topic" : "Show the rest";
}
const SAY_PLACEHOLDER = { topic: "Keep talking about this…", other: "Ask anything, or start something new…" };

let renderedTopicId = null;
function renderContext(keep) {
  const t = current;
  $("say").placeholder = SAY_PLACEHOLDER[t.kind] || SAY_PLACEHOLDER.topic;
  const conversations = new Set(t.thread.filter((i) => i.kind === "divider").map((i) => i.conversation)).size;
  const since = t.first_at ? new Date(t.first_at).toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "";
  const has = t.artifacts.length > 0;
  $("context").classList.toggle("delivering", has);
  $("context").innerHTML = `<div class="context-inner" data-topic-id="${t.id}">
    <header class="topic-head">
      <h2 id="topic-name" contenteditable="true" spellcheck="false">${escapeHtml(t.name)}</h2>
      ${t.kind === "other" ? `<div class="purpose">Miscellany, and where new topics start: ask anything here. Whatever grows into a subject of its own moves to a topic of its own.</div>` : ""}
      ${since ? `<div class="since">Since ${since} · ${conversations} conversation${conversations === 1 ? "" : "s"}</div>` : ""}
      <div class="prose ${has ? "folded" : ""}">${t.prose.map((p) => `<p>${p}</p>`).join("")}</div>
      ${has && t.prose.length > 1 ? `<button class="read-more" id="read-more">${moreLabel(t)}</button>` : ""}
    </header>
    ${has ? `<div class="things" id="things"></div><div class="stage" id="stage"></div>` : ""}
  </div>`;
  if (renderedTopicId !== t.id) $("context").scrollTop = 0;
  renderedTopicId = t.id;
  if (!has) return;
  $("read-more")?.addEventListener("click", (e) => {
    const folded = document.querySelector(".prose").classList.toggle("folded");
    e.target.textContent = folded ? moreLabel(t) : "Less";
  });
  show(keep || t.artifacts[0]);
}

const KIND_LABEL = { app: "App", skill: "Skill", image: "Picture", data: "Data", document: "Document" };
// Where a work product opens in this browser: an app at its own address; a data view at its place in the Data app.
function placeOf(a) {
  const base = appAddress(a.link);
  return base && a.kind === "data" ? base + (a.path || "") : base;
}

function renderThings() {
  const row = $("things");
  row.innerHTML = "";
  const list = document.createElement("div");
  list.className = "thing-list";
  for (const a of current.artifacts) {
    const b = document.createElement("button");
    b.className = "thing-tab" + (shown && a.title === shown.title ? " on" : "");
    b.dataset.artifact = a.title;
    b.innerHTML = `<span class="thing-kind">${KIND_LABEL[a.kind]}</span>${escapeHtml(a.title)}`;
    b.onclick = () => show(a);
    list.append(b);
  }
  row.append(list);
  const out = placeOf(shown) || shown.github || (shown.src && `/media/${shown.src}`);
  if (out) {
    const a = Object.assign(document.createElement("a"), {
      className: "open-out", href: out, target: "_blank",
      textContent: shown.link ? "Open in its own window" : shown.github ? "Open on GitHub" : "Open full size",
    });
    // A picture's own address is a page of this app, which the workspace answers by focusing this window
    // (so nothing seemed to happen); the picture opens full size over the page instead.
    if (shown.kind === "image") a.onclick = (e) => { e.preventDefault(); showFullSize(out, shown.title); };
    row.append(a);
  }
}

// The workspace's right-click menu offers only a picture's address, which is a page inside the workspace;
// on a picture Context adds Copy image, which puts the picture itself on the clipboard (as PNG, the one
// picture type every clipboard takes).
window.contextMenuRows = (element) => {
  const img = element?.closest?.(".stage.image img, .full-size img");
  if (!img) return [];
  return [{ kind: "action", key: "copy-image-itself", label: "Copy image", onSelect: () => void copyImage(img) }];
};

async function asPng(img) {
  const blob = await fetch(img.src).then((r) => r.blob());
  if (blob.type === "image/png") return blob;
  const canvas = Object.assign(document.createElement("canvas"), { width: img.naturalWidth, height: img.naturalHeight });
  canvas.getContext("2d").drawImage(img, 0, 0);
  return new Promise((done) => canvas.toBlob(done, "image/png"));
}

async function copyImage(img) {
  try {
    await navigator.clipboard.write([new ClipboardItem({ "image/png": asPng(img) })]);
  } catch (e) {
    alert("The picture couldn't be copied: " + e.message);
  }
}

function showFullSize(src, title) {
  const over = Object.assign(document.createElement("div"), { className: "full-size", title: "Click or press Escape to close" });
  over.append(Object.assign(document.createElement("img"), { src, alt: title }));
  const close = () => { over.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  over.onclick = (e) => { if (e.button === 0) close(); };
  document.addEventListener("keydown", onKey);
  document.body.append(over);
}

// Which call to show() is the latest: a slow load that a newer one overtook is dropped. (Not the
// artifact object itself: each refresh hands back a fresh copy of the same artifact.)
let showing = 0;
async function show(a) {
  const mine = ++showing;
  shown = a;
  renderThings();
  const stage = $("stage");
  stage.className = "stage " + a.kind;
  if (a.kind === "app" || a.kind === "data") {
    if (!a.link) {
      const what = a.kind === "data" ? "The Data app" : escapeHtml(a.title);
      stage.innerHTML = `<div class="stage-empty">${what} isn't running right now.</div>`;
      return;
    }
    stage.innerHTML = "";
    // The Data page, named so it knows it sits inside Context and leaves out its own banner.
    stage.append(Object.assign(document.createElement("iframe"), { src: placeOf(a), title: a.title, name: a.kind === "data" ? "context-embedded" : "", allow: "clipboard-read; clipboard-write; fullscreen" }));
  } else if (a.kind === "image") {
    stage.innerHTML = `<img alt="${escapeHtml(a.title)}" src="/media/${a.src}${a.version ? `?v=${a.version}` : ""}">`;
  } else if (a.kind === "skill") {
    stage.innerHTML = `<div class="stage-empty">Loading ${escapeHtml(a.title)}…</div>`;
    const r = await fetch(`/api/skills/${encodeURIComponent(a.skill)}`);
    if (mine !== showing) return;
    if (!r.ok) { stage.innerHTML = `<div class="stage-empty">${escapeHtml(a.title)} isn't in this workspace.</div>`; return; }
    const doc = await r.json();
    stage.innerHTML = `<article class="doc"><p class="doc-desc"></p>${markdown(doc.markdown)}</article>`;
    stage.querySelector(".doc-desc").textContent = doc.description;
  } else if (a.kind === "document") {
    stage.innerHTML = `<div class="stage-empty">Loading ${escapeHtml(a.title)}…</div>`;
    const r = await fetch(`/api/documents/${a.doc.split("/").map(encodeURIComponent).join("/")}`);
    if (mine !== showing) return;
    if (!r.ok) { stage.innerHTML = `<div class="stage-empty">${escapeHtml(a.title)} is no longer in your data folder.</div>`; return; }
    const doc = await r.json();
    stage.innerHTML = `<article class="doc">${a.doc.endsWith(".txt") ? `<pre>${escapeHtml(doc.markdown)}</pre>` : markdown(doc.markdown)}</article>`;
  }
}

// Permission requests: the review dialog is Imbue Studio's own, opened the way the chat opens it
// (a message to the workspace, which passes it up to Imbue Studio). The answer shows as soon as
// Imbue Studio reports it, and stays once its notice reaches the conversation.
const VERDICT = { granted: "Approved", denied: "Denied", error: "Couldn't be completed", expired: "No answer was recorded" };
const verdicts = new Map();
function inImbueStudio() { return window.parent !== window; }
function renderPermission(d, p) {
  const resolution = p.resolution || verdicts.get(p.request_id) || null;
  d.className = "permission " + (resolution || "waiting");
  d.innerHTML = `<div class="perm-eyebrow">Permission request</div><div class="perm-title"></div>
    <div class="perm-what"></div><div class="perm-why"></div><div class="perm-foot"></div>`;
  d.querySelector(".perm-title").textContent = p.title;
  d.querySelector(".perm-what").textContent = p.what;
  d.querySelector(".perm-why").textContent = p.rationale;
  const foot = d.querySelector(".perm-foot");
  if (resolution) {
    foot.append(Object.assign(document.createElement("span"), { className: "perm-verdict", textContent: VERDICT[resolution] || resolution }));
  } else if (inImbueStudio()) {
    const review = Object.assign(document.createElement("button"), { textContent: "Review" });
    review.onclick = () => window.parent.postMessage({ type: "minds:open-request-modal", requestId: p.request_id }, "*");
    foot.append(review);
  } else {
    foot.textContent = "Open Imbue Studio to review this request.";
  }
}
window.addEventListener("message", (e) => {
  if (e.source !== window.parent || e.data?.type !== "minds:permission-resolutions" || !Array.isArray(e.data.resolutions)) return;
  let changed = false;
  for (const r of e.data.resolutions) {
    if (typeof r?.requestId === "string" && (r.resolution === "granted" || r.resolution === "denied") && verdicts.get(r.requestId) !== r.resolution) {
      verdicts.set(r.requestId, r.resolution);
      changed = true;
    }
  }
  if (changed && current) renderThread();
});

function renderThread() {
  const thread = $("thread");
  const fromBottom = thread.scrollHeight - thread.scrollTop - thread.clientHeight;
  const keepScroll = thread.scrollTop;
  thread.innerHTML = "";
  for (const item of current.thread) {
    const d = document.createElement("div");
    if (item.kind === "divider") {
      d.className = "sep";
      d.innerHTML = `<span class="sep-when"></span><span class="sep-about"></span>`;
      d.querySelector(".sep-when").textContent = dividerDate(item.at);
      d.querySelector(".sep-about").textContent = item.text;
      d.title = `From the conversation "${item.conversation}"`;
    } else if (item.kind === "moved") {
      d.className = "moved";
      d.append(Object.assign(document.createElement("span"), { textContent: item.text }));
      const target = TOPICS.find((t) => t.id === item.topic);
      if (target) {
        const go = Object.assign(document.createElement("button"), { textContent: target.name, title: `Go to ${target.name}` });
        go.onclick = () => select(target);
        d.append(go);
      }
    } else if (item.kind === "permission") {
      renderPermission(d, item.permission);
    } else if (item.kind === "note") {
      d.className = "note";
      d.textContent = item.text.split("\n")[0].slice(0, 160);
      d.title = item.text;
      d.dataset.ref = item.ref;
    } else {
      d.className = "msg " + item.who;
      d.dataset.ref = item.ref;
      if (item.who === "you") d.textContent = item.text;
      else d.innerHTML = markdown(item.text);
      if (item.who === "sent") {  // not typed by the person: sent into a background task
        d.prepend(Object.assign(document.createElement("div"), { className: "sender", textContent: `Sent by ${item.sender || "Imbue Studio"}` }));
      }
      if (collapsible.has(item.ref) && !expanded.has(item.ref)) {
        d.classList.add("long");
        const more = Object.assign(document.createElement("button"), { className: "more", textContent: "Show all" });
        more.onclick = () => { keepOpen(item.ref); d.classList.remove("long"); more.remove(); };
        d.append(more);
      }
    }
    thread.append(d);
  }
  if (pending && pending.topic === current.id) {
    thread.append(Object.assign(document.createElement("div"), { className: "msg you sending", textContent: pending.text }));
  }
  if (current.talking || (pending && pending.topic === current.id)) {
    thread.append(Object.assign(document.createElement("div"), { className: "typing", textContent: "Gesting…",
      title: "Gesting (said \"jesting\"): digesting and suggesting." }));
  }
  // Follow new messages only when the reader was already at the end; otherwise stay exactly where they were.
  thread.scrollTop = fromBottom < 80 || pending ? thread.scrollHeight : keepScroll;
}

// Long messages that were already there when the reader came into the topic, except the newest, start
// collapsed; anything that arrives while they are here shows in full.
const LONG_MESSAGE = 1400;
let collapsible = new Set();
function select(t) {
  if (current && current.id !== t.id) saveDraft(current.id, say.value);
  if (!current || current.id !== t.id) say.value = drafts[t.id] || "";
  current = t;
  const messages = t.thread.filter((i) => i.kind === "message");
  collapsible = new Set(messages.slice(0, -1).filter((i) => i.text.length > LONG_MESSAGE).map((i) => i.ref));
  $("bar-title").textContent = t.name;
  appEl.classList.remove("drawer");
  renderTopics();
  renderContext();
  renderThread();
  $("thread").scrollTop = $("thread").scrollHeight;
}

$("context").addEventListener("click", (e) => {
  const a = e.target.closest("a");
  if (!a) return;
  if (a.dataset.topic) select(TOPICS.find((t) => t.id === a.dataset.topic));
  else if (a.dataset.thing) toast("Opens " + a.dataset.thing.split(":")[1]);
  else if (a.dataset.moment) {
    if (appEl.classList.contains("talk-hidden")) setTalkHidden(false);
    if (getComputedStyle(document.querySelector(".talk")).display === "none") setView("talk");
    const msg = document.querySelector(`[data-ref="${a.dataset.moment}"]`);
    if (!msg) return;
    keepOpen(a.dataset.moment);
    msg.classList.remove("long");
    msg.querySelector(".more")?.remove();
    msg.scrollIntoView({ behavior: "smooth", block: "center" });
    msg.classList.add("flash");
    setTimeout(() => msg.classList.remove("flash"), 1600);
  }
});

const say = $("say");
// Each topic keeps its own unsent message, through topic switches and reloads.
const drafts = JSON.parse(localStorage.getItem("context.drafts") || "{}");
function saveDraft(topicId, text) {
  if (text) drafts[topicId] = text; else delete drafts[topicId];
  localStorage.setItem("context.drafts", JSON.stringify(drafts));
}
say.addEventListener("input", () => { if (current) saveDraft(current.id, say.value); });
let pending = null; // what the person just sent, shown until the conversation has it
// Long messages the reader has opened stay open, through refreshes and reloads.
const expanded = new Set(JSON.parse(localStorage.getItem("context.expanded") || "[]"));
function keepOpen(ref) { expanded.add(ref); localStorage.setItem("context.expanded", JSON.stringify([...expanded].slice(-500))); }
say.addEventListener("keydown", async (e) => {
  if (e.key !== "Enter" || e.shiftKey || !say.value.trim()) return;
  e.preventDefault();
  const text = say.value.trim();
  const topic = current;
  say.value = "";
  saveDraft(topic.id, "");
  pending = { topic: topic.id, text };
  renderThread();
  const r = await fetch(`/api/topics/${topic.id}/message`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }),
  });
  if (!r.ok) {
    const why = (await r.json().catch(() => ({}))).detail || "The message didn't go through";
    pending = null;
    saveDraft(topic.id, text);
    if (current.id === topic.id) say.value = text;
    renderThread();
    toast(why);
    return;
  }
  watchFast(60);
});

// The thing on show was modified: reload it once the edits (and any restart) settle.
let reloadTimer = null, reloadingTo = null;
function reloadSoon(latest) {
  const key = `${current.id}/${latest.title}/${latest.version}`;
  if (key === reloadingTo) return; // already waiting on this change
  reloadingTo = key;
  clearTimeout(reloadTimer);
  const topicId = current.id;
  reloadTimer = setTimeout(() => {
    reloadingTo = null;
    if (current.id !== topicId || !shown || shown.title !== latest.title) return;
    show(current.artifacts.find((a) => a.title === latest.title) || latest);
  }, 4000);
}

// Keep the page current: quickly while a reply is coming, slowly otherwise.
let fastPolls = 0;
function watchFast(n) { fastPolls = Math.max(fastPolls, n); }
async function refresh() {
  const data = await fetch("/api/topics").then((r) => r.json()).catch(() => null);
  if (!data) return;
  const before = current;
  TOPICS = data.topics;
  const now = TOPICS.find((t) => t.id === before.id) || TOPICS[0];
  const lastOf = (t) => t.thread.length ? t.thread[t.thread.length - 1].text : "";
  const answers = (t) => t.thread.filter((i) => i.kind === "permission").map((i) => i.permission.resolution || "").join();
  const threadChanged = now.thread.length !== before.thread.length || now.talking !== before.talking || lastOf(now) !== lastOf(before) || answers(now) !== answers(before);
  const proseChanged = now.prose.join() !== before.prose.join();
  const newArtifact = now.artifacts[0] && now.artifacts[0].title !== before.artifacts[0]?.title ? now.artifacts[0] : null;
  current = now;
  if (pending && now.thread.some((i) => i.who === "you" && i.text.trim() === pending.text)) pending = null;
  if (now.talking || pending) watchFast(3);
  const nameChanged = now.name !== before.name;
  renderTopics();
  if (now.artifacts.length && !document.getElementById("stage")) {
    renderContext(); // the topic just got its first piece of work
  } else {
    const latest = shown && now.artifacts.find((a) => a.title === shown.title);
    if (latest) {
      if (latest.version !== shown.version) reloadSoon(latest);
      else shown = latest;
    }
    if (newArtifact) show(newArtifact);
    else if (now.artifacts.length !== before.artifacts.length) renderThings();
    if (proseChanged) {
      const prose = document.querySelector(".prose");
      prose.innerHTML = now.prose.map((p) => `<p>${p}</p>`).join("");
      prose.querySelectorAll("p").forEach((p) => {
        p.classList.add("fresh");
        requestAnimationFrame(() => requestAnimationFrame(() => p.classList.remove("fresh")));
      });
    }
    if (nameChanged && document.activeElement?.id !== "topic-name") $("topic-name").textContent = now.name;
  }
  if (threadChanged) renderThread();
}
(function loop() {
  const delay = fastPolls > 0 ? 2000 : 10000;
  if (fastPolls > 0) fastPolls--;
  setTimeout(async () => {
    if (!document.hidden) {
      if (current) await refresh();
      else {
        const data = await fetch("/api/topics").then((r) => r.json()).catch(() => null);
        if (data?.topics?.length) { TOPICS = data.topics; select(TOPICS[0]); }
      }
    }
    loop();
  }, delay);
})();

$("show-topics").onclick = () => appEl.classList.add("drawer");
$("scrim").onclick = () => appEl.classList.remove("drawer");
function setView(v) {
  appEl.dataset.view = v;
  $("view-topic").classList.toggle("on", v === "topic");
  $("view-talk").classList.toggle("on", v === "talk");
  if (v === "talk") { const th = $("thread"); th.scrollTop = th.scrollHeight; }
}
$("view-topic").onclick = () => setView("topic");
function setTalkHidden(hidden) {
  appEl.classList.toggle("talk-hidden", hidden);
  localStorage.setItem("context.talkHidden", hidden ? "1" : "");
}
$("hide-talk").onclick = () => setTalkHidden(true);
$("show-talk").onclick = () => setTalkHidden(false);
setTalkHidden(localStorage.getItem("context.talkHidden") === "1");
$("view-talk").onclick = () => setView("talk");

fetch("/api/topics").then((r) => r.json()).then((data) => {
  TOPICS = data.topics;
  if (TOPICS.length) select(TOPICS[0]);
  else $("context").innerHTML = `<div class="context-inner"><h2>Your topics will appear here</h2>
    <p class="since">Context is reading your conversations and sorting them into topics. This page fills in on its own.</p></div>`;
});

// The topic list's width: dragged from its border, kept in this browser.
(function sideResizer() {
  const app = $("app"), handle = $("side-resizer");
  if (!handle) return;
  const KEY = "context.sideWidth";
  const apply = (w) => app.style.setProperty("--side-w", `${w}px`);
  const fit = (w) => Math.max(140, Math.min(w, Math.round(window.innerWidth * 0.45)));
  const saved = Number(localStorage.getItem(KEY));
  if (saved) apply(fit(saved));
  handle.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    handle.setPointerCapture(e.pointerId);
    handle.classList.add("dragging");
    document.body.classList.add("resizing-side");
    const left = app.getBoundingClientRect().left;
    const move = (ev) => apply(fit(ev.clientX - left));
    const up = () => {
      handle.removeEventListener("pointermove", move);
      handle.classList.remove("dragging");
      document.body.classList.remove("resizing-side");
      localStorage.setItem(KEY, String(parseInt(app.style.getPropertyValue("--side-w"), 10)));
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", up, { once: true });
  });
  handle.addEventListener("dblclick", () => { app.style.removeProperty("--side-w"); localStorage.removeItem(KEY); });
})();
