const startSelect = document.getElementById("startSelect");
const statusPill = document.getElementById("statusPill");
const errorBox = document.getElementById("errorBox");
const actionNote = document.getElementById("actionNote");
const lastUpdatedEl = document.getElementById("lastUpdated");
const lastTitlesEl = document.getElementById("lastTitles");
const restoreBtn = document.getElementById("restoreBtn");

function flashNote(msg) {
  actionNote.textContent = msg;
  setTimeout(() => {
    if (actionNote.textContent === msg) actionNote.textContent = "";
  }, 2500);
}

async function refresh() {
  const state = await chrome.runtime.sendMessage({ type: "get_state" });
  if (!state) return;

  if (state.connected && state.httpRunning) {
    statusPill.textContent = `Connected :${state.bridgePort}`;
    statusPill.className = "pill ok";
  } else if (state.connected) {
    statusPill.textContent = "Connecting…";
    statusPill.className = "pill err";
    setTimeout(refresh, 400);
  } else {
    statusPill.textContent = "Disconnected";
    statusPill.className = "pill err";
  }

  if (state.lastError) {
    errorBox.style.display = "block";
    errorBox.textContent = state.lastError;
  } else {
    errorBox.style.display = "none";
  }

  startSelect.innerHTML = "";
  const list = state.barBookmarks || [];
  list.slice(0, 12).forEach((bm) => {
    const opt = document.createElement("option");
    opt.value = String(bm.index);
    const shortUrl = bm.url.replace(/^https?:\/\//, "").slice(0, 24);
    opt.textContent = `#${bm.index + 1}: ${bm.title} (${shortUrl})`;
    startSelect.appendChild(opt);
  });
  startSelect.value = String(state.startIndex || 0);

  restoreBtn.textContent =
    state.modifiedCount > 0 ? `Restore Names (${state.modifiedCount})` : "Restore Names";

  if (state.lastUpdatedAt) {
    const t = new Date(state.lastUpdatedAt).toLocaleTimeString();
    lastUpdatedEl.textContent = `Last update: ${t}`;
    const nonEmpty = (state.lastTitles || [])
      .map((line, i) => (line ? `${i + 1}: ${line}` : null))
      .filter(Boolean);
    lastTitlesEl.textContent = nonEmpty.join("\n");
  } else {
    lastUpdatedEl.textContent = "No updates yet.";
    lastTitlesEl.textContent = "";
  }
}

startSelect.addEventListener("change", async () => {
  await chrome.runtime.sendMessage({
    type: "set_start_index",
    startIndex: Number(startSelect.value),
  });
  flashNote(`Starting from bookmark #${Number(startSelect.value) + 1}`);
  await refresh();
});

document.getElementById("runClipboardBtn").addEventListener("click", async () => {
  await chrome.runtime.sendMessage({ type: "run_clipboard_now" });
  flashNote("Running Claude on clipboard…");
  setTimeout(refresh, 500);
});

restoreBtn.addEventListener("click", async () => {
  const res = await chrome.runtime.sendMessage({ type: "restore_originals" });
  flashNote(`Restored ${res.restored || 0} bookmark name(s).`);
  await refresh();
});

document.getElementById("testBtn").addEventListener("click", async () => {
  await chrome.runtime.sendMessage({ type: "test_update" });
  flashNote("Updated leftmost bookmarks.");
  await refresh();
});

document.getElementById("cleanupBtn").addEventListener("click", async () => {
  const res = await chrome.runtime.sendMessage({ type: "cleanup_auto_slots" });
  flashNote(`Removed ${res.removed || 0} old auto-slot bookmark(s).`);
  await refresh();
});

document.getElementById("reconnectBtn").addEventListener("click", async () => {
  await chrome.runtime.sendMessage({ type: "reconnect" });
  flashNote("Reconnecting bridge…");
  setTimeout(refresh, 400);
});

refresh();
