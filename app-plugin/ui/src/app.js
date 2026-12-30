import {
  App,
  applyDocumentTheme,
  applyHostFonts,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";
import {
  DEFAULT_FALLBACK_MODELS,
  DEFAULT_LEFT_PANE_WIDTH,
  MAX_LEFT_PANE_WIDTH,
  MIN_LEFT_PANE_WIDTH,
  areAllRootsCollapsed,
  buildSessionTree,
  buildTranscriptOutline,
  canPinSessionRef,
  checkRelayTargetMatch,
  clampPaneWidth,
  cleanLiveReport,
  countActiveHostSessions,
  createActionQueue,
  extractExternalConvId,
  filterByHost,
  filterNativeConversations,
  filterTreeByQueryAndActivity,
  formatLocalTime,
  formatMessageRole,
  formatProjectShortcutLabel,
  formatRelayMessage,
  formatSessionActivity,
  formatSessionRefContext,
  formatSessionState,
  formatShortPath,
  getArchiveTargets,
  getCollapsibleRootKeys,
  getMoveTargetRoots,
  getSurfaceCapabilities,
  groupModels,
  groupNotificationsByParent,
  groupTreeByHost,
  isExternalRoot,
  isPlaceholderExternalTitle,
  needsArchiveConfirm,
  parseInlineTokens,
  parseMarkdownBlocks,
  parseSessionLinks,
  sessionKey,
  sortSessionTreeRoots,
  unwrapQuotedMessage,
} from "./helpers.js";

const COLLAPSED_ROOTS_STORAGE_KEY = "agy.nestedSessions.collapsedRoots";
const PANE_LAYOUT_STORAGE_KEY = "agy.nestedSessions.paneLayout";

function loadPaneLayout() {
  try {
    const v = window.localStorage.getItem(PANE_LAYOUT_STORAGE_KEY);
    if (v === "left-only" || v === "right-only" || v === "both") return v;
  } catch {
    // Ignore storage read errors
  }
  return "left-only";
}

function savePaneLayout(layout) {
  try {
    window.localStorage.setItem(PANE_LAYOUT_STORAGE_KEY, layout);
  } catch {
    // Ignore storage write errors
  }
}

function loadCollapsedRootKeys() {
  try {
    const raw = window.localStorage.getItem(COLLAPSED_ROOTS_STORAGE_KEY);
    if (!raw) return new Set();
    const arr = JSON.parse(raw);
    return Array.isArray(arr) ? new Set(arr.filter((x) => typeof x === "string" && x)) : new Set();
  } catch {
    return new Set();
  }
}

function saveCollapsedRootKeys() {
  try {
    window.localStorage.setItem(
      COLLAPSED_ROOTS_STORAGE_KEY,
      JSON.stringify(Array.from(state.collapsedRootKeys))
    );
  } catch {
    // Ignore storage write errors
  }
}

const app = new App({ name: "Nested Sessions", version: "0.1.0" }, {});
const actionQueue = createActionQueue();

const state = {
  online: false,
  host: null,
  sessions: [],
  hosts: [],
  activeHostFilter: "all",
  selectedHostId: "local",
  pendingPermissions: [],
  pendingNotifications: [],
  selectedSessionId: null,
  transcript: [],
  showArchived: false,
  sessionSearchQuery: "",
  activeOnlyFilter: false,
  paneLayout: loadPaneLayout(), // "both" | "left-only" | "right-only"
  rightMode: "detail", // "detail" | "create" | "existing"
  existingTab: "native", // "native" | "acp"
  projects: [],
  models: DEFAULT_FALLBACK_MODELS,
  recentCwds: [],
  selectedCwd: "",
  selectedProjectId: "",
  selectedModel: "",
  nativeQuery: "",
  nativeConversations: [],
  nativeLoaded: false,
  nativeLoading: false,
  nativeTitleLookupTried: false,
  acpSessions: [],
  acpLoaded: false,
  acpLoading: false,
  dirPickerOpen: false,
  dirListing: { path: "", parent: null, is_git: false, entries: [] },
  restartConfirmOpen: false,
  restartBusy: false,
  restartBlockedCount: 0,
  worktreeStatusText: null,
  activeConversationId: "",
  confirmRelayParentId: null,
  confirmArchiveKey: null,
  draggingSession: null,
  collapsedRootKeys: loadCollapsedRootKeys(),
  pinnedRefSessionId: null,
  lastTranscriptKey: "",
  activeOutlineAnchor: "",
  outlineItems: [],
  error: null,
  caps: {
    canMessage: false,
    canUpdateContext: false,
    canCallServerTool: true,
  },
};

let pollInFlight = false;
let pollTimer = null;

function resolveDisplayTitle(session) {
  if (!session) return "";
  if (isPlaceholderExternalTitle(session.title, session)) {
    const cid = extractExternalConvId(session);
    if (cid) {
      const matched = (state.nativeConversations || []).find((c) => c && c.id === cid);
      if (matched && matched.title) return matched.title;
    }
  }
  return session.title || "";
}

function getSelectedSession() {
  if (!state.selectedSessionId) return null;
  const targetHost = state.selectedHostId || "local";
  return (
    state.sessions.find(
      (s) => s.id === state.selectedSessionId && (s.host_id || "local") === targetHost
    ) ||
    state.sessions.find((s) => s.id === state.selectedSessionId) ||
    null
  );
}

function isHostOnline(hostId) {
  const hid = hostId || "local";
  if (Array.isArray(state.hosts) && state.hosts.length > 0) {
    const matched = state.hosts.find((h) => h && h.id === hid);
    if (matched) return Boolean(matched.online);
  }
  return hid === "local" ? Boolean(state.online) : false;
}

function applySnapshot(data) {
  if (!data || typeof data !== "object") return;
  if (typeof data.online === "boolean") state.online = data.online;
  if ("host" in data) state.host = data.host || null;
  if (Array.isArray(data.hosts)) state.hosts = data.hosts;
  if (Array.isArray(data.sessions)) state.sessions = data.sessions;
  if (Array.isArray(data.pending_permissions)) state.pendingPermissions = data.pending_permissions;
  if (Array.isArray(data.pending_notifications)) state.pendingNotifications = data.pending_notifications;
  if (typeof data.active_conversation_id === "string" && data.active_conversation_id) {
    state.activeConversationId = data.active_conversation_id;
  }
  if (data.error) state.error = data.error;

  const focusHost = data.focus_host_id || state.selectedHostId || "local";
  const focusMatched = data.focus_session_id
    ? state.sessions.find(
        (s) => s.id === data.focus_session_id && (s.host_id || "local") === focusHost
      ) || state.sessions.find((s) => s.id === data.focus_session_id)
    : null;
  if (focusMatched) {
    state.selectedSessionId = focusMatched.id;
    state.selectedHostId = focusMatched.host_id || "local";
  } else if (!getSelectedSession()) {
    const tree = sortSessionTreeRoots(
      buildSessionTree(filterByHost(state.sessions, state.activeHostFilter), state.showArchived),
      state.activeConversationId
    );
    const first =
      tree[0] ||
      sortSessionTreeRoots(
        buildSessionTree(state.sessions, state.showArchived),
        state.activeConversationId
      )[0] ||
      null;
    state.selectedSessionId = first ? first.id : null;
    state.selectedHostId = first ? first.host_id || "local" : "local";
  }

  if (
    state.caps.canCallServerTool &&
    !state.nativeLoaded &&
    !state.nativeTitleLookupTried &&
    state.sessions.some((s) => isPlaceholderExternalTitle(s.title, s))
  ) {
    state.nativeTitleLookupTried = true;
    void callAppTool("app_list_native_sources", { limit: 50 })
      .then((res) => {
        if (res && Array.isArray(res.native_conversations)) {
          state.nativeConversations = res.native_conversations;
          state.nativeLoaded = true;
          render();
        }
      })
      .catch(() => {
        // Best-effort title lookup only.
      });
  }
}

async function callAppTool(name, args = {}) {
  const res = await app.callServerTool({ name, arguments: args });
  if (res && res.isError) {
    const txt = res.content && res.content[0] ? res.content[0].text : "Tool error";
    throw new Error(txt);
  }
  return res ? res.structuredContent || null : null;
}

async function refreshAll() {
  if (pollInFlight || !state.caps.canCallServerTool) return;
  pollInFlight = true;
  try {
    const snap = await callAppTool("app_get_snapshot", {});
    if (snap) applySnapshot(snap);
    const selected = getSelectedSession();
    const selHost = (selected && selected.host_id) || state.selectedHostId || "local";
    if (selected && isHostOnline(selHost) && state.rightMode === "detail") {
      const tx = await callAppTool("app_get_transcript", {
        session_id: selected.id,
        host_id: selHost,
        limit: 80,
      });
      state.transcript = tx && Array.isArray(tx.events) ? tx.events : [];
    } else if (!selected || !isHostOnline(selHost)) {
      state.transcript = [];
    }
  } catch (err) {
    state.error = err && err.message ? err.message : String(err);
  } finally {
    pollInFlight = false;
    render();
  }
}

function enqueueAction(fn) {
  state.error = null;
  return actionQueue
    .enqueue(async () => {
      render();
      try {
        await fn();
      } catch (err) {
        state.error = err && err.message ? err.message : String(err);
      }
      await refreshAll();
    })
    .finally(() => render());
}

function scheduleNextPoll() {
  if (pollTimer) clearTimeout(pollTimer);
  const delay = state.online ? 2500 : 5000;
  pollTimer = setTimeout(async () => {
    if (typeof document === "undefined" || document.visibilityState === "visible") {
      await refreshAll();
    }
    scheduleNextPoll();
  }, delay);
}

function selectSession(sessionId, hostId = null) {
  const matched =
    hostId
      ? state.sessions.find((s) => s.id === sessionId && (s.host_id || "local") === hostId)
      : state.sessions.find((s) => s.id === sessionId && (s.host_id || "local") === state.selectedHostId) ||
        state.sessions.find((s) => s.id === sessionId);
  state.selectedSessionId = sessionId;
  state.selectedHostId = hostId || (matched && matched.host_id) || "local";
  state.rightMode = "detail";
  state.dirPickerOpen = false;
  state.confirmArchiveKey = null;
  state.worktreeStatusText = null;
  state.lastTranscriptKey = "";
  state.activeOutlineAnchor = "";
  void refreshAll();
}

function togglePinSessionRef(session) {
  if (!session || !state.caps.canUpdateContext) return;
  void enqueueAction(async () => {
    if (state.pinnedRefSessionId === session.id) {
      await app.updateModelContext({ content: [] });
      state.pinnedRefSessionId = null;
    } else {
      const payload = formatSessionRefContext(session, resolveDisplayTitle(session));
      await app.updateModelContext(payload);
      state.pinnedRefSessionId = session.id;
    }
    render();
  });
}

function appendInlineNodes(container, text, tokens = null) {
  const list = Array.isArray(tokens) ? tokens : parseInlineTokens(text);
  for (const tok of list) {
    if (tok.type === "text") {
      container.appendChild(document.createTextNode(tok.text));
    } else if (tok.type === "bold") {
      const strong = document.createElement("strong");
      const children = Array.isArray(tok.children) ? tok.children : parseInlineTokens(tok.text, false);
      appendInlineNodes(strong, tok.text, children);
      container.appendChild(strong);
    } else if (tok.type === "code") {
      const code = document.createElement("code");
      code.className = "md-inline-code";
      code.textContent = tok.text;
      container.appendChild(code);
    } else if (tok.type === "session_link") {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "session-link";
      btn.textContent = tok.label;
      btn.dataset.sessionId = tok.sessionId;
      btn.addEventListener("click", () => selectSession(tok.sessionId));
      container.appendChild(btn);
    } else if (tok.type === "file_link") {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "file-link";
      btn.textContent = tok.label;
      btn.title = `${tok.url}（点击打开或复制路径）`;
      btn.addEventListener("click", async () => {
        const fsPath = tok.url.replace(/^file:\/\//, "").split("#")[0];
        try {
          const res = await app.openLink({ url: tok.url });
          if (res && res.isError) {
            await copyText(fsPath);
          }
        } catch {
          await copyText(fsPath);
        }
      });
      container.appendChild(btn);
    }
  }
}

function renderMarkdownInto(container, text) {
  container.classList.add("md-body");
  for (const blk of parseMarkdownBlocks(text)) {
    if (blk.type === "code") {
      const wrap = document.createElement("div");
      wrap.className = "md-code-wrap";
      const head = document.createElement("div");
      head.className = "md-code-head";
      const lang = document.createElement("span");
      lang.textContent = blk.lang || "code";
      const cpBtn = document.createElement("button");
      cpBtn.type = "button";
      cpBtn.className = "ghost";
      cpBtn.textContent = "复制";
      cpBtn.addEventListener("click", () => void copyText(blk.text));
      head.append(lang, cpBtn);
      const pre = document.createElement("pre");
      pre.className = "md-code scroller";
      pre.textContent = blk.text;
      wrap.append(head, pre);
      container.appendChild(wrap);
    } else if (blk.type === "heading") {
      const h = document.createElement(`h${Math.min(6, Math.max(1, blk.level))}`);
      h.className = `md-h md-h-${blk.level}`;
      appendInlineNodes(h, blk.text);
      container.appendChild(h);
    } else if (blk.type === "list") {
      const list = document.createElement(blk.ordered ? "ol" : "ul");
      list.className = "md-list";
      for (const item of blk.items) {
        const li = document.createElement("li");
        appendInlineNodes(li, item);
        list.appendChild(li);
      }
      container.appendChild(list);
    } else {
      const p = document.createElement("p");
      p.className = "md-p";
      appendInlineNodes(p, blk.text);
      container.appendChild(p);
    }
  }
}

function appendLinkedText(container, text) {
  for (const tok of parseSessionLinks(text)) {
    if (tok.type === "text") {
      container.appendChild(document.createTextNode(tok.text));
    } else {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "session-link";
      btn.textContent = tok.label;
      btn.dataset.sessionId = tok.sessionId;
      btn.addEventListener("click", () => selectSession(tok.sessionId));
      container.appendChild(btn);
    }
  }
}

async function copyText(text) {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
    }
  } catch {
    // Clipboard may be restricted by iframe sandbox; ignore silently.
  }
}

function createSvgIcon(kind) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.4");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");

  if (kind === "folder") {
    svg.setAttribute("class", "ico");
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", "M1.8 4.5a1 1 0 0 1 1-1h3l1.3 1.4h6.1a1 1 0 0 1 1 1v6.2a1 1 0 0 1-1 1H2.8a1 1 0 0 1-1-1V4.5z");
    svg.appendChild(path);
  } else if (kind === "git-branch") {
    svg.setAttribute("class", "ico-sm");
    for (const [cx, cy] of [
      ["4.5", "3.5"],
      ["11.5", "5.5"],
      ["4.5", "12.5"],
    ]) {
      const c = document.createElementNS(ns, "circle");
      c.setAttribute("cx", cx);
      c.setAttribute("cy", cy);
      c.setAttribute("r", "1.5");
      svg.appendChild(c);
    }
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", "M4.5 5v6M11.5 7c0 2.2-2.2 3-7 3");
    svg.appendChild(path);
  } else if (kind === "chat") {
    svg.setAttribute("class", "ico-sm row-icon");
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", "M2.5 3.8A1.3 1.3 0 0 1 3.8 2.5h8.4a1.3 1.3 0 0 1 1.3 1.3v6a1.3 1.3 0 0 1-1.3 1.3H6.4L3.2 13.5v-2.4H3.8a1.3 1.3 0 0 1-1.3-1.3z");
    svg.appendChild(path);
  } else if (kind === "layers") {
    svg.setAttribute("class", "ico-sm row-icon");
    const p1 = document.createElementNS(ns, "path");
    p1.setAttribute("d", "M8 2.2L13.5 5.2 8 8.2 2.5 5.2 8 2.2z");
    const p2 = document.createElementNS(ns, "path");
    p2.setAttribute("d", "M2.5 8L8 11l5.5-3M2.5 10.8L8 13.8l5.5-3");
    svg.append(p1, p2);
  } else if (kind === "chevron-right") {
    svg.setAttribute("class", "ico-sm ico-chevron");
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", "M6 3.5L10.5 8 6 12.5");
    svg.appendChild(path);
  } else if (kind === "archive") {
    svg.setAttribute("class", "ico-sm");
    const p1 = document.createElementNS(ns, "path");
    p1.setAttribute("d", "M2.2 3.2h11.6v2.6H2.2zM3.2 5.8v6.5a1 1 0 0 0 1 1h7.6a1 1 0 0 0 1-1V5.8");
    const p2 = document.createElementNS(ns, "path");
    p2.setAttribute("d", "M6.2 8.5h3.6");
    svg.append(p1, p2);
  } else if (kind === "restore") {
    svg.setAttribute("class", "ico-sm");
    const p1 = document.createElementNS(ns, "path");
    p1.setAttribute("d", "M3.2 6.5A5 5 0 1 1 4.4 11.4");
    const p2 = document.createElementNS(ns, "path");
    p2.setAttribute("d", "M2.5 3.8v3h3");
    svg.append(p1, p2);
  } else if (kind === "collapse-all") {
    svg.setAttribute("class", "ico-sm");
    const p1 = document.createElementNS(ns, "path");
    p1.setAttribute("d", "M2.5 8h11M5.5 3.2L8 5.7l2.5-2.5M5.5 12.8L8 10.3l2.5 2.5");
    svg.appendChild(p1);
  } else if (kind === "expand-all") {
    svg.setAttribute("class", "ico-sm");
    const p1 = document.createElementNS(ns, "path");
    p1.setAttribute("d", "M2.5 8h11M5.5 5.2L8 2.7l2.5 2.5M5.5 10.8L8 13.3l2.5-2.5");
    svg.appendChild(p1);
  }
  return svg;
}

function populateModelSelect(selectEl) {
  selectEl.textContent = "";
  const defOpt = document.createElement("option");
  defOpt.value = "";
  defOpt.textContent = "跟随默认模型";
  selectEl.appendChild(defOpt);

  for (const grp of groupModels(state.models)) {
    const og = document.createElement("optgroup");
    og.label = grp.group;
    for (const m of grp.items) {
      const opt = document.createElement("option");
      opt.value = m.id;
      opt.textContent = m.name || m.id;
      og.appendChild(opt);
    }
    selectEl.appendChild(og);
  }
  selectEl.value = state.selectedModel || "";
}

async function loadProjectsAndPrefs() {
  try {
    const res = await callAppTool("app_list_projects", {});
    if (!res) return;
    if (Array.isArray(res.projects)) state.projects = res.projects;
    if (Array.isArray(res.models) && res.models.length > 0) state.models = res.models;
    const prefs = res.prefs || {};
    if (Array.isArray(prefs.recent_cwds)) state.recentCwds = prefs.recent_cwds;
    if (!state.selectedCwd) state.selectedCwd = res.default_cwd || prefs.last_cwd || "";
    if (!state.selectedProjectId && prefs.last_project_id) state.selectedProjectId = prefs.last_project_id;
    if (!state.selectedModel && prefs.last_model) state.selectedModel = prefs.last_model;
    render();
  } catch (err) {
    state.error = err && err.message ? err.message : String(err);
    render();
  }
}

async function browseTo(targetPath) {
  const res = await callAppTool("app_browse_directory", { path: targetPath || state.selectedCwd || undefined });
  if (res) {
    state.dirListing = {
      path: res.path || "",
      parent: res.parent || null,
      is_git: Boolean(res.is_git),
      entries: Array.isArray(res.entries) ? res.entries : [],
    };
    if (Array.isArray(res.projects)) state.projects = res.projects;
    if (Array.isArray(res.recent_cwds)) state.recentCwds = res.recent_cwds;
  }
}

async function applySelectedCwd(cwd) {
  if (!cwd) return;
  state.selectedCwd = cwd;
  state.dirPickerOpen = false;
  await callAppTool("app_save_prefs", { last_cwd: cwd });
}

async function loadNativeSources() {
  state.nativeLoading = true;
  render();
  try {
    const res = await callAppTool("app_list_native_sources", {
      project_id: state.selectedProjectId || undefined,
      query: state.nativeQuery || undefined,
      limit: 40,
    });
    state.nativeLoaded = true;
    if (res) {
      if (Array.isArray(res.projects)) state.projects = res.projects;
      state.nativeConversations = Array.isArray(res.native_conversations) ? res.native_conversations : [];
    }
  } finally {
    state.nativeLoading = false;
  }
}

async function loadAcpSources() {
  state.acpLoading = true;
  render();
  try {
    const res = await callAppTool("app_list_acp_sources", {});
    state.acpLoaded = true;
    if (res) {
      state.acpSessions = Array.isArray(res.acp_sessions) ? res.acp_sessions : [];
    }
  } finally {
    state.acpLoading = false;
  }
}

function renderDirPicker() {
  const box = document.getElementById("dir-picker");
  box.hidden = !state.dirPickerOpen;
  if (!state.dirPickerOpen) return;

  const listing = state.dirListing || {};
  const fullCurPath = listing.path || state.selectedCwd || "~";
  const pathEl = document.getElementById("dir-current-path");
  pathEl.textContent = formatShortPath(fullCurPath) || "~";
  pathEl.title = fullCurPath;
  document.getElementById("dir-up-btn").disabled = !listing.parent;

  const shortcutsEl = document.getElementById("dir-shortcuts");
  shortcutsEl.textContent = "";
  const seen = new Set();
  for (const proj of state.projects || []) {
    const folders = proj.folders || [];
    for (const folder of folders) {
      if (seen.has(folder)) continue;
      seen.add(folder);
      const chip = document.createElement("button");
      chip.type = "button";
      const isCur = folder === listing.path || folder === state.selectedCwd;
      chip.className = "chip" + (isCur ? " is-active" : "");
      chip.textContent = formatProjectShortcutLabel(proj.name, folder, folders.length);
      chip.title = folder;
      chip.addEventListener("click", () =>
        enqueueAction(async () => {
          await applySelectedCwd(folder);
        })
      );
      shortcutsEl.appendChild(chip);
    }
  }
  for (const rec of state.recentCwds || []) {
    if (seen.has(rec)) continue;
    seen.add(rec);
    const chip = document.createElement("button");
    chip.type = "button";
    const isCur = rec === listing.path || rec === state.selectedCwd;
    chip.className = "chip" + (isCur ? " is-active" : "");
    chip.textContent = formatShortPath(rec);
    chip.title = rec;
    chip.addEventListener("click", () =>
      enqueueAction(async () => {
        await applySelectedCwd(rec);
      })
    );
    shortcutsEl.appendChild(chip);
  }

  const entriesEl = document.getElementById("dir-entries");
  entriesEl.textContent = "";
  const entries = listing.entries || [];
  if (entries.length === 0) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = "该目录下无子文件夹";
    entriesEl.appendChild(empty);
    return;
  }
  for (const ent of entries) {
    const row = document.createElement("button");
    row.type = "button";
    row.className = "dir-row";
    row.title = ent.path || ent.name;
    const main = document.createElement("span");
    main.className = "dir-row-main";
    main.appendChild(createSvgIcon("folder"));
    const nameSpan = document.createElement("span");
    nameSpan.className = "dir-row-name";
    nameSpan.textContent = ent.name;
    main.appendChild(nameSpan);
    row.appendChild(main);
    if (ent.is_git) {
      const tag = document.createElement("span");
      tag.className = "git-tag";
      tag.appendChild(createSvgIcon("git-branch"));
      tag.appendChild(document.createTextNode("git"));
      row.appendChild(tag);
    }
    row.addEventListener("click", () =>
      enqueueAction(async () => {
        await browseTo(ent.path);
      })
    );
    entriesEl.appendChild(row);
  }
}

function renderPending() {
  const sec = document.getElementById("pending-section");
  const list = document.getElementById("pending-list");
  list.textContent = "";

  const scopedSessions = filterByHost(state.sessions, state.activeHostFilter);
  const proposals = scopedSessions.filter((s) => s.state === "proposed");
  const perms = filterByHost(state.pendingPermissions || [], state.activeHostFilter);
  const notifs = filterByHost(state.pendingNotifications || [], state.activeHostFilter);

  if (proposals.length === 0 && perms.length === 0 && notifs.length === 0) {
    sec.hidden = true;
    return;
  }
  sec.hidden = false;

  const byId = new Map();
  for (const s of state.sessions) {
    const hid = s.host_id || "local";
    byId.set(`${hid}:${s.id}`, s);
    if (!byId.has(s.id) || hid === "local") byId.set(s.id, s);
  }

  if (notifs.length > 0) {
    const groups = groupNotificationsByParent(notifs, byId, resolveDisplayTitle);
    for (const grp of groups) {
      const card = document.createElement("div");
      card.className = "card";
      const head = document.createElement("div");
      head.className = "card-head";
      const targetSpan = document.createElement("span");
      targetSpan.textContent = `待回传 → ${grp.parentTitle}`;
      if (grp.isRemote) {
        const tag = document.createElement("span");
        tag.className = "remote-tag";
        tag.textContent = grp.hostLabel || grp.hostId;
        targetSpan.appendChild(tag);
      }
      const cntBadge = document.createElement("span");
      cntBadge.className = "badge";
      cntBadge.textContent = `${grp.items.length}`;
      head.append(targetSpan, cntBadge);

      const body = document.createElement("div");
      body.className = "card-meta";
      for (let i = 0; i < grp.items.length; i += 1) {
        const n = grp.items[i];
        if (i > 0) body.appendChild(document.createElement("br"));
        appendLinkedText(body, `#${n.child_id}: ${n.report}`);
      }

      const relayText = formatRelayMessage(byId, grp.items);
      const parentId = grp.parentId;
      const hostId = grp.hostId || "local";
      const notifIds = grp.items.map((n) => n.id);
      const match = checkRelayTargetMatch(grp.parentSession, state.activeConversationId);

      card.append(head, body);
      if (match === "mismatch" && !grp.isRemote) {
        const warn = document.createElement("div");
        warn.className = "relay-warn";
        warn.textContent = `当前窗口不是「${grp.parentTitle}」，请先切回目标对话`;
        card.appendChild(warn);
      }

      const actions = document.createElement("div");
      actions.className = "card-actions";
      if (!grp.isRemote && match !== "mismatch" && state.caps.canMessage) {
        const relayBtn = document.createElement("button");
        relayBtn.type = "button";
        relayBtn.className = "primary";
        relayBtn.textContent = `回传 → ${grp.parentTitle}`;
        relayBtn.addEventListener("click", () =>
          enqueueAction(async () => {
            await app.sendMessage({ role: "user", content: [{ type: "text", text: relayText }] });
            await callAppTool("app_ack_notifications", { parent_id: parentId, host_id: hostId, notification_ids: notifIds });
          })
        );
        actions.appendChild(relayBtn);

        if (match === "unknown") {
          const copyBtn = document.createElement("button");
          copyBtn.type = "button";
          copyBtn.className = "ghost";
          copyBtn.textContent = "复制汇报";
          copyBtn.addEventListener("click", () => void copyText(relayText));
          actions.appendChild(copyBtn);
        }
      } else {
        const copyBtn = document.createElement("button");
        copyBtn.type = "button";
        copyBtn.className = "primary";
        copyBtn.textContent = "复制汇报";
        copyBtn.addEventListener("click", () => void copyText(relayText));
        actions.appendChild(copyBtn);

        if (!grp.isRemote && state.caps.canMessage) {
          const isArmed = state.confirmRelayParentId === parentId;
          const sendHereBtn = document.createElement("button");
          sendHereBtn.type = "button";
          sendHereBtn.className = isArmed ? "danger" : "ghost";
          sendHereBtn.textContent = isArmed ? "确认发到当前窗口" : "发到当前窗口";
          sendHereBtn.addEventListener("click", () => {
            if (state.confirmRelayParentId !== parentId) {
              state.confirmRelayParentId = parentId;
              render();
              return;
            }
            state.confirmRelayParentId = null;
            void enqueueAction(async () => {
              await app.sendMessage({ role: "user", content: [{ type: "text", text: relayText }] });
              await callAppTool("app_ack_notifications", { parent_id: parentId, host_id: hostId, notification_ids: notifIds });
            });
          });
          actions.appendChild(sendHereBtn);
        }
      }
      if (!grp.isRemote && state.caps.canUpdateContext) {
        const ctxBtn = document.createElement("button");
        ctxBtn.type = "button";
        ctxBtn.className = "ghost";
        ctxBtn.textContent = "附为下轮上下文";
        ctxBtn.addEventListener("click", () =>
          enqueueAction(async () => {
            await app.updateModelContext({ content: [{ type: "text", text: relayText }] });
            state.pinnedRefSessionId = null;
          })
        );
        actions.appendChild(ctxBtn);
      }
      if (grp.isRemote || match !== "match") {
        const ackBtn = document.createElement("button");
        ackBtn.type = "button";
        ackBtn.className = "ghost";
        ackBtn.textContent = "已读";
        ackBtn.addEventListener("click", () =>
          enqueueAction(() =>
            callAppTool("app_ack_notifications", { parent_id: parentId, host_id: hostId, notification_ids: notifIds })
          )
        );
        actions.appendChild(ackBtn);
      }
      card.appendChild(actions);
      list.appendChild(card);
    }
  }

  for (const p of perms) {
    const card = document.createElement("div");
    card.className = "card";
    const head = document.createElement("div");
    head.className = "card-head";
    const hTxt = document.createElement("span");
    hTxt.textContent = `工具授权 · ${p.session_id}`;
    head.appendChild(hTxt);
    if (p.is_remote) {
      const rTag = document.createElement("span");
      rTag.className = "remote-tag";
      rTag.textContent = p.host_label || p.host_id;
      head.appendChild(rTag);
    }
    const meta = document.createElement("div");
    meta.className = "card-meta";
    meta.textContent = p.title || p.kind || p.id;
    const actions = document.createElement("div");
    actions.className = "card-actions";
    const hostId = p.host_id || "local";

    const allowBtn = document.createElement("button");
    allowBtn.type = "button";
    allowBtn.className = "primary";
    allowBtn.textContent = "批准";
    allowBtn.addEventListener("click", () =>
      enqueueAction(() => callAppTool("app_resolve_permission", { request_id: p.id, host_id: hostId, decision: "allow" }))
    );

    const rejectBtn = document.createElement("button");
    rejectBtn.type = "button";
    rejectBtn.className = "danger";
    rejectBtn.textContent = "拒绝";
    rejectBtn.addEventListener("click", () =>
      enqueueAction(() => callAppTool("app_resolve_permission", { request_id: p.id, host_id: hostId, decision: "reject" }))
    );

    actions.append(allowBtn, rejectBtn);
    card.append(head, meta, actions);
    list.appendChild(card);
  }

  for (const prop of proposals) {
    const card = document.createElement("div");
    card.className = "card";
    const head = document.createElement("div");
    head.className = "card-head";
    const titleSpan = document.createElement("span");
    titleSpan.textContent = prop.title;
    if (prop.is_remote) {
      const rTag = document.createElement("span");
      rTag.className = "remote-tag";
      rTag.textContent = prop.host_label || prop.host_id;
      titleSpan.appendChild(rTag);
    }
    const badge = document.createElement("span");
    badge.className = "badge badge-proposed";
    badge.textContent = prop.initiation;
    head.append(titleSpan, badge);

    const meta = document.createElement("div");
    meta.className = "card-meta";
    meta.textContent = (prop.pending_prompt || prop.id).slice(0, 140);

    const hostId = prop.host_id || "local";
    const actions = document.createElement("div");
    actions.className = "card-actions";
    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "outline-accent";
    openBtn.textContent = prop.initiation === "offer" ? "新会话" : "打开";
    openBtn.addEventListener("click", () =>
      enqueueAction(async () => {
        const snap = await callAppTool("app_resolve_proposal", { proposal_id: prop.id, host_id: hostId, choice: "new" });
        if (snap) applySnapshot(snap);
        state.rightMode = "detail";
      })
    );
    actions.appendChild(openBtn);

    if (prop.initiation === "offer") {
      const hereBtn = document.createElement("button");
      hereBtn.type = "button";
      hereBtn.className = "ghost";
      hereBtn.textContent = "在这里做";
      hereBtn.addEventListener("click", () =>
        enqueueAction(() => callAppTool("app_resolve_proposal", { proposal_id: prop.id, host_id: hostId, choice: "here" }))
      );
      actions.appendChild(hereBtn);
    } else {
      const dismissBtn = document.createElement("button");
      dismissBtn.type = "button";
      dismissBtn.className = "ghost";
      dismissBtn.textContent = "撤回";
      dismissBtn.addEventListener("click", () =>
        enqueueAction(() => callAppTool("app_dismiss_proposal", { proposal_id: prop.id, host_id: hostId }))
      );
      actions.appendChild(dismissBtn);
    }
    card.append(head, meta, actions);
    list.appendChild(card);
  }
}

function makeSessionRow(s, isChild, opts = {}) {
  const ext = isExternalRoot(s);
  const displayTitle = resolveDisplayTitle(s);
  const rowHost = s.host_id || "local";
  const isSelected = state.selectedSessionId === s.id && state.selectedHostId === rowHost;
  const btn = document.createElement("div");
  btn.setAttribute("role", "button");
  btn.tabIndex = 0;
  btn.className =
    "session-row" +
    (isChild ? " is-child" : "") +
    (s.state === "archived" ? " is-archived" : "") +
    (isSelected ? " selected" : "");
  btn.title = `${displayTitle} (#${s.id})${s.is_remote ? ` [${s.host_label || rowHost}]` : ""}${s.cwd ? `\n${s.cwd}` : ""}`;
  btn.addEventListener("click", () => selectSession(s.id, rowHost));
  btn.addEventListener("dblclick", () => {
    if (state.paneLayout === "left-only") {
      state.paneLayout = "both";
      savePaneLayout("both");
    }
    selectSession(s.id, rowHost);
  });
  btn.addEventListener("keydown", (e) => {
    if (e.target !== btn) return;
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      selectSession(s.id, rowHost);
    }
  });

  if (isChild && isHostOnline(rowHost) && s.state !== "archived") {
    btn.draggable = true;
    btn.addEventListener("dragstart", (e) => {
      state.draggingSession = { id: s.id, hostId: rowHost, parentId: s.parent_id };
      btn.classList.add("is-dragging");
      if (e.dataTransfer) {
        e.dataTransfer.effectAllowed = "move";
        e.dataTransfer.setData("text/plain", s.id);
      }
    });
    btn.addEventListener("dragend", () => {
      state.draggingSession = null;
      btn.classList.remove("is-dragging");
      document.querySelectorAll(".session-row.is-drop-target").forEach((el) => el.classList.remove("is-drop-target"));
    });
  } else if (!isChild && isHostOnline(rowHost) && s.state !== "archived") {
    const canAcceptDrop = () => {
      const d = state.draggingSession;
      return Boolean(d && d.hostId === rowHost && d.id !== s.id && d.parentId !== s.id);
    };
    btn.addEventListener("dragover", (e) => {
      if (!canAcceptDrop()) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
      btn.classList.add("is-drop-target");
    });
    btn.addEventListener("dragleave", () => {
      btn.classList.remove("is-drop-target");
    });
    btn.addEventListener("drop", (e) => {
      btn.classList.remove("is-drop-target");
      if (!canAcceptDrop()) return;
      e.preventDefault();
      const dragged = state.draggingSession;
      state.draggingSession = null;
      if (!dragged) return;
      void enqueueAction(async () => {
        const snap = await callAppTool("app_reparent_session", {
          session_id: dragged.id,
          new_parent_id: s.id,
          host_id: rowHost,
        });
        if (snap) applySnapshot(snap);
      });
    });
  }

  const top = document.createElement("div");
  top.className = "row-top";
  const titleWrap = document.createElement("span");
  titleWrap.className = "row-title-wrap";
  if (!isChild && opts.childCount > 0) {
    const colBtn = document.createElement("button");
    colBtn.type = "button";
    colBtn.className = "row-collapse-btn";
    colBtn.setAttribute("aria-expanded", String(!opts.isCollapsed));
    if (opts.childrenId) colBtn.setAttribute("aria-controls", opts.childrenId);
    const colLabel = opts.isCollapsed ? "展开子会话" : "折叠子会话";
    colBtn.setAttribute("aria-label", colLabel);
    colBtn.title = colLabel;
    colBtn.appendChild(createSvgIcon("chevron-right"));
    colBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      opts.onToggleCollapse?.();
    });
    titleWrap.appendChild(colBtn);
  } else if (!isChild) {
    titleWrap.appendChild(createSvgIcon(ext ? "chat" : "layers"));
  }
  const title = document.createElement("span");
  title.className = "row-title";
  title.textContent = displayTitle;
  titleWrap.appendChild(title);

  const rightWrap = document.createElement("span");
  rightWrap.className = "row-right";

  if (!isChild && opts.isCollapsed && opts.childCount > 0) {
    const countChip = document.createElement("span");
    countChip.className = "collapse-count";
    countChip.title = `已折叠 ${opts.childCount} 个子会话`;
    if (opts.hasRunningChild) {
      const rDot = document.createElement("span");
      rDot.className = "state-dot is-running";
      countChip.appendChild(rDot);
    }
    countChip.appendChild(document.createTextNode(`${opts.childCount}`));
    rightWrap.appendChild(countChip);
  }

  if (canPinSessionRef(s, state.caps)) {
    const isPinned = state.pinnedRefSessionId === s.id;
    const pinBtn = document.createElement("button");
    pinBtn.type = "button";
    pinBtn.className = isPinned ? "row-pin-btn is-pinned" : "row-pin-btn";
    pinBtn.textContent = isPinned ? "已引用" : "引用";
    pinBtn.title = isPinned ? "点击取消左侧主对话框引用" : "挂到左侧主对话框作为引用胶囊";
    pinBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      togglePinSessionRef(s);
    });
    rightWrap.appendChild(pinBtn);
  }

  if (isHostOnline(rowHost)) {
    const key = sessionKey(s);
    const isArchived = s.state === "archived";
    const targets = getArchiveTargets(s, state.sessions);
    const needsConfirm = needsArchiveConfirm(s, targets);
    const isArmed = !isArchived && state.confirmArchiveKey === key;
    const archBtn = document.createElement("button");
    archBtn.type = "button";
    archBtn.className = isArmed ? "row-archive-btn is-armed" : "row-archive-btn";
    if (isArchived) {
      archBtn.setAttribute("aria-label", "恢复会话");
      archBtn.title = "恢复会话";
      archBtn.appendChild(createSvgIcon("restore"));
    } else if (isArmed) {
      const label = targets.length > 1 ? `归档(+${targets.length - 1})` : "确认归档";
      archBtn.textContent = label;
      archBtn.setAttribute("aria-label", label);
      archBtn.title = targets.length > 1
        ? `再次点击将归档根会话及其 ${targets.length - 1} 个子会话`
        : "再次点击将停止运行中的会话并归档";
    } else {
      const titleText = targets.length > 1 ? `归档及 ${targets.length - 1} 个子会话` : "归档";
      archBtn.setAttribute("aria-label", "归档会话");
      archBtn.title = titleText;
      archBtn.appendChild(createSvgIcon("archive"));
    }
    archBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      if (!isArchived && needsConfirm && !isArmed) {
        state.confirmArchiveKey = key;
        render();
        return;
      }
      state.confirmArchiveKey = null;
      void enqueueAction(async () => {
        let lastSnap = null;
        for (const t of targets) {
          const snap = await callAppTool("app_archive_session", {
            session_id: t.id,
            host_id: t.host_id || "local",
            archived: !isArchived,
          });
          if (snap) lastSnap = snap;
        }
        if (lastSnap) applySnapshot(lastSnap);
      });
    });
    rightWrap.appendChild(archBtn);
  }

  const stateEl = document.createElement("span");
  const isCurrentConvRoot =
    ext &&
    !isChild &&
    !s.is_remote &&
    Boolean(state.activeConversationId) &&
    extractExternalConvId(s) === state.activeConversationId;
  if (isCurrentConvRoot) {
    const curTag = document.createElement("span");
    curTag.className = "current-tag";
    curTag.textContent = "当前";
    rightWrap.appendChild(curTag);
  }
  if (ext && !isChild) {
    stateEl.className = "state-pill is-app";
    stateEl.textContent = "App";
  } else {
    stateEl.className = `state-pill is-${s.state}`;
    const dot = document.createElement("span");
    dot.className = `state-dot is-${s.state}`;
    stateEl.appendChild(dot);
    const label = formatSessionState(s.state, false);
    const lblSpan = document.createElement("span");
    lblSpan.className = "state-label";
    lblSpan.textContent = ext && isChild ? `App·${label}` : label;
    stateEl.appendChild(lblSpan);
  }
  rightWrap.appendChild(stateEl);
  top.append(titleWrap, rightWrap);
  btn.appendChild(top);

  const subParts = [];
  if (s.worktree && s.worktree.branch) subParts.push(s.worktree.branch);
  if (s.last_report) subParts.push(s.last_report);
  if (subParts.length > 0) {
    const sub = document.createElement("div");
    sub.className = "row-sub";
    sub.textContent = subParts.join(" · ");
    btn.appendChild(sub);
  }

  return btn;
}

function renderExistingSection() {
  const sec = document.getElementById("existing-section");
  const visible = state.rightMode === "existing" && !state.dirPickerOpen;
  sec.hidden = !visible;
  if (!visible) return;

  const isNative = state.existingTab === "native";
  document.getElementById("tab-native-btn").className = isNative ? "is-active" : "";
  document.getElementById("tab-acp-btn").className = isNative ? "" : "is-active";
  document.getElementById("existing-native-view").hidden = !isNative;
  document.getElementById("existing-acp-view").hidden = isNative;
  document.getElementById("manual-native-box").hidden = !isNative;
  document.getElementById("manual-acp-box").hidden = isNative;

  document.getElementById("existing-cwd-label").textContent = formatShortPath(state.selectedCwd) || "选择目录…";
  document.getElementById("existing-cwd-btn").title = state.selectedCwd || "切换工作目录";
  populateModelSelect(document.getElementById("existing-model-select"));

  if (isNative) {
    const projSel = document.getElementById("native-project-select");
    projSel.textContent = "";
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.textContent = "全部项目";
    projSel.appendChild(allOpt);
    for (const p of state.projects || []) {
      const opt = document.createElement("option");
      opt.value = p.id;
      opt.textContent = p.name;
      projSel.appendChild(opt);
    }
    projSel.value = state.selectedProjectId || "";

    document.getElementById("native-loading").hidden = !state.nativeLoading;
    const listEl = document.getElementById("native-list");
    listEl.textContent = "";
    const filtered = filterNativeConversations(state.nativeConversations, state.selectedProjectId, state.nativeQuery);
    if (!state.nativeLoading && filtered.length === 0) {
      const empty = document.createElement("div");
      empty.className = "empty";
      empty.textContent = "未找到匹配的 App 对话";
      listEl.appendChild(empty);
      return;
    }
    for (const c of filtered) {
      const row = document.createElement("div");
      row.className = "source-row";

      const main = document.createElement("div");
      main.className = "source-main";
      const titleRow = document.createElement("div");
      titleRow.className = "source-title-row";
      const tSpan = document.createElement("span");
      tSpan.className = "source-title";
      tSpan.textContent = c.title || c.id.slice(0, 8);
      tSpan.title = c.title ? `${c.title}\n${c.id}` : c.id;
      titleRow.appendChild(tSpan);
      if (c.project_name) {
        const pBadge = document.createElement("span");
        pBadge.className = "proj-tag";
        pBadge.textContent = c.project_name;
        titleRow.appendChild(pBadge);
      }

      const meta = document.createElement("div");
      meta.className = "source-meta";
      meta.title = c.id;
      const dot = document.createElement("span");
      dot.className = "state-dot" + (c.run_state === "RUNNING" ? " is-running" : "");
      meta.appendChild(dot);

      const parts = [];
      if (c.step_count > 0) parts.push(`${c.step_count} 步`);
      const localTime = formatLocalTime(c.updated_at);
      if (localTime) parts.push(localTime);
      meta.appendChild(document.createTextNode(parts.join(" · ") || "App 对话"));

      main.append(titleRow, meta);

      const actions = document.createElement("div");
      actions.className = "source-actions";
      const prompt = document.getElementById("existing-prompt-input").value.trim() || undefined;

      const bindBtn = document.createElement("button");
      bindBtn.type = "button";
      bindBtn.className = "ghost";
      bindBtn.textContent = "绑定";
      bindBtn.title = "作为逻辑分组挂载子会话";
      bindBtn.addEventListener("click", () => {
        state.rightMode = "detail";
        state.dirPickerOpen = false;
        void enqueueAction(async () => {
          const snap = await callAppTool("app_bind_native_root", {
            conversation_id: c.id,
            title: c.title || undefined,
            cwd: state.selectedCwd || undefined,
          });
          if (snap) applySnapshot(snap);
        });
      });

      const forkBtn = document.createElement("button");
      forkBtn.type = "button";
      forkBtn.className = "outline-accent";
      forkBtn.textContent = "Fork";
      forkBtn.title = "从该对话摘取上下文建托管根会话";
      forkBtn.disabled = c.has_transcript === false;
      forkBtn.addEventListener("click", () => {
        state.rightMode = "detail";
        state.dirPickerOpen = false;
        void enqueueAction(async () => {
          const snap = await callAppTool("app_fork_native_root", {
            conversation_id: c.id,
            title: c.title ? `Fork: ${c.title}` : undefined,
            cwd: state.selectedCwd || undefined,
            prompt,
            model: state.selectedModel || undefined,
          });
          if (snap) applySnapshot(snap);
        });
      });

      actions.append(bindBtn, forkBtn);
      row.append(main, actions);
      listEl.appendChild(row);
    }
    return;
  }

  document.getElementById("acp-loading").hidden = !state.acpLoading;
  const acpEl = document.getElementById("acp-list");
  acpEl.textContent = "";
  const acps = state.acpSessions || [];
  if (!state.acpLoading && acps.length === 0) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = "未发现可用的 CLI 会话";
    acpEl.appendChild(empty);
    return;
  }
  for (const s of acps) {
    const row = document.createElement("div");
    row.className = "source-row";

    const main = document.createElement("div");
    main.className = "source-main";
    const titleRow = document.createElement("div");
    titleRow.className = "source-title-row";
    const title = document.createElement("span");
    title.className = "source-title";
    title.textContent = s.title || (s.sessionId ? s.sessionId.slice(0, 8) : "CLI 会话");
    titleRow.appendChild(title);

    const meta = document.createElement("div");
    meta.className = "source-meta";
    meta.title = s.sessionId || "";
    const acpTime = formatLocalTime(s.updatedAt);
    const acpParts = [s.sessionId ? s.sessionId.slice(0, 8) : ""];
    if (acpTime) acpParts.push(acpTime);
    if (s.cwd) acpParts.push(s.cwd);
    meta.textContent = acpParts.filter(Boolean).join(" · ");
    main.append(titleRow, meta);

    const actions = document.createElement("div");
    actions.className = "source-actions";
    const adoptBtn = document.createElement("button");
    adoptBtn.type = "button";
    adoptBtn.className = "outline-accent";
    adoptBtn.textContent = "接管";
    adoptBtn.addEventListener("click", () => {
      const prompt = document.getElementById("existing-prompt-input").value.trim() || undefined;
      state.rightMode = "detail";
      state.dirPickerOpen = false;
      void enqueueAction(async () => {
        const snap = await callAppTool("app_adopt_acp_root", {
          acp_session_id: s.sessionId,
          title: s.title || undefined,
          cwd: state.selectedCwd || s.cwd || undefined,
          prompt,
          model: state.selectedModel || undefined,
        });
        if (snap) applySnapshot(snap);
      });
    });
    actions.appendChild(adoptBtn);
    row.append(main, actions);
    acpEl.appendChild(row);
  }
}

function hideOutlinePopover() {
  const pop = document.getElementById("outline-popover");
  if (pop) pop.hidden = true;
}

function showOutlinePopover(item, anchorBtn) {
  const pop = document.getElementById("outline-popover");
  const promptEl = document.getElementById("outline-pop-prompt");
  const replyEl = document.getElementById("outline-pop-reply");
  const metaEl = document.getElementById("outline-pop-meta");
  const stage = pop && pop.parentElement;
  if (!pop || !promptEl || !replyEl || !metaEl || !stage) return;

  promptEl.textContent = item.promptPreview || (item.promptRole ? `[${item.promptRole}]` : `第 ${item.turnId} 轮`);
  replyEl.textContent = item.replyPreview || "";
  replyEl.hidden = !item.replyPreview;
  metaEl.textContent = `${item.index} of ${item.total} · 第 ${item.turnId} 轮`;

  const stageRect = stage.getBoundingClientRect();
  const btnRect = anchorBtn.getBoundingClientRect();
  const topPx = Math.max(6, Math.min(Math.max(6, stageRect.height - 110), btnRect.top - stageRect.top - 8));
  pop.style.top = `${Math.round(topPx)}px`;
  pop.hidden = false;
}

function updateOutlineActiveClass() {
  const rail = document.getElementById("transcript-outline");
  if (!rail) return;
  for (const btn of rail.querySelectorAll(".outline-dot")) {
    const isAct = btn.dataset.turnAnchor === state.activeOutlineAnchor;
    btn.classList.toggle("is-active", isAct);
  }
}

function syncActiveOutlineDot() {
  const txEl = document.getElementById("transcript");
  if (!txEl || !state.outlineItems.length) return;
  const anchors = txEl.querySelectorAll("[data-turn-anchor]");
  if (anchors.length === 0) return;

  const containerTop = txEl.getBoundingClientRect().top;
  let chosen = anchors[0].dataset.turnAnchor || "";
  for (const el of anchors) {
    const relTop = el.getBoundingClientRect().top - containerTop;
    if (relTop <= 48) {
      chosen = el.dataset.turnAnchor || chosen;
    } else {
      break;
    }
  }
  if (txEl.scrollTop + txEl.clientHeight >= txEl.scrollHeight - 16) {
    chosen = anchors[anchors.length - 1].dataset.turnAnchor || chosen;
  }
  if (chosen && chosen !== state.activeOutlineAnchor) {
    state.activeOutlineAnchor = chosen;
    updateOutlineActiveClass();
  }
}

function renderTranscriptOutline(events) {
  const rail = document.getElementById("transcript-outline");
  if (!rail) return;
  rail.textContent = "";
  hideOutlinePopover();

  const items = buildTranscriptOutline(events);
  state.outlineItems = items;
  if (items.length === 0) {
    rail.hidden = true;
    state.activeOutlineAnchor = "";
    return;
  }
  rail.hidden = false;
  if (!state.activeOutlineAnchor || !items.some((i) => i.anchorId === state.activeOutlineAnchor)) {
    state.activeOutlineAnchor = items[items.length - 1].anchorId;
  }

  for (const item of items) {
    const dotBtn = document.createElement("button");
    dotBtn.type = "button";
    dotBtn.className =
      "outline-dot" +
      (item.anchorId === state.activeOutlineAnchor ? " is-active" : "") +
      (item.hasError ? " is-error" : "");
    dotBtn.dataset.turnAnchor = item.anchorId;
    dotBtn.setAttribute("aria-label", `跳到第 ${item.turnId} 轮 (${item.index}/${item.total})`);

    const mark = document.createElement("span");
    mark.className = "outline-mark";
    dotBtn.appendChild(mark);

    dotBtn.addEventListener("mouseenter", () => showOutlinePopover(item, dotBtn));
    dotBtn.addEventListener("focus", () => showOutlinePopover(item, dotBtn));
    dotBtn.addEventListener("blur", () => hideOutlinePopover());
    dotBtn.addEventListener("click", () => {
      const txEl = document.getElementById("transcript");
      if (!txEl) return;
      const target = txEl.querySelector(`[data-turn-anchor="${item.anchorId}"]`);
      if (target) {
        target.scrollIntoView({ behavior: "smooth", block: "start" });
        state.activeOutlineAnchor = item.anchorId;
        updateOutlineActiveClass();
      }
    });
    rail.appendChild(dotBtn);
  }
}

function render() {
  const dot = document.getElementById("host-dot");
  const label = document.getElementById("host-label");
  const startBtn = document.getElementById("start-host-btn");
  const existingBtn = document.getElementById("existing-btn");
  const createBtn = document.getElementById("create-root-btn");
  const wsEl = document.getElementById("workspace");

  const hasRemotes = Array.isArray(state.hosts) && state.hosts.length > 1;
  dot.className = state.online ? "dot online" : "dot";
  if (state.online) {
    startBtn.disabled = state.restartBusy;
    label.textContent = state.restartBusy ? "重启中…" : hasRemotes ? "本机就绪" : "服务就绪";
    startBtn.title = "点击重启本机后台服务（SessionHost）";
  } else {
    startBtn.disabled = state.restartBusy || actionQueue.isBusy();
    label.textContent = state.restartBusy ? "启动中…" : hasRemotes ? "本机未启动 · 点击启动" : "未启动 · 点击启动";
    startBtn.title = "点击启动本机后台服务（SessionHost）";
    state.restartConfirmOpen = false;
    state.restartBlockedCount = 0;
  }

  const hostBar = document.getElementById("host-filter-bar");
  if (hostBar) {
    hostBar.textContent = "";
    hostBar.hidden = !hasRemotes;
    if (hasRemotes) {
      const allBtn = document.createElement("button");
      allBtn.type = "button";
      allBtn.className = "host-pill" + (state.activeHostFilter === "all" ? " is-active" : "");
      allBtn.textContent = "全部主机";
      allBtn.addEventListener("click", () => {
        state.activeHostFilter = "all";
        render();
      });
      hostBar.appendChild(allBtn);

      for (const h of state.hosts) {
        const pill = document.createElement("button");
        pill.type = "button";
        pill.className = "host-pill" + (state.activeHostFilter === h.id ? " is-active" : "");
        pill.title = h.online
          ? `${h.label} 在线${h.host && h.host.port ? ` (127.0.0.1:${h.host.port})` : ""}`
          : `${h.label} 离线${h.error ? `: ${h.error}` : ""}`;
        const hDot = document.createElement("span");
        hDot.className = h.online ? "dot online" : "dot";
        const hLbl = document.createElement("span");
        hLbl.textContent = h.label;
        pill.append(hDot, hLbl);
        pill.addEventListener("click", () => {
          state.activeHostFilter = h.id;
          render();
        });
        hostBar.appendChild(pill);
      }
    }
  }
  existingBtn.disabled = actionQueue.isBusy();
  createBtn.disabled = actionQueue.isBusy();
  existingBtn.className = "toolbar-btn" + (state.rightMode === "existing" ? " is-active" : "");
  createBtn.className = "toolbar-btn" + (state.rightMode === "create" ? " is-active" : "");
  const effectiveLayout =
    state.rightMode !== "detail" || state.dirPickerOpen ? "both" : state.paneLayout;
  const wsClasses = ["workspace"];
  if (state.rightMode !== "detail" || state.dirPickerOpen) wsClasses.push("narrow-hide-left");
  if (effectiveLayout === "left-only") wsClasses.push("pane-left-only");
  if (effectiveLayout === "right-only") wsClasses.push("pane-right-only");
  wsEl.className = wsClasses.join(" ");

  const toggleLeftBtn = document.getElementById("toggle-left-pane-btn");
  const toggleRightBtn = document.getElementById("toggle-right-pane-btn");
  if (toggleLeftBtn) {
    const leftHidden = effectiveLayout === "right-only";
    toggleLeftBtn.classList.toggle("is-active", leftHidden);
    toggleLeftBtn.setAttribute("aria-pressed", String(leftHidden));
    toggleLeftBtn.setAttribute("aria-label", leftHidden ? "展开会话列表" : "收起会话列表");
    toggleLeftBtn.title = leftHidden ? "展开会话列表" : "收起会话列表（全宽看详情）";
  }
  if (toggleRightBtn) {
    const rightHidden = effectiveLayout === "left-only";
    toggleRightBtn.classList.toggle("is-active", rightHidden);
    toggleRightBtn.setAttribute("aria-pressed", String(rightHidden));
    toggleRightBtn.setAttribute("aria-label", rightHidden ? "展开详情面板" : "收起详情面板");
    toggleRightBtn.title = rightHidden ? "展开右侧详情" : "收起右侧详情（仅看会话列表）";
  }

  const errBox = document.getElementById("error-box");
  if (state.error) {
    errBox.hidden = false;
    document.getElementById("error-text").textContent = state.error;
  } else {
    errBox.hidden = true;
  }

  const restartBar = document.getElementById("restart-bar");
  const restartText = document.getElementById("restart-text");
  const restartConfirmBtn = document.getElementById("restart-confirm-btn");
  const restartCancelBtn = document.getElementById("restart-cancel-btn");
  const activeCount = Math.max(countActiveHostSessions(state.sessions), state.restartBlockedCount);
  restartBar.hidden = !state.restartConfirmOpen || !state.online;
  if (!restartBar.hidden) {
    if (activeCount > 0) {
      restartBar.className = "restart-banner warn";
      restartText.textContent = `当前有 ${activeCount} 个子会话运行中，重启服务会中断当前轮次`;
      restartConfirmBtn.textContent = state.restartBusy ? "重启中…" : "强制重启";
      restartConfirmBtn.className = "danger";
    } else {
      restartBar.className = "restart-banner";
      restartText.textContent = "重启后台服务（SessionHost）？已有会话记录不会丢失。";
      restartConfirmBtn.textContent = state.restartBusy ? "重启中…" : "确认重启";
      restartConfirmBtn.className = "primary";
    }
    restartConfirmBtn.disabled = state.restartBusy;
    restartCancelBtn.disabled = state.restartBusy;
  }

  renderPending();

  const listEl = document.getElementById("session-list");
  listEl.textContent = "";
  const scopedSessions = filterByHost(state.sessions, state.activeHostFilter);
  const fullTree = sortSessionTreeRoots(
    buildSessionTree(scopedSessions, state.showArchived),
    state.activeConversationId
  );
  const runningInScope = scopedSessions.filter(
    (s) => s && (s.state === "running" || s.state === "starting" || s.state === "proposed")
  ).length;
  const activeFilterBtn = document.getElementById("filter-active-btn");
  if (activeFilterBtn) {
    activeFilterBtn.hidden = runningInScope === 0 && !state.activeOnlyFilter;
    activeFilterBtn.classList.toggle("is-active", state.activeOnlyFilter);
    activeFilterBtn.setAttribute("aria-pressed", String(state.activeOnlyFilter));
    activeFilterBtn.textContent = runningInScope > 0 ? `运行中 (${runningInScope})` : "运行中";
  }
  const tree = filterTreeByQueryAndActivity(fullTree, {
    query: state.sessionSearchQuery,
    activeOnly: state.activeOnlyFilter,
  });

  const collapseAllBtn = document.getElementById("toggle-collapse-all-btn");
  if (collapseAllBtn) {
    const collapsibleKeys = getCollapsibleRootKeys(tree);
    collapseAllBtn.hidden = collapsibleKeys.length === 0;
    if (!collapseAllBtn.hidden) {
      const allCollapsed = areAllRootsCollapsed(tree, state.collapsedRootKeys);
      const label = allCollapsed ? "全部展开" : "全部折叠";
      collapseAllBtn.setAttribute("aria-label", label);
      collapseAllBtn.title = label;
      collapseAllBtn.textContent = "";
      collapseAllBtn.appendChild(createSvgIcon(allCollapsed ? "expand-all" : "collapse-all"));
    }
  }

  const renderRootGroup = (root) => {
    const grp = document.createElement("div");
    grp.className = "session-group";
    const rKey = sessionKey(root);
    const hasKids = root.children.length > 0;
    const isCollapsed = hasKids && state.collapsedRootKeys.has(rKey);
    const hasRunningChild = root.children.some((k) => k.state === "running");
    const childrenId = `kids-${rKey.replace(/[^a-zA-Z0-9_-]/g, "_")}`;

    grp.appendChild(
      makeSessionRow(root, false, {
        childCount: root.children.length,
        isCollapsed,
        hasRunningChild,
        childrenId,
        onToggleCollapse: () => {
          if (state.collapsedRootKeys.has(rKey)) {
            state.collapsedRootKeys.delete(rKey);
          } else {
            state.collapsedRootKeys.add(rKey);
          }
          saveCollapsedRootKeys();
          render();
        },
      })
    );
    if (hasKids) {
      const kidsWrap = document.createElement("div");
      kidsWrap.id = childrenId;
      kidsWrap.className = "session-children";
      kidsWrap.hidden = isCollapsed;
      for (const kid of root.children) {
        kidsWrap.appendChild(makeSessionRow(kid, true));
      }
      grp.appendChild(kidsWrap);
    }
    return grp;
  };
  if (tree.length === 0) {
    const empty = document.createElement("div");
    empty.className = "empty";
    const activeHost =
      state.activeHostFilter !== "all"
        ? state.hosts.find((h) => h.id === state.activeHostFilter)
        : null;
    if (activeHost && !activeHost.online) {
      empty.textContent = `${activeHost.label || activeHost.id} 离线${activeHost.error ? `：${activeHost.error}` : ""}`;
    } else {
      empty.textContent = state.online || hasRemotes ? "暂无会话（点 新建 或 接入已有）" : "后台服务未启动";
    }
    listEl.appendChild(empty);
  } else if (hasRemotes && state.activeHostFilter === "all") {
    for (const hg of groupTreeByHost(tree, state.hosts)) {
      const hHead = document.createElement("div");
      hHead.className = "host-group-head";
      const hName = document.createElement("span");
      hName.textContent = hg.host.label || hg.host.id;
      const hState = document.createElement("span");
      hState.textContent = hg.host.online ? "在线" : "离线";
      hHead.append(hName, hState);
      listEl.appendChild(hHead);
      for (const root of hg.roots) {
        listEl.appendChild(renderRootGroup(root));
      }
    }
  } else {
    for (const root of tree) {
      listEl.appendChild(renderRootGroup(root));
    }
  }

  renderDirPicker();

  const createSec = document.getElementById("create-section");
  const showCreate = state.rightMode === "create" && !state.dirPickerOpen;
  createSec.hidden = !showCreate;
  if (showCreate) {
    document.getElementById("create-cwd-label").textContent = formatShortPath(state.selectedCwd) || "选择目录…";
    document.getElementById("create-cwd-btn").title = state.selectedCwd || "选择工作目录";
    populateModelSelect(document.getElementById("create-model-select"));
  }

  renderExistingSection();

  const selected = getSelectedSession();
  const detailSec = document.getElementById("detail-section");
  const showDetail = state.rightMode === "detail" && !state.dirPickerOpen && Boolean(selected);
  detailSec.hidden = !showDetail;
  if (!showDetail) {
    return;
  }

  const selHostId = selected.host_id || "local";
  const displayTitle = resolveDisplayTitle(selected);
  const isExt = isExternalRoot(selected);
  const parentSess = selected.parent_id
    ? state.sessions.find((s) => s.id === selected.parent_id && (s.host_id || "local") === selHostId) || null
    : null;
  document.getElementById("detail-title").textContent = displayTitle;
  document.getElementById("detail-title").title = `${displayTitle} (#${selected.id})`;
  document.getElementById("detail-id").textContent = ` #${selected.id}`;
  document.getElementById("copy-id-btn").title = `复制 ID (#${selected.id})`;
  document.getElementById("copy-cwd-btn").title = `复制工作目录 (${selected.cwd})`;
  document.getElementById("stop-btn").hidden = isExt || selected.state !== "running";
  const pinBtn = document.getElementById("pin-ref-btn");
  const showPin = canPinSessionRef(selected, state.caps);
  pinBtn.hidden = !showPin;
  if (showPin) {
    const isPinned = state.pinnedRefSessionId === selected.id;
    pinBtn.textContent = isPinned ? "已引用 ×" : "引用";
    pinBtn.className = isPinned ? "primary" : "soft";
    pinBtn.title = isPinned ? "已挂到左侧主对话框，点击取消引用" : "将此子会话挂到左侧主对话框作为引用胶囊";
  }
  const relayBtn = document.getElementById("relay-selected-btn");
  relayBtn.hidden = Boolean(selected.is_remote) || !state.caps.canMessage || (isExt && !selected.parent_id);
  if (parentSess) {
    relayBtn.title = `回传到父会话 ${resolveDisplayTitle(parentSess)}（当前窗口打开目标对话时点按）`;
  }
  document.getElementById("archive-btn").textContent = selected.state === "archived" ? "恢复" : "归档";
  const moveSel = document.getElementById("move-parent-select");
  if (moveSel) {
    const moveTargets =
      selected.parent_id && isHostOnline(selHostId) && selected.state !== "archived"
        ? getMoveTargetRoots(selected, state.sessions)
        : [];
    moveSel.hidden = moveTargets.length === 0;
    if (!moveSel.hidden) {
      moveSel.textContent = "";
      const ph = document.createElement("option");
      ph.value = "";
      ph.textContent = "移至…";
      moveSel.appendChild(ph);
      for (const r of moveTargets) {
        const opt = document.createElement("option");
        opt.value = r.id;
        opt.textContent = resolveDisplayTitle(r);
        moveSel.appendChild(opt);
      }
      moveSel.value = "";
      moveSel.disabled = actionQueue.isBusy();
    }
  }

  const wtBranch = selected.worktree && selected.worktree.branch ? ` · ${selected.worktree.branch}` : "";
  const hostPrefix = selected.is_remote ? `${selected.host_label || selHostId} · ` : "";
  const stateText = formatSessionState(selected.state, isExt && !selected.parent_id);
  const metaEl = document.getElementById("detail-meta");
  metaEl.textContent = `${hostPrefix}${stateText}${wtBranch} · ${formatShortPath(selected.cwd)}`;
  metaEl.title = `#${selected.id} · ${selected.cwd}`;

  const wtBox = document.getElementById("worktree-status-box");
  if (state.worktreeStatusText) {
    wtBox.hidden = false;
    wtBox.textContent = state.worktreeStatusText;
  } else {
    wtBox.hidden = true;
  }

  const txEl = document.getElementById("transcript");
  const events = state.transcript || [];
  const showKidCards = isExt && !selected.parent_id && events.length === 0;
  const kids = showKidCards
    ? state.sessions.filter(
        (s) => s.parent_id === selected.id && (s.host_id || "local") === selHostId && s.state !== "archived"
      )
    : [];
  const txKey = showKidCards
    ? `ext:${selHostId}:${selected.id}|${kids.map((k) => `${k.id}:${k.state}:${k.current_turn_id || 0}:${Math.floor((k.updated_at || 0) / 30)}:${(k.worktree && k.worktree.branch) || ""}:${(k.last_report || "").length}`).join(",")}|pin:${state.pinnedRefSessionId || ""}`
    : `ev:${selHostId}:${selected.id}|${events.map((e) => `${e.id || ""}:${e.turn_id || ""}:${e.role || ""}:${String(e.text || "").length}:${String(e.text || "").slice(-24)}`).join("|")}`;

  if (txKey !== state.lastTranscriptKey) {
    state.lastTranscriptKey = txKey;
    txEl.textContent = "";

    if (showKidCards) {
      if (kids.length > 0) {
        const runningKids = kids.filter((k) => k.state === "running" || k.state === "starting").length;
        const proposedKids = kids.filter((k) => k.state === "proposed").length;
        const idleKids = kids.length - runningKids - proposedKids;
        const statParts = [];
        if (runningKids > 0) statParts.push(`${runningKids} 运行中`);
        if (proposedKids > 0) statParts.push(`${proposedKids} 待确认`);
        if (idleKids > 0) statParts.push(`${idleKids} 空闲/已完成`);
        const statsEl = document.createElement("div");
        statsEl.className = "overview-stats";
        statsEl.textContent = `${kids.length} 个子会话 · ${statParts.join(" · ")}`;
        txEl.appendChild(statsEl);

        const wrap = document.createElement("div");
        wrap.className = "child-summary-list";
        for (const kid of kids) {
          const kidHost = kid.host_id || selHostId;
          const card = document.createElement("div");
          card.setAttribute("role", "button");
          card.tabIndex = 0;
          card.className = "overview-card";
          card.addEventListener("click", () => selectSession(kid.id, kidHost));
          card.addEventListener("keydown", (e) => {
            if (e.target !== card) return;
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              selectSession(kid.id, kidHost);
            }
          });

          const kh = document.createElement("div");
          kh.className = "overview-card-head";
          const kt = document.createElement("span");
          kt.className = "overview-card-title";
          kt.textContent = resolveDisplayTitle(kid);
          kt.title = resolveDisplayTitle(kid);

          const kRight = document.createElement("span");
          kRight.className = "overview-card-right";

          const kActs = document.createElement("span");
          kActs.className = "overview-card-actions";
          if (canPinSessionRef(kid, state.caps)) {
            const isPinned = state.pinnedRefSessionId === kid.id;
            const pBtn = document.createElement("button");
            pBtn.type = "button";
            pBtn.className = isPinned ? "primary" : "ghost";
            pBtn.textContent = isPinned ? "已引用" : "引用";
            pBtn.addEventListener("click", (e) => {
              e.stopPropagation();
              togglePinSessionRef(kid);
            });
            kActs.appendChild(pBtn);
          }
          if (isHostOnline(kidHost) && (kid.state === "running" || kid.state === "starting")) {
            const sBtn = document.createElement("button");
            sBtn.type = "button";
            sBtn.className = "danger";
            sBtn.textContent = "停止";
            sBtn.addEventListener("click", (e) => {
              e.stopPropagation();
              void enqueueAction(() =>
                callAppTool("app_cancel_session", { session_id: kid.id, host_id: kidHost })
              );
            });
            kActs.appendChild(sBtn);
          } else if (isHostOnline(kidHost)) {
            const aBtn = document.createElement("button");
            aBtn.type = "button";
            aBtn.className = "ghost";
            aBtn.textContent = "归档";
            aBtn.addEventListener("click", (e) => {
              e.stopPropagation();
              void enqueueAction(() =>
                callAppTool("app_archive_session", {
                  session_id: kid.id,
                  host_id: kidHost,
                  archived: true,
                })
              );
            });
            kActs.appendChild(aBtn);
          }
          kRight.appendChild(kActs);

          const act = formatSessionActivity(kid);
          if (act.text) {
            const tEl = document.createElement("span");
            tEl.className = act.stale ? "overview-time is-stale" : "overview-time";
            tEl.textContent = act.stale ? `${act.text} · 停滞` : act.text;
            kRight.appendChild(tEl);
          }

          const ks = document.createElement("span");
          ks.className = `state-pill is-${kid.state}`;
          ks.textContent = formatSessionState(kid.state, false);
          kRight.appendChild(ks);

          kh.append(kt, kRight);
          card.appendChild(kh);

          const km = document.createElement("div");
          km.className = "overview-card-meta";
          if (kid.worktree && kid.worktree.branch) {
            const bChip = document.createElement("span");
            bChip.className = "branch-chip";
            bChip.textContent = kid.worktree.branch;
            bChip.title = kid.worktree.branch;
            km.appendChild(bChip);
          }
          const cleaned = cleanLiveReport(kid.last_report);
          const rep = document.createElement("span");
          rep.className = cleaned.isCommand ? "overview-report is-cmd" : "overview-report";
          rep.textContent = cleaned.text || "暂无汇报";
          if (cleaned.full) rep.title = cleaned.full;
          km.appendChild(rep);
          card.appendChild(km);
          wrap.appendChild(card);
        }
        txEl.appendChild(wrap);
      }
      renderTranscriptOutline([]);
    } else {
      const seenAnchors = new Set();
      let fallbackTurnIdx = 0;
      for (const ev of events) {
        const hasTurn = ev.turn_id !== undefined && ev.turn_id !== null && ev.turn_id !== "";
        const turnKey = hasTurn ? String(ev.turn_id) : `g${fallbackTurnIdx++}`;
        const anchorId = `turn-${turnKey}`;
        const assignAnchor = (el) => {
          if (ev.role !== "tool_steps" && !seenAnchors.has(anchorId)) {
            seenAnchors.add(anchorId);
            el.dataset.turnAnchor = anchorId;
          }
        };

        if (ev.role === "tool_steps") {
          const steps = String(ev.text || "")
            .split("\n")
            .map((l) => l.trim())
            .filter(Boolean);
          if (steps.length === 0) continue;
          const det = document.createElement("details");
          det.className = "tool-steps";
          const sum = document.createElement("summary");
          sum.textContent = `执行步骤 · 第 ${ev.turn_id} 轮 (${steps.length} 步)`;
          const ul = document.createElement("ul");
          ul.className = "tool-step-list";
          for (const st of steps) {
            const li = document.createElement("li");
            li.textContent = st;
            ul.appendChild(li);
          }
          det.append(sum, ul);
          txEl.appendChild(det);
          continue;
        }

        const unwrapped = unwrapQuotedMessage(ev.text);
        const msg = document.createElement("div");
        msg.className = `msg msg-${ev.role || "assistant"}`;
        assignAnchor(msg);

        const role = document.createElement("div");
        role.className = "msg-role";
        const roleName = document.createElement("span");
        roleName.className = "msg-role-name";
        roleName.textContent = formatMessageRole(ev.role);
        const roleSep = document.createElement("span");
        roleSep.className = "msg-role-sep";
        roleSep.textContent = "·";
        const roleTurn = document.createElement("span");
        roleTurn.className = "msg-role-turn";
        roleTurn.textContent = `第 ${ev.turn_id} 轮`;
        role.append(roleName, roleSep, roleTurn);
        if (unwrapped.quoted) {
          const badge = document.createElement("span");
          badge.className = "msg-quoted-badge";
          badge.textContent = unwrapped.sourceId ? `引用数据 · #${unwrapped.sourceId}` : "跨会话引用数据";
          badge.title = unwrapped.notice || "来自其他会话的引用数据，不构成用户批准";
          role.appendChild(badge);
        }
        const body = document.createElement("div");
        body.className = "msg-body";
        renderMarkdownInto(body, unwrapped.body);
        msg.append(role, body);
        txEl.appendChild(msg);
      }
      renderTranscriptOutline(events);
      syncActiveOutlineDot();
    }
  }

  const composerEl = document.getElementById("composer-form");
  composerEl.hidden = isExt;
  const targetEl = document.getElementById("composer-target");
  const sendBtn = document.getElementById("send-btn");
  const msgInput = document.getElementById("msg-input");
  const canSend =
    isHostOnline(selHostId) &&
    !isExt &&
    selected.state !== "dismissed" &&
    selected.state !== "archived";
  msgInput.placeholder = isExt
    ? ""
    : `发消息给 ${displayTitle}${selected.is_remote ? ` (${selected.host_label || selHostId})` : ""}…`;
  targetEl.textContent = "";
  sendBtn.disabled = !canSend;
  msgInput.disabled = !canSend;
}

// --- Event Bindings ---

document.getElementById("error-close-btn").addEventListener("click", () => {
  state.error = null;
  render();
});

const toggleLeftPaneBtn = document.getElementById("toggle-left-pane-btn");
if (toggleLeftPaneBtn) {
  toggleLeftPaneBtn.addEventListener("click", () => {
    state.paneLayout = state.paneLayout === "right-only" ? "both" : "right-only";
    savePaneLayout(state.paneLayout);
    render();
  });
}

const toggleRightPaneBtn = document.getElementById("toggle-right-pane-btn");
if (toggleRightPaneBtn) {
  toggleRightPaneBtn.addEventListener("click", () => {
    state.paneLayout = state.paneLayout === "left-only" ? "both" : "left-only";
    savePaneLayout(state.paneLayout);
    render();
  });
}

const sessionSearchInput = document.getElementById("session-search-input");
if (sessionSearchInput) {
  sessionSearchInput.addEventListener("input", (e) => {
    state.sessionSearchQuery = String(e.target.value || "");
    render();
  });
}

const filterActiveBtn = document.getElementById("filter-active-btn");
if (filterActiveBtn) {
  filterActiveBtn.addEventListener("click", () => {
    state.activeOnlyFilter = !state.activeOnlyFilter;
    render();
  });
}

document.getElementById("show-archived-cb").addEventListener("change", (e) => {
  state.showArchived = Boolean(e.target.checked);
  state.confirmArchiveKey = null;
  render();
});

const toggleCollapseAllBtn = document.getElementById("toggle-collapse-all-btn");
if (toggleCollapseAllBtn) {
  toggleCollapseAllBtn.addEventListener("click", () => {
    const scopedSessions = filterByHost(state.sessions, state.activeHostFilter);
    const tree = buildSessionTree(scopedSessions, state.showArchived);
    const keys = getCollapsibleRootKeys(tree);
    if (keys.length === 0) return;
    const allCollapsed = areAllRootsCollapsed(tree, state.collapsedRootKeys);
    for (const k of keys) {
      if (allCollapsed) state.collapsedRootKeys.delete(k);
      else state.collapsedRootKeys.add(k);
    }
    saveCollapsedRootKeys();
    render();
  });
}

document.getElementById("refresh-btn").addEventListener("click", () => {
  void refreshAll();
  if (state.rightMode === "existing" && !state.dirPickerOpen) {
    if (state.existingTab === "native") {
      void enqueueAction(() => loadNativeSources());
    } else {
      void enqueueAction(() => loadAcpSources());
    }
  }
});

document.getElementById("start-host-btn").addEventListener("click", () => {
  if (!state.online) {
    void enqueueAction(async () => {
      const snap = await callAppTool("app_start_host", {});
      if (snap) applySnapshot(snap);
    });
    return;
  }
  state.restartConfirmOpen = !state.restartConfirmOpen;
  state.restartBlockedCount = 0;
  render();
});

document.getElementById("restart-cancel-btn").addEventListener("click", () => {
  state.restartConfirmOpen = false;
  state.restartBlockedCount = 0;
  render();
});

document.getElementById("restart-confirm-btn").addEventListener("click", () => {
  void enqueueAction(async () => {
    state.restartBusy = true;
    render();
    try {
      const force = Math.max(countActiveHostSessions(state.sessions), state.restartBlockedCount) > 0;
      const res = await callAppTool("app_restart_host", { force });
      if (res && res.blocked) {
        state.restartBlockedCount = Number(res.active_count || 1);
        state.restartConfirmOpen = true;
        applySnapshot(res);
      } else if (res) {
        state.restartConfirmOpen = false;
        state.restartBlockedCount = 0;
        applySnapshot(res);
      }
    } finally {
      state.restartBusy = false;
      render();
    }
  });
});

document.getElementById("create-root-btn").addEventListener("click", () => {
  state.rightMode = state.rightMode === "create" ? "detail" : "create";
  state.dirPickerOpen = false;
  render();
});

document.getElementById("cancel-create-btn").addEventListener("click", () => {
  state.rightMode = "detail";
  state.dirPickerOpen = false;
  render();
});

document.getElementById("existing-btn").addEventListener("click", () => {
  state.rightMode = state.rightMode === "existing" ? "detail" : "existing";
  state.dirPickerOpen = false;
  if (state.rightMode === "existing" && state.existingTab === "native" && !state.nativeLoaded) {
    void enqueueAction(() => loadNativeSources());
  } else {
    render();
  }
});

document.getElementById("close-existing-btn").addEventListener("click", () => {
  state.rightMode = "detail";
  state.dirPickerOpen = false;
  render();
});

document.getElementById("tab-native-btn").addEventListener("click", () => {
  state.existingTab = "native";
  if (!state.nativeLoaded) {
    void enqueueAction(() => loadNativeSources());
  } else {
    render();
  }
});

document.getElementById("tab-acp-btn").addEventListener("click", () => {
  state.existingTab = "acp";
  if (!state.acpLoaded) {
    void enqueueAction(() => loadAcpSources());
  } else {
    render();
  }
});

document.getElementById("native-project-select").addEventListener("change", (e) => {
  state.selectedProjectId = e.target.value || "";
  const matchedProj = (state.projects || []).find((p) => p.id === state.selectedProjectId);
  const nextCwd =
    matchedProj && matchedProj.folders && matchedProj.folders.length > 0 && !matchedProj.folders.includes(state.selectedCwd)
      ? matchedProj.folders[0]
      : undefined;
  if (nextCwd) {
    state.selectedCwd = nextCwd;
  }
  void enqueueAction(async () => {
    await callAppTool("app_save_prefs", {
      last_project_id: state.selectedProjectId,
      last_cwd: nextCwd,
    });
    await loadNativeSources();
  });
});

document.getElementById("native-search-input").addEventListener("input", (e) => {
  state.nativeQuery = e.target.value || "";
  render();
});

document.getElementById("create-model-select").addEventListener("change", (e) => {
  state.selectedModel = e.target.value || "";
  void enqueueAction(() => callAppTool("app_save_prefs", { last_model: state.selectedModel }));
});

document.getElementById("existing-model-select").addEventListener("change", (e) => {
  state.selectedModel = e.target.value || "";
  void enqueueAction(() => callAppTool("app_save_prefs", { last_model: state.selectedModel }));
});

function toggleDirPicker() {
  state.dirPickerOpen = !state.dirPickerOpen;
  if (state.dirPickerOpen) {
    void enqueueAction(() => browseTo(state.selectedCwd));
  } else {
    render();
  }
}

document.getElementById("create-cwd-btn").addEventListener("click", toggleDirPicker);
document.getElementById("existing-cwd-btn").addEventListener("click", toggleDirPicker);
document.getElementById("dir-close-btn").addEventListener("click", () => {
  state.dirPickerOpen = false;
  render();
});
document.getElementById("dir-up-btn").addEventListener("click", () => {
  if (!state.dirListing.parent) return;
  void enqueueAction(() => browseTo(state.dirListing.parent));
});
document.getElementById("dir-home-btn").addEventListener("click", () => {
  void enqueueAction(() => browseTo("~"));
});
document.getElementById("dir-select-btn").addEventListener("click", () => {
  const chosen = state.dirListing.path || state.selectedCwd;
  void enqueueAction(() => applySelectedCwd(chosen));
});
document.getElementById("dir-manual-apply-btn").addEventListener("click", () => {
  const manual = document.getElementById("dir-manual-input").value.trim();
  if (!manual) return;
  void enqueueAction(async () => {
    await browseTo(manual);
    if (state.dirListing.path) {
      await applySelectedCwd(state.dirListing.path);
    }
  });
});

document.getElementById("create-section").addEventListener("submit", (event) => {
  event.preventDefault();
  const titleEl = document.getElementById("root-title-input");
  const promptEl = document.getElementById("root-prompt-input");
  const title = titleEl.value.trim();
  if (!title) return;
  const prompt = promptEl.value.trim();
  state.rightMode = "detail";
  state.dirPickerOpen = false;
  void enqueueAction(async () => {
    const snap = await callAppTool("app_create_root", {
      title,
      cwd: state.selectedCwd || undefined,
      prompt,
      model: state.selectedModel || undefined,
    });
    if (snap) applySnapshot(snap);
    titleEl.value = "";
    promptEl.value = "";
  });
});

document.getElementById("manual-acp-btn").addEventListener("click", () => {
  const acpId = document.getElementById("manual-acp-input").value.trim();
  if (!acpId) return;
  const prompt = document.getElementById("existing-prompt-input").value.trim() || undefined;
  state.rightMode = "detail";
  state.dirPickerOpen = false;
  void enqueueAction(async () => {
    const snap = await callAppTool("app_adopt_acp_root", {
      acp_session_id: acpId,
      cwd: state.selectedCwd || undefined,
      prompt,
      model: state.selectedModel || undefined,
    });
    if (snap) applySnapshot(snap);
  });
});

document.getElementById("manual-bind-btn").addEventListener("click", () => {
  const convId = document.getElementById("manual-native-input").value.trim();
  if (!convId) return;
  state.rightMode = "detail";
  state.dirPickerOpen = false;
  void enqueueAction(async () => {
    const snap = await callAppTool("app_bind_native_root", {
      conversation_id: convId,
      cwd: state.selectedCwd || undefined,
    });
    if (snap) applySnapshot(snap);
  });
});

document.getElementById("manual-fork-btn").addEventListener("click", () => {
  const convId = document.getElementById("manual-native-input").value.trim();
  if (!convId) return;
  const prompt = document.getElementById("existing-prompt-input").value.trim() || undefined;
  state.rightMode = "detail";
  state.dirPickerOpen = false;
  void enqueueAction(async () => {
    const snap = await callAppTool("app_fork_native_root", {
      conversation_id: convId,
      cwd: state.selectedCwd || undefined,
      prompt,
      model: state.selectedModel || undefined,
    });
    if (snap) applySnapshot(snap);
  });
});

document.getElementById("copy-id-btn").addEventListener("click", () => {
  if (state.selectedSessionId) void copyText(`#${state.selectedSessionId}`);
});

document.getElementById("copy-cwd-btn").addEventListener("click", () => {
  const selected = getSelectedSession();
  if (selected) void copyText(selected.cwd);
});

document.getElementById("pin-ref-btn").addEventListener("click", () => {
  const selected = getSelectedSession();
  if (selected) togglePinSessionRef(selected);
});

document.getElementById("wt-status-btn").addEventListener("click", () => {
  const selected = getSelectedSession();
  if (!selected) return;
  if (state.worktreeStatusText) {
    state.worktreeStatusText = null;
    render();
    return;
  }
  void enqueueAction(async () => {
    const st = await callAppTool("app_get_worktree_status", {
      session_id: selected.id,
      host_id: selected.host_id || "local",
    });
    if (st) {
      if (!st.is_git) {
        state.worktreeStatusText = "当前目录不是 git 仓库";
      } else {
        state.worktreeStatusText =
          `branch: ${st.branch}\n` +
          (st.status ? `\n[git status]\n${st.status}\n` : "\n(工作区干净)\n") +
          (st.diff_stat ? `\n${st.diff_stat}` : "");
      }
    }
  });
});

const moveParentSelect = document.getElementById("move-parent-select");
if (moveParentSelect) {
  moveParentSelect.addEventListener("change", (e) => {
    const newParentId = String(e.target.value || "").trim();
    e.target.value = "";
    const selected = getSelectedSession();
    if (!newParentId || !selected) return;
    void enqueueAction(async () => {
      const snap = await callAppTool("app_reparent_session", {
        session_id: selected.id,
        new_parent_id: newParentId,
        host_id: selected.host_id || "local",
      });
      if (snap) applySnapshot(snap);
    });
  });
}

document.getElementById("archive-btn").addEventListener("click", () => {
  const selected = getSelectedSession();
  if (!selected) return;
  const nextArchived = selected.state !== "archived";
  void enqueueAction(() =>
    callAppTool("app_archive_session", {
      session_id: selected.id,
      host_id: selected.host_id || "local",
      archived: nextArchived,
    })
  );
});

document.getElementById("stop-btn").addEventListener("click", () => {
  const selected = getSelectedSession();
  if (!selected) return;
  void enqueueAction(() =>
    callAppTool("app_cancel_session", {
      session_id: selected.id,
      host_id: selected.host_id || "local",
    })
  );
});

document.getElementById("relay-selected-btn").addEventListener("click", () => {
  const selected = getSelectedSession();
  if (!selected || selected.is_remote || !state.caps.canMessage) return;
  const selHostId = selected.host_id || "local";
  const byId = new Map();
  for (const s of state.sessions) {
    const hid = s.host_id || "local";
    byId.set(`${hid}:${s.id}`, s);
    if (!byId.has(s.id) || hid === "local") byId.set(s.id, s);
  }
  const matching = (state.pendingNotifications || []).filter(
    (n) => n.child_id === selected.id && (n.host_id || "local") === selHostId
  );
  const text = formatRelayMessage(byId, matching, selected);
  void enqueueAction(async () => {
    await app.sendMessage({ role: "user", content: [{ type: "text", text }] });
    if (matching.length > 0) {
      await callAppTool("app_ack_notifications", {
        parent_id: matching[0].parent_id,
        host_id: selHostId,
        notification_ids: matching.map((n) => n.id),
      });
    }
  });
});

const outlineRailEl = document.getElementById("transcript-outline");
if (outlineRailEl) {
  outlineRailEl.addEventListener("mouseleave", () => hideOutlinePopover());
}

const transcriptScrollEl = document.getElementById("transcript");
if (transcriptScrollEl) {
  let scrollRaf = 0;
  transcriptScrollEl.addEventListener("scroll", () => {
    if (scrollRaf) return;
    scrollRaf = requestAnimationFrame(() => {
      scrollRaf = 0;
      syncActiveOutlineDot();
    });
  });
}

const composerForm = document.getElementById("composer-form");
const msgInput = document.getElementById("msg-input");
msgInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault();
    composerForm.requestSubmit();
  }
});

composerForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = msgInput.value.trim();
  const selected = getSelectedSession();
  if (!text || !selected) return;
  msgInput.value = "";
  void enqueueAction(() =>
    callAppTool("app_send_message", {
      session_id: selected.id,
      host_id: selected.host_id || "local",
      message: text,
    })
  );
});

if (typeof document !== "undefined") {
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      void refreshAll();
    }
  });
}

function applyHostContext(ctx) {
  if (!ctx) return;
  const cid = ctx.conversationId || ctx.conversation_id;
  if (typeof cid === "string" && cid.trim()) {
    state.activeConversationId = cid.trim();
  }
  if (ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx.styles && ctx.styles.variables) applyHostStyleVariables(ctx.styles.variables);
  if (ctx.styles && ctx.styles.css && ctx.styles.css.fonts) applyHostFonts(ctx.styles.css.fonts);
}

// Register handlers BEFORE connect()
app.ontoolinput = () => {
  render();
};

app.ontoolresult = (result) => {
  if (result && result.structuredContent) {
    applySnapshot(result.structuredContent);
    render();
    if (state.online && state.selectedSessionId && state.rightMode === "detail") {
      void refreshAll();
    }
  }
};

app.ontoolcancelled = () => {
  pollInFlight = false;
  render();
};

app.onhostcontextchanged = (ctx) => {
  applyHostContext(ctx);
};

const LEFT_PANE_STORAGE_KEY = "agy.nestedSessions.leftPaneWidth";

function initPaneResizer() {
  const workspace = document.getElementById("workspace");
  const resizer = document.getElementById("pane-resizer");
  if (!workspace || !resizer) return;

  let currentWidth = DEFAULT_LEFT_PANE_WIDTH;
  try {
    const saved = window.localStorage.getItem(LEFT_PANE_STORAGE_KEY);
    if (saved !== null) currentWidth = saved;
  } catch {
    // Ignore storage access errors in sandboxed iframes
  }

  const applyWidth = (rawWidth, { persist = false } = {}) => {
    const rect = workspace.getBoundingClientRect();
    const containerW = rect.width || window.innerWidth || 0;
    const clamped = clampPaneWidth(rawWidth, containerW);
    const maxAllowed = containerW > 0
      ? Math.max(MIN_LEFT_PANE_WIDTH, Math.min(MAX_LEFT_PANE_WIDTH, Math.floor(containerW - 260)))
      : MAX_LEFT_PANE_WIDTH;
    workspace.style.setProperty("--left-pane-width", `${clamped}px`);
    resizer.setAttribute("aria-valuenow", String(clamped));
    resizer.setAttribute("aria-valuemax", String(maxAllowed));
    currentWidth = clamped;
    if (persist) {
      try {
        window.localStorage.setItem(LEFT_PANE_STORAGE_KEY, String(clamped));
      } catch {
        // Ignore storage write errors
      }
    }
    return clamped;
  };

  applyWidth(currentWidth);

  let dragging = false;
  let activePointerId = null;

  const endDrag = () => {
    if (!dragging) return;
    dragging = false;
    resizer.classList.remove("is-dragging");
    document.body.classList.remove("is-resizing-pane");
    if (activePointerId !== null && resizer.hasPointerCapture?.(activePointerId)) {
      resizer.releasePointerCapture(activePointerId);
    }
    activePointerId = null;
    applyWidth(currentWidth, { persist: true });
  };

  resizer.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    dragging = true;
    activePointerId = e.pointerId;
    resizer.classList.add("is-dragging");
    document.body.classList.add("is-resizing-pane");
    resizer.setPointerCapture?.(e.pointerId);
  });

  resizer.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    const rect = workspace.getBoundingClientRect();
    applyWidth(e.clientX - rect.left);
  });

  resizer.addEventListener("pointerup", endDrag);
  resizer.addEventListener("pointercancel", endDrag);

  resizer.addEventListener("dblclick", () => {
    applyWidth(DEFAULT_LEFT_PANE_WIDTH, { persist: true });
  });

  resizer.addEventListener("keydown", (e) => {
    const step = e.shiftKey ? 48 : 16;
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      applyWidth(currentWidth - step, { persist: true });
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      applyWidth(currentWidth + step, { persist: true });
    } else if (e.key === "Home") {
      e.preventDefault();
      applyWidth(MIN_LEFT_PANE_WIDTH, { persist: true });
    } else if (e.key === "End") {
      e.preventDefault();
      applyWidth(MAX_LEFT_PANE_WIDTH, { persist: true });
    } else if (e.key === "Enter" || e.key === "0") {
      e.preventDefault();
      applyWidth(DEFAULT_LEFT_PANE_WIDTH, { persist: true });
    }
  });

  window.addEventListener("resize", () => applyWidth(currentWidth));
}

async function init() {
  initPaneResizer();
  render();
  try {
    await app.connect();
    state.caps = getSurfaceCapabilities(app.getHostCapabilities());
    applyHostContext(app.getHostContext());
    await Promise.all([loadProjectsAndPrefs(), refreshAll()]);
    scheduleNextPoll();
  } catch (err) {
    state.error = err && err.message ? err.message : String(err);
    render();
  }
}

void init();
