"use strict";

const crypto = require("crypto");
const fs = require("fs");
const http = require("http");
const os = require("os");
const path = require("path");

let vscode = null;
try {
  vscode = require("vscode");
} catch {
  vscode = null;
}

const SESSION_LINK_RE = /\[([^\]]+)\]\(#(ses_[0-9a-f]{8})\)|#(ses_[0-9a-f]{8})/g;

function resolveUserPath(p) {
  if (!p) return "";
  if (p === "~") return os.homedir();
  if (p.startsWith("~/")) return path.join(os.homedir(), p.slice(2));
  return path.resolve(p);
}

function readHostInfo(stateDir) {
  const infoPath = path.join(resolveUserPath(stateDir || "~/.agy-sessions"), "host.json");
  if (!fs.existsSync(infoPath)) {
    return null;
  }
  try {
    const raw = fs.readFileSync(infoPath, "utf8");
    const parsed = JSON.parse(raw);
    if (!parsed || !parsed.port || !parsed.token) {
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

const DEFAULT_MODEL_OPTIONS = [
  { id: "gemini-4-neon-high", name: "Gemini 4 Neon (High)", group: "Gemini 4 Neon" },
  { id: "gemini-4-neon-medium", name: "Gemini 4 Neon (Medium)", group: "Gemini 4 Neon" },
  { id: "gemini-4-neon-low", name: "Gemini 4 Neon (Low)", group: "Gemini 4 Neon" },
  { id: "gemini-4-carbon-high", name: "Gemini 4 Carbon (High)", group: "Gemini 4 Carbon" },
  { id: "gemini-4-carbon-medium", name: "Gemini 4 Carbon (Medium)", group: "Gemini 4 Carbon" },
  { id: "gemini-4-carbon-low", name: "Gemini 4 Carbon (Low)", group: "Gemini 4 Carbon" },
  { id: "gemini-4-hydrogen-high", name: "Gemini 4 Hydrogen (High)", group: "Gemini 4 Hydrogen" },
  { id: "gemini-4-hydrogen-medium", name: "Gemini 4 Hydrogen (Medium)", group: "Gemini 4 Hydrogen" },
  { id: "gemini-4-hydrogen-low", name: "Gemini 4 Hydrogen (Low)", group: "Gemini 4 Hydrogen" },
  { id: "claude-opus-5-5-high", name: "Claude Opus 5.5 (High)", group: "Claude Opus" },
  { id: "claude-sonnet-5-5-high", name: "Claude Sonnet 5.5 (High)", group: "Claude Sonnet" },
];

function readCachedModels(stateDir) {
  const cachePath = path.join(resolveUserPath(stateDir || "~/.agy-sessions"), "models_cache.json");
  if (fs.existsSync(cachePath)) {
    try {
      const parsed = JSON.parse(fs.readFileSync(cachePath, "utf8"));
      if (parsed && Array.isArray(parsed.models) && parsed.models.length > 0) {
        return parsed.models;
      }
    } catch {
      // Ignore invalid cache file and fall back to defaults.
    }
  }
  return DEFAULT_MODEL_OPTIONS;
}

function postHostJson(hostInfo, endpoint, body) {
  return new Promise((resolve, reject) => {
    const data = JSON.stringify(body || {});
    const req = http.request(
      {
        hostname: "127.0.0.1",
        port: Number(hostInfo.port),
        path: endpoint,
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Content-Length": Buffer.byteLength(data),
          "X-Agy-Token": String(hostInfo.token),
        },
        timeout: 15000,
      },
      (res) => {
        const chunks = [];
        res.on("data", (chunk) => chunks.push(chunk));
        res.on("end", () => {
          const text = Buffer.concat(chunks).toString("utf8");
          try {
            const payload = JSON.parse(text || "{}");
            if (res.statusCode >= 400 || payload.ok === false) {
              reject(new Error(payload.error || `HTTP ${res.statusCode}`));
              return;
            }
            resolve(payload.result);
          } catch (err) {
            reject(err);
          }
        });
      }
    );
    req.on("timeout", () => {
      req.destroy(new Error("Host request timed out"));
    });
    req.on("error", reject);
    req.write(data);
    req.end();
  });
}

function buildSessionTree(sessions) {
  const list = Array.isArray(sessions) ? sessions : [];
  const byId = new Map();
  for (const s of list) {
    byId.set(s.id, s);
  }
  const roots = [];
  const childrenByParent = new Map();
  for (const s of list) {
    if (!s.parent_id || !byId.has(s.parent_id)) {
      roots.push(s);
    } else {
      if (!childrenByParent.has(s.parent_id)) {
        childrenByParent.set(s.parent_id, []);
      }
      childrenByParent.get(s.parent_id).push(s);
    }
  }
  roots.sort((a, b) => {
    const dt = Number(b.created_at || 0) - Number(a.created_at || 0);
    return dt !== 0 ? dt : String(b.id).localeCompare(String(a.id));
  });
  return roots.map((r) => {
    const kids = (childrenByParent.get(r.id) || []).slice().sort((a, b) => {
      const dt = Number(a.created_at || 0) - Number(b.created_at || 0);
      return dt !== 0 ? dt : String(a.id).localeCompare(String(b.id));
    });
    return { ...r, children: kids };
  });
}

function parseSessionLinks(text) {
  const src = String(text || "");
  const out = [];
  const re = new RegExp(SESSION_LINK_RE.source, "g");
  let lastIdx = 0;
  let match;
  while ((match = re.exec(src)) !== null) {
    if (match.index > lastIdx) {
      out.push({ type: "text", text: src.slice(lastIdx, match.index) });
    }
    if (match[1] && match[2]) {
      out.push({ type: "link", label: match[1], sessionId: match[2] });
    } else if (match[3]) {
      out.push({ type: "link", label: `#${match[3]}`, sessionId: match[3] });
    }
    lastIdx = re.lastIndex;
  }
  if (lastIdx < src.length) {
    out.push({ type: "text", text: src.slice(lastIdx) });
  }
  return out;
}

function buildWebviewHtml(nonce) {
  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-${nonce}';" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Nested Sessions</title>
  <style>
    :root {
      --border: var(--vscode-panel-border, rgba(128,128,128,0.25));
      --muted: var(--vscode-descriptionForeground, #888);
      --card-bg: var(--vscode-sideBarSectionHeader-background, rgba(128,128,128,0.08));
      --hover-bg: var(--vscode-list-hoverBackground, rgba(128,128,128,0.14));
      --active-bg: var(--vscode-list-activeSelectionBackground, rgba(64,128,255,0.22));
      --active-fg: var(--vscode-list-activeSelectionForeground, inherit);
    }
    * { box-sizing: border-box; }
    [hidden] { display: none !important; }
    html, body {
      margin: 0;
      padding: 0;
      height: 100%;
      color: var(--vscode-foreground);
      background: var(--vscode-sideBar-background);
      font-family: var(--vscode-font-family);
      font-size: var(--vscode-font-size, 13px);
    }
    .app {
      display: flex;
      flex-direction: column;
      height: 100%;
      overflow: hidden;
    }
    .sr-only {
      position: absolute;
      width: 1px;
      height: 1px;
      padding: 0;
      margin: -1px;
      overflow: hidden;
      clip: rect(0, 0, 0, 0);
      white-space: nowrap;
      border: 0;
    }
    .topbar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      padding: 8px 10px;
      border-bottom: 1px solid var(--border);
      flex-shrink: 0;
    }
    .status-pill {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-size: 11px;
      font-weight: 600;
      padding: 2px 8px;
      border-radius: 999px;
      background: var(--card-bg);
      border: 1px solid var(--border);
    }
    .dot {
      width: 7px;
      height: 7px;
      border-radius: 50%;
      background: var(--vscode-testing-iconFailed, #f14c4c);
    }
    .dot.online {
      background: var(--vscode-testing-iconPassed, #3fb950);
    }
    .toolbar-actions {
      display: flex;
      gap: 4px;
    }
    button {
      font-family: inherit;
      font-size: 12px;
      cursor: pointer;
      border-radius: 4px;
      border: 1px solid transparent;
      padding: 3px 8px;
      color: var(--vscode-button-foreground);
      background: var(--vscode-button-background);
    }
    button:hover:not(:disabled) {
      background: var(--vscode-button-hoverBackground);
    }
    button.secondary {
      color: var(--vscode-button-secondaryForeground, var(--vscode-foreground));
      background: var(--vscode-button-secondaryBackground, var(--card-bg));
      border-color: var(--border);
    }
    button.danger {
      background: var(--vscode-inputValidation-errorBackground, #5a1d1d);
      color: var(--vscode-errorForeground, #fff);
      border-color: var(--vscode-inputValidation-errorBorder, #be1100);
    }
    button:disabled {
      opacity: 0.55;
      cursor: default;
    }
    .scroll-pane {
      flex: 1;
      overflow-y: auto;
      padding: 8px 10px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .section-title {
      font-size: 11px;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--muted);
      margin-bottom: 4px;
    }
    .card {
      background: var(--card-bg);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 8px;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .card-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      font-weight: 600;
    }
    .card-meta {
      font-size: 11px;
      color: var(--muted);
      word-break: break-word;
    }
    .card-actions {
      display: flex;
      gap: 6px;
      flex-wrap: wrap;
    }
    .session-list {
      display: flex;
      flex-direction: column;
      gap: 3px;
    }
    .session-row {
      display: flex;
      flex-direction: column;
      gap: 2px;
      width: 100%;
      text-align: left;
      background: transparent;
      color: inherit;
      border: 1px solid transparent;
      border-radius: 5px;
      padding: 6px 8px;
    }
    .session-row:hover {
      background: var(--hover-bg);
    }
    .session-row.selected {
      background: var(--active-bg);
      color: var(--active-fg);
      border-color: var(--border);
    }
    .session-row.is-child {
      padding-left: 20px;
      border-left: 2px solid var(--border);
    }
    .row-top {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      min-width: 0;
    }
    .row-title {
      font-weight: 600;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .row-sub {
      display: flex;
      align-items: center;
      gap: 6px;
      font-size: 11px;
      color: var(--muted);
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .badge {
      font-size: 10px;
      padding: 1px 6px;
      border-radius: 999px;
      border: 1px solid var(--border);
      background: var(--card-bg);
      flex-shrink: 0;
    }
    .badge-running { border-color: #3fb950; color: #3fb950; }
    .badge-proposed { border-color: #d29922; color: #d29922; }
    .badge-failed { border-color: #f85149; color: #f85149; }
    .detail-pane {
      border-top: 1px solid var(--border);
      padding-top: 8px;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .detail-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
    }
    .transcript {
      display: flex;
      flex-direction: column;
      gap: 6px;
      max-height: 320px;
      overflow-y: auto;
    }
    .msg {
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 6px 8px;
      background: var(--card-bg);
      display: flex;
      flex-direction: column;
      gap: 3px;
    }
    .msg-role {
      font-size: 10px;
      font-weight: 700;
      text-transform: uppercase;
      color: var(--muted);
    }
    .msg-body {
      white-space: pre-wrap;
      word-break: break-word;
      line-height: 1.4;
    }
    .session-link {
      display: inline;
      padding: 0 4px;
      margin: 0 1px;
      border-radius: 3px;
      border: 1px solid var(--border);
      background: transparent;
      color: var(--vscode-textLink-foreground, #4ea1ff);
      font-size: inherit;
      font-weight: 600;
    }
    .session-link:hover {
      text-decoration: underline;
      background: var(--hover-bg);
    }
    .composer {
      border-top: 1px solid var(--border);
      padding: 8px 10px;
      display: flex;
      flex-direction: column;
      gap: 6px;
      flex-shrink: 0;
    }
    #msg-input {
      field-sizing: content;
      height: auto;
      width: 100%;
      min-block-size: 2lh;
      max-block-size: 8lh;
      align-self: start;
      box-sizing: border-box;
      resize: none;
      padding: 6px 8px;
      border-radius: 4px;
      border: 1px solid var(--vscode-input-border, var(--border));
      background: var(--vscode-input-background);
      color: var(--vscode-input-foreground, var(--vscode-foreground));
      font-family: inherit;
      font-size: inherit;
      line-height: 1.4;
    }
    .composer-footer {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }
    .target-tag {
      font-size: 11px;
      color: var(--muted);
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .empty {
      color: var(--muted);
      font-size: 12px;
      padding: 12px 4px;
    }
    .error-banner {
      padding: 6px 8px;
      border-radius: 5px;
      font-size: 12px;
      background: var(--vscode-inputValidation-errorBackground, #5a1d1d);
      border: 1px solid var(--vscode-inputValidation-errorBorder, #be1100);
    }
  </style>
</head>
<body>
  <div class="app">
    <div class="topbar">
      <span class="status-pill"><span id="host-dot" class="dot"></span><span id="host-label">离线</span></span>
      <div class="toolbar-actions">
        <button type="button" id="start-host-btn" class="secondary">启动 Host</button>
        <button type="button" id="create-root-btn">+ 新建</button>
        <button type="button" id="refresh-btn" class="secondary">刷新</button>
      </div>
    </div>

    <div class="scroll-pane">
      <div id="error-box" class="error-banner" hidden></div>
      <section id="pending-section" hidden>
        <div class="section-title">待确认</div>
        <div id="pending-list" class="session-list"></div>
      </section>

      <section>
        <div class="section-title">会话</div>
        <div id="session-list" class="session-list"></div>
      </section>

      <section id="detail-section" class="detail-pane" hidden>
        <div class="detail-head">
          <div>
            <strong id="detail-title"></strong>
            <span id="detail-id" class="card-meta"></span>
          </div>
          <button type="button" id="stop-btn" class="danger" hidden>停止</button>
        </div>
        <div id="detail-meta" class="card-meta"></div>
        <div id="transcript" class="transcript"></div>
      </section>
    </div>

    <form id="composer-form" class="composer">
      <label for="msg-input" class="sr-only">发送消息</label>
      <textarea id="msg-input" rows="1" placeholder="输入消息…"></textarea>
      <div class="composer-footer">
        <span id="composer-target" class="target-tag"></span>
        <button type="submit" id="send-btn">发送</button>
      </div>
    </form>
  </div>

  <script nonce="${nonce}">
    const vscode = acquireVsCodeApi();
    const state = {
      online: false,
      host: null,
      sessions: [],
      pendingPermissions: [],
      selectedSessionId: null,
      transcript: [],
      error: null,
    };

    const LINK_RE = ${JSON.stringify(SESSION_LINK_RE.source)};

    function parseLinks(text) {
      const src = String(text || "");
      const out = [];
      const re = new RegExp(LINK_RE, "g");
      let last = 0;
      let m;
      while ((m = re.exec(src)) !== null) {
        if (m.index > last) {
          out.push({ type: "text", text: src.slice(last, m.index) });
        }
        if (m[1] && m[2]) {
          out.push({ type: "link", label: m[1], sessionId: m[2] });
        } else if (m[3]) {
          out.push({ type: "link", label: "#" + m[3], sessionId: m[3] });
        }
        last = re.lastIndex;
      }
      if (last < src.length) {
        out.push({ type: "text", text: src.slice(last) });
      }
      return out;
    }

    function appendLinkedText(container, text) {
      for (const tok of parseLinks(text)) {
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

    function selectSession(sessionId) {
      state.selectedSessionId = sessionId;
      vscode.postMessage({ type: "selectSession", sessionId });
      render();
    }

    function buildTree(sessions) {
      const byId = new Map();
      for (const s of sessions) byId.set(s.id, s);
      const roots = [];
      const kids = new Map();
      for (const s of sessions) {
        if (!s.parent_id || !byId.has(s.parent_id)) {
          roots.push(s);
        } else {
          if (!kids.has(s.parent_id)) kids.set(s.parent_id, []);
          kids.get(s.parent_id).push(s);
        }
      }
      roots.sort((a, b) => Number(b.created_at || 0) - Number(a.created_at || 0));
      return roots.map((r) => ({
        ...r,
        children: (kids.get(r.id) || []).slice().sort((a, b) => Number(a.created_at || 0) - Number(b.created_at || 0)),
      }));
    }

    function renderPending() {
      const sec = document.getElementById("pending-section");
      const list = document.getElementById("pending-list");
      list.textContent = "";
      const proposals = state.sessions.filter((s) => s.state === "proposed");
      const perms = state.pendingPermissions || [];
      if (proposals.length === 0 && perms.length === 0) {
        sec.hidden = true;
        return;
      }
      sec.hidden = false;

      for (const p of perms) {
        const card = document.createElement("div");
        card.className = "card";
        const head = document.createElement("div");
        head.className = "card-head";
        head.textContent = "工具授权 · " + p.session_id;
        const meta = document.createElement("div");
        meta.className = "card-meta";
        meta.textContent = p.title || p.kind || p.id;
        const actions = document.createElement("div");
        actions.className = "card-actions";

        const allowBtn = document.createElement("button");
        allowBtn.type = "button";
        allowBtn.textContent = "批准";
        allowBtn.addEventListener("click", () => {
          vscode.postMessage({ type: "resolvePermission", requestId: p.id, decision: "allow" });
        });
        const rejectBtn = document.createElement("button");
        rejectBtn.type = "button";
        rejectBtn.className = "danger";
        rejectBtn.textContent = "拒绝";
        rejectBtn.addEventListener("click", () => {
          vscode.postMessage({ type: "resolvePermission", requestId: p.id, decision: "reject" });
        });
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
        const badge = document.createElement("span");
        badge.className = "badge badge-proposed";
        badge.textContent = prop.initiation;
        head.append(titleSpan, badge);

        const meta = document.createElement("div");
        meta.className = "card-meta";
        meta.textContent = (prop.pending_prompt || prop.id).slice(0, 140);

        const actions = document.createElement("div");
        actions.className = "card-actions";
        const openBtn = document.createElement("button");
        openBtn.type = "button";
        openBtn.textContent = prop.initiation === "offer" ? "新会话" : "打开";
        openBtn.addEventListener("click", () => {
          vscode.postMessage({ type: "resolveProposal", proposalId: prop.id, choice: "new" });
        });
        actions.appendChild(openBtn);

        if (prop.initiation === "offer") {
          const hereBtn = document.createElement("button");
          hereBtn.type = "button";
          hereBtn.className = "secondary";
          hereBtn.textContent = "在这里做";
          hereBtn.addEventListener("click", () => {
            vscode.postMessage({ type: "resolveProposal", proposalId: prop.id, choice: "here" });
          });
          actions.appendChild(hereBtn);
        } else {
          const dismissBtn = document.createElement("button");
          dismissBtn.type = "button";
          dismissBtn.className = "secondary";
          dismissBtn.textContent = "撤回";
          dismissBtn.addEventListener("click", () => {
            vscode.postMessage({ type: "dismissProposal", proposalId: prop.id });
          });
          actions.appendChild(dismissBtn);
        }
        card.append(head, meta, actions);
        list.appendChild(card);
      }
    }

    function makeSessionRow(s, isChild) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "session-row" + (isChild ? " is-child" : "") + (state.selectedSessionId === s.id ? " selected" : "");
      btn.addEventListener("click", () => selectSession(s.id));

      const top = document.createElement("div");
      top.className = "row-top";
      const title = document.createElement("span");
      title.className = "row-title";
      title.textContent = s.title;
      const badge = document.createElement("span");
      badge.className = "badge badge-" + s.state;
      badge.textContent = s.state;
      top.append(title, badge);

      const sub = document.createElement("div");
      sub.className = "row-sub";
      const branch = s.worktree && s.worktree.branch ? " · " + s.worktree.branch : "";
      const rep = s.last_report ? " · " + s.last_report : "";
      sub.textContent = "#" + s.id + branch + rep;

      btn.append(top, sub);
      return btn;
    }

    function render() {
      const dot = document.getElementById("host-dot");
      const label = document.getElementById("host-label");
      const startBtn = document.getElementById("start-host-btn");
      const createBtn = document.getElementById("create-root-btn");
      dot.className = state.online ? "dot online" : "dot";
      label.textContent = state.online && state.host ? "在线 :" + state.host.port : "离线";
      startBtn.hidden = state.online;
      createBtn.disabled = !state.online;

      const errBox = document.getElementById("error-box");
      if (state.error) {
        errBox.hidden = false;
        errBox.textContent = state.error;
      } else {
        errBox.hidden = true;
      }

      renderPending();

      const listEl = document.getElementById("session-list");
      listEl.textContent = "";
      const tree = buildTree(state.sessions);
      if (tree.length === 0) {
        const empty = document.createElement("div");
        empty.className = "empty";
        empty.textContent = state.online ? "暂无会话" : "Host 未运行";
        listEl.appendChild(empty);
      } else {
        for (const root of tree) {
          listEl.appendChild(makeSessionRow(root, false));
          for (const kid of root.children) {
            listEl.appendChild(makeSessionRow(kid, true));
          }
        }
      }

      const selected = state.sessions.find((s) => s.id === state.selectedSessionId) || null;
      const detailSec = document.getElementById("detail-section");
      const targetEl = document.getElementById("composer-target");
      const sendBtn = document.getElementById("send-btn");
      const msgInput = document.getElementById("msg-input");

      if (!selected) {
        detailSec.hidden = true;
        targetEl.textContent = "未选择会话";
        sendBtn.disabled = true;
        msgInput.disabled = true;
        return;
      }

      detailSec.hidden = false;
      document.getElementById("detail-title").textContent = selected.title;
      document.getElementById("detail-id").textContent = " #" + selected.id;
      const stopBtn = document.getElementById("stop-btn");
      stopBtn.hidden = selected.state !== "running";
      const wtBranch = selected.worktree && selected.worktree.branch ? " · branch=" + selected.worktree.branch : "";
      document.getElementById("detail-meta").textContent = selected.state + wtBranch + " · " + selected.cwd;

      const txEl = document.getElementById("transcript");
      txEl.textContent = "";
      for (const ev of state.transcript || []) {
        const msg = document.createElement("div");
        msg.className = "msg";
        const role = document.createElement("div");
        role.className = "msg-role";
        role.textContent = ev.role + " · turn " + ev.turn_id;
        const body = document.createElement("div");
        body.className = "msg-body";
        appendLinkedText(body, ev.text);
        msg.append(role, body);
        txEl.appendChild(msg);
      }

      const canSend = state.online && selected.state !== "dismissed" && selected.state !== "archived";
      targetEl.textContent = selected.title + " (#" + selected.id + ")";
      sendBtn.disabled = !canSend;
      msgInput.disabled = !canSend;
    }

    document.getElementById("refresh-btn").addEventListener("click", () => {
      vscode.postMessage({ type: "refresh" });
    });
    document.getElementById("start-host-btn").addEventListener("click", () => {
      vscode.postMessage({ type: "startHost" });
    });
    document.getElementById("create-root-btn").addEventListener("click", () => {
      vscode.postMessage({ type: "createRoot" });
    });
    document.getElementById("stop-btn").addEventListener("click", () => {
      if (state.selectedSessionId) {
        vscode.postMessage({ type: "cancelSession", sessionId: state.selectedSessionId });
      }
    });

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
      if (!text || !state.selectedSessionId) return;
      vscode.postMessage({ type: "sendMessage", sessionId: state.selectedSessionId, message: text });
      msgInput.value = "";
    });

    window.addEventListener("message", (event) => {
      const data = event.data;
      if (!data || data.type !== "state") return;
      state.online = Boolean(data.online);
      state.host = data.host || null;
      state.sessions = data.sessions || [];
      state.pendingPermissions = data.pendingPermissions || [];
      state.selectedSessionId = data.selectedSessionId || null;
      state.transcript = data.transcript || [];
      state.error = data.error || null;
      render();
    });

    vscode.postMessage({ type: "ready" });
  </script>
</body>
</html>`;
}

class NestedSessionsViewProvider {
  constructor(context) {
    this.context = context;
    this.view = null;
    this.selectedSessionId = null;
    this.pollTimer = null;
  }

  getConfig() {
    const cfg = vscode.workspace.getConfiguration("agyNestedSessions");
    return {
      stateDir: cfg.get("stateDir", "~/.agy-sessions"),
      pollIntervalMs: Math.max(800, Number(cfg.get("pollIntervalMs", 2000))),
      pythonPath: cfg.get("pythonPath", "python3"),
      repoPath: resolveUserPath(cfg.get("repoPath", "~/agy-nested-sessions")),
    };
  }

  resolveWebviewView(webviewView) {
    this.view = webviewView;
    webviewView.webview.options = { enableScripts: true };
    const nonce = crypto.randomBytes(16).toString("hex");
    webviewView.webview.html = buildWebviewHtml(nonce);

    webviewView.webview.onDidReceiveMessage(async (msg) => {
      await this.handleMessage(msg);
    });
    webviewView.onDidDispose(() => {
      if (this.pollTimer) {
        clearInterval(this.pollTimer);
        this.pollTimer = null;
      }
      this.view = null;
    });

    const { pollIntervalMs } = this.getConfig();
    this.pollTimer = setInterval(() => {
      if (webviewView.visible) {
        void this.refresh();
      }
    }, pollIntervalMs);
  }

  async handleMessage(msg) {
    if (!msg || typeof msg !== "object") return;
    try {
      if (msg.type === "ready" || msg.type === "refresh") {
        await this.refresh();
      } else if (msg.type === "selectSession") {
        this.selectedSessionId = msg.sessionId || null;
        await this.refresh();
      } else if (msg.type === "startHost") {
        this.startHostTerminal();
      } else if (msg.type === "createRoot") {
        await this.promptCreateRoot();
      } else if (msg.type === "sendMessage") {
        await this.post("/user/send", { to: msg.sessionId, message: msg.message });
        await this.refresh();
      } else if (msg.type === "cancelSession") {
        await this.post("/user/cancel", { session_id: msg.sessionId });
        await this.refresh();
      } else if (msg.type === "resolveProposal") {
        await this.post("/user/resolve_proposal", {
          proposal_id: msg.proposalId,
          choice: msg.choice,
        });
        await this.refresh();
      } else if (msg.type === "dismissProposal") {
        await this.post("/user/dismiss", { proposal_id: msg.proposalId });
        await this.refresh();
      } else if (msg.type === "resolvePermission") {
        await this.post("/user/permission", {
          request_id: msg.requestId,
          decision: msg.decision,
        });
        await this.refresh();
      }
    } catch (err) {
      await this.refresh(err.message || String(err));
    }
  }

  async post(endpoint, body) {
    const { stateDir } = this.getConfig();
    const hostInfo = readHostInfo(stateDir);
    if (!hostInfo) {
      throw new Error("SessionHost 未运行");
    }
    return postHostJson(hostInfo, endpoint, body);
  }

  startHostTerminal() {
    const { pythonPath, repoPath, stateDir } = this.getConfig();
    const resolvedStateDir = resolveUserPath(stateDir);
    const term = vscode.window.createTerminal({
      name: "SessionHost",
      cwd: repoPath,
      env: { PYTHONPATH: repoPath },
    });
    term.show();
    term.sendText(`${pythonPath} -m agy_sessions.cli --state-dir "${resolvedStateDir}" host`);
    setTimeout(() => void this.refresh(), 1200);
  }

  async promptCreateRoot() {
    const title = await vscode.window.showInputBox({ prompt: "根会话标题" });
    if (!title || !title.trim()) return;

    const folders = vscode.workspace.workspaceFolders || [];
    const folderItems = folders.map((f) => ({
      label: f.name || path.basename(f.uri.fsPath),
      description: f.uri.fsPath,
      cwd: f.uri.fsPath,
    }));
    folderItems.push({ label: "浏览文件夹…", description: "打开目录选择框", action: "browse" });
    const pickedFolder = await vscode.window.showQuickPick(folderItems, { placeHolder: "选择工作目录" });
    if (!pickedFolder) return;

    let cwd = pickedFolder.cwd;
    if (pickedFolder.action === "browse") {
      const selected = await vscode.window.showOpenDialog({
        canSelectFolders: true,
        canSelectFiles: false,
        canSelectMany: false,
        defaultUri: folders[0] ? folders[0].uri : undefined,
        openLabel: "选择目录",
      });
      if (!selected || selected.length === 0) return;
      cwd = selected[0].fsPath;
    }

    const { stateDir } = this.getConfig();
    const modelItems = [
      { label: "跟随默认模型", model: null },
      ...readCachedModels(stateDir).map((m) => ({
        label: m.name || m.id,
        description: m.id,
        model: m.id,
      })),
    ];
    const pickedModel = await vscode.window.showQuickPick(modelItems, { placeHolder: "选择模型" });
    if (!pickedModel) return;

    const prompt = (await vscode.window.showInputBox({ prompt: "初始任务（可选）" })) || "";
    const created = await this.post("/user/create_root", {
      title: title.trim(),
      cwd: cwd || os.homedir(),
      prompt,
      model: pickedModel.model || undefined,
    });
    if (created && created.id) {
      this.selectedSessionId = created.id;
    }
    await this.refresh();
  }

  async refresh(errorMsg = null) {
    if (!this.view) return;
    const { stateDir } = this.getConfig();
    const hostInfo = readHostInfo(stateDir);
    if (!hostInfo) {
      this.view.webview.postMessage({
        type: "state",
        online: false,
        host: null,
        sessions: [],
        pendingPermissions: [],
        selectedSessionId: null,
        transcript: [],
        error: errorMsg,
      });
      return;
    }

    try {
      const snap = await postHostJson(hostInfo, "/user/snapshot", {});
      const sessions = snap.sessions || [];
      if (!this.selectedSessionId || !sessions.some((s) => s.id === this.selectedSessionId)) {
        const tree = buildSessionTree(sessions);
        this.selectedSessionId = tree.length > 0 ? tree[0].id : null;
      }
      let transcript = [];
      if (this.selectedSessionId) {
        const tx = await postHostJson(hostInfo, "/user/transcript", {
          session_id: this.selectedSessionId,
          limit: 80,
        });
        transcript = tx.events || [];
      }
      this.view.webview.postMessage({
        type: "state",
        online: true,
        host: snap.host || { port: hostInfo.port },
        sessions,
        pendingPermissions: snap.pending_permissions || [],
        selectedSessionId: this.selectedSessionId,
        transcript,
        error: errorMsg,
      });
    } catch (err) {
      this.view.webview.postMessage({
        type: "state",
        online: false,
        host: null,
        sessions: [],
        pendingPermissions: [],
        selectedSessionId: null,
        transcript: [],
        error: errorMsg || err.message || String(err),
      });
    }
  }
}

function activate(context) {
  const provider = new NestedSessionsViewProvider(context);
  context.subscriptions.push(
    vscode.window.registerWebviewViewProvider("agyNestedSessions.panel", provider),
    vscode.commands.registerCommand("agyNestedSessions.refresh", () => provider.refresh()),
    vscode.commands.registerCommand("agyNestedSessions.startHost", () => provider.startHostTerminal()),
    vscode.commands.registerCommand("agyNestedSessions.createRoot", () => provider.promptCreateRoot())
  );
}

function deactivate() {}

module.exports = {
  activate,
  deactivate,
  buildSessionTree,
  parseSessionLinks,
  buildWebviewHtml,
  readHostInfo,
  readCachedModels,
  postHostJson,
  resolveUserPath,
  NestedSessionsViewProvider,
};
