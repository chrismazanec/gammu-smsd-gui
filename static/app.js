const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);

let currentNumber = null;
let pollTimer = null;
let convosCache = [];

// --- Auth ---

async function login() {
  const pw = $("#login-password").value;
  const res = await fetch("/api/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password: pw }),
  });
  if (res.ok) {
    showApp();
  } else {
    $("#login-error").textContent = "Wrong password";
  }
}

async function logout() {
  await fetch("/api/logout", { method: "POST" });
  showLogin();
}

function showLogin() {
  $("#login-screen").style.display = "";
  $("#app").style.display = "none";
  stopPolling();
}

async function showApp() {
  $("#login-screen").style.display = "none";
  $("#app").style.display = "";
  await loadConversations();
  startPolling();
  loadSyncStatus();

  // Open conversation from URL hash (e.g. #%2B1234567890)
  const hash = decodeURIComponent(window.location.hash.slice(1));
  if (hash) {
    // Put the list under the chat, so back goes to the list.
    history.replaceState(null, "", location.pathname + location.search);
    const convo = convosCache.find(c => c.number === hash);
    openConversation(hash, convo?.name);
  }
}

// --- Conversations ---

async function loadConversations() {
  const res = await fetch("/api/conversations");
  if (res.status === 401) {
    showLogin();
    return;
  }
  convosCache = await res.json();
  renderConversations(convosCache);
}

function renderConversations(convos) {
  const list = $("#conversation-list");
  list.innerHTML = "";
  for (const c of convos) {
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
    `;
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
      await fetch(`/api/conversations/${encodeURIComponent(number)}`, { method: "DELETE" });
      if (currentNumber === number) closeChat();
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

// --- Messages ---

async function openConversation(number, name, fromHistory = false) {
  if (!fromHistory) {
    const url = "#" + encodeURIComponent(number);
    if (history.state?.chat) history.replaceState({ chat: number }, "", url);
    else history.pushState({ chat: number }, "", url);
  }
  currentNumber = number;
  const chatArea = $("#chat-area");
  chatArea.classList.add("open");
  $("#chat-number").textContent = name || number;
  $("#compose").style.display = "";

  // highlight active
  $$(".conversation-item").forEach((el, i) => {
    el.classList.toggle("active", el.querySelector(".convo-number")?.textContent === number);
  });

  await loadMessages();

  // Mark messages as read
  fetch(`/api/conversations/${encodeURIComponent(number)}/read`, { method: "POST" });
  loadConversations();
}

async function loadMessages() {
  if (!currentNumber) return;
  const res = await fetch(`/api/conversations/${encodeURIComponent(currentNumber)}`);
  if (res.status === 401) {
    showLogin();
    return;
  }
  const msgs = await res.json();
  renderMessages(msgs);
}

function renderMessages(msgs) {
  const container = $("#messages");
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
  }
  container.scrollTop = container.scrollHeight;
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
  await fetch("/api/send", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ to: currentNumber, text }),
  });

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
  const res = await fetch("/api/contacts");
  if (res.status === 401) return showLogin();
  if (!res.ok) return;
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

  await fetch("/api/send", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ to, text }),
  });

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
  const res = await fetch("/api/contacts/sync");
  if (!res.ok) return;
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
    const res = await fetch("/api/contacts/sync", { method: "POST" });
    if (res.status === 401) return showLogin();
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
function toast(text, error = false) {
  const el = $("#toast");
  el.textContent = text;
  el.classList.toggle("error", error);
  el.style.display = "";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.style.display = "none"), error ? 8000 : 3000);
}

// --- Polling ---

function startPolling() {
  stopPolling();
  pollTimer = setInterval(() => {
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

(async function init() {
  // Check if already logged in
  const res = await fetch("/api/conversations");
  if (res.ok) {
    showApp();
  } else {
    showLogin();
  }
})();
