const HOST_NAME = "com.akibhabad.bookmark_claude";
const SLOT_COUNT = 10;

let port = null;
let connected = false;
let httpRunning = false;
let bridgePort = 47821;
let lastError = null;
let lastTitles = [];
let lastUpdatedAt = null;
let reconnectTimer = null;
let heartbeatTimer = null;

function saveDebugState(lastEvent = "") {
  chrome.storage.local.set({
    debugState: {
      connected,
      httpRunning,
      bridgePort,
      lastError,
      lastEvent,
      updatedAt: new Date().toISOString(),
    },
  });
}

function isAutoSlotUrl(url) {
  return typeof url === "string" && url.startsWith("https://www.google.com/#bc-slot-");
}

async function getBookmarksBarId() {
  const tree = await chrome.bookmarks.getTree();
  const root = tree && tree[0];
  if (!root || !root.children || !root.children.length) return "1";
  const bar =
    root.children.find((n) => n.folderType === "bookmarks-bar") ||
    root.children.find((n) => (n.title || "").toLowerCase().includes("bookmarks bar")) ||
    root.children[0];
  return bar.id;
}

async function getBarBookmarksLeftToRight() {
  const barId = await getBookmarksBarId();
  const children = await chrome.bookmarks.getChildren(barId);
  return (children || []).filter((n) => Boolean(n.url) && !isAutoSlotUrl(n.url));
}

async function getSettings() {
  const data = await chrome.storage.local.get(["startIndex", "originalTitles"]);
  return {
    startIndex: Number.isInteger(data.startIndex) && data.startIndex >= 0 ? data.startIndex : 0,
    originalTitles: data.originalTitles && typeof data.originalTitles === "object" ? { ...data.originalTitles } : {},
  };
}

async function updateBookmarkSlots(titles, partial = false) {
  const { startIndex, originalTitles } = await getSettings();
  const barBookmarks = await getBarBookmarksLeftToRight();
  const updated = [];

  const maxSlots = partial ? titles.length : Math.max(titles.length, SLOT_COUNT);
  for (let i = 0; i < maxSlots; i++) {
    const target = barBookmarks[startIndex + i];
    if (!target) break;

    const incoming = i < titles.length ? String(titles[i] ?? "") : "";

    if (incoming !== "") {
      // Back up original title the first time we rename this bookmark
      if (!(target.id in originalTitles)) {
        originalTitles[target.id] = target.title;
      }
      await chrome.bookmarks.update(target.id, { title: incoming });
      updated.push({ slot: i + 1, id: target.id, title: incoming });
    } else if (!partial && target.id in originalTitles) {
      // Restore unused slot back to its original bookmark name
      const orig = originalTitles[target.id];
      await chrome.bookmarks.update(target.id, { title: orig });
      delete originalTitles[target.id];
      updated.push({ slot: i + 1, id: target.id, title: orig, restored: true });
    }
  }

  await chrome.storage.local.set({ originalTitles });

  if (!partial) {
    lastTitles = titles;
    lastUpdatedAt = new Date().toISOString();
    await chrome.storage.local.set({ lastTitles, lastUpdatedAt });
  }
  return updated;
}

async function restoreAllOriginals() {
  const { originalTitles } = await getSettings();
  let count = 0;
  for (const [id, origTitle] of Object.entries(originalTitles)) {
    try {
      await chrome.bookmarks.update(id, { title: origTitle });
      count++;
    } catch {
      // Bookmark may have been deleted manually
    }
  }
  await chrome.storage.local.set({ originalTitles: {} });
  return count;
}

async function removeAutoSlotBookmarks() {
  const tree = await chrome.bookmarks.getTree();
  const toDelete = [];
  function walk(nodes) {
    for (const n of nodes || []) {
      if (isAutoSlotUrl(n.url)) toDelete.push(n.id);
      if (n.children) walk(n.children);
    }
  }
  walk(tree);
  for (const id of toDelete) {
    try {
      await chrome.bookmarks.remove(id);
    } catch {}
  }
  return toDelete.length;
}

function scheduleReconnect() {
  if (reconnectTimer) return;
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connectNative();
  }, 2000);
  chrome.alarms.create("bc-reconnect", { delayInMinutes: 0.5 });
}

function startHeartbeat() {
  if (heartbeatTimer) clearInterval(heartbeatTimer);
  heartbeatTimer = setInterval(() => {
    if (port && connected) {
      try {
        port.postMessage({ type: "ping" });
      } catch (e) {
        lastError = String(e);
        connected = false;
        port = null;
        saveDebugState("heartbeat_error");
        scheduleReconnect();
      }
    } else {
      connectNative();
    }
  }, 20000);
}

function connectNative(force = false) {
  if (port && !force) return;
  if (port && force) {
    try {
      port.disconnect();
    } catch {}
    port = null;
  }

  try {
    port = chrome.runtime.connectNative(HOST_NAME);
  } catch (e) {
    connected = false;
    httpRunning = false;
    lastError = String(e);
    saveDebugState("connect_throw");
    scheduleReconnect();
    return;
  }

  connected = true;
  lastError = null;
  saveDebugState("connect_called");
  startHeartbeat();

  port.onMessage.addListener(async (msg) => {
    if (!msg || typeof msg !== "object") return;
    if (msg.type === "ready" || msg.type === "pong") {
      connected = true;
      httpRunning = Boolean(msg.httpRunning);
      if (msg.port) bridgePort = msg.port;
      lastError = httpRunning ? null : `HTTP bridge failed to bind port ${bridgePort}`;
      saveDebugState(msg.type);
      return;
    }

    if (msg.type === "update_bookmarks") {
      try {
        const updated = await updateBookmarkSlots(msg.titles || [], Boolean(msg.partial));
        port.postMessage({
          type: "ack",
          reqId: msg.reqId,
          ok: true,
          updated,
        });
      } catch (e) {
        lastError = String(e);
        saveDebugState("update_error");
        port.postMessage({
          type: "ack",
          reqId: msg.reqId,
          ok: false,
          error: String(e),
        });
      }
    }
  });

  port.onDisconnect.addListener(() => {
    const err = chrome.runtime.lastError ? chrome.runtime.lastError.message : "Disconnected";
    connected = false;
    httpRunning = false;
    lastError = err;
    port = null;
    saveDebugState("disconnect");
    scheduleReconnect();
  });

  try {
    port.postMessage({ type: "ping" });
  } catch (e) {
    lastError = String(e);
    saveDebugState("ping_throw");
  }
}

async function getActiveTabSelection() {
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id) return "";
    const results = await chrome.scripting.executeScript({
      target: { tabId: tab.id, allFrames: true },
      func: () => (window.getSelection ? window.getSelection().toString().trim() : ""),
    });
    const parts = (results || [])
      .map((r) => (typeof r.result === "string" ? r.result.trim() : ""))
      .filter(Boolean);
    return parts.join("\n").trim();
  } catch {
    return "";
  }
}

async function triggerAsk({ text = "", useClipboard = false } = {}) {
  if (!port || !connected) {
    connectNative(true);
    await new Promise((r) => setTimeout(r, 350));
  }
  if (!port) return false;
  try {
    port.postMessage({
      type: "run_ask",
      text,
      useClipboard: useClipboard || !text,
    });
    saveDebugState("run_ask_sent");
    return true;
  } catch (e) {
    lastError = String(e);
    saveDebugState("run_ask_throw");
    return false;
  }
}

chrome.commands.onCommand.addListener(async (command) => {
  if (command !== "ask-bookmark") return;
  saveDebugState("command_received");
  const selected = await getActiveTabSelection();
  if (selected) {
    await triggerAsk({ text: selected, useClipboard: false });
  } else {
    await triggerAsk({ text: "", useClipboard: true });
  }
});

chrome.runtime.onInstalled.addListener(() => {
  connectNative();
});

chrome.runtime.onStartup.addListener(() => {
  connectNative();
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "bc-reconnect" && !connected) {
    connectNative();
  }
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  (async () => {
    if (!connected) connectNative();

    if (msg.type === "get_state") {
      const { startIndex, originalTitles } = await getSettings();
      const stored = await chrome.storage.local.get(["lastTitles", "lastUpdatedAt"]);
      const barBookmarks = await getBarBookmarksLeftToRight();
      sendResponse({
        connected,
        httpRunning,
        bridgePort,
        lastError,
        startIndex,
        modifiedCount: Object.keys(originalTitles).length,
        barBookmarks: barBookmarks.map((b, idx) => ({
          index: idx,
          id: b.id,
          title: b.title || "(icon only)",
          url: b.url,
        })),
        lastTitles: lastTitles.length ? lastTitles : stored.lastTitles || [],
        lastUpdatedAt: lastUpdatedAt || stored.lastUpdatedAt || null,
      });
      return;
    }

    if (msg.type === "set_start_index") {
      await restoreAllOriginals();
      const idx = Math.max(0, Number(msg.startIndex) || 0);
      await chrome.storage.local.set({ startIndex: idx });
      sendResponse({ ok: true, startIndex: idx });
      return;
    }

    if (msg.type === "restore_originals") {
      const count = await restoreAllOriginals();
      sendResponse({ ok: true, restored: count });
      return;
    }

    if (msg.type === "cleanup_auto_slots") {
      const removed = await removeAutoSlotBookmarks();
      sendResponse({ ok: true, removed });
      return;
    }

    if (msg.type === "test_update") {
      const updated = await updateBookmarkSlots(
        ["3231_241324_31", "mitochondria", "NaCl"],
        false
      );
      sendResponse({ ok: true, updated });
      return;
    }

    if (msg.type === "run_clipboard_now") {
      const ok = await triggerAsk({ text: "", useClipboard: true });
      sendResponse({ ok });
      return;
    }

    if (msg.type === "reconnect") {
      connectNative(true);
      setTimeout(() => {
        sendResponse({ connected, httpRunning, lastError });
      }, 400);
      return;
    }

    sendResponse({ ok: false, error: "unknown message" });
  })();
  return true;
});

connectNative();
