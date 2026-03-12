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

  // Open conversation from URL hash (e.g. #%2B1234567890)
  const hash = decodeURIComponent(window.location.hash.slice(1));
  if (hash) {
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

async function openConversation(number, name) {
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

function closeChat() {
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
  $("#new-msg-to").focus();
}

function hideNewMessage() {
  $("#new-msg-modal").style.display = "none";
}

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
  // Open that conversation
  setTimeout(() => {
    loadConversations();
    openConversation(to);
  }, 500);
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
