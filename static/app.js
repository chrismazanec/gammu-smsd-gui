const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);

let currentNumber = null;
let pollTimer = null;
let convosCache = [];

// --- Server connection ---
// Only a 401 means "logged out". When the server restarts, the proxy answers
// 502-504 and a lost network makes fetch fail: the page then keeps what it
// shows, puts up the "not reachable" bar and tries again until the server is back.

let offline = false;
let retryTimer = null;
let retryDelay = 2000;

// The response, or null when the server is not reachable or the user is not
// logged in (the bar or the login screen then shows).
async function api(url, opts) {
  let res;
  try {
    res = await fetch(url, opts);
  } catch (e) {
    setOffline(true);
    return null;
  }
  if (res.status >= 502 && res.status <= 504) {
    setOffline(true);
    return null;
  }
  setOffline(false);
  if (res.status === 401) {
    showLogin();
    return null;
  }
  return res;
}

function setOffline(on) {
  if (on === offline) return;
  offline = on;
  $("#offline-bar").style.display = on ? "" : "none";
  if (on) {
    retryDelay = 2000;
    scheduleRetry();
  } else {
    clearTimeout(retryTimer);
  }
}

function scheduleRetry() {
  clearTimeout(retryTimer);
  retryTimer = setTimeout(retry, retryDelay);
  retryDelay = Math.min(retryDelay * 2, 15000);
}

async function retry() {
  await checkSession();
  if (offline) scheduleRetry();
}

// The phone wakes or the network comes back: try at once.
window.addEventListener("online", () => offline && retry());
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && offline) retry();
});

// Ask the server if the user is logged in, then show the app or the login.
// When the server is not reachable, keep the current screen.
async function checkSession() {
  const res = await api("/api/session");
  if (!res) return;
  const st = await res.json();
  if (!st.authenticated) return showLogin();
  if ($("#app").style.display === "none") return showApp();
  loadConversations();
  if (currentNumber) loadMessages();
}

// --- Auth ---

async function login() {
  const pw = $("#login-password").value;
  let res;
  try {
    res = await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password: pw }),
    });
  } catch (e) {
    res = null;
  }
  if (res?.ok) {
    $("#login-error").textContent = "";
    showApp();
  } else if (res?.status === 401) {
    $("#login-error").textContent = "Wrong password";
  } else {
    $("#login-error").textContent = "Server not reachable, try again";
  }
}

async function logout() {
  await api("/api/logout", { method: "POST" });
  showLogin();
}

function showLogin() {
  $("#boot").style.display = "none";
  $("#login-screen").style.display = "";
  $("#app").style.display = "none";
  stopPolling();
}

async function showApp() {
  $("#boot").style.display = "none";
  $("#login-screen").style.display = "none";
  $("#app").style.display = "";
  await loadConversations();
  startPolling();
  loadSyncStatus();

  // Open conversation from URL hash: #%2B1234567890, or #sms-<inbox ID>
  // from the Pushover link, which carries no number.
  let hash = decodeURIComponent(window.location.hash.slice(1));
  if (hash) {
    // Put the list under the chat, so back goes to the list.
    history.replaceState(null, "", location.pathname + location.search);
    const id = hash.match(/^sms-(\d+)$/)?.[1];
    if (id) {
      const res = await api(`/api/inbox/${id}`);
      hash = res?.ok ? (await res.json()).number : "";
    }
    if (hash) {
      const convo = convosCache.find(c => c.number === hash);
      openConversation(hash, convo?.name);
    }
  }
}

// --- Conversations ---

async function loadConversations() {
  const res = await api("/api/conversations");
  if (!res?.ok) return;
  convosCache = await res.json();
  if (searchQuery()) renderSearch();
  else renderConversations(convosCache);
}

function renderConversations(convos, keep = false) {
  const list = $("#conversation-list");
  if (!keep) list.innerHTML = "";
  for (const c of convos) {
    if (c.number === pendingDelete?.number) continue; // swiped away, undo still possible
    const div = document.createElement("div");
    div.className =
      "conversation-item" + (c.number === currentNumber ? " active" : "");
    div.onclick = () => openConversation(c.number, c.name);

    const time = formatTime(c.last_time);
    const arrow = c.direction === "outgoing" ? "↗ " : "";
    const displayName = c.name ? esc(c.name) : esc(c.number);
    div.innerHTML = `
      <div class="convo-info">
        <div class="convo-number">${displayName}</div>
        ${c.name ? `<div class="convo-subnum">${esc(c.number)}</div>` : ""}
        <div class="convo-preview">${arrow}${esc(c.last_message || "")}</div>
      </div>
      <div class="convo-meta">
        <div class="convo-time">${time}</div>
        ${c.unread_count ? `<span class="unread-badge">${c.unread_count}</span>` : ""}
      </div>
      <button class="btn-icon convo-delete" title="Delete conversation"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/><path d="M10 11v6M14 11v6"/></svg></button>
    `;
    // Mouse users cannot swipe: a delete button shows on hover.
    div.querySelector(".convo-delete").onclick = (e) => {
      e.stopPropagation();
      confirmDelete(c.number, c.name);
    };
    const row = document.createElement("div");
    row.className = "conversation-row";
    row.innerHTML = `<div class="conversation-delete-bg">Delete</div>`;
    row.appendChild(div);
    addSwipeToDelete(div, row, c.number);
    list.appendChild(row);
  }
}

function addSwipeToDelete(el, row, number) {
  let startX = 0;
  let currentX = 0;
  let swiping = false;

  el.addEventListener("touchstart", (e) => {
    startX = e.touches[0].clientX;
    swiping = true;
    el.style.transition = "none";
  }, { passive: true });

  el.addEventListener("touchmove", (e) => {
    if (!swiping) return;
    currentX = e.touches[0].clientX - startX;
    if (currentX < 0) {
      el.style.transform = `translateX(${currentX}px)`;
    }
  }, { passive: true });

  el.addEventListener("touchend", async () => {
    swiping = false;
    el.style.transition = "transform 0.25s ease";
    if (currentX < -80) {
      el.style.transform = "translateX(-100%)";
      deleteWithUndo(number);
      row.style.transition = "max-height 0.2s ease, opacity 0.2s ease";
      row.style.maxHeight = row.offsetHeight + "px";
      requestAnimationFrame(() => {
        row.style.maxHeight = "0";
        row.style.opacity = "0";
      });
      setTimeout(() => loadConversations(), 300);
    } else {
      el.style.transform = "";
    }
    currentX = 0;
  });
}

// --- Search ---
// Conversations match by name or number (in the browser, instant); messages
// match by text (server, /api/search). Case and diacritics do not matter.

let searchHits = [];
let searchTimer = null;
let searchSeq = 0;

function searchQuery() {
  return $("#search").value.trim();
}

function matchConversation(c, q) {
  const digits = q.replace(/\D/g, "");
  if (digits.length >= 3 && /^[\d\s+()\/-]+$/.test(q)) {
    return c.number.replace(/\D/g, "").includes(digits);
  }
  const hay = fold(`${c.name || ""} ${c.number}`);
  return fold(q).split(/\s+/).filter(Boolean).every((w) => hay.includes(w));
}

$("#search").addEventListener("input", () => {
  clearTimeout(searchTimer);
  if (!searchQuery()) {
    searchHits = [];
    renderConversations(convosCache);
    return;
  }
  renderSearch(); // conversations at once, messages after the request
  searchTimer = setTimeout(loadSearchHits, 250);
});

$("#search").addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    e.stopPropagation();
    $("#search").value = "";
    $("#search").dispatchEvent(new Event("input"));
    $("#search").blur();
  }
});

async function loadSearchHits() {
  const q = searchQuery();
  const seq = ++searchSeq;
  const res = await api(`/api/search?q=${encodeURIComponent(q)}`);
  if (!res?.ok || seq !== searchSeq) return; // a newer search is running
  searchHits = await res.json();
  if (searchQuery() === q) renderSearch();
}

function renderSearch() {
  const q = searchQuery();
  const list = $("#conversation-list");
  list.innerHTML = "";
  const convos = convosCache.filter((c) => matchConversation(c, q) && c.number !== pendingDelete?.number);
  if (convos.length) renderConversations(convos, true);

  const words = fold(q).split(/\s+/).filter(Boolean);
  if (searchHits.length) {
    const head = document.createElement("div");
    head.className = "search-section";
    head.textContent = "Messages";
    list.appendChild(head);
  }
  for (const h of searchHits) {
    const div = document.createElement("div");
    div.className = "conversation-item search-hit";
    div.onclick = () => openConversation(h.number, h.name, false, h);
    const arrow = h.direction === "outgoing" ? "↗ " : "";
    div.innerHTML = `
      <div class="convo-info">
        <div class="convo-number">${esc(h.name || h.number)}</div>
        <div class="hit-text">${arrow}${highlight(snippet(h.text, words), words)}</div>
      </div>
      <div class="convo-meta"><div class="convo-time">${formatTime(h.timestamp)}</div></div>
    `;
    list.appendChild(div);
  }
  if (!convos.length && !searchHits.length) {
    list.innerHTML = `<div class="search-empty">No results</div>`;
  }
}

// Map each folded character back to its position in the original text, so
// "stefan" can mark "Štefan".
function foldMap(text) {
  let folded = "";
  const pos = [];
  for (let i = 0; i < text.length; i++) {
    const f = fold(text[i]);
    folded += f;
    for (let k = 0; k < f.length; k++) pos.push(i);
  }
  return { folded, pos };
}

// Start the text shortly before the first match, so it shows in two lines.
function snippet(text, words) {
  const { folded, pos } = foldMap(text);
  const first = Math.min(...words.map((w) => folded.indexOf(w)).filter((i) => i >= 0));
  if (!isFinite(first) || pos[first] < 40) return text;
  return "…" + text.slice(text.lastIndexOf(" ", pos[first] - 25) + 1 || pos[first] - 25);
}

function highlight(text, words) {
  const { folded, pos } = foldMap(text);
  const marked = new Array(text.length).fill(false);
  for (const w of words) {
    for (let i = folded.indexOf(w); i >= 0; i = folded.indexOf(w, i + 1)) {
      for (let k = i; k < i + w.length; k++) marked[pos[k]] = true;
    }
  }
  let out = "";
  for (let i = 0; i < text.length; ) {
    let j = i;
    while (j < text.length && marked[j] === marked[i]) j++;
    const part = esc(text.slice(i, j));
    out += marked[i] ? `<mark>${part}</mark>` : part;
    i = j;
  }
  return out;
}

// --- Delete ---

async function deleteConversation(number) {
  const res = await api(`/api/conversations/${encodeURIComponent(number)}`, { method: "DELETE" });
  if (!res?.ok) return toast("Not deleted: server not reachable", true);
  if (currentNumber === number) closeChat();
}

async function confirmDelete(number, name) {
  if (!confirm(`Delete the whole conversation with ${name || number}?`)) return;
  await deleteConversation(number);
  await loadConversations();
}

function deleteCurrentConversation() {
  if (!currentNumber) return;
  confirmDelete(currentNumber, convosCache.find((c) => c.number === currentNumber)?.name);
}

// Swipe deletes without asking, so it waits 5 s with an Undo button before
// the server deletes. A second swipe, or leaving the page, deletes at once.
let pendingDelete = null;

function deleteWithUndo(number) {
  flushPendingDelete();
  if (currentNumber === number) closeChat();
  pendingDelete = { number, timer: setTimeout(flushPendingDelete, 5000) };
  toast("Conversation deleted", false, { label: "Undo", run: undoDelete });
}

function undoDelete() {
  if (!pendingDelete) return;
  clearTimeout(pendingDelete.timer);
  pendingDelete = null;
  hideToast();
  if (searchQuery()) renderSearch();
  else renderConversations(convosCache);
}

function flushPendingDelete() {
  if (!pendingDelete) return;
  const { number, timer } = pendingDelete;
  clearTimeout(timer);
  pendingDelete = null;
  // keepalive: the request survives when the page is closing.
  api(`/api/conversations/${encodeURIComponent(number)}`, { method: "DELETE", keepalive: true })
    .then((res) => {
      if (!res?.ok) toast("Not deleted: server not reachable", true);
      loadConversations();
    });
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") flushPendingDelete();
});
window.addEventListener("pagehide", flushPendingDelete);

// --- Messages ---

async function openConversation(number, name, fromHistory = false, focus = null) {
  if (!fromHistory) {
    const url = "#" + encodeURIComponent(number);
    if (history.state?.chat) history.replaceState({ chat: number }, "", url);
    else history.pushState({ chat: number }, "", url);
  }
  currentNumber = number;
  const chatArea = $("#chat-area");
  chatArea.classList.add("open");
  $("#chat-number").textContent = name || number;
  $("#chat-delete").style.display = "";
  $("#compose").style.display = "";

  // highlight active
  $$(".conversation-item").forEach((el, i) => {
    el.classList.toggle("active", el.querySelector(".convo-number")?.textContent === number);
  });

  lastMessagesKey = null;
  $("#messages").innerHTML = "";
  await loadMessages(focus);

  // Mark messages as read
  api(`/api/conversations/${encodeURIComponent(number)}/read`, { method: "POST" });
  loadConversations();
}

let lastMessagesKey = null;

async function loadMessages(focus = null) {
  if (!currentNumber) return;
  const res = await api(`/api/conversations/${encodeURIComponent(currentNumber)}`);
  if (!res?.ok) return;
  const msgs = await res.json();
  // Polling: redraw only when something changed, so the scroll position stays.
  const key = JSON.stringify(msgs);
  if (key === lastMessagesKey && !focus) return;
  lastMessagesKey = key;
  renderMessages(msgs, focus);
}

function renderMessages(msgs, focus = null) {
  const container = $("#messages");
  const atBottom = container.scrollHeight - container.scrollTop - container.clientHeight < 80;
  const firstRender = !container.children.length;
  let focusEl = null;
  container.innerHTML = "";
  let shownUnreadDivider = false;
  for (const m of msgs) {
    if (m.unread && !shownUnreadDivider) {
      const divider = document.createElement("div");
      divider.className = "unread-divider";
      divider.textContent = "New messages";
      container.appendChild(divider);
      shownUnreadDivider = true;
    }
    const div = document.createElement("div");
    div.className = `message ${m.direction}`;
    div.innerHTML = `${esc(m.text)}<span class="time">${formatTime(m.timestamp)}</span>`;
    container.appendChild(div);
    if (focus && m.timestamp === focus.timestamp && m.text === focus.text) focusEl = div;
  }
  if (focusEl) {
    // Opened from a search hit: show that message.
    focusEl.scrollIntoView({ block: "center" });
    focusEl.classList.add("flash");
  } else if (firstRender || atBottom) {
    container.scrollTop = container.scrollHeight;
  }
}

// Back button, Escape, swipe back: an open chat has its own history entry
// (#number), so the system back gesture returns to the list instead of
// closing the app.
function closeChat() {
  if (history.state?.chat) {
    history.back(); // popstate closes the view
  } else {
    closeChatView();
  }
}

window.addEventListener("popstate", (e) => {
  const number = e.state?.chat;
  if (number) {
    const convo = convosCache.find((c) => c.number === number);
    openConversation(number, convo?.name, true);
  } else if (currentNumber) {
    closeChatView();
  }
});

function closeChatView() {
  currentNumber = null;
  $("#chat-delete").style.display = "none";
  $("#chat-area").classList.remove("open");
  $("#compose").style.display = "none";
  $("#messages").innerHTML = "";
  $("#chat-number").textContent = "";
  $$(".conversation-item").forEach((el) => el.classList.remove("active"));
}

// --- Send ---

async function sendReply() {
  const input = $("#compose-input");
  const text = input.value.trim();
  if (!text || !currentNumber) return;

  input.value = "";
  const res = await api("/api/send", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ to: currentNumber, text }),
  });
  if (!res?.ok) {
    // Not sent: give the text back, so nothing is lost.
    if (!input.value) input.value = text;
    toast("Not sent: server not reachable", true);
    return;
  }

  // Reload to show the message once gammu-smsd processes it
  // For immediate feedback, add it optimistically
  const container = $("#messages");
  const div = document.createElement("div");
  div.className = "message outgoing";
  div.innerHTML = `${esc(text)}<span class="time">sending...</span>`;
  container.appendChild(div);
  container.scrollTop = container.scrollHeight;
}

// New message (to a new number)
function showNewMessage() {
  $("#new-msg-modal").style.display = "";
  $("#new-msg-to").value = "";
  $("#new-msg-text").value = "";
  $("#new-msg-to-name").textContent = "";
  hideSuggestions();
  loadContacts();
  $("#new-msg-to").focus();
}

function hideNewMessage() {
  $("#new-msg-modal").style.display = "none";
  hideSuggestions();
}

// --- Contact search in the new-message dialog ---

let contactList = null;
let suggestions = [];
let suggestIndex = -1;

async function loadContacts() {
  if (contactList) return;
  const res = await api("/api/contacts");
  if (!res?.ok) return;
  contactList = (await res.json()).map((c) => ({ ...c, key: fold(c.name) }));
}

// Lowercase, no diacritics: "Štefan" matches "stefan".
function fold(str) {
  return str.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();
}

function findContacts(query) {
  if (!contactList) return [];
  const words = fold(query).split(/\s+/).filter(Boolean);
  const digits = query.replace(/\D/g, "");
  const byNumber = digits.length >= 3 && /^[\d\s+()\/-]+$/.test(query);
  if (!words.length) return [];
  return contactList
    .filter((c) =>
      byNumber
        ? c.number.replace(/\D/g, "").includes(digits)
        : words.every((w) => c.key.includes(w))
    )
    .slice(0, 8);
}

function renderSuggestions() {
  const list = $("#contact-suggestions");
  if (!suggestions.length) return hideSuggestions();
  list.innerHTML = suggestions
    .map(
      (c, i) => `<li data-i="${i}" class="${i === suggestIndex ? "active" : ""}">
        <span class="s-name">${esc(c.name)}</span>
        <span class="s-number">${esc(c.number)}${c.label ? " · " + esc(c.label) : ""}</span>
      </li>`
    )
    .join("");
  list.style.display = "";
}

function hideSuggestions() {
  suggestions = [];
  suggestIndex = -1;
  $("#contact-suggestions").style.display = "none";
}

function pickContact(c) {
  $("#new-msg-to").value = c.number;
  $("#new-msg-to-name").textContent = c.label ? `${c.name} · ${c.label}` : c.name;
  hideSuggestions();
  $("#new-msg-text").focus();
}

$("#new-msg-to").addEventListener("input", (e) => {
  $("#new-msg-to-name").textContent = "";
  suggestions = findContacts(e.target.value);
  suggestIndex = suggestions.length ? 0 : -1;
  renderSuggestions();
});

$("#new-msg-to").addEventListener("keydown", (e) => {
  if (!suggestions.length) return;
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    const step = e.key === "ArrowDown" ? 1 : -1;
    suggestIndex = (suggestIndex + step + suggestions.length) % suggestions.length;
    renderSuggestions();
  } else if (e.key === "Enter" && suggestIndex >= 0) {
    e.preventDefault();
    pickContact(suggestions[suggestIndex]);
  } else if (e.key === "Escape") {
    e.stopPropagation();
    hideSuggestions();
  }
});

// pointerdown, not click: it fires before the input loses focus.
$("#contact-suggestions").addEventListener("pointerdown", (e) => {
  const li = e.target.closest("li");
  if (!li) return;
  e.preventDefault();
  pickContact(suggestions[Number(li.dataset.i)]);
});

async function sendNewMessage() {
  const to = $("#new-msg-to").value.trim();
  const text = $("#new-msg-text").value.trim();
  if (!to || !text) return;

  const res = await api("/api/send", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ to, text }),
  });
  if (!res?.ok) {
    // The dialog stays open with the text.
    toast("Not sent: server not reachable", true);
    return;
  }

  hideNewMessage();
  // Open that conversation, with the contact name in the header. The name comes
  // from the contacts, also when the number was typed by hand.
  const name = contactName(to);
  setTimeout(async () => {
    await loadConversations();
    const convo = convosCache.find((c) => c.number === to);
    openConversation(to, convo?.name || name);
  }, 500);
}

function contactName(number) {
  const n = number.replace(/[^\d+]/g, "");
  return contactList?.find((c) => c.number === n)?.name || "";
}

// --- Google contacts sync ---

async function loadSyncStatus() {
  const res = await api("/api/contacts/sync");
  if (!res?.ok) return;
  const st = await res.json();
  const btn = $("#sync-btn");
  btn.style.display = st.enabled ? "" : "none";
  btn.title = "Sync contacts from Google" + (st.synced ? ` (last: ${new Date(st.synced).toLocaleString()})` : "");
}

async function syncContacts() {
  const btn = $("#sync-btn");
  if (btn.classList.contains("spinning")) return;
  btn.classList.add("spinning");
  try {
    const res = await api("/api/contacts/sync", { method: "POST" });
    if (!res) {
      if (offline) toast("Sync failed: server not reachable", true);
      return;
    }
    const st = await res.json();
    if (!res.ok) {
      toast(`Sync failed: ${st.error || res.status}`, true);
      return;
    }
    contactList = null; // the new-message search loads the new list
    toast(`Synced ${st.count} numbers`);
    loadSyncStatus();
    loadConversations();
  } catch (e) {
    toast("Sync failed: no connection", true);
  } finally {
    btn.classList.remove("spinning");
  }
}

let toastTimer = null;
function toast(text, error = false, action = null) {
  const el = $("#toast");
  el.textContent = text;
  if (action) {
    const btn = document.createElement("button");
    btn.className = "toast-action";
    btn.textContent = action.label;
    btn.onclick = action.run;
    el.appendChild(btn);
  }
  el.classList.toggle("error", error);
  el.style.display = "";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(hideToast, action ? 5000 : error ? 8000 : 3000);
}

function hideToast() {
  clearTimeout(toastTimer);
  $("#toast").style.display = "none";
}

// --- Polling ---

function startPolling() {
  stopPolling();
  pollTimer = setInterval(() => {
    if (offline) return; // the retry loop is on
    loadConversations();
    if (currentNumber) loadMessages();
  }, 15000);
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

// --- Helpers ---

function formatTime(ts) {
  if (!ts) return "";
  const d = new Date(ts.replace(" ", "T"));
  const now = new Date();
  if (d.toDateString() === now.toDateString()) {
    return d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  }
  return d.toLocaleDateString([], { month: "short", day: "numeric" });
}

function esc(str) {
  const div = document.createElement("div");
  div.textContent = str;
  return div.innerHTML;
}

// --- Key handlers ---

document.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && e.target.id === "login-password") login();
  if (e.key === "Enter" && e.target.id === "compose-input") sendReply();
  if (e.key === "Enter" && e.target.id === "new-msg-text") sendNewMessage();
  if (e.key === "Escape") {
    hideNewMessage();
    closeChat();
  }
});

// --- Init ---

// The page starts with neither screen. It shows the login only when the
// server says so, never because the server is restarting.
checkSession();
