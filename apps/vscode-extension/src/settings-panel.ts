import * as fs from "node:fs";
import * as vscode from "vscode";

import type { BackendClientFactory } from "./controller.js";
import type { RuntimeManager } from "./runtime/vscode-runtime.js";
import { createSettingsHandler, type SettingsInMsg, type SettingsMutationHandler } from "./settings-data.js";
import { buildSettingsDeps } from "./settings-deps.js";
import type { SettingsSectionId } from "./settings-sections.js";
import { injectThemeAttributes, themeHub, themeReadyReply } from "./theme-settings.js";

/** Settings panel: provider hot-swap, MCP server management, skills toggles, runtime
 * versions + restart. Loads the webview-ui `settings` Vite entry (dist/settings.html).
 * Mirrors setup-panel.ts/memory-panel.ts. */
export class SettingsPanel {
  private panel: vscode.WebviewPanel | null = null;
  private themeSubscription: (() => void) | null = null;
  // Section to deep-link to once the freshly-created webview signals readiness
  // (its `settings/load` mount message). Posting before mount would race the
  // webview's own message listener; deferring makes the jump reliable.
  private pendingSection: SettingsSectionId | null = null;

  constructor(
    private readonly extensionUri: vscode.Uri,
    private readonly runtimeManager: RuntimeManager,
    private readonly workspacePath: string,
    private readonly clientFactory: BackendClientFactory,
    // Resolves the backend URL the same way the chat controller does — honors an
    // explicit `crucible.backendBaseUrl` (dev-attach flow), falling back to the
    // managed backend. runtimeManager.backendUrl() alone only knows the managed
    // port, so the panel could never reach a dev backend without this.
    private readonly resolveBackendUrl: () => string,
    private readonly setSandboxEnabled: (enabled: boolean) => Promise<void>,
    private readonly afterMutation?: SettingsMutationHandler,
  ) {}

  open(section?: SettingsSectionId): void {
    if (this.panel) {
      this.panel.reveal(vscode.ViewColumn.One);
      // Already mounted — its listener is live, so navigate immediately.
      if (section) this.panel.webview.postMessage({ type: "settings/navigate", section });
      return;
    }
    this.pendingSection = section ?? null;
    this.panel = vscode.window.createWebviewPanel(
      "crucibleSettings",
      "Crucible Settings",
      vscode.ViewColumn.One,
      {
        enableScripts: true,
        localResourceRoots: [vscode.Uri.joinPath(this.extensionUri, "webview-ui", "dist")],
      }
    );
    this.panel.iconPath = vscode.Uri.joinPath(this.extensionUri, "resources", "icon.png");
    this.panel.webview.html = this.buildHtml();
    this.themeSubscription?.();
    this.themeSubscription = themeHub.subscribe((message) => {
      void this.panel?.webview.postMessage(message);
    });
    const handle = createSettingsHandler(
      this.buildDeps(), (msg) => this.panel?.webview.postMessage(msg), this.afterMutation,
    );
    this.panel.webview.onDidReceiveMessage((msg: unknown) => {
      const themeReply = themeReadyReply(msg, themeHub);
      if (themeReply) {
        void this.panel?.webview.postMessage(themeReply);
        return;
      }
      const inbound = msg as SettingsInMsg;
      // The webview posts `settings/load` on mount — the reliable "I'm ready"
      // signal. Fire the deferred deep-link navigate exactly once, then hand off.
      if (inbound?.type === "settings/load" && this.pendingSection) {
        this.panel?.webview.postMessage({ type: "settings/navigate", section: this.pendingSection });
        this.pendingSection = null;
      }
      void handle(inbound);
    });
    this.panel.onDidDispose(() => {
      this.themeSubscription?.();
      this.themeSubscription = null;
      this.panel = null;
      this.pendingSection = null;
    });
  }

  private buildDeps() {
    return buildSettingsDeps({
      runtimeManager: this.runtimeManager,
      workspacePath: this.workspacePath,
      clientFactory: this.clientFactory,
      resolveBackendUrl: this.resolveBackendUrl,
      setSandboxEnabled: this.setSandboxEnabled,
    });
  }

  private buildHtml(): string {
    const distPath = vscode.Uri.joinPath(this.extensionUri, "webview-ui", "dist");
    let rawHtml: string;
    try {
      rawHtml = fs.readFileSync(vscode.Uri.joinPath(distPath, "settings.html").fsPath, "utf8");
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : String(err);
      return `<!DOCTYPE html><html><head><meta charset="UTF-8"><title>Settings</title></head>
<body style="background:#1e1e1e;color:#ccc;font-family:sans-serif;padding:2em">
  <p>Settings webview build is missing.</p>
  <pre>Run: npm run -w crucible-vscode-extension build</pre>
  <p style="color:#888">${errMsg}</p>
</body></html>`;
    }
    const nonce = Array.from({ length: 16 }, () =>
      Math.floor(Math.random() * 256).toString(16).padStart(2, "0")
    ).join("");
    const cspSource = this.panel!.webview.cspSource;
    let html = rawHtml.replace(/(src|href)="\.\/(assets\/[^"]+)"/g, (_m, attr: string, assetPath: string) => {
      const uri = this.panel!.webview.asWebviewUri(vscode.Uri.joinPath(distPath, assetPath));
      return `${attr}="${uri}"`;
    });
    html = html.replace(/<script(?=[\s>])/g, `<script nonce="${nonce}"`);
    html = html.replace(
      "<head>",
      `<head>\n<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline' ${cspSource}; script-src 'nonce-${nonce}' ${cspSource}; img-src ${cspSource} data:; font-src ${cspSource};">`
    );
    return injectThemeAttributes(html, themeHub.settings);
  }
}
