import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { build } from "esbuild";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const outDir = path.join(__dirname, "dist");
fs.mkdirSync(outDir, { recursive: true });

const res = await build({
  entryPoints: [path.join(__dirname, "src", "app.js")],
  bundle: true,
  charset: "utf8",
  format: "iife",
  platform: "browser",
  target: ["es2022"],
  write: false,
  minify: false,
});

const bundledJs = res.outputFiles[0].text.replace(/<\/script>/gi, "<\\/script>");

const html = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="color-scheme" content="light dark" />
  <title>Nested Sessions</title>
  <style>
    :root {
      color-scheme: light dark;
      --_bg-primary: #ffffff;
      --_bg-subtle: #f5f6f8;
      --_bg-hover: rgba(15, 23, 42, 0.045);
      --_bg-selected: #eceef1;
      --_fg-primary: #2c3038;
      --_fg-secondary: #6b7280;
      --_fg-muted: #9ca3af;
      --_border: rgba(15, 23, 42, 0.10);
      --_border-subtle: rgba(15, 23, 42, 0.06);
      --_btn-primary-bg: #2c3038;
      --_btn-primary-fg: #ffffff;
      --_accent: #3b82f6;
      --_danger: #dc2626;
      --_success: #16a34a;
      --_warning: #b45309;
      --_shadow-pop: 0 6px 20px rgba(0, 0, 0, 0.08), 0 1px 3px rgba(0, 0, 0, 0.05);
      --_scrollbar-thumb: rgba(128, 128, 128, 0.35);

      --bg-primary: var(--color-background-primary, var(--_bg-primary));
      --bg-secondary: var(--color-background-secondary, var(--_bg-subtle));
      --bg-hover: var(--color-background-ghost, var(--_bg-hover));
      --bg-tertiary: var(--color-background-tertiary, var(--_bg-selected));
      --fg-primary: var(--color-text-primary, var(--_fg-primary));
      --fg-secondary: var(--color-text-secondary, var(--_fg-secondary));
      --fg-muted: var(--color-text-tertiary, var(--_fg-muted));
      --border: var(--color-border-primary, var(--_border));
      --border-subtle: var(--color-border-secondary, var(--_border-subtle));
      --btn-primary-bg: var(--color-background-inverse, var(--_btn-primary-bg));
      --btn-primary-fg: var(--color-text-inverse, var(--_btn-primary-fg));
      --accent: var(--color-ring-primary, var(--_accent));
      --danger: var(--color-background-danger, var(--_danger));
      --danger-fg: var(--color-text-inverse, #ffffff);
      --success: var(--color-text-success, var(--_success));
      --warning: var(--color-text-warning, var(--_warning));
      --error-text: var(--color-text-danger, var(--_danger));
      --shadow-pop: var(--shadow-md, var(--_shadow-pop));
      --radius-sm: var(--border-radius-sm, 6px);
      --radius-md: var(--border-radius-md, 8px);
      --scrollbar-thumb: var(--_scrollbar-thumb);
      --scrollbar-track: transparent;
      --ui-font-sans: var(--font-sans, "Inter", "Segoe UI", "Microsoft YaHei UI", "PingFang SC", system-ui, -apple-system, sans-serif);
      --ui-font-mono: var(--font-mono, "Cascadia Code", "Consolas", "JetBrains Mono", "SFMono-Regular", ui-monospace, monospace);
      accent-color: var(--accent);
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --_bg-primary: #141517;
        --_bg-subtle: #1e2024;
        --_bg-hover: rgba(255, 255, 255, 0.06);
        --_bg-selected: #282b31;
        --_fg-primary: #e5e7eb;
        --_fg-secondary: #9ca3af;
        --_fg-muted: #6b7280;
        --_border: rgba(255, 255, 255, 0.12);
        --_border-subtle: rgba(255, 255, 255, 0.07);
        --_btn-primary-bg: #e5e7eb;
        --_btn-primary-fg: #141517;
        --_accent: #60a5fa;
        --_danger: #ef4444;
        --_success: #4ade80;
        --_warning: #fbbf24;
        --_shadow-pop: 0 8px 24px rgba(0, 0, 0, 0.45);
        --_scrollbar-thumb: rgba(160, 160, 160, 0.35);
      }
    }
    @supports (color: light-dark(white, black)) {
      :root {
        --_bg-primary: light-dark(#ffffff, #141517);
        --_bg-subtle: light-dark(#f5f6f8, #1e2024);
        --_bg-hover: light-dark(rgba(15, 23, 42, 0.045), rgba(255, 255, 255, 0.06));
        --_bg-selected: light-dark(#eceef1, #282b31);
        --_fg-primary: light-dark(#2c3038, #e5e7eb);
        --_fg-secondary: light-dark(#6b7280, #9ca3af);
        --_fg-muted: light-dark(#9ca3af, #6b7280);
        --_border: light-dark(rgba(15, 23, 42, 0.10), rgba(255, 255, 255, 0.12));
        --_border-subtle: light-dark(rgba(15, 23, 42, 0.06), rgba(255, 255, 255, 0.07));
        --_btn-primary-bg: light-dark(#2c3038, #e5e7eb);
        --_btn-primary-fg: light-dark(#ffffff, #141517);
        --_accent: light-dark(#3b82f6, #60a5fa);
        --_danger: light-dark(#dc2626, #ef4444);
        --_success: light-dark(#16a34a, #4ade80);
        --_warning: light-dark(#b45309, #fbbf24);
        --_shadow-pop: light-dark(0 6px 20px rgba(0, 0, 0, 0.08), 0 8px 24px rgba(0, 0, 0, 0.45));
        --_scrollbar-thumb: light-dark(rgba(128, 128, 128, 0.35), rgba(160, 160, 160, 0.35));
      }
    }
    * { box-sizing: border-box; }
    [hidden] { display: none !important; }
    html, body {
      margin: 0;
      padding: 0;
      height: 100%;
      overflow: hidden;
      background: var(--bg-primary);
      color: var(--fg-primary);
      font-family: var(--ui-font-sans);
      font-size: var(--font-text-md-size, 14px);
      line-height: 1.45;
      font-weight: 400;
      -webkit-font-smoothing: antialiased;
    }
    .app {
      display: flex;
      flex-direction: column;
      height: 100vh;
      height: 100dvh;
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
    .scroller {
      scrollbar-color: var(--scrollbar-thumb) var(--scrollbar-track);
      scrollbar-width: auto;
    }
    @supports not (scrollbar-color: auto) {
      .scroller { scrollbar-width: auto; }
      .scroller::-webkit-scrollbar { width: 10px; height: 10px; }
      .scroller::-webkit-scrollbar-thumb { background: var(--scrollbar-thumb); border-radius: 5px; }
      .scroller::-webkit-scrollbar-track { background: var(--scrollbar-track); }
    }
    .ico {
      width: 15px;
      height: 15px;
      flex-shrink: 0;
      display: block;
    }
    .ico-sm {
      width: 13px;
      height: 13px;
      flex-shrink: 0;
      display: block;
    }
    .topbar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 6px;
      padding: 7px 10px;
      border-bottom: 1px solid var(--border-subtle);
      flex-shrink: 0;
    }
    .status-btn {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      height: 26px;
      padding: 0 10px;
      border-radius: 999px;
      font-size: 12px;
      font-weight: 400;
      border: none;
      background: var(--bg-secondary);
      color: var(--fg-secondary);
      cursor: pointer;
    }
    .status-btn:hover:not(:disabled) {
      background: var(--bg-tertiary);
      color: var(--fg-primary);
    }
    .status-btn:disabled {
      opacity: 1;
      cursor: default;
    }
    .dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: var(--error-text);
      flex-shrink: 0;
    }
    .dot.online { background: var(--success); }
    .topbar-left {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      min-inline-size: 0;
    }
    .pane-toggle-btn {
      display: none;
    }
    .pane-toggle-btn.is-active {
      background: var(--bg-tertiary);
      color: var(--fg-primary);
    }
    .toolbar-actions { display: flex; gap: 4px; flex-wrap: wrap; align-items: center; }
    button {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 5px;
      font-family: inherit;
      font-size: 13px;
      font-weight: 400;
      height: 30px;
      padding: 0 10px;
      cursor: pointer;
      border-radius: var(--radius-sm);
      border: 1px solid transparent;
      background: transparent;
      color: var(--fg-primary);
      transition: background 0.12s ease, color 0.12s ease, opacity 0.12s ease;
    }
    button:hover:not(:disabled) {
      background: var(--bg-hover);
    }
    button:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 1px;
    }
    button.primary {
      background: var(--btn-primary-bg);
      color: var(--btn-primary-fg);
      font-weight: 500;
    }
    button.primary:hover:not(:disabled) {
      opacity: 0.9;
      background: var(--btn-primary-bg);
    }
    button.soft {
      background: var(--bg-secondary);
      color: var(--fg-primary);
    }
    button.soft:hover:not(:disabled) {
      background: var(--bg-tertiary);
    }
    button.ghost {
      background: transparent;
      color: var(--fg-secondary);
      height: 28px;
      padding: 0 8px;
    }
    button.ghost:hover:not(:disabled) {
      background: var(--bg-hover);
      color: var(--fg-primary);
    }
    button.icon-btn {
      width: 30px;
      height: 30px;
      padding: 0;
      color: var(--fg-secondary);
    }
    button.icon-btn:hover:not(:disabled) {
      background: var(--bg-hover);
      color: var(--fg-primary);
    }
    button.toolbar-btn {
      height: 28px;
      padding: 0 9px;
      color: var(--fg-secondary);
    }
    button.toolbar-btn:hover:not(:disabled) {
      background: var(--bg-hover);
      color: var(--fg-primary);
    }
    button.toolbar-btn.is-active {
      background: var(--bg-tertiary);
      color: var(--fg-primary);
      font-weight: 500;
    }
    button.outline-accent {
      background: var(--bg-secondary);
      color: var(--fg-primary);
      font-weight: 500;
      height: 26px;
      padding: 0 10px;
    }
    button.outline-accent:hover:not(:disabled) {
      background: var(--bg-tertiary);
    }
    button.danger {
      background: rgba(220, 38, 38, 0.10);
      background: color-mix(in srgb, var(--error-text) 12%, transparent);
      color: var(--error-text);
      font-weight: 500;
    }
    button.danger:hover:not(:disabled) {
      background: rgba(220, 38, 38, 0.16);
      background: color-mix(in srgb, var(--error-text) 18%, transparent);
    }
    button.chip {
      height: 26px;
      font-size: 12px;
      padding: 0 10px;
      border-radius: 999px;
      background: var(--bg-secondary);
      color: var(--fg-secondary);
      border: none;
    }
    button.chip:hover:not(:disabled) {
      background: var(--bg-tertiary);
      color: var(--fg-primary);
    }
    button.chip.is-active {
      background: var(--bg-tertiary);
      color: var(--fg-primary);
      font-weight: 500;
    }
    button:disabled { opacity: 0.42; cursor: default; }

    .segmented {
      display: inline-flex;
      padding: 2px;
      border-radius: 7px;
      background: var(--bg-secondary);
      gap: 2px;
    }
    .segmented button {
      height: 26px;
      padding: 0 11px;
      border: none;
      border-radius: 5px;
      background: transparent;
      color: var(--fg-secondary);
      font-size: 13px;
      font-weight: 400;
    }
    .segmented button:hover:not(:disabled) {
      background: transparent;
      color: var(--fg-primary);
    }
    .segmented button.is-active {
      background: var(--bg-primary);
      color: var(--fg-primary);
      font-weight: 500;
      box-shadow: 0 1px 2px rgba(0, 0, 0, 0.06);
    }

    .workspace {
      flex: 1;
      display: flex;
      flex-direction: column;
      min-height: 0;
      overflow: hidden;
    }
    .left-pane, .right-pane {
      padding: 10px 12px;
      display: flex;
      flex-direction: column;
      gap: 10px;
      min-height: 0;
    }
    .left-pane {
      overflow-y: auto;
    }
    .pane-resizer {
      display: none;
    }
    body.is-resizing-pane {
      cursor: col-resize;
      user-select: none;
    }
    .right-pane {
      border-top: 1px solid var(--border-subtle);
      flex: 1;
      min-height: 0;
      overflow: hidden;
    }
    @media (max-width: 719px) {
      .left-pane { max-height: 32vh; flex-shrink: 0; }
      .workspace.narrow-hide-left .left-pane { display: none; }
      .workspace.narrow-hide-left .right-pane { border-top: none; }
    }
    @media (min-width: 720px) {
      .pane-toggle-btn {
        display: inline-flex;
      }
      .workspace {
        flex-direction: row;
        align-items: stretch;
      }
      .left-pane {
        flex: 0 0 var(--left-pane-width, 248px);
        min-inline-size: 180px;
        max-inline-size: min(560px, 70%);
        max-height: none;
        overflow-y: auto;
        overscroll-behavior: contain;
        container: left-pane / inline-size;
      }
      .workspace.pane-right-only .left-pane,
      .workspace.pane-right-only .pane-resizer {
        display: none;
      }
      .workspace.pane-left-only .right-pane,
      .workspace.pane-left-only .pane-resizer {
        display: none;
      }
      .workspace.pane-left-only .left-pane {
        flex: 1 1 auto;
        max-inline-size: none;
      }
      .pane-resizer {
        display: block;
        position: relative;
        flex: 0 0 1px;
        background: var(--border-subtle);
        cursor: col-resize;
        touch-action: pan-y;
        user-select: none;
        z-index: 4;
      }
      .pane-resizer::after {
        content: "";
        position: absolute;
        inset-block: 0;
        inset-inline: -5px;
      }
      .pane-resizer::before {
        content: "";
        position: absolute;
        inset-block: 0;
        inset-inline: -1px;
        background: transparent;
        transition: background 0.12s ease;
        pointer-events: none;
      }
      .pane-resizer:hover::before,
      .pane-resizer.is-dragging::before,
      .pane-resizer:focus-visible::before {
        background: var(--accent);
      }
      .pane-resizer:focus-visible {
        outline: 2px solid var(--accent);
        outline-offset: 1px;
      }
      @media (pointer: coarse) {
        .pane-resizer::after {
          inset-inline: -12px;
        }
      }
      .right-pane {
        flex: 1;
        border-top: none;
        min-width: 0;
      }
    }
    .panel-body {
      display: flex;
      flex-direction: column;
      gap: 8px;
      min-height: 0;
      flex: 1;
      overflow: hidden;
    }
    .view-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }
    .view-title {
      font-size: 14px;
      font-weight: 500;
      color: var(--fg-primary);
    }
    .section-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: 4px;
    }
    .section-title {
      font-size: 12px;
      font-weight: 500;
      letter-spacing: 0.02em;
      color: var(--fg-muted);
    }
    .toggle-label {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      font-size: 12px;
      color: var(--fg-secondary);
      cursor: pointer;
    }
    .section-head-actions {
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }
    .section-icon-btn {
      width: 24px;
      height: 24px;
      padding: 0;
      border-radius: var(--radius-sm);
      color: var(--fg-muted);
    }
    .section-icon-btn:hover:not(:disabled) {
      background: var(--bg-hover);
      color: var(--fg-primary);
    }
    .card {
      background: var(--bg-secondary);
      border-radius: var(--radius-md);
      padding: 8px 10px;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .card-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      font-weight: 500;
    }
    .card-meta {
      font-size: 12px;
      color: var(--fg-secondary);
      word-break: break-word;
      font-variant-numeric: tabular-nums;
    }
    .card-actions { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
    .form-grid {
      display: grid;
      grid-template-columns: 1fr;
      gap: 8px;
    }
    @media (min-width: 440px) {
      .form-grid.two-col {
        grid-template-columns: 1fr 1fr;
      }
    }
    .field-label {
      display: block;
      font-size: 12px;
      color: var(--fg-secondary);
      margin-bottom: 3px;
    }
    .inline-config {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 6px;
    }
    .dir-pill {
      display: inline-flex;
      align-items: center;
      justify-content: flex-start;
      gap: 6px;
      height: 30px;
      padding: 0 9px;
      flex: 1 1 150px;
      min-width: 0;
      border-radius: var(--radius-sm);
      border: 1px solid transparent;
      background: var(--bg-secondary);
      color: var(--fg-primary);
      text-align: left;
    }
    .dir-pill:hover:not(:disabled) {
      background: var(--bg-tertiary);
    }
    .dir-pill-full {
      width: 100%;
    }
    .dir-pill .ico,
    .dir-pill .ico-sm {
      color: var(--fg-muted);
    }
    .dir-pill-text {
      flex: 1;
      min-width: 0;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      font-family: var(--ui-font-mono);
      font-size: 12.5px;
      color: var(--fg-primary);
    }
    .dir-path {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      font-family: var(--ui-font-mono);
      font-size: 12.5px;
    }
    .dir-picker {
      display: flex;
      flex-direction: column;
      gap: 10px;
      flex: 1;
      min-height: 0;
      overflow: hidden;
    }
    .dir-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }
    .dir-head-left {
      display: flex;
      align-items: center;
      gap: 6px;
      min-width: 0;
      flex: 1;
    }
    .dir-title-path {
      color: var(--fg-primary);
      font-weight: 500;
    }
    .chip-row {
      display: flex;
      flex-wrap: wrap;
      gap: 5px;
    }
    .dir-list {
      display: flex;
      flex-direction: column;
      gap: 2px;
      flex: 1 1 0;
      min-height: 0;
      overflow-y: auto;
    }
    .dir-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      width: 100%;
      height: 32px;
      text-align: left;
      padding: 0 8px;
      background: transparent;
      color: var(--fg-primary);
      border: none;
      border-radius: var(--radius-sm);
      font-weight: 400;
    }
    .dir-row:hover { background: var(--bg-hover); }
    .dir-row-main {
      display: inline-flex;
      align-items: center;
      gap: 7px;
      min-width: 0;
      overflow: hidden;
    }
    .dir-row-main .ico { color: var(--fg-muted); }
    .dir-row-name {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      font-family: var(--ui-font-sans);
      font-weight: 400;
    }
    .git-tag {
      display: inline-flex;
      align-items: center;
      gap: 3px;
      font-size: 12px;
      color: var(--fg-muted);
      flex-shrink: 0;
    }
    .session-list { display: flex; flex-direction: column; gap: 2px; }
    .session-tree { display: flex; flex-direction: column; gap: 6px; }
    .session-group { display: flex; flex-direction: column; gap: 2px; }
    .session-children {
      position: relative;
      margin-left: 13px;
      padding-left: 11px;
      border-left: 1.5px solid var(--border);
      display: flex;
      flex-direction: column;
      gap: 2px;
      margin-top: 2px;
    }
    .session-children[hidden] { display: none; }
    .session-row.is-archived { opacity: 0.62; }
    .row-collapse-btn {
      width: 20px;
      height: 20px;
      padding: 0;
      margin-left: -4px;
      flex-shrink: 0;
      border-radius: 4px;
      color: var(--fg-muted);
    }
    .row-collapse-btn:hover:not(:disabled) {
      background: var(--bg-tertiary);
      color: var(--fg-primary);
    }
    .row-collapse-btn .ico-chevron {
      transition: transform 0.14s ease;
    }
    .row-collapse-btn[aria-expanded="true"] .ico-chevron {
      transform: rotate(90deg);
    }
    @media (prefers-reduced-motion: reduce) {
      .row-collapse-btn .ico-chevron {
        transition: none;
      }
    }
    .collapse-count {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      height: 18px;
      padding: 0 6px;
      border-radius: 999px;
      font-size: 11px;
      font-variant-numeric: tabular-nums;
      background: var(--bg-secondary);
      color: var(--fg-secondary);
      flex-shrink: 0;
    }
    .source-list {
      display: flex;
      flex-direction: column;
      gap: 2px;
      flex: 1 1 0;
      min-height: 0;
      overflow-y: auto;
      padding-top: 2px;
    }
    .source-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      padding: 7px 8px;
      border-radius: var(--radius-sm);
      border: none;
      transition: background 0.12s ease;
    }
    .source-row:hover { background: var(--bg-hover); }
    .source-main {
      min-width: 0;
      flex: 1;
      display: flex;
      flex-direction: column;
      gap: 2px;
    }
    .source-title-row {
      display: flex;
      align-items: center;
      gap: 6px;
      min-width: 0;
    }
    .source-title {
      font-weight: 400;
      font-size: 14px;
      color: var(--fg-primary);
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .proj-tag {
      font-size: 12px;
      padding: 1px 6px;
      border-radius: 4px;
      background: var(--bg-secondary);
      color: var(--fg-muted);
      flex-shrink: 0;
    }
    .source-meta {
      display: flex;
      align-items: center;
      gap: 5px;
      font-size: 12px;
      color: var(--fg-muted);
      font-variant-numeric: tabular-nums;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .state-dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: var(--fg-muted);
      opacity: 0.4;
      flex-shrink: 0;
    }
    .state-dot.is-running {
      background: var(--success);
      opacity: 1;
    }
    .source-actions {
      display: flex;
      align-items: center;
      gap: 4px;
      flex-shrink: 0;
      opacity: 0.72;
      transition: opacity 0.12s ease;
    }
    .source-row:hover .source-actions,
    .source-row:focus-within .source-actions {
      opacity: 1;
    }
    .session-row {
      position: relative;
      display: flex;
      flex-direction: column;
      align-items: stretch;
      height: auto;
      gap: 2px;
      width: 100%;
      text-align: left;
      background: transparent;
      color: inherit;
      border: none;
      border-radius: var(--radius-sm);
      padding: 6px 8px;
      font-weight: 400;
      cursor: pointer;
    }
    .session-row:hover { background: var(--bg-hover); }
    .session-row:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 1px;
    }
    .session-row.selected {
      background: var(--bg-tertiary);
    }
    .session-row.selected .row-title {
      font-weight: 500;
    }
    .session-row.is-dragging {
      opacity: 0.45;
    }
    .session-row.is-drop-target {
      outline: 2px dashed var(--accent);
      outline-offset: -2px;
      background: color-mix(in srgb, var(--accent) 10%, transparent);
    }
    .move-select {
      height: 28px;
      max-inline-size: 132px;
      padding: 0 6px;
      font-size: 12px;
      font-family: inherit;
      color: var(--fg-secondary);
      background: var(--bg-secondary);
      border: 1px solid var(--border-subtle);
      border-radius: var(--radius-sm);
      cursor: pointer;
    }
    .move-select:hover:not(:disabled) {
      background: var(--bg-tertiary);
      color: var(--fg-primary);
    }
    .session-row.is-child::before {
      content: "";
      position: absolute;
      left: -11px;
      top: 16px;
      width: 9px;
      height: 1.5px;
      background: var(--border);
    }
    .row-top {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
    }
    .row-title-wrap {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      min-width: 0;
      flex: 1;
    }
    .row-icon {
      color: var(--fg-muted);
      flex-shrink: 0;
    }
    .row-title {
      font-weight: 400;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .row-sub {
      font-size: 12px;
      color: var(--fg-muted);
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      font-variant-numeric: tabular-nums;
    }
    .state-pill {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      font-size: 11px;
      color: var(--fg-muted);
      flex-shrink: 0;
    }
    .row-right {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      flex-shrink: 0;
    }
    .row-pin-btn {
      height: 20px;
      padding: 0 6px;
      font-size: 11px;
      border-radius: 999px;
      background: var(--bg-secondary);
      color: var(--fg-secondary);
      opacity: 0;
      transition: opacity 0.12s ease, background 0.12s ease, color 0.12s ease;
    }
    .session-row:hover .row-pin-btn,
    .session-row:focus-within .row-pin-btn,
    .session-row.selected .row-pin-btn,
    .row-pin-btn.is-pinned {
      opacity: 1;
    }
    .row-pin-btn:hover:not(:disabled) {
      background: var(--bg-tertiary);
      color: var(--fg-primary);
    }
    .row-pin-btn.is-pinned {
      background: color-mix(in srgb, var(--accent) 14%, transparent);
      color: var(--accent);
      font-weight: 500;
    }
    .row-archive-btn {
      height: 22px;
      min-inline-size: 22px;
      padding: 0 4px;
      border-radius: 4px;
      color: var(--fg-muted);
      opacity: 0;
      transition: opacity 0.12s ease, background 0.12s ease, color 0.12s ease;
    }
    .session-row:hover .row-archive-btn,
    .session-row:focus-within .row-archive-btn,
    .session-row.selected .row-archive-btn,
    .row-archive-btn.is-armed {
      opacity: 1;
    }
    .row-archive-btn:hover:not(:disabled) {
      background: var(--bg-tertiary);
      color: var(--fg-primary);
    }
    .row-archive-btn.is-armed {
      padding: 0 6px;
      font-size: 11px;
      font-weight: 500;
      border-radius: 999px;
      background: color-mix(in srgb, var(--error-text) 14%, transparent);
      color: var(--error-text);
    }
    @media (pointer: coarse) {
      .row-collapse-btn,
      .row-archive-btn {
        min-inline-size: 28px;
        min-block-size: 28px;
      }
    }
    .state-pill.is-running { color: var(--success); }
    .state-pill.is-proposed { color: var(--warning); }
    .state-pill.is-failed { color: var(--error-text); }
    .state-dot.is-starting { background: var(--success); opacity: 1; }
    .state-dot.is-proposed { background: var(--warning); opacity: 1; }
    .state-dot.is-failed { background: var(--error-text); opacity: 1; }
    .state-dot.is-idle,
    .state-dot.is-archived,
    .state-dot.is-dismissed { display: none; }
    @container left-pane (inline-size < 280px) {
      .session-row .state-label {
        display: none;
      }
      .session-row .state-pill.is-app {
        display: none;
      }
    }
    .session-filter-bar {
      display: flex;
      align-items: center;
      gap: 4px;
      margin-bottom: 6px;
    }
    .session-search-input {
      flex: 1 1 80px;
      min-inline-size: 0;
      height: 26px;
      padding: 0 8px;
      font-size: 12px;
      border-radius: var(--radius-sm);
      border: 1px solid var(--border-subtle);
      background: var(--bg-secondary);
      color: var(--fg-primary);
    }
    .session-search-input:focus {
      outline: none;
      border-color: var(--accent);
      background: var(--bg-primary);
    }
    .filter-active-btn {
      height: 26px;
      padding: 0 8px;
      font-size: 11px;
      border-radius: var(--radius-sm);
      background: var(--bg-secondary);
      color: var(--fg-secondary);
      white-space: nowrap;
      flex-shrink: 0;
    }
    .filter-active-btn.is-active {
      background: color-mix(in srgb, var(--success) 15%, transparent);
      color: var(--success);
      font-weight: 500;
    }
    .overview-stats {
      display: flex;
      align-items: center;
      gap: 8px;
      padding: 0 2px 6px;
      font-size: 12px;
      color: var(--fg-secondary);
      font-variant-numeric: tabular-nums;
    }
    .overview-card {
      display: flex;
      flex-direction: column;
      gap: 6px;
      padding: 10px 12px;
      border-radius: var(--radius-md);
      border: 1px solid var(--border-subtle);
      background: var(--bg-secondary);
      cursor: pointer;
      transition: background 0.12s ease, border-color 0.12s ease;
    }
    .overview-card:hover {
      background: var(--bg-hover);
      border-color: var(--border);
    }
    .overview-card:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 1px;
    }
    .overview-card-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      min-inline-size: 0;
    }
    .overview-card-title {
      font-size: 13px;
      font-weight: 500;
      color: var(--fg-primary);
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      min-inline-size: 0;
      flex: 1;
    }
    .overview-card-right {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      flex-shrink: 0;
    }
    .overview-time {
      font-size: 11px;
      color: var(--fg-muted);
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }
    .overview-time.is-stale {
      color: var(--warning);
      font-weight: 500;
    }
    .overview-card-actions {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      opacity: 0;
      transition: opacity 0.12s ease;
    }
    .overview-card:hover .overview-card-actions,
    .overview-card:focus-within .overview-card-actions {
      opacity: 1;
    }
    .overview-card-actions button {
      height: 22px;
      padding: 0 7px;
      font-size: 11px;
    }
    .overview-card-meta {
      display: flex;
      align-items: baseline;
      gap: 6px;
      min-inline-size: 0;
    }
    .branch-chip {
      font-family: var(--ui-font-mono);
      font-size: 11px;
      padding: 1px 6px;
      border-radius: 4px;
      background: var(--bg-primary);
      border: 1px solid var(--border-subtle);
      color: var(--fg-secondary);
      max-inline-size: 200px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      flex-shrink: 0;
    }
    .overview-report {
      font-size: 12px;
      color: var(--fg-secondary);
      min-inline-size: 0;
      flex: 1;
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      line-clamp: 2;
      overflow: hidden;
      word-break: break-word;
    }
    .overview-report.is-cmd {
      font-family: var(--ui-font-mono);
      font-size: 11.5px;
      color: var(--fg-muted);
    }
    .state-pill.is-app {
      padding: 1px 6px;
      border-radius: 4px;
      background: var(--bg-secondary);
      color: var(--fg-secondary);
    }
    .current-tag {
      padding: 1px 6px;
      border-radius: 999px;
      font-size: 11px;
      font-weight: 500;
      background: color-mix(in srgb, var(--accent) 14%, transparent);
      color: var(--accent);
      flex-shrink: 0;
    }
    .badge {
      font-size: 11px;
      padding: 1px 6px;
      border-radius: 999px;
      background: var(--bg-secondary);
      color: var(--fg-secondary);
      flex-shrink: 0;
    }
    .badge-running { color: var(--success); }
    .badge-proposed { color: var(--warning); }
    .badge-failed { color: var(--error-text); }
    .detail-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      flex-shrink: 0;
    }
    .detail-title-wrap {
      min-width: 0;
      flex: 1;
      display: flex;
      align-items: center;
      gap: 6px;
    }
    .detail-title-wrap .view-title {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .detail-actions {
      display: flex;
      align-items: center;
      gap: 4px;
      flex-shrink: 0;
      flex-wrap: wrap;
    }
    .detail-meta-line {
      font-size: 12px;
      color: var(--fg-secondary);
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      font-variant-numeric: tabular-nums;
      flex-shrink: 0;
    }
    .status-pre {
      margin: 0;
      padding: 8px;
      border-radius: var(--radius-sm);
      background: var(--bg-secondary);
      font-family: var(--ui-font-mono);
      font-size: 12px;
      white-space: pre-wrap;
      max-height: 160px;
      flex-shrink: 0;
      overflow-y: auto;
    }
    .transcript-stage {
      position: relative;
      display: flex;
      flex: 1 1 0;
      min-height: 0;
      gap: 4px;
    }
    .transcript {
      display: flex;
      flex-direction: column;
      gap: 8px;
      flex: 1 1 0;
      min-height: 0;
      min-width: 0;
      overflow-y: auto;
      padding-right: 2px;
    }
    .outline-rail {
      width: 18px;
      flex-shrink: 0;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 4px;
      padding: 6px 0;
      overflow-y: auto;
      scrollbar-width: none;
    }
    .outline-rail::-webkit-scrollbar {
      display: none;
    }
    .outline-dot {
      width: 16px;
      height: 14px;
      padding: 0;
      border: none;
      background: transparent;
      display: flex;
      align-items: center;
      justify-content: center;
      cursor: pointer;
      flex-shrink: 0;
      border-radius: 4px;
    }
    .outline-dot:hover:not(:disabled) {
      background: transparent;
    }
    .outline-mark {
      width: 6px;
      height: 6px;
      border-radius: 999px;
      background: var(--border);
      transition: background 0.12s ease, height 0.12s ease, transform 0.12s ease;
    }
    .outline-dot:hover .outline-mark,
    .outline-dot:focus-visible .outline-mark {
      background: var(--fg-secondary);
      transform: scale(1.15);
    }
    .outline-dot.is-active .outline-mark {
      width: 6px;
      height: 14px;
      background: var(--fg-primary);
    }
    .outline-dot.is-error .outline-mark {
      background: var(--error-text);
    }
    .outline-popover {
      position: absolute;
      right: 24px;
      top: 8px;
      width: min(260px, calc(100% - 34px));
      padding: 8px 10px;
      border-radius: var(--radius-md);
      background: var(--bg-primary);
      border: 1px solid var(--border);
      box-shadow: 0 4px 16px rgba(0, 0, 0, 0.12);
      pointer-events: none;
      z-index: 15;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }
    .outline-pop-prompt {
      font-size: 12.5px;
      font-weight: 600;
      color: var(--fg-primary);
      line-height: 1.35;
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }
    .outline-pop-reply {
      font-size: 12px;
      color: var(--fg-secondary);
      line-height: 1.35;
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }
    .outline-pop-meta {
      font-size: 11.5px;
      color: var(--fg-muted);
      font-variant-numeric: tabular-nums;
    }
    .msg {
      border-radius: var(--radius-md);
      padding: 9px 11px;
      background: var(--bg-secondary);
      border: 1px solid transparent;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }
    .msg-agent {
      background: var(--bg-secondary);
    }
    .msg-assistant {
      background: var(--bg-primary);
      border-color: var(--border-subtle);
    }
    .msg-user {
      background: var(--bg-tertiary);
    }
    .msg-error {
      background: rgba(220, 38, 38, 0.08);
      border-color: color-mix(in srgb, var(--error-text) 28%, transparent);
    }
    .msg-role {
      font-family: var(--ui-font-sans);
      font-size: 12.5px;
      font-weight: 500;
      line-height: 1.35;
      text-transform: none;
      color: var(--fg-secondary);
      font-variant-numeric: tabular-nums;
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 6px;
      margin-bottom: 2px;
    }
    .msg-role-name {
      font-weight: 600;
      color: var(--fg-primary);
    }
    .msg-role-sep {
      color: var(--fg-muted);
    }
    .msg-role-turn {
      font-size: 12px;
      font-weight: 400;
      color: var(--fg-muted);
    }
    .msg-quoted-badge {
      padding: 1px 6px;
      border-radius: 999px;
      font-size: 11.5px;
      line-height: 1.3;
      font-weight: 400;
      background: var(--bg-tertiary);
      color: var(--fg-secondary);
    }
    .msg-body {
      white-space: pre-wrap;
      word-break: break-word;
      line-height: 1.5;
    }
    .md-body {
      white-space: normal;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .md-p {
      margin: 0;
      white-space: pre-wrap;
    }
    .md-h {
      margin: 4px 0 0;
      font-size: 14px;
      font-weight: 600;
      color: var(--fg-primary);
      line-height: 1.35;
    }
    .md-h-1 { font-size: 15px; }
    .md-h-2 { font-size: 14.5px; }
    .md-h-3 { font-size: 14px; }
    .md-h-4,
    .md-h-5,
    .md-h-6 { font-size: 13.5px; }
    .md-list {
      margin: 0;
      padding-left: 18px;
      display: flex;
      flex-direction: column;
      gap: 3px;
    }
    .md-inline-code {
      font-family: var(--ui-font-mono);
      font-size: 12px;
      background: var(--bg-tertiary);
      padding: 1px 4px;
      border-radius: 4px;
    }
    .md-code-wrap {
      border-radius: var(--radius-sm);
      background: var(--bg-secondary);
      border: 1px solid var(--border-subtle);
      overflow: hidden;
    }
    .md-code-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 3px 8px;
      font-size: 11px;
      color: var(--fg-muted);
      border-bottom: 1px solid var(--border-subtle);
    }
    .md-code {
      margin: 0;
      padding: 8px 10px;
      font-family: var(--ui-font-mono);
      font-size: 12px;
      line-height: 1.45;
      overflow-x: auto;
      white-space: pre;
    }
    .session-link,
    .file-link {
      display: inline;
      height: auto;
      padding: 0 4px;
      margin: 0 1px;
      border-radius: 4px;
      background: var(--bg-secondary);
      color: var(--accent);
      font-size: inherit;
      font-weight: 500;
    }
    .file-link {
      background: transparent;
      padding: 0 2px;
      text-decoration: underline dotted;
    }
    .relay-target {
      font-size: 12px;
      color: var(--fg-secondary);
    }
    .relay-warn {
      font-size: 12px;
      color: var(--warning);
      line-height: 1.4;
    }
    details.tool-steps {
      background: var(--bg-secondary);
      border: 1px solid var(--border-subtle);
      border-radius: var(--radius-sm);
      padding: 6px 10px;
      font-family: var(--ui-font-sans);
      font-size: 12.5px;
      color: var(--fg-secondary);
      font-variant-numeric: tabular-nums;
    }
    details.tool-steps summary {
      cursor: pointer;
      font-weight: 500;
      user-select: none;
    }
    .tool-step-list {
      margin: 6px 0 0;
      padding-left: 16px;
      font-family: var(--ui-font-mono);
      font-size: 11.5px;
      display: flex;
      flex-direction: column;
      gap: 2px;
    }
    .child-summary-list {
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .child-summary-card {
      text-align: left;
      height: auto;
      padding: 9px 11px;
      border-radius: var(--radius-md);
      background: var(--bg-secondary);
      display: flex;
      flex-direction: column;
      align-items: stretch;
      gap: 4px;
    }
    .child-summary-card:hover {
      background: var(--bg-tertiary);
    }
    .composer {
      flex-shrink: 0;
      padding-top: 8px;
      border-top: 1px solid var(--border-subtle);
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    input[type="text"], input[type="search"], textarea {
      width: 100%;
      height: 30px;
      padding: 0 8px;
      border-radius: var(--radius-sm);
      border: 1px solid transparent;
      background: var(--bg-secondary);
      color: var(--fg-primary);
      font-family: inherit;
      font-size: 13px;
      transition: background 0.12s ease, border-color 0.12s ease;
    }
    input[type="text"]:focus, input[type="search"]:focus, textarea:focus {
      background: var(--bg-primary);
      border-color: var(--border);
      outline: none;
      box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent) 20%, transparent);
    }
    select,
    select::picker(select) {
      appearance: base-select;
    }
    select {
      height: 30px;
      padding: 0 8px;
      border-radius: var(--radius-sm);
      border: 1px solid transparent;
      background: var(--bg-secondary);
      color: var(--fg-primary);
      font-family: inherit;
      font-size: 13px;
      font-weight: 400;
      align-items: center;
      gap: 6px;
      cursor: pointer;
      min-width: 0;
    }
    select:hover:not(:disabled) {
      background: var(--bg-tertiary);
    }
    select:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 1px;
    }
    select::picker(select) {
      background: var(--bg-primary);
      color: var(--fg-primary);
      border: 1px solid var(--border);
      border-radius: var(--radius-md);
      box-shadow: var(--shadow-pop);
      padding: 4px;
      max-height: 280px;
      overflow-y: auto;
      margin-top: 4px;
    }
    select::picker-icon {
      color: var(--fg-muted);
      font-size: 11px;
      margin-inline-start: auto;
    }
    select option {
      padding: 5px 8px;
      border-radius: 5px;
      font-size: 13px;
      color: var(--fg-primary);
      cursor: pointer;
    }
    select option:hover,
    select option:focus {
      background: var(--bg-hover);
    }
    select option:checked {
      background: var(--bg-tertiary);
      font-weight: 500;
    }
    select optgroup {
      font-size: 12px;
      font-weight: 500;
      color: var(--fg-muted);
      padding: 4px 4px 2px;
    }
    textarea {
      height: auto;
      padding: 6px 8px;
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
      line-height: 1.4;
      font-size: 14px;
    }
    .composer-footer {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }
    .filter-bar {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      align-items: center;
    }
    .search-wrap {
      position: relative;
      flex: 1 1 140px;
      min-width: 0;
      display: flex;
      align-items: center;
    }
    .search-icon {
      position: absolute;
      left: 8px;
      color: var(--fg-muted);
      pointer-events: none;
    }
    #native-search-input {
      padding-left: 26px;
      width: 100%;
    }
    #create-model-select {
      width: 100%;
    }
    #existing-model-select {
      flex: 1 1 130px;
      min-width: 110px;
      max-width: 240px;
    }
    #native-project-select {
      flex: 0 1 135px;
      min-width: 104px;
    }
    .target-tag, .empty {
      font-size: 12px;
      color: var(--fg-muted);
      padding: 6px 0;
    }
    .error-banner {
      margin: 8px 12px 0;
      padding: 6px 8px;
      border-radius: var(--radius-sm);
      border: 1px solid color-mix(in srgb, var(--error-text) 40%, transparent);
      color: var(--error-text);
      background: var(--bg-secondary);
      font-size: 13px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }
    .restart-banner {
      margin: 8px 12px 0;
      padding: 6px 10px;
      border-radius: var(--radius-sm);
      border: 1px solid var(--border-subtle);
      color: var(--fg-primary);
      background: var(--bg-secondary);
      font-size: 13px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 8px;
    }
    .restart-banner.warn {
      border-color: color-mix(in srgb, var(--warn-text) 45%, transparent);
      background: color-mix(in srgb, var(--warn-text) 8%, var(--bg-secondary));
    }
    .restart-actions {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-shrink: 0;
    }
    .host-bar {
      display: flex;
      align-items: center;
      gap: 4px;
      flex-wrap: wrap;
      padding: 6px 10px;
      border-bottom: 1px solid var(--border-subtle);
      background: var(--bg-primary);
      flex-shrink: 0;
    }
    .host-pill {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      height: 24px;
      padding: 0 8px;
      border-radius: 999px;
      font-size: 12px;
      color: var(--fg-secondary);
      background: var(--bg-secondary);
      border: 1px solid transparent;
    }
    .host-pill.is-active {
      background: var(--bg-tertiary);
      color: var(--fg-primary);
      border-color: var(--border);
      font-weight: 500;
    }
    .host-group-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      padding: 6px 8px 2px;
      font-size: 11px;
      font-weight: 600;
      color: var(--fg-muted);
      letter-spacing: 0.02em;
    }
    .remote-tag {
      padding: 1px 6px;
      border-radius: 4px;
      font-size: 11px;
      font-weight: 400;
      background: var(--bg-tertiary);
      color: var(--fg-secondary);
      margin-left: 6px;
    }
    details.more-opts summary, details.manual-box summary {
      cursor: pointer;
      font-size: 12px;
      color: var(--fg-muted);
      user-select: none;
    }
    details.more-opts[open], details.manual-box[open] {
      display: flex;
      flex-direction: column;
      gap: 6px;
      padding-top: 4px;
    }
  </style>
</head>
<body>
  <div class="app">
    <div class="topbar">
      <div class="topbar-left">
        <button type="button" id="toggle-left-pane-btn" class="icon-btn pane-toggle-btn" aria-label="收起会话列表" title="收起/展开会话列表" aria-pressed="false">
          <svg class="ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="2.5" width="12" height="11" rx="1.5"/><path d="M6 2.5v11"/></svg>
        </button>
        <button type="button" id="toggle-right-pane-btn" class="icon-btn pane-toggle-btn" aria-label="收起详情面板" title="收起/展开右侧详情" aria-pressed="false">
          <svg class="ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="2.5" width="12" height="11" rx="1.5"/><path d="M10 2.5v11"/></svg>
        </button>
        <button type="button" id="start-host-btn" class="status-btn" title="点击启动 SessionHost">
          <span id="host-dot" class="dot"></span>
          <span id="host-label">离线 · 启动</span>
        </button>
      </div>
      <div class="toolbar-actions">
        <button type="button" id="existing-btn" class="toolbar-btn">
          <svg class="ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 2.5v7M5.2 6.8L8 9.6l2.8-2.8"/><path d="M2.5 10.5v2a1 1 0 0 0 1 1h9a1 1 0 0 0 1-1v-2"/></svg>
          <span>接入已有</span>
        </button>
        <button type="button" id="create-root-btn" class="toolbar-btn">
          <svg class="ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 3.5v9M3.5 8h9"/></svg>
          <span>新建</span>
        </button>
        <button type="button" id="refresh-btn" class="icon-btn" aria-label="刷新" title="刷新">
          <svg class="ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13.2 6.5A5.5 5.5 0 0 0 3.7 4.4L2.5 5.5"/><path d="M2.5 2.8v2.7h2.7"/><path d="M2.8 9.5a5.5 5.5 0 0 0 9.5 2.1l1.2-1.1"/><path d="M13.5 13.2v-2.7h-2.7"/></svg>
        </button>
      </div>
    </div>

    <div id="host-filter-bar" class="host-bar" hidden></div>

    <div id="error-box" class="error-banner" hidden>
      <span id="error-text"></span>
      <button type="button" id="error-close-btn" class="ghost">×</button>
    </div>

    <div id="restart-bar" class="restart-banner" hidden>
      <span id="restart-text"></span>
      <div class="restart-actions">
        <button type="button" id="restart-confirm-btn">确认重启</button>
        <button type="button" id="restart-cancel-btn" class="ghost">取消</button>
      </div>
    </div>

    <div id="workspace" class="workspace">
      <div id="left-pane" class="left-pane scroller">
        <section id="pending-section" hidden>
          <div class="section-head"><span class="section-title">待确认</span></div>
          <div id="pending-list" class="session-list"></div>
        </section>

        <section>
          <div class="section-head">
            <span class="section-title">会话</span>
            <div class="section-head-actions">
              <button type="button" id="toggle-collapse-all-btn" class="section-icon-btn" aria-label="全部折叠" title="全部折叠" hidden></button>
              <label class="toggle-label"><input type="checkbox" id="show-archived-cb" />已归档</label>
            </div>
          </div>
          <div class="session-filter-bar">
            <input type="search" id="session-search-input" class="session-search-input" placeholder="筛选会话或分支…" aria-label="筛选会话" />
            <button type="button" id="filter-active-btn" class="filter-active-btn" aria-pressed="false" hidden>运行中</button>
          </div>
          <div id="session-list" class="session-tree"></div>
        </section>
      </div>

      <div
        id="pane-resizer"
        class="pane-resizer"
        role="separator"
        aria-orientation="vertical"
        aria-label="调整会话列表宽度"
        aria-controls="left-pane"
        aria-valuemin="180"
        aria-valuemax="560"
        aria-valuenow="248"
        tabindex="0"
      ></div>

      <div class="right-pane">
        <div id="dir-picker" class="dir-picker" hidden>
          <div class="dir-head">
            <div class="dir-head-left">
              <button type="button" id="dir-close-btn" class="icon-btn" aria-label="返回" title="返回">
                <svg class="ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 3.5L5.5 8 10 12.5"/></svg>
              </button>
              <span id="dir-current-path" class="dir-path dir-title-path"></span>
            </div>
            <div class="card-actions">
              <button type="button" id="dir-up-btn" class="icon-btn" aria-label="上级目录" title="上级目录">
                <svg class="ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 12.5V4M4.5 7.5L8 4l3.5 3.5"/></svg>
              </button>
              <button type="button" id="dir-home-btn" class="ghost" title="用户主目录">~</button>
              <button type="button" id="dir-select-btn" class="primary">选用</button>
            </div>
          </div>
          <div id="dir-shortcuts" class="chip-row"></div>
          <div id="dir-entries" class="dir-list scroller"></div>
          <details class="manual-box">
            <summary>手动输入路径</summary>
            <div class="card-actions">
              <input type="text" id="dir-manual-input" placeholder="/path/to/workspace" />
              <button type="button" id="dir-manual-apply-btn" class="soft">应用</button>
            </div>
          </details>
        </div>

        <form id="create-section" class="panel-body" hidden>
          <div class="view-head">
            <span class="view-title">新建根会话</span>
            <button type="button" id="cancel-create-btn" class="ghost">
              <svg class="ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 3.5L5.5 8 10 12.5"/></svg>
              <span>返回</span>
            </button>
          </div>
          <div>
            <label class="field-label" for="root-title-input">标题</label>
            <input type="text" id="root-title-input" placeholder="例如：DRAM 调研" required />
          </div>
          <div class="form-grid two-col">
            <div>
              <span class="field-label">工作目录</span>
              <button type="button" id="create-cwd-btn" class="dir-pill dir-pill-full" title="选择工作目录">
                <svg class="ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1.8 4.5a1 1 0 0 1 1-1h3l1.3 1.4h6.1a1 1 0 0 1 1 1v6.2a1 1 0 0 1-1 1H2.8a1 1 0 0 1-1-1V4.5z"/></svg>
                <span id="create-cwd-label" class="dir-pill-text">选择目录…</span>
                <svg class="ico-sm" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4.5 6.5L8 10l3.5-3.5"/></svg>
              </button>
            </div>
            <div>
              <label class="field-label" for="create-model-select">模型</label>
              <select id="create-model-select" name="create-model"></select>
            </div>
          </div>
          <div>
            <label class="field-label" for="root-prompt-input">初始任务（可选）</label>
            <textarea id="root-prompt-input" rows="3" placeholder="输入第一轮任务…"></textarea>
          </div>
          <div class="card-actions">
            <button type="submit" id="create-submit-btn" class="primary">创建并启动</button>
          </div>
        </form>

        <section id="existing-section" class="panel-body" hidden>
          <div class="view-head">
            <div class="segmented" role="tablist">
              <button type="button" id="tab-native-btn" class="is-active" title="Antigravity 桌面端里的历史对话（可绑定分组或 Fork 接力）">App 对话</button>
              <button type="button" id="tab-acp-btn" title="通过 agy 命令行或后台启动的可续接会话（支持直接接管）">CLI 会话</button>
            </div>
            <button type="button" id="close-existing-btn" class="ghost">
              <svg class="ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 3.5L5.5 8 10 12.5"/></svg>
              <span>返回</span>
            </button>
          </div>

          <div class="inline-config">
            <button type="button" id="existing-cwd-btn" class="dir-pill" title="切换工作目录">
              <svg class="ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1.8 4.5a1 1 0 0 1 1-1h3l1.3 1.4h6.1a1 1 0 0 1 1 1v6.2a1 1 0 0 1-1 1H2.8a1 1 0 0 1-1-1V4.5z"/></svg>
              <span id="existing-cwd-label" class="dir-pill-text">选择目录…</span>
              <svg class="ico-sm" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4.5 6.5L8 10l3.5-3.5"/></svg>
            </button>
            <select id="existing-model-select" name="existing-model" aria-label="模型"></select>
          </div>

          <div id="existing-native-view" class="panel-body">
            <div class="filter-bar">
              <select id="native-project-select" name="native-project" aria-label="按项目筛选"></select>
              <div class="search-wrap">
                <svg class="ico-sm search-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="7" cy="7" r="4.5"/><path d="M10.5 10.5L13.5 13.5"/></svg>
                <input type="search" id="native-search-input" placeholder="搜索对话…" aria-label="搜索对话" />
              </div>
            </div>
            <div id="native-loading" class="card-meta" hidden>正在读取 App 对话…</div>
            <div id="native-list" class="source-list scroller"></div>
          </div>

          <div id="existing-acp-view" class="panel-body" hidden>
            <div id="acp-loading" class="card-meta" hidden>正在读取 CLI 会话…</div>
            <div id="acp-list" class="source-list scroller"></div>
          </div>

          <details class="more-opts">
            <summary>更多选项（首轮指令 / 手动输入 ID）</summary>
            <input type="text" id="existing-prompt-input" placeholder="接管或 Fork 后的首轮追问（可选）" />
            <div id="manual-native-box" class="card-actions">
              <input type="text" id="manual-native-input" placeholder="手动输入 App 对话 ID" />
              <button type="button" id="manual-bind-btn" class="soft">绑定</button>
              <button type="button" id="manual-fork-btn" class="outline-accent">Fork</button>
            </div>
            <div id="manual-acp-box" class="card-actions" hidden>
              <input type="text" id="manual-acp-input" placeholder="手动输入 CLI 会话 ID" />
              <button type="button" id="manual-acp-btn" class="outline-accent">接管</button>
            </div>
          </details>
        </section>

        <section id="detail-section" class="panel-body" hidden>
          <div class="detail-head">
            <div class="detail-title-wrap">
              <span id="detail-title" class="view-title"></span>
              <span id="detail-id" class="sr-only"></span>
            </div>
            <div class="detail-actions">
              <button type="button" id="copy-id-btn" class="icon-btn" aria-label="复制会话 ID" title="复制会话 ID">
                <svg class="ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5.5 3.5h-1a1 1 0 0 0-1 1v8a1 1 0 0 0 1 1h6a1 1 0 0 0 1-1v-1"/><rect x="6.5" y="2.5" width="6" height="8" rx="1"/></svg>
              </button>
              <button type="button" id="copy-cwd-btn" class="icon-btn" aria-label="复制工作目录" title="复制工作目录">
                <svg class="ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1.8 4.5a1 1 0 0 1 1-1h3l1.3 1.4h6.1a1 1 0 0 1 1 1v6.2a1 1 0 0 1-1 1H2.8a1 1 0 0 1-1-1V4.5z"/></svg>
              </button>
              <button type="button" id="pin-ref-btn" class="soft" title="将此子会话挂到左侧主对话框作为引用胶囊" hidden>引用</button>
              <button type="button" id="wt-status-btn" class="ghost" title="查看 worktree git 改动">改动</button>
              <select id="move-parent-select" class="move-select" aria-label="移动到其他主会话" title="移动到其他主会话" hidden></select>
              <button type="button" id="archive-btn" class="ghost">归档</button>
              <button type="button" id="relay-selected-btn" class="soft" title="将当前子会话结果回传到主对话" hidden>回传</button>
              <button type="button" id="stop-btn" class="danger" hidden>停止</button>
            </div>
          </div>
          <div id="detail-meta" class="detail-meta-line"></div>
          <pre id="worktree-status-box" class="status-pre scroller" hidden></pre>
          <div class="transcript-stage">
            <div id="transcript" class="transcript scroller"></div>
            <nav id="transcript-outline" class="outline-rail" aria-label="对话大纲" hidden></nav>
            <div id="outline-popover" class="outline-popover" hidden>
              <div id="outline-pop-prompt" class="outline-pop-prompt"></div>
              <div id="outline-pop-reply" class="outline-pop-reply"></div>
              <div id="outline-pop-meta" class="outline-pop-meta"></div>
            </div>
          </div>

          <form id="composer-form" class="composer">
            <label for="msg-input" class="sr-only">发送消息</label>
            <textarea id="msg-input" rows="1" placeholder="输入消息…"></textarea>
            <div class="composer-footer">
              <span id="composer-target" class="target-tag"></span>
              <button type="submit" id="send-btn" class="primary">发送</button>
            </div>
          </form>
        </section>
      </div>
    </div>
  </div>

  <script>${bundledJs}</script>
</body>
</html>`;

const outPath = path.join(outDir, "app.html");
fs.writeFileSync(outPath, html, "utf8");
console.log(`Built ${outPath} (${Buffer.byteLength(html, "utf8")} bytes)`);

const cardRes = await build({
  entryPoints: [path.join(__dirname, "src", "card.js")],
  bundle: true,
  charset: "utf8",
  format: "iife",
  platform: "browser",
  target: ["es2022"],
  write: false,
  minify: false,
});

const bundledCardJs = cardRes.outputFiles[0].text.replace(/<\/script>/gi, "<\\/script>");

const cardHtml = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="color-scheme" content="light dark" />
  <title>Nested Session</title>
  <style>
    :root {
      color-scheme: light dark;
      --_bg-primary: #ffffff;
      --_bg-subtle: #f5f6f8;
      --_bg-hover: rgba(15, 23, 42, 0.045);
      --_bg-selected: #eceef1;
      --_fg-primary: #2c3038;
      --_fg-secondary: #6b7280;
      --_fg-muted: #9ca3af;
      --_border: rgba(15, 23, 42, 0.10);
      --_border-subtle: rgba(15, 23, 42, 0.06);
      --_btn-primary-bg: #2c3038;
      --_btn-primary-fg: #ffffff;
      --_accent: #3b82f6;
      --_danger: #dc2626;
      --_success: #16a34a;
      --_warning: #b45309;

      --bg-primary: var(--color-background-primary, var(--_bg-primary));
      --bg-secondary: var(--color-background-secondary, var(--_bg-subtle));
      --bg-hover: var(--color-background-ghost, var(--_bg-hover));
      --bg-tertiary: var(--color-background-tertiary, var(--_bg-selected));
      --fg-primary: var(--color-text-primary, var(--_fg-primary));
      --fg-secondary: var(--color-text-secondary, var(--_fg-secondary));
      --fg-muted: var(--color-text-tertiary, var(--_fg-muted));
      --border: var(--color-border-primary, var(--_border));
      --border-subtle: var(--color-border-secondary, var(--_border-subtle));
      --btn-primary-bg: var(--color-background-inverse, var(--_btn-primary-bg));
      --btn-primary-fg: var(--color-text-inverse, var(--_btn-primary-fg));
      --accent: var(--color-ring-primary, var(--_accent));
      --success: var(--color-text-success, var(--_success));
      --warning: var(--color-text-warning, var(--_warning));
      --error-text: var(--color-text-danger, var(--_danger));
      --radius-sm: var(--border-radius-sm, 6px);
      --radius-md: var(--border-radius-md, 8px);
      --ui-font-sans: var(--font-sans, "Inter", "Segoe UI", "Microsoft YaHei UI", "PingFang SC", system-ui, -apple-system, sans-serif);
      accent-color: var(--accent);
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --_bg-primary: #141517;
        --_bg-subtle: #1e2024;
        --_bg-hover: rgba(255, 255, 255, 0.055);
        --_bg-selected: #282b31;
        --_fg-primary: #eceef1;
        --_fg-secondary: #9ca3af;
        --_fg-muted: #6b7280;
        --_border: rgba(255, 255, 255, 0.11);
        --_border-subtle: rgba(255, 255, 255, 0.06);
        --_btn-primary-bg: #eceef1;
        --_btn-primary-fg: #141517;
        --_accent: #60a5fa;
        --_danger: #f87171;
        --_success: #4ade80;
        --_warning: #fbbf24;
      }
    }
    [data-theme="dark"] {
      --_bg-primary: #141517;
      --_bg-subtle: #1e2024;
      --_bg-hover: rgba(255, 255, 255, 0.055);
      --_bg-selected: #282b31;
      --_fg-primary: #eceef1;
      --_fg-secondary: #9ca3af;
      --_fg-muted: #6b7280;
      --_border: rgba(255, 255, 255, 0.11);
      --_border-subtle: rgba(255, 255, 255, 0.06);
      --_btn-primary-bg: #eceef1;
      --_btn-primary-fg: #141517;
      --_accent: #60a5fa;
      --_danger: #f87171;
      --_success: #4ade80;
      --_warning: #fbbf24;
    }
    [data-theme="light"] {
      --_bg-primary: #ffffff;
      --_bg-subtle: #f5f6f8;
      --_bg-hover: rgba(15, 23, 42, 0.045);
      --_bg-selected: #eceef1;
      --_fg-primary: #2c3038;
      --_fg-secondary: #6b7280;
      --_fg-muted: #9ca3af;
      --_border: rgba(15, 23, 42, 0.10);
      --_border-subtle: rgba(15, 23, 42, 0.06);
      --_btn-primary-bg: #2c3038;
      --_btn-primary-fg: #ffffff;
      --_accent: #3b82f6;
      --_danger: #dc2626;
      --_success: #16a34a;
      --_warning: #b45309;
    }
    * { box-sizing: border-box; }
    html, body {
      margin: 0;
      padding: 0;
      background: transparent;
      color: var(--fg-primary);
      font-family: var(--ui-font-sans);
      font-size: 13px;
      line-height: 1.45;
      -webkit-font-smoothing: antialiased;
    }
    #card-root {
      padding: 2px 0;
    }
    .inline-card {
      display: flex;
      flex-direction: column;
      gap: 4px;
      padding: 8px 12px;
      border-radius: var(--radius-md);
      border: 1px solid var(--border);
      background: var(--bg-primary);
    }
    .card-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      min-inline-size: 0;
    }
    .card-main {
      display: flex;
      align-items: center;
      gap: 7px;
      min-inline-size: 0;
      flex: 1;
    }
    .state-dot {
      width: 7px;
      height: 7px;
      border-radius: 50%;
      flex-shrink: 0;
      background: var(--fg-muted);
    }
    .state-dot.is-running,
    .state-dot.is-starting {
      background: var(--success);
    }
    .state-dot.is-proposed {
      background: var(--warning);
    }
    .state-dot.is-failed {
      background: var(--error-text);
    }
    .card-title {
      font-weight: 500;
      color: var(--fg-primary);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      min-inline-size: 0;
    }
    .state-tag {
      font-size: 11px;
      padding: 1px 6px;
      border-radius: 999px;
      background: var(--bg-secondary);
      color: var(--fg-secondary);
      flex-shrink: 0;
      white-space: nowrap;
    }
    .state-tag.is-running,
    .state-tag.is-starting {
      color: var(--success);
    }
    .state-tag.is-proposed {
      color: var(--warning);
    }
    .state-tag.is-failed {
      color: var(--error-text);
    }
    .card-actions {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      flex-shrink: 0;
    }
    button {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      height: 24px;
      padding: 0 9px;
      border-radius: var(--radius-sm);
      border: 1px solid transparent;
      background: transparent;
      color: var(--fg-secondary);
      font-family: inherit;
      font-size: 12px;
      font-weight: 400;
      cursor: pointer;
      white-space: nowrap;
      transition: background 0.12s ease, color 0.12s ease, opacity 0.12s ease;
    }
    button:hover:not(:disabled) {
      background: var(--bg-hover);
      color: var(--fg-primary);
    }
    button:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 1px;
    }
    button:disabled {
      opacity: 0.45;
      cursor: default;
    }
    button.primary {
      background: var(--btn-primary-bg);
      color: var(--btn-primary-fg);
      font-weight: 500;
    }
    button.primary:hover:not(:disabled) {
      opacity: 0.9;
      background: var(--btn-primary-bg);
      color: var(--btn-primary-fg);
    }
    button.danger {
      background: color-mix(in srgb, var(--error-text) 12%, transparent);
      color: var(--error-text);
      font-weight: 500;
    }
    button.danger:hover:not(:disabled) {
      background: color-mix(in srgb, var(--error-text) 18%, transparent);
      color: var(--error-text);
    }
    button.pin.is-pinned {
      background: color-mix(in srgb, var(--accent) 14%, transparent);
      color: var(--accent);
      font-weight: 500;
    }
    .card-meta {
      font-size: 12px;
      color: var(--fg-secondary);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      font-variant-numeric: tabular-nums;
      padding-inline-start: 14px;
    }
    .perm-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      margin-top: 2px;
      padding: 5px 8px;
      border-radius: var(--radius-sm);
      background: var(--bg-secondary);
    }
    .perm-text {
      font-size: 12px;
      color: var(--fg-primary);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      min-inline-size: 0;
      flex: 1;
    }
    .card-error {
      font-size: 12px;
      color: var(--error-text);
      padding-inline-start: 14px;
    }
  </style>
</head>
<body>
  <div id="card-root"></div>
  <script>${bundledCardJs}</script>
</body>
</html>`;

const cardOutPath = path.join(outDir, "card.html");
fs.writeFileSync(cardOutPath, cardHtml, "utf8");
console.log(`Built ${cardOutPath} (${Buffer.byteLength(cardHtml, "utf8")} bytes)`);
