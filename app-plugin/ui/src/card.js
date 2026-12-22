import {
  App,
  applyDocumentTheme,
  applyHostFonts,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";
import {
  canPinSessionRef,
  createActionQueue,
  formatSessionRefContext,
  formatSessionState,
  getSurfaceCapabilities,
  shouldPollInlineCard,
} from "./helpers.js";

const app = new App({ name: "Nested Session Card", version: "0.1.0" }, {});
const actionQueue = createActionQueue();

const state = {
  targetId: null,
  session: null,
  created: null,
  pendingPermissions: [],
  pinned: false,
  loading: true,
  error: null,
  caps: {
    canMessage: false,
    canUpdateContext: false,
    canCallServerTool: true,
  },
};

let pollTimer = null;
let pollInFlight = false;

function stopPolling() {
  if (pollTimer) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
}

function schedulePoll() {
  stopPolling();
  if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
  if (!state.targetId || !shouldPollInlineCard(state.session, state.pendingPermissions)) return;
  pollTimer = setTimeout(() => {
    void refreshSnapshot();
  }, 3000);
}

function applySnapshot(snap) {
  if (!snap || typeof snap !== "object") return;
  if (snap.created && typeof snap.created === "object") {
    state.created = snap.created;
  }
  const focusId =
    snap.focus_session_id ||
    (snap.created && (snap.created.session_id || snap.created.proposal_id)) ||
    state.targetId;
  if (focusId) state.targetId = String(focusId);

  const sessions = Array.isArray(snap.sessions) ? snap.sessions : [];
  if (state.targetId) {
    const found = sessions.find((s) => s && s.id === state.targetId && (s.host_id || "local") === "local") ||
      sessions.find((s) => s && s.id === state.targetId);
    if (found) state.session = found;
  }
  const perms = Array.isArray(snap.pending_permissions) ? snap.pending_permissions : [];
  state.pendingPermissions = state.targetId
    ? perms.filter((p) => p && p.session_id === state.targetId)
    : [];
  state.loading = false;
}

async function callAppTool(name, args) {
  const res = await app.callServerTool({ name, arguments: args || {} });
  if (res && res.isError) {
    const msg = (res.content || []).map((c) => c.text || "").join("\n") || `${name} failed`;
    throw new Error(msg);
  }
  return res ? res.structuredContent || null : null;
}

async function refreshSnapshot() {
  if (pollInFlight || !state.targetId) return;
  pollInFlight = true;
  try {
    const snap = await callAppTool("app_get_snapshot", {});
    if (snap) applySnapshot(snap);
    state.error = null;
  } catch (err) {
    state.error = err && err.message ? err.message : String(err);
  } finally {
    pollInFlight = false;
    render();
    schedulePoll();
  }
}

function runAction(fn) {
  return actionQueue.enqueue(async () => {
    state.error = null;
    render();
    try {
      const snap = await fn();
      if (snap && Array.isArray(snap.sessions)) applySnapshot(snap);
    } catch (err) {
      state.error = err && err.message ? err.message : String(err);
    } finally {
      render();
      schedulePoll();
    }
  });
}

function togglePin(sess) {
  if (!sess || !canPinSessionRef(sess, state.caps)) return;
  void runAction(async () => {
    if (state.pinned) {
      await app.updateModelContext({ content: [] });
      state.pinned = false;
    } else {
      const ctx = formatSessionRefContext(sess, sess.title || sess.id);
      await app.updateModelContext(ctx);
      state.pinned = true;
    }
  });
}

function render() {
  const root = document.getElementById("card-root");
  if (!root) return;
  root.textContent = "";

  const card = document.createElement("div");
  card.className = "inline-card";

  const sess = state.session;
  const created = state.created || {};

  if (!sess && state.loading) {
    const row = document.createElement("div");
    row.className = "card-row";
    const left = document.createElement("div");
    left.className = "card-main";
    const dot = document.createElement("span");
    dot.className = "state-dot is-starting";
    const title = document.createElement("span");
    title.className = "card-title";
    title.textContent = created.title || "正在创建子会话…";
    left.append(dot, title);
    row.appendChild(left);
    card.appendChild(row);
    root.appendChild(card);
    return;
  }

  const titleText = (sess && sess.title) || created.title || state.targetId || "子会话";
  const sessState = (sess && sess.state) || (created.status === "proposed" ? "proposed" : "starting");
  const branch = (sess && sess.worktree && sess.worktree.branch) || created.branch || "";
  const sid = (sess && sess.id) || state.targetId || "";
  const busy = actionQueue.isBusy();

  const topRow = document.createElement("div");
  topRow.className = "card-row";

  const main = document.createElement("div");
  main.className = "card-main";

  const dot = document.createElement("span");
  dot.className = `state-dot is-${sessState}`;

  const titleEl = document.createElement("span");
  titleEl.className = "card-title";
  titleEl.textContent = titleText;
  titleEl.title = titleText;

  const badge = document.createElement("span");
  badge.className = `state-tag is-${sessState}`;
  badge.textContent = formatSessionState(sessState, false);

  main.append(dot, titleEl, badge);

  const actions = document.createElement("div");
  actions.className = "card-actions";

  if (sess && sessState === "proposed") {
    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "primary";
    openBtn.disabled = busy;
    openBtn.textContent = "在新会话打开";
    openBtn.addEventListener("click", () =>
      runAction(() => callAppTool("app_resolve_proposal", { proposal_id: sess.id, choice: "new" }))
    );
    actions.appendChild(openBtn);

    if (sess.initiation === "offer") {
      const hereBtn = document.createElement("button");
      hereBtn.type = "button";
      hereBtn.className = "ghost";
      hereBtn.disabled = busy;
      hereBtn.textContent = "在这里做";
      hereBtn.addEventListener("click", () =>
        runAction(() => callAppTool("app_resolve_proposal", { proposal_id: sess.id, choice: "here" }))
      );
      actions.appendChild(hereBtn);
    } else {
      const dismissBtn = document.createElement("button");
      dismissBtn.type = "button";
      dismissBtn.className = "ghost";
      dismissBtn.disabled = busy;
      dismissBtn.textContent = "撤回";
      dismissBtn.addEventListener("click", () =>
        runAction(() => callAppTool("app_dismiss_proposal", { proposal_id: sess.id }))
      );
      actions.appendChild(dismissBtn);
    }
  } else if (sess) {
    if (canPinSessionRef(sess, state.caps)) {
      const pinBtn = document.createElement("button");
      pinBtn.type = "button";
      pinBtn.className = state.pinned ? "pin is-pinned" : "ghost";
      pinBtn.disabled = busy;
      pinBtn.textContent = state.pinned ? "已引用" : "引用";
      pinBtn.title = state.pinned ? "点击取消引用" : "附加到主对话框作为引用";
      pinBtn.addEventListener("click", () => togglePin(sess));
      actions.appendChild(pinBtn);
    }
    if (sessState === "running" || sessState === "starting") {
      const stopBtn = document.createElement("button");
      stopBtn.type = "button";
      stopBtn.className = "danger";
      stopBtn.disabled = busy;
      stopBtn.textContent = "停止";
      stopBtn.addEventListener("click", () =>
        runAction(() => callAppTool("app_cancel_session", { session_id: sess.id }))
      );
      actions.appendChild(stopBtn);
    }
  }

  topRow.append(main, actions);
  card.appendChild(topRow);

  const metaParts = [];
  if (sid) metaParts.push(`#${sid}`);
  if (branch) metaParts.push(branch);
  const summaryText = (sess && sess.last_report) || "";
  if (summaryText) metaParts.push(summaryText);

  if (metaParts.length > 0) {
    const meta = document.createElement("div");
    meta.className = "card-meta";
    const fullMeta = metaParts.join(" · ");
    meta.textContent = fullMeta;
    meta.title = fullMeta;
    card.appendChild(meta);
  }

  for (const perm of state.pendingPermissions) {
    const pRow = document.createElement("div");
    pRow.className = "perm-row";
    const pText = document.createElement("span");
    pText.className = "perm-text";
    pText.textContent = `工具授权 · ${perm.title || perm.kind || perm.id}`;
    pText.title = pText.textContent;
    const pBtns = document.createElement("div");
    pBtns.className = "card-actions";
    const allowBtn = document.createElement("button");
    allowBtn.type = "button";
    allowBtn.className = "primary";
    allowBtn.disabled = busy;
    allowBtn.textContent = "允许";
    allowBtn.addEventListener("click", () =>
      runAction(() => callAppTool("app_resolve_permission", { request_id: perm.id, decision: "allow" }))
    );
    const rejectBtn = document.createElement("button");
    rejectBtn.type = "button";
    rejectBtn.className = "danger";
    rejectBtn.disabled = busy;
    rejectBtn.textContent = "拒绝";
    rejectBtn.addEventListener("click", () =>
      runAction(() => callAppTool("app_resolve_permission", { request_id: perm.id, decision: "reject" }))
    );
    pBtns.append(allowBtn, rejectBtn);
    pRow.append(pText, pBtns);
    card.appendChild(pRow);
  }

  if (state.error) {
    const errEl = document.createElement("div");
    errEl.className = "card-error";
    errEl.textContent = state.error;
    card.appendChild(errEl);
  }

  root.appendChild(card);
}

function applyHostContext(ctx) {
  if (!ctx) return;
  if (ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx.styles && ctx.styles.variables) applyHostStyleVariables(ctx.styles.variables);
  if (ctx.styles && ctx.styles.css && ctx.styles.css.fonts) applyHostFonts(ctx.styles.css.fonts);
}

app.ontoolinput = (input) => {
  const args = (input && input.arguments) || {};
  if (args.title) {
    state.created = { ...(state.created || {}), title: String(args.title) };
  }
  render();
};

app.ontoolresult = (result) => {
  if (result && result.structuredContent) {
    applySnapshot(result.structuredContent);
    render();
    schedulePoll();
  }
};

app.ontoolcancelled = () => {
  stopPolling();
  state.loading = false;
  render();
};

app.onhostcontextchanged = (ctx) => {
  applyHostContext(ctx);
};

if (typeof document !== "undefined") {
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      if (state.targetId && shouldPollInlineCard(state.session, state.pendingPermissions)) {
        void refreshSnapshot();
      }
    } else {
      stopPolling();
    }
  });
}

async function init() {
  render();
  try {
    await app.connect();
    state.caps = getSurfaceCapabilities(app.getHostCapabilities());
    applyHostContext(app.getHostContext());
    render();
    schedulePoll();
  } catch (err) {
    state.error = err && err.message ? err.message : String(err);
    render();
  }
}

void init();
