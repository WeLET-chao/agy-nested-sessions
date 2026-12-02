"use strict";

const assert = require("assert");
const fs = require("fs");
const Module = require("module");
const os = require("os");
const path = require("path");

const registeredViews = [];
const registeredCommands = [];
const quickPickQueue = [
  { label: "浏览文件夹…", action: "browse" },
  { label: "gemini-4-hydrogen-low", model: "gemini-4-hydrogen-low" },
];

const mockVscode = {
  workspace: {
    workspaceFolders: [{ name: "ws", uri: { fsPath: "/tmp/ws" } }],
    getConfiguration: () => ({
      get: (_k, def) => def,
    }),
  },
  window: {
    registerWebviewViewProvider: (id, provider) => {
      registeredViews.push({ id, provider });
      return { dispose() {} };
    },
    createTerminal: () => ({ show() {}, sendText() {} }),
    showInputBox: async () => "Demo Root",
    showQuickPick: async () => quickPickQueue.shift(),
    showOpenDialog: async () => [{ fsPath: "/tmp/picked-repo" }],
  },
  commands: {
    registerCommand: (id, fn) => {
      registeredCommands.push({ id, fn });
      return { dispose() {} };
    },
  },
};

const origLoad = Module._load;
Module._load = function (request, parent, isMain) {
  if (request === "vscode") return mockVscode;
  return origLoad.apply(this, arguments);
};

const ext = require(path.join(__dirname, "..", "extension.js"));

// 1. Test buildSessionTree ordering (roots newest first, children oldest first)
const tree = ext.buildSessionTree([
  { id: "ses_11111111", parent_id: null, created_at: 10 },
  { id: "ses_22222222", parent_id: null, created_at: 20 },
  { id: "ses_aaaaaaaa", parent_id: "ses_22222222", created_at: 25 },
  { id: "ses_bbbbbbbb", parent_id: "ses_22222222", created_at: 21 },
]);
assert.strictEqual(tree.length, 2);
assert.strictEqual(tree[0].id, "ses_22222222");
assert.deepStrictEqual(
  tree[0].children.map((c) => c.id),
  ["ses_bbbbbbbb", "ses_aaaaaaaa"]
);

// 2. Test parseSessionLinks (markdown links, bare links, and XSS literal preservation)
const tokens = ext.parseSessionLinks(
  "请看 [DRAM 立项](#ses_1234abcd) 与 #ses_deadbeef，以及 <script>alert(1)</script>。"
);
assert.deepStrictEqual(tokens, [
  { type: "text", text: "请看 " },
  { type: "link", label: "DRAM 立项", sessionId: "ses_1234abcd" },
  { type: "text", text: " 与 " },
  { type: "link", label: "#ses_deadbeef", sessionId: "ses_deadbeef" },
  { type: "text", text: "，以及 <script>alert(1)</script>。" },
]);

// 3. Test buildWebviewHtml CSP, nonce, IME guard, field-sizing, label
const html = ext.buildWebviewHtml("testnonce123");
assert(html.includes("script-src 'nonce-testnonce123';"));
assert(html.includes('<script nonce="testnonce123">'));
assert(html.includes("field-sizing: content;"));
assert(html.includes("!event.isComposing && event.keyCode !== 229"));
assert(html.includes('<label for="msg-input" class="sr-only">'));
assert(html.includes('<button type="submit" id="send-btn">'));

// 4. Test activate() registration
const ctx = { subscriptions: [] };
ext.activate(ctx);
assert.strictEqual(registeredViews.length, 1);
assert.strictEqual(registeredViews[0].id, "agyNestedSessions.panel");
assert.deepStrictEqual(
  registeredCommands.map((c) => c.id),
  [
    "agyNestedSessions.refresh",
    "agyNestedSessions.startHost",
    "agyNestedSessions.createRoot",
  ]
);
assert.strictEqual(ctx.subscriptions.length, 4);

// 5. Test promptCreateRoot folder dialog + model quick pick
(async () => {
  const posted = [];
  const provider = registeredViews[0].provider;
  provider.post = async (endpoint, body) => {
    posted.push({ endpoint, body });
    return { id: "ses_newroot1" };
  };
  await provider.promptCreateRoot();
  assert.strictEqual(posted.length, 1);
  assert.strictEqual(posted[0].endpoint, "/user/create_root");
  assert.strictEqual(posted[0].body.cwd, "/tmp/picked-repo");
  assert.strictEqual(posted[0].body.model, "gemini-4-hydrogen-low");
  assert.strictEqual(provider.selectedSessionId, "ses_newroot1");

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "agy-ext-models-"));
  fs.writeFileSync(
    path.join(tmpDir, "models_cache.json"),
    JSON.stringify({ models: [{ id: "gemini-4-neon-high", name: "Gemini 4 Neon (High)", group: "Gemini 4 Neon" }] })
  );
  const cached = ext.readCachedModels(tmpDir);
  assert.strictEqual(cached.length, 1);
  assert.strictEqual(cached[0].id, "gemini-4-neon-high");
  fs.rmSync(tmpDir, { recursive: true, force: true });

  console.log("IDE_EXTENSION_TESTS_PASSED");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
