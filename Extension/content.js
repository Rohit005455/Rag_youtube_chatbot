// ── Config ────────────────────────────────────────────────────────────────────
const BACKEND = "http://localhost:8000";

// ── Get video ID from URL ─────────────────────────────────────────────────────
function getVideoId() {
  const url = new URL(window.location.href);
  return url.searchParams.get("v");
}

// ── Inject sidebar ────────────────────────────────────────────────────────────
function createSidebar() {
  // Don't inject twice
  if (document.getElementById("yt-chat-sidebar")) return;

  const sidebar = document.createElement("div");
  sidebar.id = "yt-chat-sidebar";
  sidebar.innerHTML = `
    <div id="yt-chat-header">
      <span id="yt-chat-title">▶ YT Chat</span>
      <button id="yt-chat-close">✕</button>
    </div>
    <div id="yt-chat-status">Click Load to start chatting</div>
    <div id="yt-chat-messages">
      <div class="yt-msg yt-msg-bot">👋 Load the video first, then ask me anything!</div>
    </div>
    <div id="yt-chat-load-area">
      <button id="yt-chat-load-btn">⬇ Load this video</button>
    </div>
    <div id="yt-chat-input-area">
      <input id="yt-chat-input" type="text" placeholder="Ask anything..." disabled />
      <button id="yt-chat-send-btn" disabled>➤</button>
    </div>
  `;

  document.body.appendChild(sidebar);

  // ── Events ──────────────────────────────────────────────────────────────────
  document.getElementById("yt-chat-close").onclick = () => sidebar.remove();
  document.getElementById("yt-chat-load-btn").onclick = loadVideo;
  document.getElementById("yt-chat-send-btn").onclick = sendMessage;
  document.getElementById("yt-chat-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") sendMessage();
  });
}

// ── Add message bubble ────────────────────────────────────────────────────────
function addMessage(text, sender) {
  const messages = document.getElementById("yt-chat-messages");
  const bubble = document.createElement("div");
  bubble.classList.add("yt-msg", sender === "user" ? "yt-msg-user" : "yt-msg-bot");
  bubble.innerText = text;
  messages.appendChild(bubble);
  messages.scrollTop = messages.scrollHeight;
}

function setStatus(text) {
  const el = document.getElementById("yt-chat-status");
  if (el) el.innerText = text;
}

// ── Load video ────────────────────────────────────────────────────────────────
async function loadVideo() {
  const videoId = getVideoId();
  if (!videoId) { setStatus("No video found."); return; }

  const btn = document.getElementById("yt-chat-load-btn");
  btn.disabled = true;
  btn.innerText = "⏳ Loading...";
  setStatus("Fetching transcript and building embeddings...");

  try {
    const res = await fetch(`${BACKEND}/load`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ video_id: videoId }),
    });

    const data = await res.json();

    if (!res.ok) {
      setStatus(`Error: ${data.detail}`);
      btn.disabled = false;
      btn.innerText = "⬇ Load this video";
      return;
    }

    const source = data.source === "ram"  ? "⚡ RAM"
                 : data.source === "disk" ? "💾 Disk cache"
                 : "✅ Fresh";

    setStatus(`${source} — ${data.chunks} chunks ready`);
    addMessage(`Ready! Loaded ${data.chunks} chunks. Ask me anything!`, "bot");

    document.getElementById("yt-chat-input").disabled = false;
    document.getElementById("yt-chat-send-btn").disabled = false;
    btn.innerText = "✓ Loaded";

  } catch (err) {
    setStatus("❌ Cannot reach backend. Is it running on port 8000?");
    btn.disabled = false;
    btn.innerText = "⬇ Load this video";
  }
}

// ── Send message ──────────────────────────────────────────────────────────────
async function sendMessage() {
  const input = document.getElementById("yt-chat-input");
  const question = input.value.trim();
  if (!question) return;

  const videoId = getVideoId();
  input.value = "";
  input.disabled = true;
  document.getElementById("yt-chat-send-btn").disabled = true;

  addMessage(question, "user");
  addMessage("⏳ Thinking...", "bot");

  try {
    const res = await fetch(`${BACKEND}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ video_id: videoId, question }),
    });

    const data = await res.json();
    const messages = document.getElementById("yt-chat-messages");
    messages.removeChild(messages.lastChild); // remove Thinking...

    addMessage(res.ok ? data.answer : `Error: ${data.detail}`, "bot");

  } catch (err) {
    const messages = document.getElementById("yt-chat-messages");
    messages.removeChild(messages.lastChild);
    addMessage("❌ Cannot reach backend.", "bot");
  }

  input.disabled = false;
  document.getElementById("yt-chat-send-btn").disabled = false;
  input.focus();
}

// ── Inject on page load ───────────────────────────────────────────────────────
function tryInject() {
  if (window.location.href.includes("youtube.com/watch")) {
    createSidebar();
  }
}

// Run immediately
tryInject();

// Also run after 2 seconds in case YouTube loads slowly
setTimeout(tryInject, 2000);

// Watch for YouTube navigation (it's a single page app)
let lastUrl = location.href;
setInterval(() => {
  if (location.href !== lastUrl) {
    lastUrl = location.href;
    const old = document.getElementById("yt-chat-sidebar");
    if (old) old.remove();
    setTimeout(tryInject, 1500);
  }
}, 1000);