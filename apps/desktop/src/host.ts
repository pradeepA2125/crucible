import { restoreAction, readRestoreResponse, type RestoreAction } from "./restore-protocol.js";
import { randomUUID } from "node:crypto";
import { readLifecycleReply } from "./lifecycle-protocol.js";
import { agentTranscript } from "./terminal-protocol.js";
import { parseProjectSession,ownerFor } from "../../vscode-extension/src/runtime/project-owner.js";
import { DraftVault } from "./draft-vault.js";
import type { ProjectActivity } from "./project-pool.js";
import { ThreadMetadata } from "./thread-metadata.js";
import { createGateActions } from "../../vscode-extension/src/gate-actions.js";
import { join, basename } from "node:path";
import { homedir } from "node:os";
import { createHash } from "node:crypto";
import { HttpBackendClient } from "@crucible/editor-client";
import { CrucibleController, type ControllerUI } from "../../vscode-extension/src/controller.js";
import { ChatView } from "../../vscode-extension/src/chat-view.js";
import { createControllerViewUI } from "../../vscode-extension/src/controller-view-ui.js";
import { routeChatMessage, type ChatMessageActions } from "../../vscode-extension/src/chat-message-router.js";
import { createComposerModelHost } from "../../vscode-extension/src/composer-model-host.js";
import { createHostSettingsDeps } from "../../vscode-extension/src/host-settings-deps.js";
import { createHostSetupDeps } from "../../vscode-extension/src/host-setup-deps.js";
import { createSettingsHandler, type SettingsInMsg } from "../../vscode-extension/src/settings-data.js";
import { createSetupHandler, PROVIDERS, type SetupInMsg } from "../../vscode-extension/src/setup-data.js";
import { BackendGate, normalizeBackendUrl } from "../../vscode-extension/src/backend-auth/backend-gate.js";
import { readBackendToken } from "../../vscode-extension/src/runtime/backend-token.js";
import { probeHealth } from "../../vscode-extension/src/runtime/probe-health.js";
import { isApprovalMode } from "../../vscode-extension/src/approval-mode.js";
import { DraftSession } from "../../vscode-extension/src/drafts/draft-session.js";
import { currentBaselineBackend } from "./baseline-host.js";
import { ThreadListPoller } from "./thread-list.js";
import { JsonState, EncryptedSecrets, type Encryption } from "./store.js";
import { createDesktopRuntime, assertInstalledLocalModels, INSTALL_NOTICE, runtimeUpdateNeeded } from "./runtime.js";
import { projectFiles } from "./project-files.js";
import type { Payload } from "./contract.js";
import type { VoiceThread } from "./voice/host.js";
import type { ThemeSettings } from "../../vscode-extension/src/theme-settings.js";
import type { Approvals } from "./god-mode-protocol.js";
import type { Answer, BackendReply, DriverProject, ProjectFacts, RequestOptions } from "./driver/bridge.js";
import { DriverPoller, SCREEN_PATHS, type PollerPorts } from "./driver/poller.js";
import type { ScreenHelper, ScreenHelperEvent, UserInputKind } from "./screen/helper.js";
import { ScreenControl, overtakes, type ScreenSurface } from "./screen/control.js";
import { readScreenAccess } from "./screen/access.js";
import { driverHandlerFor } from "./driver/wiring.js";
export interface HostPorts {
  draftPersistence(): boolean;
  provisionRuntime?: Parameters<typeof createDesktopRuntime>[1];
  canStartRuntime?: ()=>void;
  localTerminalBusy?(): boolean;
  takeThreadTarget?(): string | undefined;
  root: string; profile: string; resources: string; runtimeDir?: string; encryption: Encryption;
  openInspector?(kind: "memory" | "graph"): Promise<void>;
  post(message: Record<string, unknown>): void; viewIdentity(): unknown; isFocused?(): boolean;
  showChat(): void; showSetup(): void; showSettings(section?: string): void; isOpen(): boolean;
  openExternal(url: string): Promise<void>; revealFile(path: string): Promise<void>;
  readTheme(): ThemeSettings; saveTheme(theme: ThemeSettings): Promise<void>;
  log(text: string): void; backendReady(url: string): void;
  /** Set only for god mode's own project: its backend is the driver, and this carries out
   *  the requests it hands to the app. */
  driver?: { handle(op: string, args: Record<string, unknown>): Promise<Answer> };
  /** Asked for on the driver's first screen operation; null when this build has no helper. */
  screenHelper?(onEvent: (event: ScreenHelperEvent, input?: UserInputKind) => void): ScreenHelper | null;
  /** The strip and the approval card shown while god mode acts in other apps. */
  screenSurface?: ScreenSurface;
  /** The user's setting: how a step gets their approval. A click without it. */
  approvals?(): Approvals;
  /** The user's setting: god mode may see pictures of the windows it works in. */
  mayTakePictures?(): boolean;
  /** When the user last came back to the Mac. */
  userBackSince?(): number;
  /** The user's setting: god mode hears only while the talk key is held. */
  isHoldToTalk?(): boolean;
}
/** Until the app gives a surface nothing is shown, and a task must not wait for a card nobody sees. */
const NO_SURFACE: ScreenSurface = { status: () => {}, card: view => { if(view)throw new Error("There is nothing to show the card with."); } };
/** `fields` are the provider's own settings beyond the key (OpenAI-compatible's Base URL,
 *  watsonx's Space ID and URL): without them its backend cannot start. */
export interface ProviderSetup { backend: string; model: string; apiKey?: string; fields: Record<string, string>; registration: Record<string, string> }
/** A provider's declared fields, read from a project's settings. Only the env vars the provider
 *  declares: the same settings also carry policy flags, which never travel or count. */
export function providerFields(backend: string, extraEnv: Record<string, string> | undefined): { fields: Record<string, string>; missing: string[] } {
  const fields: Record<string, string> = {}, missing: string[] = [];
  for (const field of PROVIDERS.find(provider => provider.id === backend)?.extraFields ?? []) {
    const value = extraEnv?.[field.envVar]?.trim();
    if (value) fields[field.envVar] = value; else if (!field.optional) missing.push(field.label);
  }
  return { fields, missing };
}
export function createProjectHost(ports: HostPorts) {
  const { root } = ports;
  let disposed = false, restoring = false;
  let listPoller: ThreadListPoller | undefined;
  let selectedThread = "", lastTurnActive = false;
  const post = (message: Record<string, unknown>) => {
    if(message.type === "setup/preferences"){const update=runtimeUpdate();message={...message,runtimePath:ports.runtimeDir ?? join(homedir(), ".crucible", "runtime"),...(update?{runtimeUpdate:update}:{})};}
    if (message.type === "clearThread" && typeof message.threadId === "string") selectedThread = message.threadId;
    if (message.type === "renderThreadList" && typeof message.activeThreadId === "string") { selectedThread = message.activeThreadId; listPoller?.invalidate(); }
    if (message.type === "liveStatus") {
      message = { ...message, threadId: selectedThread };
      if (lastTurnActive && message.turnActive === false) void listPoller?.refresh(true);
      lastTurnActive = message.turnActive === true;
    }
    drafts.observe(message);
    ports.post(message);
  };
  let vault: DraftVault;
  const drafts = new DraftSession({ post, identity: ports.viewIdentity, admission: value => view.renderChatAdmission(value),
    changed: urgent => {if(!disposed)vault?.changed(() => drafts.exportState(), urgent);} });
  const rejectDraft = (id: string) => drafts.reject(id);
  const projectId = createHash("sha256").update(root).digest("hex");
  const state = new JsonState(join(ports.profile, "projects", projectId, "state.json"));
  const threadMetadata = new ThreadMetadata(state);
  const preferences = new JsonState(join(ports.profile, "projects", projectId, "preferences.json"));
  const readSecrets=()=>new EncryptedSecrets(new JsonState(join(ports.profile,"projects",projectId,"secrets.json")),ports.encryption);
  const secrets={get:(key:string)=>readSecrets().get(key),store:(key:string,value:string)=>readSecrets().store(key,value),delete:(key:string)=>readSecrets().delete(key)};
  const notice = (content: string) => post({ type: "appendMessage", message: { role: "agent", type: "notice", content, timestamp: new Date().toISOString(), metadata: {} } });
  vault = new DraftVault(join(ports.profile,"drafts"),projectId,ports.encryption,ports.draftPersistence, message => post({type:"desktop/draftError",message}));
  let draftError: string | undefined;
  try { const saved=vault.read(); if (saved !== undefined) drafts.importState(saved); }
  catch(error) { vault.invalidate(); draftError=error instanceof Error?error.message:"Saved drafts could not be restored."; }
  let backendURL = "", projectTrusted=false, handling=0, accessReads=0, backendGeneration=0;

  const runtime = createDesktopRuntime({ clientName:"Crucible Desktop",runtimeDir: ports.runtimeDir ?? join(homedir(), ".crucible", "runtime"), resourceDir: ports.resources,
    state, secrets, configuration: () => preferences, updateGlobalSetting: (key, value) => preferences.update(key, value),
    output: { append: ports.log, appendLine: text => ports.log(`${text}\n`), show: () => notice("Runtime logs are in the desktop profile's runtime.log file.") },
    statusBar: { set text(text: string) { post({ type: "desktop/status", text }); }, show() {}, hide() {} },
    authStatus: { text: "", show: () => notice("Backend authorization failed. Reopen the project after checking the runtime logs."), hide() {} },
    showError: async message => { notice(message); return undefined; },
  },ports.provisionRuntime,ports.canStartRuntime,{driver:!!(ports.driver ?? driverHandlerFor(root))});
  // Only a packaged app provisions its own runtime; a development build uses whatever is installed.
  const runtimeUpdate = () => ports.provisionRuntime ? runtimeUpdateNeeded(runtime.installedRuntime(), runtime.bundledManifest()) : null;
  const gate = new BackendGate({ fetch: (input, init) => fetch(input, init), readToken: readBackendToken,
    probe: port => probeHealth(port, { readToken: readBackendToken, fetchRaw: async (url, init) => { const response = await fetch(url, { ...init, redirect: "manual" }); return { status: response.status, body: await response.text() }; } }),
    now: Date.now, report: (_base, ok, reason) => runtime.setAuthError(ok ? null : reason ?? "Unauthorized"),
  });
  // What god mode may do here is decided from this project's own session. A paused project
  // has no session to read, so the last answer is kept; the bridge reads it again after waking.
  let knownRole: ProjectFacts["role"]="unknown", knownTrusted=false;
  // Trust lives in the backend process, so every restart (the idle pause included) would
  // forget it. The user's decision is kept for this app run and given to the next backend
  // this app owns; it is not saved, so a new app run starts untrusted as before.
  let userTrusted=false, retrustedGeneration=-1;
  // God mode's own project is recognised by its folder, so it is opened by the same code
  // as every other project.
  const driver = ports.driver ?? driverHandlerFor(root);
  const pollerPorts = (handle: PollerPorts["handle"]): PollerPorts => ({
    request: async (_method, path, body, signal) => {
      const base=backendURL; if(!base)throw new Error("The driver backend is not running.");
      const response=await gate.authedFetchFor(base)(`${base}${path}`,{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify(body),signal:AbortSignal.any([signal,AbortSignal.timeout(40000)])});
      return {status:response.status,body:await response.json().catch(()=>null)};
    },
    handle, log: ports.log,
    delay: (ms, signal) => new Promise<void>((resolve, reject) => {
      const timer=setTimeout(resolve,ms); signal.addEventListener("abort",()=>{clearTimeout(timer);reject(new Error("stopped"));},{once:true}); }),
  });
  const poller = driver ? new DriverPoller(pollerPorts(driver.handle)) : undefined;
  // Screen operations have their own lane, so a slow one never holds up the driver's requests.
  let screenHelper: ScreenHelper | null = null;
  const openScreen = () => disposed ? null : screenHelper ??= ports.screenHelper?.((event, input) => screenControl.onHelperEvent(event, input)) ?? null;
  const screenControl = new ScreenControl({ helper: openScreen, log: ports.log, surface: ports.screenSurface ?? NO_SURFACE,
    approvals: () => ports.approvals?.() ?? "click", mayTakePictures: () => ports.mayTakePictures?.() ?? false, userBackSince: () => ports.userBackSince?.() ?? 0, isHoldToTalk: () => ports.isHoldToTalk?.() ?? false,
    post: (path, body) => driverPort().request("POST", path, { body }) });
  const screenPoller = driver ? new DriverPoller({ ...pollerPorts((op, args) => screenControl.handle(op, args)),
    overtakes,
    unreachable: () => screenControl.backendLost(), polled: () => screenControl.polled() }, undefined, SCREEN_PATHS) : undefined;
  const startPolling = () => { poller?.start(); screenPoller?.start(); };
  const stopPolling = async () => { await Promise.all([poller?.stop(), screenPoller?.stop()]); };
  const driverPort = (): Omit<DriverProject,"id"|"name"|"open"> => ({
    root, running: () => !!backendURL, refreshed: () => { void listPoller?.refresh(true); },
    facts: async () => {
      // A provider missing a required field (an OpenAI-compatible Base URL) cannot start a backend.
      const settings=runtime.isInstalled() && !runtimeUpdate() ? await runtime.getProviderSettings() : undefined;
      const setUp=!!settings && providerFields(settings.backend,settings.extraEnv).missing.length===0;
      // A running backend is asked now; what was remembered only stands for a paused one.
      if(setUp && backendURL && !await readAccess(false))return {setUp,role:"unknown",trusted:false};
      return {setUp,role:knownRole,trusted:knownTrusted};
    },
    wake: async () => {
      if(!backendURL)await runtime.startForWorkspace(root);
      if(!backendURL)throw new Error(`${basename(root)} could not be started.`);
    },
    request: async (method, path, options: RequestOptions = {}): Promise<BackendReply> => {
      const base=backendURL; if(!base)throw new Error("This project's backend is not running.");
      const url=new URL(`${base}${path}`);
      for(const [key,value] of Object.entries(options.query??{}))if(value!==undefined)url.searchParams.set(key,String(value));
      const response=await gate.authedFetchFor(base)(url.toString(),{method,signal:AbortSignal.timeout(15000),
        ...(options.body!==undefined?{headers:{"content-type":"application/json"},body:JSON.stringify(options.body)}:{})});
      // A started turn answers with an event stream; the turn is detached, so only the status matters.
      if(options.detach && response.ok){void response.body?.cancel().catch(()=>{});return {status:response.status,body:null};}
      return {status:response.status,body:await response.json().catch(()=>null)};
    },
    // The approval process, not the session's: /message checks the id the approval mode
    // was claimed under, which is a different id from the one that names the owner.
    processId: async () => {
      const access=await readAccess(false);
      if(!access || access.role!=="owner")throw new Error("This app does not control the project.");
      const confirmed=await controller.confirmedApprovalProcess();
      if(!confirmed)throw new Error("This project's approval mode is not confirmed.");
      return confirmed;
    },
  });
  const readAccess=async(publish=true)=>{
    // Only a publishing read supersedes earlier ones. Passive reads (god mode's feed every 2 s,
    // the driver's checks, rename and trust) must not cancel a publishing read or each other.
    const base=backendURL, read=publish?++accessReads:accessReads, generation=backendGeneration;
    if(!base){projectTrusted=false;post({type:"desktop/access",state:"unavailable",workspace:root,message:"Project backend is not connected."});return;}
    const capturedOwner=ownerFor(base);
    const current=()=>base===backendURL && generation===backendGeneration && read===accessReads && capturedOwner===ownerFor(base);
    try {
      const response=await gate.authedFetchFor(base)(`${base}/v1/project/session`,{signal:AbortSignal.timeout(3000)});
      if(!response.ok)throw new Error("Runtime update required for project ownership. Inspection is read only.");
      let access=parseProjectSession(await response.json());
      if(!current())return;
      if(access.workspace!==root)throw new Error("This backend belongs to a different project.");
      let retrusted=false;
      if(userTrusted && !access.trusted && access.role==="owner" && ownerFor(base) && retrustedGeneration!==generation){
        retrustedGeneration=generation;
        const put=await gate.authedFetchFor(base)(`${base}/v1/project/trust`,{method:"PUT",headers:{"content-type":"application/json"},body:JSON.stringify({process_id:access.process_id,trusted:true}),signal:AbortSignal.timeout(5000)});
        if(!current())return;
        if(put.ok){access={...access,trusted:true};retrusted=true;}
        else ports.log(`[trust] ${basename(root)}: the restarted backend refused the trust given earlier (${put.status}).`);
      }
      projectTrusted=access.role==="owner" && !!ownerFor(backendURL) && access.trusted;
      knownRole=access.role==="owner" && !!ownerFor(backendURL)?"owner":"observer";knownTrusted=projectTrusted;
      if(publish)post({type:"desktop/access",state:access.role,workspace:root,processId:access.process_id,pid:access.pid,client:access.client_name,trusted:projectTrusted,message:access.role==="observer"?"Read only. Use the controlling client, or close it and reopen this project here.":"This client controls the project. Trust never selects Full access automatically."});
      if(retrusted)void controller.approvalTrustGranted().catch(error=>ports.log(`[trust] ${basename(root)}: re-applying the approval mode after trust failed: ${error instanceof Error?error.message:String(error)}`));
      return access;
    }catch(error){if(!current())return;projectTrusted=false;knownRole="unknown";knownTrusted=false;post({type:"desktop/access",state:"unavailable",workspace:root,message:error instanceof Error?error.message:"Ownership is unavailable."});return;}
  };
  const clientFactory = (url: string) => { const { base } = normalizeBackendUrl(url); return new HttpBackendClient({ baseUrl: base, fetchFn: gate.fetchFor(base), authToken: gate.tokenFor(base) }); };
  let controller: CrucibleController;
  const models = createComposerModelHost({ client: () => controller.configClient(), runtime,
    refreshContextUsage: () => controller.refreshContextUsage(), refreshModels: () => view.refreshModels() });
  const view = new ChatView({ postMessage: post, isOpen: ports.isOpen, identity: ports.viewIdentity,
    createRequestId: () => crypto.randomUUID(), listModels: () => models.state() });
  listPoller = new ThreadListPoller({ list: () => controller.configClient().listChatThreads(root), activeThread: () => selectedThread,
    focused: () => ports.isFocused?.() ?? true, identity: () => `${backendURL}|${String(ports.viewIdentity())}`,
    render: (threads, active) => view.renderThreadList(threads, active), log: ports.log });
  const files = projectFiles(root, runtime.runtimeDir, ports.revealFile, notice, post);
  const ui: ControllerUI = { ...createControllerViewUI(view), getWorkspacePath: () => root,
    restoreDraft: (text, recovery) => { if (!recovery || !rejectDraft(recovery.draftId)) view.restoreDraft(text, recovery); },
    staleDraft: (_text, recovery) => { if (recovery) rejectDraft(recovery.draftId); },
    renderChatAdmission: value => drafts.renderAdmission(value),
    draftCreated: (id, threadId) => drafts.created(id, threadId),
    draftAccepted: (id, threadId) => drafts.accepted(id, threadId),
    promptForGoal: async () => undefined, promptForTaskId: async () => undefined, promptForRejectReason: async () => undefined,
    promptForResumeStage: async () => undefined, promptForMaxIterationsOverride: async () => undefined, promptForScopeDecision: async () => undefined,
    showInfo: notice, showWarning: notice, showError: notice, promptSetup: message => { notice(message); ports.showSetup(); }, openChatPanel: ports.showChat,
  };
  controller = new CrucibleController(clientFactory, {
    load: async () => state.get("session", null), save: async session => state.update("session", session), clear: async () => state.update("session", undefined),
  }, { getBackendBaseUrl: () => backendURL, getDefaultMode: () => "project_edit", getPollIntervalMs: () => 1000 }, ui,
  { openDiff: async () => notice("Diff view arrives with the desktop workspace panel in the next UI checkpoint.") });
  controller.configureApproval({
    savedMode: () => { const mode = state.get("crucible.approvalMode"); return isApprovalMode(mode) ? mode : undefined; },
    reviewOn: () => runtime.getStepReview(), saveMode: async mode => { await state.update("crucible.approvalMode", mode); await runtime.setStepReview(mode === "ask"); },
    warningDismissed: () => state.get("crucible.fullAccessWarningDismissed", false), saveWarningDismissed: () => state.update("crucible.fullAccessWarningDismissed", true),
    isTrusted: () => projectTrusted, firstSendAcknowledged: () => state.get("crucible.fullAccessFirstSendAcknowledged", false),
    acknowledgeFirstSend: () => state.update("crucible.fullAccessFirstSendAcknowledged", true), confirmFirstFullAccessSend: () => view.confirmFullAccessFirstSend(basename(root)),
    sandboxEnabled: () => state.get("crucible.sandbox.enabled", true),
    saveSandboxEnabled: async enabled => { await state.update("crucible.sandbox.enabled", enabled); },
    notifySandboxUnavailable: reason => notice(`Sandbox unavailable: ${reason} — commands run unprotected.`),
  });
  controller.onBackendReachable(() => { void controller.pushPreferences({ autoAccept: !runtime.getStepReview(), planMode: runtime.getPlanMode() }); });
  controller.onAttention(thread => ports.log(`[attention] Thread ${thread} needs a decision.\n`));
  runtime.onBackendReady(() => { ++backendGeneration; backendURL = runtime.backendUrl(root) ?? ""; ports.backendReady(backendURL); void readAccess(); if(backendURL){screenControl.backendReady();startPolling();} });
  const settingsDeps = createHostSettingsDeps({ runtimeManager: runtime, workspacePath: root, clientFactory,
    resolveBackendUrl: () => backendURL, setSandboxEnabled: enabled => controller.setSandboxEnabled(enabled),
    openExternal: ports.openExternal, native: {
      readAppearance: ports.readTheme, setAppearance: ports.saveTheme,
      readEnvFlags: () => Object.fromEntries(Object.entries({ "crucible.policy.shell": "ask", "crucible.policy.scope": "ask", "crucible.webSearch.enabled": true, "crucible.webFetch.enabled": true, "crucible.memory.enabled": true, "crucible.localModels": runtime.localModels() }).map(([key, fallback]) => [key, String(key === "crucible.policy.shell" ? "ask" : preferences.get(key, fallback))])),
      updateSetting: async (key, value) => { if (key === "crucible.localModels") { const enabled = value === true || value === "true"; assertInstalledLocalModels(runtime, enabled); await runtime.setLocalModels(enabled); } else await preferences.update(key, value); },
      readInstructions: files.readInstructions, writeInstructions: async (...args) => {
        const access = await readAccess(false);
        if (access?.role !== "owner" || !ownerFor(backendURL)) throw new Error("Read only. Save project instructions in the controlling client.");
        return files.writeInstructions(...args);
      },
      openFile: async path => {
        // Global agent files are allowed only when the backend catalog names that exact file.
        try { await files.open(path); } catch {
          const catalog = await controller.configClient().listAgentDefinitions();
          if (!catalog.agents.some(agent => agent.path === path)) throw new Error("This file is not in the project or agent catalog.");
          await ports.revealFile(path);
        }
      },
    } });
  // Settings › Voice picks a voice model from the same catalog the composer's model menu shows.
  settingsDeps.listVoiceModels = async () => { const list = await models.state(); return { backend: list.current?.backend ?? null, options: list.options }; };
  const settingsHandler = createSettingsHandler(settingsDeps, post, models.afterSettingsMutation);
  const setupHandler = createSetupHandler(createHostSetupDeps({ runtime, workspace: root, clientFactory,
    openChat: ports.showChat, onBackendUrl: url => { if(url!==backendURL)++backendGeneration;backendURL = url; }, openExternal: ports.openExternal,
    install: async (progress, localModels = true) => {
      if(ports.provisionRuntime){await runtime.setLocalModels(localModels);return runtime.install(progress);}
      if (!runtime.isInstalled()) throw new Error(INSTALL_NOTICE);
      if ((runtime.installedRuntime()?.localModels ?? true) !== localModels) throw new Error(INSTALL_NOTICE);
      await runtime.setLocalModels(localModels); progress({ id: "runtime", status: "done", detail: "Using the installed runtime; no shared packages were changed." }); return { ok: true };
    }, start: async () => backendURL ? { port: Number(new URL(backendURL).port), reused: false } : runtime.startForWorkspace(root),
  }), post);
  const gateActions = createGateActions({ controller, drafts, post, setPlanMode: async (enabled, isCurrent = () => true) => {
    const client = controller.configClient();
    if (!isCurrent()) return;
    await runtime.setPlanMode(enabled);
    if (!isCurrent()) return;
    await client.setPlanMode(enabled).catch(() => undefined);
  } });
  const actions: ChatMessageActions = {
    onGateDecision: action => gateActions.submit(action),
    onCheckChatReceipt: () => controller.checkChatReceipt(),
    onMessage: (...args) => drafts.send(args[6], () => controller.sendChatMessage(...args)), onNewChat: () => drafts.navigate(() => controller.newChatThread(), false), onSwitchThread: id => drafts.navigate(() => controller.switchChatThread(id), false),
    onViewDiffFile: async () => notice("Diff view arrives with the desktop workspace panel in the next UI checkpoint."),
    onCommandDecision: (...args) => controller.handleCommandDecisionFromChat(...args), onMcpDecision: (...args) => controller.handleMcpDecisionFromChat(...args),
    onModeDecision: (...args) => controller.handleModeDecisionFromChat(...args), onClarifyDecision: (...args) => controller.handleClarifyDecisionFromChat(...args),
    onEditDecision: (...args) => controller.handleEditDecisionFromChat(...args), onStopTurn: () => controller.stopActiveTurn(), onSetReviewPref: value => controller.setReviewPref(value),
    onListPrompts: () => controller.listPrompts(), onExpandPrompt: (...args) => controller.expandPrompt(...args), onListSkills: () => controller.listSkills(),
    onProjectTrustRead: () => controller.readProjectTrust(), onProjectTrustSet: (kind, sha256) => controller.trustProjectFile(kind, sha256),
    onReady: async () => {
      const identity=ports.viewIdentity();
      post({type:"desktop/project",name:basename(root)});await controller.openChat();
      if(identity!==ports.viewIdentity() || !ports.isOpen())return;
      const target=ports.takeThreadTarget?.();
      if(target)await drafts.navigate(()=>controller.switchChatThread(target),false);
      listPoller?.start();
    }, onListModels: () => models.state(), onSetModel: (...args) => models.setModel(...args), onSetReasoningEffort: value => models.setReasoningEffort(value),
    onOpenSettings: ports.showSettings, onOpenMemoryPanel: () => ports.openInspector?.("memory"), onOpenGraphPanel: () => ports.openInspector?.("graph"),
    onListWorkspaceFiles: files.inventory, onOpenFile: path => { void files.open(path).catch(error => notice(String(error))); }, onFetchSessionTranscript: id => controller.fetchSessionTranscript(id),
    onGetPlanMode: () => runtime.getPlanMode(), onSetPlanMode: enabled => gateActions.setPlanMode(enabled),
    onGetStepReview: () => runtime.getStepReview(), onRewindPreview: id => controller.previewRewind(id), onRewindConfirm: id => controller.rewindTo(id),
    onSetOpenAgents: ids => controller.setOpenAgents(ids), onStopAgent: id => controller.stopAgent(id), onStopAllAgents: () => controller.stopAllAgents(),
    onSetOpenTeams: ids => controller.setOpenTeams(ids), onDisbandTeam: id => controller.disbandTeam(id), onTeamPlanDecision: (...args) => controller.decideTeamPlan(...args),
  };
  let outputReading=false;
  let activityRead: Promise<ProjectActivity> | undefined;
  const activity = (): Promise<ProjectActivity> => {
    if (activityRead) return activityRead;
    const actual = (async (): Promise<ProjectActivity> => {
      const localBusy = restoring || !!ports.localTerminalBusy?.() || handling > 0 || drafts.hasSubmission || !controller.canDetachProjectView();
      if (!backendURL) return { state: localBusy ? "busy" : "idle", attention: [] };
      const base = backendURL, generation = backendGeneration, owner = ownerFor(base), nonce = randomUUID();
      const before = await readAccess(false);
      const response = await gate.authedFetchFor(base)(`${base}/v1/chat/lifecycle?workspace=${encodeURIComponent(root)}&request_id=${nonce}`, {signal:AbortSignal.timeout(4000)});
      if (!response.ok) return {state:"unknown",attention:[]};
      const active = await readLifecycleReply(response);
      const after = await readAccess(false);
      if (disposed || !active.supported || active.request_id !== nonce || active.requested_workspace !== root || active.workspace_path !== root ||
        base !== backendURL || generation !== backendGeneration || owner !== ownerFor(base) || !before || !after ||
        before.process_id !== after.process_id || before.pid !== after.pid) return {state:"unknown",attention:[]};
      if (new Set(active.threads.map(t=>t.thread_id)).size !== active.threads.length) return {state:"unknown",attention:[]};
      const attention = active.threads.filter(t=>t.gates>0).map(t=>({threadId:t.thread_id,title:t.title,gates:t.gates}));
      const busy = localBusy || active.threads.some(t=>t.turn_active || t.agents.length || t.teams.length || t.sessions.length || t.gates);
      return {state:busy?"busy":"idle",attention,evidence:{identity:`${generation}:${after.process_id}:${after.pid}:${active.process_id}`,owner:after.role==="owner" && !!owner,threads:active.threads}};
    })().catch(():ProjectActivity=>({state:"unknown",attention:[]}));
    // A visible deadline never releases the physical request lease.
    const visible = Promise.race([actual,new Promise<ProjectActivity>(resolve=>{const timer=setTimeout(()=>resolve({state:"unknown",attention:[]}),12000);void actual.finally(()=>clearTimeout(timer));})]);
    activityRead = visible;
    void actual.finally(()=>{if(activityRead===visible)activityRead=undefined;});
    return visible;
  };
  const canDetach=()=>!restoring && handling===0 && !drafts.hasSubmission && controller.canDetachProjectView();
  /** A conversation's voice port over this backend. `current` says whether the session
   *  still belongs here; `sendIdle` is how a request reaches the agent when no turn runs. */
  const voicePort = (client: HttpBackendClient, threadId: string, current: () => boolean, sendIdle: VoiceThread["sendIdle"]): VoiceThread => ({
    current,
    snapshot: async signal => {
      if (!current()) throw new Error("The voice conversation changed.");
      const live = await client.getThreadLiveState(threadId, signal);
      if (!current()) throw new Error("The voice conversation changed.");
      return { active: live.turnActive, turnId: live.activeTurnId ?? null,
        processId: live.approval?.supported ? live.approval.processId : live.processId ?? null };
    },
    submit: (request, signal) => {
      if (!current()) throw new Error("The voice conversation changed.");
      return client.submitConversation(threadId, request, signal);
    },
    receipt: (id, signal) => {
      if (!current()) throw new Error("The voice conversation changed.");
      return client.conversationReceipt(threadId, id, signal);
    },
    sendIdle: (text, voiceRequest, hooks) => {
      if (!current()) throw new Error("The voice conversation changed.");
      return sendIdle(text, voiceRequest, hooks);
    },
    decide: (request, signal) => {
      if (!current()) throw new Error("The voice conversation changed.");
      return client.voiceDecide(threadId, request, signal);
    },
    commit: (decisionId, expectedProcessId, signal) => {
      if (!current()) throw new Error("The voice conversation changed.");
      return client.voiceCommit(threadId, decisionId, expectedProcessId, signal);
    },
    vocabulary: signal => client.voiceVocabulary(signal),
    narrate: (heard, answer, expectedProcessId, signal, voiceModel) => {
      if (!current()) throw new Error("The voice conversation changed.");
      return client.voiceNarrate(threadId, { heard, answer, expectedProcessId, ...(voiceModel ? { voiceModel } : {}) }, signal);
    },
  });
  const voiceThread = async (threadId: string): Promise<VoiceThread> => {
    const base = backendURL, generation = backendGeneration, view = ports.viewIdentity();
    const owner = base ? ownerFor(base) : undefined;
    const current = () => !disposed && !restoring && !!owner && base === backendURL &&
      generation === backendGeneration && view === ports.viewIdentity() && ports.isOpen() &&
      threadId === controller.memoryThreadId() && ownerFor(base) === owner;
    if (!current()) throw new Error("Open the conversation in the controlling desktop window to start voice.");
    const access = await readAccess(false);
    if (!current() || access?.role !== "owner") throw new Error("Only the controlling desktop can use voice in this conversation.");
    return voicePort(clientFactory(base), threadId, current, (text, voiceRequest, hooks) =>
      controller.sendChatMessage(text, undefined, undefined, undefined,
        runtime.getPlanMode(), undefined, undefined, undefined,
        voiceRequest ? { ...hooks, voiceRequest } : hooks));
  };
  // God mode's conversation lives in the driver backend and is never the one on screen.
  let driverThread: { generation: number; id: string } | undefined;
  const driverThreadId = async (): Promise<string> => {
    const base = backendURL, generation = backendGeneration;
    if (!driver || !base) throw new Error("God mode's backend is not running.");
    if (driverThread?.generation === generation) return driverThread.id;
    const response = await gate.authedFetchFor(base)(`${base}/v1/driver/thread`, { method: "POST",
      headers: { "content-type": "application/json" }, body: "{}", signal: AbortSignal.timeout(5000) });
    const id = response.ok ? (await response.json().catch(() => null) as { thread_id?: unknown } | null)?.thread_id : undefined;
    if (typeof id !== "string" || !id) throw new Error("God mode's conversation is unavailable.");
    if (base === backendURL && generation === backendGeneration) driverThread = { generation, id };
    return id;
  };
  /** Voice for god mode's conversation. It stays current while this driver backend runs,
   *  whatever project or chat the window shows; a backend restart ends it. */
  const driverVoiceThread = async (): Promise<VoiceThread> => {
    const threadId = await driverThreadId();
    const base = backendURL, generation = backendGeneration, owner = base ? ownerFor(base) : undefined;
    const current = () => !disposed && !!owner && base === backendURL && generation === backendGeneration && ownerFor(base) === owner;
    if (!current()) throw new Error("God mode's backend restarted. Enter God mode again.");
    const access = await readAccess(false);
    if (!current() || access?.role !== "owner") throw new Error("This app does not control God mode's backend.");
    // Every voice call carries the approval process id, and the backend refuses it (409) until
    // the approval mode is claimed. A project's composer claims it when its chat opens; god
    // mode's project is never shown, so voice claims it here, as the bridge does for sends.
    if (!await controller.confirmedApprovalProcess() || !current())
      throw new Error("God mode's approval mode is not confirmed.");
    const client = clientFactory(base);
    return voicePort(client, threadId, current, async (text, voiceRequest, hooks) => {
      let finished = false;
      try {
        const result = await client.sendChatMessage(threadId, text, undefined,
          { voiceRequiresIdle: true, ...(voiceRequest ? { voiceRequest } : {}) });
        if (result.kind === "stream") {
          for await (const event of result.events) {
            if (event.type !== "chat_response") continue;
            const chunk = (event.payload as { chunk?: unknown }).chunk;
            if (typeof chunk === "string" && chunk) hooks.chunk(chunk);
          }
        }
        finished = true;
        hooks.finish();
      } catch (error) {
        ports.log(`[god mode] the driver did not take a request: ${error instanceof Error ? error.message : String(error)}\n`);
        // As the conversation's own path does: the hook reports the failure, nothing is thrown.
        if (!finished) hooks.recover();
      }
    });
  };
  /** What god mode may copy from this project, on the user's click: the provider, its model,
   *  its key, its declared fields and the plan sign-in it uses. Nothing else of the project's
   *  setup travels. A provider missing a required field is not offered: it could not start. */
  const PLAN_SIGN_INS = ["CRUCIBLE_CHATGPT_REGISTRATION", "CRUCIBLE_CLAUDE_REGISTRATION"] as const;
  const providerSetup = async (): Promise<ProviderSetup | undefined> => {
    const settings = await runtime.getProviderSettings();
    if (!settings?.backend || !settings.model) return undefined;
    const { fields, missing } = providerFields(settings.backend, settings.extraEnv);
    if (missing.length) return undefined;
    const registration: Record<string, string> = {};
    for (const key of PLAN_SIGN_INS) { const value = settings.extraEnv?.[key]; if (value) registration[key] = value; }
    return { backend: settings.backend, model: settings.model, ...(settings.apiKey?.value ? { apiKey: settings.apiKey.value } : {}), fields, registration };
  };
  const adoptProvider = async (setup: ProviderSetup): Promise<void> => {
    // Always passed, even empty, so fields left from god mode's earlier provider are removed.
    await runtime.saveProvider(setup.backend, setup.model, setup.apiKey, setup.fields);
    if (setup.registration.CRUCIBLE_CHATGPT_REGISTRATION) await runtime.saveChatGPTRegistration(setup.registration.CRUCIBLE_CHATGPT_REGISTRATION);
    if (setup.registration.CRUCIBLE_CLAUDE_REGISTRATION) await runtime.saveClaudeRegistration(setup.registration.CRUCIBLE_CLAUDE_REGISTRATION);
    if (!runtime.isInstalled() || runtimeUpdate()) return;
    if (backendURL) await runtime.restart(root); else await runtime.startForWorkspace(root);
  };
  const fileRestore=async(threadId:string,raw:RestoreAction)=>{
    const action=restoreAction.parse(raw);
    if(disposed||restoring||!canDetach()||ports.localTerminalBusy?.())throw new Error("Finish project actions and end Your shell before using file recovery.");
    if(!threadId||threadId!==controller.memoryThreadId())throw new Error("The conversation changed. Reopen its Changes view.");
    restoring=true;
    const base=backendURL,generation=backendGeneration,identity=ports.viewIdentity(),owner=base?ownerFor(base):undefined;
    const current=()=>!disposed && base===backendURL && generation===backendGeneration && identity===ports.viewIdentity() && threadId===controller.memoryThreadId() && !!base && owner===ownerFor(base);
    try{
      const access=await readAccess(false);
      if(!current()||!owner||access?.role!=="owner"||ports.localTerminalBusy?.())throw new Error("Only the current controlling client can restore files, with Your shell ended.");
      const response=await gate.authedFetchFor(base)(`${base}/v1/chat/threads/${encodeURIComponent(threadId)}/file-restore`,{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({...action,process_id:access.process_id}),signal:AbortSignal.timeout(15000)});
      const result=await readRestoreResponse(response);
      if(!current())throw new Error("The view changed. Check this conversation's recovery history before retrying.");
      return result;
    }catch(error){
      if(error instanceof Error && (error.name==="TimeoutError"||error.name==="AbortError"||error instanceof TypeError))throw new Error("File recovery could not confirm completion. Check recovery history before trying again.");
      throw error;
    }finally{restoring=false;}
  };
  return { projectId, runtime, activity, canDetach, fileRestore, restoreBusy:()=>restoring,
    providerSetup, adoptProvider, runtimeReady: () => runtime.isInstalled() && !runtimeUpdate(),
    driverPort, godModePolling: () => poller?.running ?? false,
    screenAccess: () => readScreenAccess(openScreen()), picturesAccess: () => readScreenAccess(openScreen(), "pictures"), screenControl,
    /** macOS asks the user, and lists Crucible in System Settings. */
    askForPictures: async () => { await openScreen()?.request("ask_for_pictures", {}); },
    /** Have the screen helper watch the talk key, or stop. Rejects when it can't. */
    watchTalkKey: async (on: boolean) => {
      if(!on && !screenHelper?.running)return;
      const helper=openScreen();
      if(!helper)throw new Error("This build has no screen helper.");
      await helper.request("talk_key",{on});
    },
    /** The user left god mode. A driver that isn't running has no task to stop. */
    stopScreen: async () => { if(backendURL)await screenControl.stop(); else screenControl.end(); },
    voiceThread, driverThreadId, driverVoiceThread,
    terminalLease: async () => {
      if(restoring)throw new Error("Wait for file recovery to finish before launching Your shell.");
      const base=backendURL,generation=backendGeneration,owner=base?ownerFor(base):undefined;
      const access=await readAccess(false);
      if(!owner || !access || access.role!=="owner" || base!==backendURL || generation!==backendGeneration || ownerFor(base)!==owner)throw new Error("Only this project's controlling client can launch Your shell. Agent output remains read only.");
      return {trusted:access.trusted,current:()=>base===backendURL && generation===backendGeneration && ownerFor(base)===owner};
    },
    agentOutput: async (threadId:string,sessionId?:string) => {
      if(outputReading)throw new Error("Agent output read is already in progress.");
      if(!threadId || threadId!==controller.memoryThreadId() || !backendURL)throw new Error("Open this conversation before inspecting agent output.");
      const base=backendURL,generation=backendGeneration,identity=ports.viewIdentity();
      const current=()=>base===backendURL && generation===backendGeneration && identity===ports.viewIdentity() && threadId===controller.memoryThreadId();
      outputReading=true;
      try {
        let result;
        if(sessionId){
          const response=await gate.authedFetchFor(base)(`${base}/v1/chat/threads/${encodeURIComponent(threadId)}/sessions/${encodeURIComponent(sessionId)}/transcript`,{signal:AbortSignal.timeout(4000)});
          result={transcript:response.status===404?null:response.ok?agentTranscript.parse(await response.json()):null};
        }else {const live=await controller.configClient().getThreadLiveState(threadId,AbortSignal.timeout(4000));result={agents:(live.sessions??[]).slice(0,128)};}
        if(!current())throw new Error("Agent output changed with the conversation. Refresh its current session.");
        return result;
      }finally{outputReading=false;}
    },
    hasRecovery: () => drafts.hasRecovery, recoverDraft: () => {drafts.recover();vault.flush();},
    detach: () => { if (!canDetach()) throw new Error("Finish the current project action before switching."); if(backendURL)controller.detachProjectView(); drafts.resetView(); },
    flush: () => vault.flush(),
    persistenceChanged: () => { vault.reset(); if(ports.draftPersistence())vault.changed(()=>drafts.exportState(),true); },
    backendRunning: () => !!backendURL,
    pause: async () => {
      if (!canDetach() || (await activity()).state!=="idle" || !ownerFor(backendURL)) return false;
      // The driver's requests stop with its backend; a pause that does not happen resumes them.
      await stopPolling();
      // Whatever the pause does, a backend that is still running keeps being polled.
      try { const paused=await runtime.pause(root); if(paused){backendURL="";projectTrusted=false;screenControl.end();} return paused; }
      finally { if(backendURL)startPolling(); }
    }, inspectorSource: () => ({ client: controller.configClient(), threadId: controller.memoryThreadId(), root,
      buildIndex: () => controller.buildDependencyIndex(() => requestProjectIndex(gate, backendURL, root)) }), baselineBackend: currentBaselineBackend(() => controller.configClient()), rejectDraft, hasDraftSubmission: () => drafts.hasSubmission,
    rejectBoundaryDraft: (id: string) => drafts.rejectPrepared(id),
    abandonPreparedDraft: () => drafts.resetView(),
    // An app update without its runtime would run the old backend: Setup installs the bundled one first.
    start: async () => { if (!runtime.isInstalled() || runtimeUpdate() || !await runtime.getProviderSettings()) { ports.showSetup(); return; } if(!backendURL)await runtime.startForWorkspace(root); ports.showChat(); },
    handle: async (payload: Payload, setup: boolean) => {
      // Accepted stream bodies outlive the attached view. Their preparation,
      // pending/unknown receipt and work-start are fenced by drafts/controller.
      if(disposed)throw new Error("This project is closing.");
      if(restoring)throw new Error("Wait for file recovery to finish before another project action.");
      // Setup's install is not project work: it has its own guard (provisioner busy) and must not
      // make this project look busy to the pause that the install itself requires.
      const blocking=!["sendMessage","modeDecision","clarifyDecision"].includes(payload.type) && !(setup && payload.type==="setup/install");
      if(blocking)++handling;
      try {
      if(payload.type==="desktop/accessRead"){await readAccess();return;}
      if(payload.type==="desktop/trust"){
        const current=await readAccess(false);
        if(!current || current.role!=="owner" || current.process_id!==payload.processId)throw new Error("Project ownership changed. Reopen project access before changing trust.");
        const response=await gate.authedFetchFor(backendURL)(`${backendURL}/v1/project/trust`,{method:"PUT",headers:{"content-type":"application/json"},body:JSON.stringify({process_id:current.process_id,trusted:payload.trusted}),signal:AbortSignal.timeout(5000)});
        if(!response.ok){const result=await response.json().catch(()=>({}));throw new Error(typeof result.detail==="string"?result.detail:"Trust was not changed. Retry while the project is idle.");}
        userTrusted=payload.trusted===true;
        await readAccess();await controller.approvalTrustGranted();return;
      }
      if(payload.type==="desktop/renameShared"){
        const current=await readAccess(false);if(!current || current.role!=="owner")throw new Error("Only the controlling client can rename shared conversations.");
        const response=await gate.authedFetchFor(backendURL)(`${backendURL}/v1/chat/threads/${encodeURIComponent(payload.threadId as string)}/title`,{method:"PUT",headers:{"content-type":"application/json"},body:JSON.stringify({title:payload.title}),signal:AbortSignal.timeout(5000)});
        if(!response.ok)throw new Error("Conversation title was not changed. Reopen it and retry.");
        await listPoller?.refresh(true);post({type:"desktop/sharedRenamed",threadId:payload.threadId});return;
      }
      if(payload.type==="webviewReady"){void readAccess();if(draftError)post({type:"desktop/draftError",message:draftError});}
      if (drafts.handle(payload)) return;
      if (payload.type === "desktop/threadsRead" || payload.type === "desktop/threadsUpdate") {
        try {
          const { type: _type, requestId, ...action } = payload;
          const metadata = payload.type === "desktop/threadsRead" ? threadMetadata.read() : await threadMetadata.change(action);
          post({ type: "desktop/threadsResult", requestId, metadata });
        } catch (error) { post({ type: "desktop/threadsResult", requestId: payload.requestId, error: String(error) }); }
        return;
      }
      const ownsSubmission = drafts.dispatch(payload);
      if (setup) { await setupHandler(payload as unknown as SetupInMsg); return; }
      if (payload.type.startsWith("settings/")) { await settingsHandler(payload as unknown as SettingsInMsg); return; }
      if (await files.bridge.handle(payload)) return;
      try { await routeChatMessage(payload, actions, { postMessage: post, replayState: () => view.replayState(), answerFullAccessQuestion: (...args) => view.answerFullAccessQuestion(...args),
        setApprovalMode: (...args) => controller.setApprovalMode(...args), refreshModels: () => view.refreshModels(), showError: notice }); }
      catch (error) { if (ownsSubmission) rejectDraft(payload.draftId as string); throw error; }
      } finally { if(blocking)--handling; }
    },
    refreshThreadList: () => listPoller?.refresh(true),
    refreshAfterRefusal: () => controller.pollThreadLiveState(),
    dispose: async (discardDrafts = false) => {
      // Persistence is a preflight: failure leaves the controller, drafts and
      // runtime intact so Cancel/retry can recover exact unsaved bytes.
      if(discardDrafts)vault.discardPending();
      else {try{vault.dispose();}catch(error){throw new AggregateError([error],"Project draft cleanup failed. Drafts and work remain available; retry saving or explicitly discard unsaved edits.");}}
      // First, because the polls wait for an action already under way.
      screenControl.end();
      disposed = true; const errors: unknown[] = [];
      try { await stopPolling(); } catch (error) { errors.push(error); }
      // After the polls: a request made on a closed helper would start a new process.
      try { await screenHelper?.close(); } catch (error) { errors.push(error); }
      for (const clean of [() => listPoller?.dispose(), () => controller.dispose(),
        () => view.disposeViewState(), () => files.dispose(), () => drafts.dispose()]) {
        try { clean(); } catch (error) { errors.push(error); }
      }
      try { await runtime.dispose(); } catch (error) { errors.push(error); }
      if (errors.length) throw new AggregateError(errors, "Project cleanup failed. Retry quitting."); },
  };
}

export async function requestProjectIndex(gate: BackendGate, base: string, root: string): Promise<void> {
  const response = await gate.authedFetchFor(base)(`${base}/v1/index/build`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ workspace_path: root }), signal: AbortSignal.timeout(15000),
  });
  void response.body?.cancel().catch(() => {});
  if (!response.ok) throw new Error(`Index build failed (${response.status}).`);
}
