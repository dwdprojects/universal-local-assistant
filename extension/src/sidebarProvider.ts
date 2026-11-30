/**
 * Penyedia Sidebar Webview (panel chat) untuk Universal Local Coding Assistant.
 *
 * Fitur:
 * - Tampilkan riwayat chat persisten per sesi webview.
 * - Syntax highlighting 100% offline sesuai bahasa terdeteksi.
 * - Tombol aksi per blok kode: Copy Code, Insert at Cursor, Save to File.
 * - Tampilkan sumber jawaban, versi SDK, peringatan deprecated, status backend & sync.
 */

import * as crypto from 'crypto';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import * as vscode from 'vscode';
import {
  ApiClient,
  BackendApiError,
  ChatResponse,
  EditorContext,
  EngineMode,
  ImageAttachment,
  SelectedCodeSnippet,
} from './apiClient';
import { BackendManager, ServerState } from './backendManager';
import { ChangeManager, SerializedProposal } from './changeManager';

export interface ExtensionCallbacks {
  getEditorContext: () => EditorContext;
  getLanguageOverride: () => string | null;
  getCacheThresholdMb: () => number;
  getFlagConfig: () => {
    engineMode: EngineMode;
    onlineDocsEnabled: boolean;
    ollamaModel: string;
    ollamaUrl: string;
    browserHeadless: boolean;
    externalLlmUrl: string;
    externalLlmModel: string;
    externalLlmApiKey: string;
  };
  onStartServer: () => Promise<void>;
  onStopServer: () => void;
  onSyncKnowledge: () => Promise<void>;
  onTeachSomething: (prefillQuestion?: string, prefillLang?: string) => Promise<void>;
  onSwitchLanguage: () => Promise<void>;
  onShowVersions: () => Promise<void>;
  onWhatsNew: () => Promise<void>;
  onManageBrainCache: () => Promise<void>;
  onBrowseOsFolder: () => Promise<void>;
  onSwitchEngineMode: () => Promise<void>;
  onSelectOllamaModel: () => Promise<void>;
  onToggleOnlineDocs: () => Promise<void>;
  onShowSystemSpecs: () => Promise<void>;
  onRunBrowserAgent: () => Promise<void>;
  onRunCodingAgent: () => Promise<void>;
  onViewBrowserRecordings: () => Promise<void>;
  onRateAnswer: (interactionId?: number, action?: 'up' | 'down', query?: string, language?: string) => Promise<void>;
  onCorrectAnswer: (interactionId?: number, prefillQuery?: string, prefillLang?: string, prefillCode?: string) => Promise<void>;
  onConfirmPendingKnowledge: () => Promise<void>;
  onRunEvaluation: () => Promise<void>;
  onShowAccuracyMetrics: () => Promise<void>;
  onShowLearningReport: () => Promise<void>;
  onToggleBrainMode: () => Promise<void>;
  onHardwareSpecsCheck: () => Promise<void>;
  onCacheThresholdCheck: (cacheMb: number, thresholdMb: number) => Promise<void>;
  handleApiError: (err: unknown) => Promise<void>;
}

const IMAGE_EXT_MIME: Record<string, string> = {
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.gif': 'image/gif',
  '.bmp': 'image/bmp',
};

const LANGUAGE_EXT_MAP: Record<string, string> = {
  dart: '.dart',
  python: '.py',
  javascript: '.js',
  typescript: '.ts',
  go: '.go',
  rust: '.rs',
  java: '.java',
  cpp: '.cpp',
  php: '.php',
  kotlin: '.kt',
  swift: '.swift',
  elixir: '.ex',
  json: '.json',
  bash: '.sh',
};

export class SidebarProvider implements vscode.WebviewViewProvider {
  public static readonly viewType = 'universalAssistant.chatView';

  private view?: vscode.WebviewView;
  private isSyncing = false;
  private lastSymbolsCount = 0;
  private lastDocsCount = 0;
  private lastCacheMb = 0;
  private cacheExceedsThreshold = false;
  private lastPendingCount = 0;
  private lastBrainMode: 'from_scratch' | 'local_llm' = 'from_scratch';
  private lastInteraction?: { id?: number; query: string; language: string; code: string };
  private sessionId = `session_${crypto.randomBytes(5).toString('hex')}`;
  private pendingSnippetsToAttach: SelectedCodeSnippet[] = [];

  public getLastInteraction(): { id?: number; query: string; language: string; code: string } | undefined {
    return this.lastInteraction;
  }

  public attachSelectedSnippet(snippet: SelectedCodeSnippet): void {
    if (this.view) {
      this.view.webview.postMessage({ type: 'snippetAttached', snippet });
    } else {
      this.pendingSnippetsToAttach.push(snippet);
    }
  }

  public getSessionId(): string {
    return this.sessionId;
  }

  public resetSessionAfterClear(): void {
    this.sessionId = `session_${crypto.randomBytes(5).toString('hex')}`;
    this.postStatusUpdate(this.backendManager.getState());
  }

  constructor(
    private readonly extensionUri: vscode.Uri,
    private readonly apiClient: ApiClient,
    private readonly backendManager: BackendManager,
    private readonly changeManager: ChangeManager,
    private readonly callbacks: ExtensionCallbacks
  ) {
    this.backendManager.onStateChanged((state) => {
      this.postStatusUpdate(state);
    });
    this.changeManager.onDidUpdate((pending) => {
      this.view?.webview.postMessage({
        type: 'pendingBarUpdate',
        pending,
      });
    });
  }

  public resolveWebviewView(
    webviewView: vscode.WebviewView,
    _context: vscode.WebviewViewResolveContext,
    _token: vscode.CancellationToken
  ): void {
    this.view = webviewView;
    webviewView.webview.options = {
      enableScripts: true,
      localResourceRoots: [vscode.Uri.joinPath(this.extensionUri, 'webview')],
    };

    webviewView.webview.html = this.buildHtml(webviewView.webview);

    webviewView.webview.onDidReceiveMessage(async (msg) => {
      switch (msg.type) {
        case 'ready':
        case 'refreshStatus':
          await this.syncLiveStatus();
          this.view?.webview.postMessage({
            type: 'pendingBarUpdate',
            pending: this.changeManager.getPendingSerialized(),
          });
          if (this.pendingSnippetsToAttach.length > 0) {
            for (const sn of this.pendingSnippetsToAttach.splice(0)) {
              this.view?.webview.postMessage({ type: 'snippetAttached', snippet: sn });
            }
          }
          break;
        case 'ask': {
          const text = typeof msg.text === 'string' ? msg.text.trim() : '';
          const attachedPaths = Array.isArray(msg.attachedPaths)
            ? msg.attachedPaths.filter((p: unknown): p is string => typeof p === 'string')
            : [];
          const images: ImageAttachment[] = Array.isArray(msg.images)
            ? msg.images
                .filter(
                  (im: unknown): im is ImageAttachment =>
                    Boolean(im && typeof (im as ImageAttachment).dataBase64 === 'string')
                )
                .slice(0, 4)
            : [];
          const selectedSnippets: SelectedCodeSnippet[] = Array.isArray(msg.selectedSnippets)
            ? msg.selectedSnippets
                .filter(
                  (sn: unknown): sn is SelectedCodeSnippet =>
                    Boolean(sn && typeof (sn as SelectedCodeSnippet).content === 'string')
                )
                .slice(0, 4)
            : [];
          if (text || images.length > 0 || selectedSnippets.length > 0) {
            await this.handleUserQuestion(text, attachedPaths, images, selectedSnippets);
          }
          break;
        }
        case 'openSnippetLocation':
          if (typeof msg.filePath === 'string' && fs.existsSync(msg.filePath)) {
            const doc = await vscode.workspace.openTextDocument(vscode.Uri.file(msg.filePath));
            const ed = await vscode.window.showTextDocument(doc, { preview: false });
            const sLine = Math.max(0, (Number(msg.startLine) || 1) - 1);
            const eLine = Math.max(sLine, (Number(msg.endLine) || sLine + 1) - 1);
            const targetRange = new vscode.Range(
              sLine,
              0,
              Math.min(eLine, doc.lineCount - 1),
              doc.lineAt(Math.min(eLine, doc.lineCount - 1)).text.length
            );
            ed.selection = new vscode.Selection(targetRange.start, targetRange.end);
            ed.revealRange(targetRange, vscode.TextEditorRevealType.InCenter);
          }
          break;
        case 'pickFiles':
        case 'pickImage':
          await this.handlePickFiles();
          break;
        case 'newSession':
          this.sessionId = `session_${crypto.randomBytes(5).toString('hex')}`;
          this.postStatusUpdate(this.backendManager.getState());
          break;
        case 'manageBrainCache':
          await this.callbacks.onManageBrainCache();
          break;
        case 'browseOsFolder':
          await this.callbacks.onBrowseOsFolder();
          break;
        case 'switchEngineMode':
          await this.callbacks.onSwitchEngineMode();
          break;
        case 'selectOllamaModel':
          await this.callbacks.onSelectOllamaModel();
          break;
        case 'toggleOnlineDocs':
          await this.callbacks.onToggleOnlineDocs();
          break;
        case 'showSystemSpecs':
          await this.callbacks.onShowSystemSpecs();
          break;
        case 'runBrowserAgent':
          await this.callbacks.onRunBrowserAgent();
          break;
        case 'runCodingAgent':
          await this.callbacks.onRunCodingAgent();
          break;
        case 'viewBrowserRecordings':
          await this.callbacks.onViewBrowserRecordings();
          break;
        case 'openLocalPath':
          if (typeof msg.filePath === 'string' && fs.existsSync(msg.filePath)) {
            const targetUri = vscode.Uri.file(msg.filePath);
            if (msg.reveal) {
              await vscode.commands.executeCommand('revealFileInOS', targetUri);
            } else {
              await vscode.env.openExternal(targetUri);
            }
          }
          break;
        case 'openExternalUrl':
          if (typeof msg.url === 'string' && /^https?:\/\//i.test(msg.url.trim())) {
            await vscode.env.openExternal(vscode.Uri.parse(msg.url.trim()));
          }
          break;
        case 'searchFiles':
          await this.handleSearchFiles(typeof msg.query === 'string' ? msg.query : '');
          break;
        case 'attachDroppedUri':
          if (typeof msg.raw === 'string') {
            await this.handleAttachDroppedUri(msg.raw);
          }
          break;
        case 'openDiff':
          if (typeof msg.id === 'string') {
            await this.changeManager.openDiff(msg.id);
          }
          break;
        case 'acceptChange':
          if (typeof msg.id === 'string') {
            const updated = await this.changeManager.acceptChange(msg.id);
            if (updated) {
              void this.apiClient.recordAcceptedFile(this.sessionId, updated.targetPath, updated.mode);
              this.view?.webview.postMessage({
                type: 'proposalUpdated',
                proposal: this.changeManager.serialize(updated),
              });
            }
          }
          break;
        case 'rejectChange':
          if (typeof msg.id === 'string') {
            const updated = await this.changeManager.rejectChange(msg.id);
            if (updated) {
              this.view?.webview.postMessage({
                type: 'proposalUpdated',
                proposal: this.changeManager.serialize(updated),
              });
            }
          }
          break;
        case 'changeTargetPath':
          if (typeof msg.id === 'string') {
            const updated = await this.changeManager.changeTargetPath(msg.id);
            if (updated) {
              this.view?.webview.postMessage({
                type: 'proposalUpdated',
                proposal: this.changeManager.serialize(updated),
              });
            }
          }
          break;
        case 'openFile':
          if (typeof msg.id === 'string') {
            await this.changeManager.openFile(msg.id);
          }
          break;
        case 'acceptAll': {
          const accepted = await this.changeManager.acceptAll();
          for (const p of accepted) {
            this.view?.webview.postMessage({
              type: 'proposalUpdated',
              proposal: this.changeManager.serialize(p),
            });
          }
          break;
        }
        case 'rejectAll': {
          const rejected = await this.changeManager.rejectAll();
          for (const p of rejected) {
            this.view?.webview.postMessage({
              type: 'proposalUpdated',
              proposal: this.changeManager.serialize(p),
            });
          }
          break;
        }
        case 'proposeToActiveFile':
          if (typeof msg.code === 'string') {
            const proposal = await this.changeManager.createProposalFromCode({
              code: msg.code,
              language: msg.language || 'plaintext',
              forceMode: 'modify_active',
            });
            if (proposal) {
              this.view?.webview.postMessage({
                type: 'assistantMessage',
                payload: {
                  answer: `Perubahan pada **${proposal.displayPath}** sudah ditampilkan langsung di editor.`,
                  code: '',
                  code_language: proposal.language,
                  proposal: this.changeManager.serialize(proposal),
                  sources: [],
                  deprecated_warnings: [],
                  needs_clarification: false,
                  can_learn: false,
                  meta: 'Edit langsung di editor siap Accept / Reject',
                },
              });
            }
          }
          break;
        case 'copyCode':
          if (typeof msg.code === 'string') {
            await vscode.env.clipboard.writeText(msg.code);
            vscode.window.showInformationMessage('Kode berhasil disalin ke clipboard.');
          }
          break;
        case 'insertCode':
          if (typeof msg.code === 'string') {
            await this.insertCodeAtCursor(msg.code, msg.language);
          }
          break;
        case 'saveCode':
          if (typeof msg.code === 'string') {
            await this.saveCodeToFile(msg.code, msg.language);
          }
          break;
        case 'startServer':
          await this.callbacks.onStartServer();
          await this.syncLiveStatus();
          break;
        case 'stopServer':
          this.callbacks.onStopServer();
          await this.syncLiveStatus();
          break;
        case 'syncKnowledge':
          await this.callbacks.onSyncKnowledge();
          break;
        case 'teachSomething':
          await this.callbacks.onTeachSomething(msg.question, msg.language);
          break;
        case 'switchLanguage':
          await this.callbacks.onSwitchLanguage();
          break;
        case 'showVersions':
          await this.callbacks.onShowVersions();
          break;
        case 'whatsNew':
          await this.callbacks.onWhatsNew();
          break;
        case 'rateAnswer':
          await this.callbacks.onRateAnswer(
            typeof msg.interactionId === 'number' ? msg.interactionId : undefined,
            msg.action === 'down' ? 'down' : 'up',
            typeof msg.query === 'string' ? msg.query : undefined,
            typeof msg.language === 'string' ? msg.language : undefined
          );
          await this.syncLiveStatus();
          break;
        case 'correctAnswer':
          await this.callbacks.onCorrectAnswer(
            typeof msg.interactionId === 'number' ? msg.interactionId : undefined,
            typeof msg.query === 'string' ? msg.query : undefined,
            typeof msg.language === 'string' ? msg.language : undefined,
            typeof msg.code === 'string' ? msg.code : undefined
          );
          await this.syncLiveStatus();
          break;
        case 'saveToKb':
          try {
            const qText = typeof msg.query === 'string' ? msg.query.trim() : '';
            const aText = typeof msg.answer === 'string' ? msg.answer.trim() : '';
            if (!qText || !aText) {
              vscode.window.showWarningMessage('Pertanyaan atau jawaban kosong — tidak dapat disimpan ke KB.');
              break;
            }
            const langVal =
              typeof msg.language === 'string' && msg.language && msg.language !== 'unknown'
                ? msg.language
                : 'general';
            const intentVal =
              typeof msg.intent === 'string' && msg.intent ? msg.intent : 'general_qa';
            const saved = await this.apiClient.learn({
              question: qText,
              answer: aText.slice(0, 2200),
              language: langVal,
              intent: intentVal,
              code_snippet: typeof msg.code === 'string' ? msg.code.slice(0, 3000) : '',
              tags: ['self_learned', 'saved_from_chat', 'verified'],
            });
            vscode.window.showInformationMessage(
              `Disimpan ke Knowledge Base offline (${langVal} · ${saved.entry.id}).`
            );
            await this.syncLiveStatus();
          } catch (err) {
            const errMsg = err instanceof Error ? err.message : String(err);
            vscode.window.showErrorMessage(`Gagal menyimpan ke KB offline: ${errMsg}`);
          }
          break;
        case 'enableAutoAiAndRetry': {
          const cfg = vscode.workspace.getConfiguration('universalAssistant');
          await cfg.update('engineMode', 'auto', vscode.ConfigurationTarget.Global);
          await cfg.update('onlineDocsEnabled', true, vscode.ConfigurationTarget.Global);
          this.notifyContextChanged();
          vscode.window.showInformationMessage(
            'Mode Auto AI + Smart Web Search aktif! Memproses ulang pertanyaan Anda...'
          );
          const retryQuery = typeof msg.query === 'string' ? msg.query.trim() : '';
          if (retryQuery) {
            await this.handleUserQuestion(retryQuery);
          }
          break;
        }
        case 'showAccuracyMetrics':
          await this.callbacks.onShowAccuracyMetrics();
          break;
        case 'confirmPendingKnowledge':
          await this.callbacks.onConfirmPendingKnowledge();
          await this.syncLiveStatus();
          break;
        case 'toggleBrainMode':
          await this.callbacks.onToggleBrainMode();
          await this.syncLiveStatus();
          break;
      }
    });
  }

  /**
   * Membuka panel sidebar dan mengirimkan pertanyaan ke backend.
   */
  public async askFromCommand(question: string): Promise<void> {
    await vscode.commands.executeCommand('universalAssistant.chatView.focus');
    await this.handleUserQuestion(question);
  }

  /**
   * Menampilkan pesan sistem/informasi (mis. hasil Generate Snippet, Versions, What's New) di webview.
   */
  public async postAssistantCard(payload: {
    title?: string;
    answer: string;
    code?: string;
    code_language?: string;
    proposal?: SerializedProposal;
    sources?: Array<{ label: string; sdk_version?: string | null }>;
    deprecated_warnings?: Array<{ symbol: string; replacement: string }>;
    meta?: string;
  }): Promise<void> {
    await vscode.commands.executeCommand('universalAssistant.chatView.focus');
    this.view?.webview.postMessage({
      type: 'assistantMessage',
      payload: {
        answer: payload.title ? `**${payload.title}**\n\n${payload.answer}` : payload.answer,
        code: payload.code || '',
        code_language: payload.code_language || 'plaintext',
        proposal: payload.proposal || null,
        sources: payload.sources || [],
        deprecated_warnings: payload.deprecated_warnings || [],
        needs_clarification: false,
        can_learn: false,
        meta: payload.meta || '',
      },
    });
  }

  public setSyncing(syncing: boolean, symbolsCount?: number, docsCount?: number): void {
    this.isSyncing = syncing;
    if (typeof symbolsCount === 'number') {
      this.lastSymbolsCount = symbolsCount;
    }
    if (typeof docsCount === 'number') {
      this.lastDocsCount = docsCount;
    }
    this.postStatusUpdate(this.backendManager.getState());
  }

  public async syncLiveStatus(): Promise<void> {
    const isUp = await this.backendManager.refreshHealth();
    const thresholdMb = this.callbacks.getCacheThresholdMb();
    if (isUp) {
      try {
        const health = await this.apiClient.health(thresholdMb);
        this.lastSymbolsCount = health.local_index.symbols_count;
        this.lastDocsCount = health.local_index.documents_count;
        if (health.brain) {
          this.lastCacheMb = health.brain.cache_mb;
          this.cacheExceedsThreshold = health.brain.exceeds_threshold;
          if (health.brain.exceeds_threshold) {
            void this.callbacks.onCacheThresholdCheck(health.brain.cache_mb, thresholdMb);
          }
        }
        if (health.accuracy_engine) {
          this.lastPendingCount = health.accuracy_engine.pending_candidates || 0;
          this.lastBrainMode = health.accuracy_engine.brain_mode || 'from_scratch';
        }
        void this.callbacks.onHardwareSpecsCheck();
      } catch {
        // Abaikan jika gagal sesaat
      }
    }
    this.postStatusUpdate(this.backendManager.getState());
  }

  public notifyContextChanged(): void {
    this.postStatusUpdate(this.backendManager.getState());
  }

  private postStatusUpdate(serverState: ServerState): void {
    const ctx = this.callbacks.getEditorContext();
    const override = this.callbacks.getLanguageOverride();
    const activeContextLabel = override
      ? `${override} (manual)`
      : ctx.fileName
        ? `${ctx.languageId || path.extname(ctx.fileName)} · ${ctx.fileName}`
        : 'Auto';

    const flags = this.callbacks.getFlagConfig();
    this.view?.webview.postMessage({
      type: 'statusUpdate',
      serverState,
      isSyncing: this.isSyncing,
      symbolsCount: this.lastSymbolsCount,
      docsCount: this.lastDocsCount,
      cacheMb: this.lastCacheMb,
      cacheExceedsThreshold: this.cacheExceedsThreshold,
      pendingCandidatesCount: this.lastPendingCount,
      brainMode: this.lastBrainMode,
      sessionId: this.sessionId,
      engineMode: flags.engineMode,
      onlineDocsEnabled: flags.onlineDocsEnabled,
      ollamaModel: flags.ollamaModel,
      externalLlmModel: flags.externalLlmModel,
      externalLlmUrl: flags.externalLlmUrl,
      contextLabel: activeContextLabel,
    });
  }

  /**
   * Mencari file di workspace + tab terbuka ATAU menjelajahi path OS langsung
   * (mis. `@~/Documents/`, `@/home/...`, `@C:\Users\...`) untuk autocomplete popup `@`.
   */
  private async handleSearchFiles(query: string): Promise<void> {
    const rawQ = (query || '').trim();
    const q = rawQ.toLowerCase();

    // Mode OS Path Autocomplete: jika query dimulai dengan ~, /, drive Windows (C:\), atau folder standar OS
    const homeDir = os.homedir();
    let osBasePath: string | null = null;
    if (rawQ.startsWith('~')) {
      osBasePath = path.join(homeDir, rawQ.slice(1));
    } else if (rawQ.startsWith('/') || /^[a-zA-Z]:[\\/]/.test(rawQ)) {
      osBasePath = rawQ;
    } else if (/^(documents|dokumen|downloads|desktop|pictures)([\\/]|$)/i.test(rawQ)) {
      const normalized = rawQ
        .replace(/^dokumen/i, 'Documents')
        .replace(/^documents/i, 'Documents')
        .replace(/^downloads/i, 'Downloads')
        .replace(/^desktop/i, 'Desktop')
        .replace(/^pictures/i, 'Pictures');
      osBasePath = path.join(homeDir, normalized);
    }

    if (osBasePath) {
      const endsWithSep = rawQ.endsWith('/') || rawQ.endsWith('\\');
      const dirToRead = endsWithSep || (fs.existsSync(osBasePath) && fs.statSync(osBasePath).isDirectory())
        ? osBasePath
        : path.dirname(osBasePath);
      const filterPrefix = endsWithSep || dirToRead === osBasePath
        ? ''
        : path.basename(osBasePath).toLowerCase();

      const osItems: Array<{
        fileName: string;
        relativePath: string;
        filePath: string;
        languageId: string;
        isOpen: boolean;
        isDir: boolean;
      }> = [];

      try {
        if (fs.existsSync(dirToRead) && fs.statSync(dirToRead).isDirectory()) {
          const entries = fs.readdirSync(dirToRead, { withFileTypes: true });
          for (const ent of entries) {
            if (ent.name.startsWith('.')) {
              continue;
            }
            if (filterPrefix && !ent.name.toLowerCase().includes(filterPrefix)) {
              continue;
            }
            const fullPath = path.join(dirToRead, ent.name);
            const isDir = ent.isDirectory();
            osItems.push({
              fileName: isDir ? `${ent.name}/` : ent.name,
              relativePath: fullPath.replace(homeDir, '~').replace(/\\/g, '/'),
              filePath: fullPath,
              languageId: '',
              isOpen: false,
              isDir,
            });
          }
          osItems.sort((a, b) => Number(b.isDir) - Number(a.isDir) || a.fileName.localeCompare(b.fileName));
        }
      } catch {
        // Lewati jika folder sistem tidak punya izin baca
      }

      this.view?.webview.postMessage({
        type: 'fileSearchResults',
        query,
        files: osItems.slice(0, 18),
      });
      return;
    }

    const wsRoot = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath || '';
    const seen = new Map<
      string,
      { fileName: string; relativePath: string; filePath: string; languageId: string; isOpen: boolean; isDir: boolean; priority: number }
    >();

    const activePath = vscode.window.activeTextEditor?.document.uri.fsPath;

    // 1. Masukkan seluruh file yang sedang dibuka di tab editor (prioritas tertinggi)
    for (const doc of vscode.workspace.textDocuments) {
      if (doc.uri.scheme !== 'file' || doc.isUntitled) {
        continue;
      }
      const fsPath = doc.uri.fsPath;
      const rel = (wsRoot ? path.relative(wsRoot, fsPath) : path.basename(fsPath)).replace(/\\/g, '/');
      const fileName = path.basename(fsPath);
      if (!q || fileName.toLowerCase().includes(q) || rel.toLowerCase().includes(q)) {
        seen.set(fsPath, {
          fileName,
          relativePath: rel,
          filePath: fsPath,
          languageId: doc.languageId,
          isOpen: true,
          isDir: false,
          priority: fsPath === activePath ? 0 : 1,
        });
      }
    }

    // 2. Cari file di workspace (skip folder cache/build berat)
    const exclude = '**/{node_modules,.git,.venv,venv,build,out,dist,.dart_tool,__pycache__,target,.gradle}/**';
    const uris = await vscode.workspace.findFiles('**/*', exclude, 200);
    for (const uri of uris) {
      const fsPath = uri.fsPath;
      if (seen.has(fsPath)) {
        continue;
      }
      const rel = (wsRoot ? path.relative(wsRoot, fsPath) : path.basename(fsPath)).replace(/\\/g, '/');
      const fileName = path.basename(fsPath);
      if (!q || fileName.toLowerCase().includes(q) || rel.toLowerCase().includes(q)) {
        seen.set(fsPath, {
          fileName,
          relativePath: rel,
          filePath: fsPath,
          languageId: '',
          isOpen: false,
          isDir: false,
          priority: 2,
        });
      }
    }

    // 3. Tambahkan pintasan folder OS standar jika query kosong atau cocok (Documents, Downloads, Home)
    for (const stdName of ['Documents', 'Downloads', 'Desktop']) {
      const stdPath = path.join(homeDir, stdName);
      if (fs.existsSync(stdPath) && (!q || stdName.toLowerCase().includes(q))) {
        seen.set(stdPath, {
          fileName: `${stdName}/`,
          relativePath: `~/${stdName}/`,
          filePath: stdPath,
          languageId: '',
          isOpen: false,
          isDir: true,
          priority: 3,
        });
      }
    }

    const sorted = Array.from(seen.values())
      .sort((a, b) => a.priority - b.priority || a.relativePath.length - b.relativePath.length || a.fileName.localeCompare(b.fileName))
      .slice(0, 16);

    this.view?.webview.postMessage({
      type: 'fileSearchResults',
      query,
      files: sorted,
    });
  }

  /**
   * Membuka dialog file picker terpadu bergaya Antigravity ("Add Context -> Files"):
   * mendukung pemilihan gambar/screenshot (PNG/JPG/WebP/GIF) sekaligus file kode/teks dari OS mana pun.
   */
  private async handlePickFiles(): Promise<void> {
    const picked = await vscode.window.showOpenDialog({
      canSelectMany: true,
      openLabel: 'Lampirkan ke Chat',
      filters: {
        'Semua File & Gambar': [
          'png', 'jpg', 'jpeg', 'webp', 'gif', 'bmp',
          'html', 'htm', 'css', 'scss', 'js', 'jsx', 'ts', 'tsx',
          'dart', 'kt', 'kts', 'java', 'py', 'go', 'rs', 'php', 'rb', 'swift', 'c', 'cpp',
          'json', 'yaml', 'yml', 'xml', 'toml', 'gradle', 'sql', 'md', 'txt', 'sh',
        ],
        'Gambar / Screenshot': ['png', 'jpg', 'jpeg', 'webp', 'gif', 'bmp'],
        'Semua File (*)': ['*'],
      },
    });
    if (!picked || picked.length === 0) {
      return;
    }

    const wsRoot = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath || '';
    const images: ImageAttachment[] = [];
    const attached: Array<{ fileName: string; relativePath: string; filePath: string; languageId: string }> = [];

    for (const uri of picked.slice(0, 8)) {
      const fsPath = uri.fsPath;
      if (!fs.existsSync(fsPath)) {
        continue;
      }
      const stat = fs.statSync(fsPath);
      if (!stat.isFile()) {
        continue;
      }

      const ext = path.extname(fsPath).toLowerCase();
      if (IMAGE_EXT_MIME[ext]) {
        if (images.length < 4) {
          const img = this.readImageFileAsAttachment(fsPath);
          if (img) {
            images.push(img);
          }
        }
        continue;
      }

      // Lindungi file kredensial sensitif agar tidak dilampirkan tak sengaja
      const baseLower = path.basename(fsPath).toLowerCase();
      if (
        baseLower === '.env' ||
        baseLower.startsWith('.env.') ||
        baseLower === 'id_rsa' ||
        baseLower === 'id_ed25519' ||
        ext === '.pem' ||
        ext === '.key' ||
        ext === '.p12'
      ) {
        vscode.window.showWarningMessage(
          `File kredensial sensitif (${path.basename(fsPath)}) tidak dilampirkan demi keamanan.`
        );
        continue;
      }

      if (stat.size > 2 * 1024 * 1024) {
        vscode.window.showWarningMessage(
          `File ${path.basename(fsPath)} terlalu besar (> 2 MB) untuk dilampirkan langsung ke chat.`
        );
        continue;
      }

      const openDoc = vscode.workspace.textDocuments.find((d) => d.uri.fsPath === fsPath);
      const rel = (
        wsRoot && fsPath.startsWith(wsRoot) ? path.relative(wsRoot, fsPath) : fsPath.replace(os.homedir(), '~')
      ).replace(/\\/g, '/');

      attached.push({
        fileName: path.basename(fsPath),
        relativePath: rel,
        filePath: fsPath,
        languageId: openDoc?.languageId || '',
      });
    }

    if (images.length > 0) {
      this.view?.webview.postMessage({ type: 'imagesAttached', images });
    }
    if (attached.length > 0) {
      this.view?.webview.postMessage({ type: 'filesAttached', files: attached });
    }
  }

  private readImageFileAsAttachment(fsPath: string): ImageAttachment | null {
    try {
      const ext = path.extname(fsPath).toLowerCase();
      const mimeType = IMAGE_EXT_MIME[ext];
      if (!mimeType || !fs.existsSync(fsPath)) {
        return null;
      }
      const stat = fs.statSync(fsPath);
      if (!stat.isFile() || stat.size > 10 * 1024 * 1024) {
        vscode.window.showWarningMessage(
          `Gambar ${path.basename(fsPath)} terlalu besar (> 10 MB).`
        );
        return null;
      }
      const b64 = fs.readFileSync(fsPath).toString('base64');
      return {
        fileName: path.basename(fsPath),
        mimeType,
        dataBase64: `data:${mimeType};base64,${b64}`,
      };
    } catch {
      return null;
    }
  }

  /**
   * Memproses file atau gambar yang di-drag-and-drop dari Explorer / Desktop / Tab Editor ke chat.
   */
  private async handleAttachDroppedUri(rawText: string): Promise<void> {
    const wsRoot = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath || '';
    const lines = rawText
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter((s) => s && !s.startsWith('#'));

    const attached: Array<{ fileName: string; relativePath: string; filePath: string; languageId: string }> = [];
    const attachedImages: ImageAttachment[] = [];

    for (const line of lines) {
      let fsPath = '';
      try {
        if (line.startsWith('file://')) {
          fsPath = vscode.Uri.parse(line).fsPath;
        } else if (path.isAbsolute(line)) {
          fsPath = line;
        } else if (wsRoot) {
          fsPath = path.resolve(wsRoot, line);
        }
      } catch {
        continue;
      }

      if (!fsPath || !fs.existsSync(fsPath)) {
        continue;
      }
      const stat = fs.statSync(fsPath);
      if (!stat.isFile()) {
        continue;
      }

      // Jika file yang di-drop adalah gambar -> lampirkan sebagai screenshot/image!
      const ext = path.extname(fsPath).toLowerCase();
      if (IMAGE_EXT_MIME[ext]) {
        const img = this.readImageFileAsAttachment(fsPath);
        if (img) {
          attachedImages.push(img);
        }
        continue;
      }

      const openDoc = vscode.workspace.textDocuments.find((d) => d.uri.fsPath === fsPath);
      const rel = (wsRoot ? path.relative(wsRoot, fsPath) : path.basename(fsPath)).replace(/\\/g, '/');
      attached.push({
        fileName: path.basename(fsPath),
        relativePath: rel,
        filePath: fsPath,
        languageId: openDoc?.languageId || '',
      });
    }

    if (attached.length > 0) {
      this.view?.webview.postMessage({
        type: 'filesAttached',
        files: attached,
      });
    }
    if (attachedImages.length > 0) {
      this.view?.webview.postMessage({
        type: 'imagesAttached',
        images: attachedImages,
      });
    }
  }

  private findFileInDirShallow(baseDir: string, candidate: string, maxDepth = 4): string | null {
    const candNorm = candidate.replace(/\\/g, '/').toLowerCase();
    const candBase = path.basename(candidate).toLowerCase();
    const skipDirs = new Set([
      '.git', 'node_modules', '.venv', 'venv', '__pycache__',
      '.dart_tool', 'build', 'dist', 'out', 'target', '.gradle', '.idea', '.vscode',
    ]);
    let scanned = 0;

    const walk = (dir: string, depth: number): string | null => {
      if (depth > maxDepth || scanned > 1200) {
        return null;
      }
      let entries: fs.Dirent[];
      try {
        entries = fs.readdirSync(dir, { withFileTypes: true });
      } catch {
        return null;
      }
      for (const ent of entries) {
        scanned += 1;
        if (scanned > 1200) {
          return null;
        }
        const fullPath = path.join(dir, ent.name);
        if (ent.isDirectory()) {
          if (ent.name.startsWith('.') || skipDirs.has(ent.name)) {
            continue;
          }
          const subHit = walk(fullPath, depth + 1);
          if (subHit) {
            return subHit;
          }
        } else if (ent.isFile()) {
          const relNorm = path.relative(baseDir, fullPath).replace(/\\/g, '/').toLowerCase();
          if (
            ent.name.toLowerCase() === candBase ||
            relNorm === candNorm ||
            relNorm.endsWith('/' + candNorm)
          ) {
            return fullPath;
          }
        }
      }
      return null;
    };

    return fs.existsSync(baseDir) && fs.statSync(baseDir).isDirectory() ? walk(baseDir, 0) : null;
  }

  private resolveAttachedInputs(
    paths: string[],
    questionText: string,
    existingImages: ImageAttachment[]
  ): {
    attachedFiles: NonNullable<EditorContext['attachedFiles']>;
    attachedImages: ImageAttachment[];
  } {
    const wsRoot = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath || '';
    const activeFilePath = vscode.window.activeTextEditor?.document.uri.fsPath || '';
    const activeDir = activeFilePath ? path.dirname(activeFilePath) : '';
    const resolvedSet = new Set<string>(paths);

    // Fallback: jika user mengetik @namafile manual di teks tanpa memilih dari popup (termasuk @10.jpeg atau @~/Pictures/10.jpeg)
    const mentionMatches = questionText.matchAll(/(?:^|\s)@([~a-zA-Z0-9_./\\-]+\.[a-zA-Z0-9]{1,8})(?=$|[\s,?!:;)\]"'])/g);
    for (const m of mentionMatches) {
      const candidate = m[1];
      const expanded = candidate.startsWith('~')
        ? path.join(os.homedir(), candidate.slice(1))
        : candidate;
      if (path.isAbsolute(expanded) && fs.existsSync(expanded) && fs.statSync(expanded).isFile()) {
        resolvedSet.add(expanded);
        continue;
      }
      const openHit = vscode.workspace.textDocuments.find(
        (d) =>
          d.uri.scheme === 'file' &&
          (path.basename(d.uri.fsPath).toLowerCase() === path.basename(candidate).toLowerCase() ||
            d.uri.fsPath.replace(/\\/g, '/').toLowerCase().endsWith('/' + candidate.replace(/\\/g, '/').toLowerCase()))
      );
      if (openHit) {
        resolvedSet.add(openHit.uri.fsPath);
        continue;
      }
      let found: string | null = null;
      for (const base of [activeDir, wsRoot].filter(Boolean)) {
        const direct = path.resolve(base, candidate);
        if (fs.existsSync(direct) && fs.statSync(direct).isFile()) {
          found = direct;
          break;
        }
      }
      if (!found && activeDir) {
        found = this.findFileInDirShallow(activeDir, candidate, 3);
      }
      if (!found && wsRoot) {
        found = this.findFileInDirShallow(wsRoot, candidate, 4);
      }
      if (found) {
        resolvedSet.add(found);
      }
    }

    const attachedFiles: NonNullable<EditorContext['attachedFiles']> = [];
    const attachedImages: ImageAttachment[] = [...existingImages];
    const seenImageNames = new Set(attachedImages.map((im) => im.fileName.toLowerCase()));

    for (const fsPath of Array.from(resolvedSet).slice(0, 6)) {
      if (!fs.existsSync(fsPath)) {
        continue;
      }
      try {
        const stat = fs.statSync(fsPath);
        if (!stat.isFile()) {
          continue;
        }
        const ext = path.extname(fsPath).toLowerCase();
        // Jika file yang di-mention adalah GAMBAR (.jpeg, .jpg, .png, .webp, .gif, .bmp) -> kirim sebagai ImageAttachment (bukan teks UTF-8!)
        if (IMAGE_EXT_MIME[ext]) {
          if (attachedImages.length < 4 && !seenImageNames.has(path.basename(fsPath).toLowerCase())) {
            const img = this.readImageFileAsAttachment(fsPath);
            if (img) {
              attachedImages.push(img);
              seenImageNames.add(img.fileName.toLowerCase());
            }
          }
          continue;
        }

        if (attachedFiles.length >= 3 || stat.size > 200_000) {
          continue;
        }
        const openDoc = vscode.workspace.textDocuments.find((d) => d.uri.fsPath === fsPath);
        const rawContent = openDoc ? openDoc.getText() : fs.readFileSync(fsPath, 'utf-8');
        const content = rawContent.length > 60_000 ? rawContent.slice(0, 60_000) : rawContent;
        const rel = (wsRoot ? path.relative(wsRoot, fsPath) : path.basename(fsPath)).replace(/\\/g, '/');
        attachedFiles.push({
          fileName: path.basename(fsPath),
          relativePath: rel,
          filePath: fsPath,
          languageId: openDoc?.languageId || undefined,
          content,
        });
      } catch {
        // Lewati file yang tidak bisa dibaca
      }
    }
    return { attachedFiles, attachedImages };
  }

  private async handleUserQuestion(
    question: string,
    attachedPaths: string[] = [],
    images: ImageAttachment[] = [],
    selectedSnippets: SelectedCodeSnippet[] = []
  ): Promise<void> {
    const baseCtx = this.callbacks.getEditorContext();
    const { attachedFiles, attachedImages } = this.resolveAttachedInputs(attachedPaths, question, images);
    const effectiveQuestion =
      question ||
      (selectedSnippets.length > 0
        ? 'Jelaskan potongan kode yang dipilih ini.'
        : attachedImages.length > 0
          ? 'Analisis gambar terlampir'
          : '');
    // Gabungkan diagnostik IDE (error/warning merah) dari file aktif, snippet terpilih, & file @terlampir
    const diagList: NonNullable<EditorContext['diagnostics']> = [...(baseCtx.diagnostics || [])];
    const seenDiagKey = new Set(diagList.map((d) => `${d.filePath || d.fileName}:${d.line}:${d.message}`));
    const extraPaths = new Set<string>();
    for (const sn of selectedSnippets) {
      if (sn.filePath) {
        extraPaths.add(sn.filePath);
      }
    }
    for (const af of attachedFiles) {
      if (af.filePath) {
        extraPaths.add(af.filePath);
      }
    }
    for (const fsPath of extraPaths) {
      if (diagList.length >= 20) {
        break;
      }
      try {
        const uri = vscode.Uri.file(fsPath);
        for (const d of vscode.languages.getDiagnostics(uri)) {
          if (
            d.severity !== vscode.DiagnosticSeverity.Error &&
            d.severity !== vscode.DiagnosticSeverity.Warning
          ) {
            continue;
          }
          const line = d.range.start.line + 1;
          const msg = d.message.slice(0, 240);
          const key = `${fsPath}:${line}:${msg}`;
          if (seenDiagKey.has(key)) {
            continue;
          }
          seenDiagKey.add(key);
          diagList.push({
            fileName: path.basename(fsPath),
            filePath: fsPath,
            line,
            severity: d.severity === vscode.DiagnosticSeverity.Error ? 'error' : 'warning',
            message: msg,
            source: d.source || undefined,
          });
          if (diagList.length >= 20) {
            break;
          }
        }
      } catch {
        // Abaikan URI yang gagal dibaca
      }
    }

    const ctx: EditorContext = {
      ...baseCtx,
      attachedFiles: attachedFiles.length > 0 ? attachedFiles : undefined,
      selectedSnippets: selectedSnippets.length > 0 ? selectedSnippets : undefined,
      diagnostics: diagList.length > 0 ? diagList : undefined,
    };
    const override = this.callbacks.getLanguageOverride();
    const thresholdMb = this.callbacks.getCacheThresholdMb();

    const tags: string[] = [];
    if (selectedSnippets.length > 0) {
      tags.push(
        ...selectedSnippets.map(
          (s) => `${s.fileName}#L${s.startLine}${s.endLine > s.startLine ? `-${s.endLine}` : ''}`
        )
      );
    }
    if (attachedFiles.length > 0) {
      tags.push(...attachedFiles.map((f) => `@${f.fileName}`));
    }
    if (attachedImages.length > 0) {
      tags.push(...attachedImages.map((im) => `@${im.fileName}`));
    }
    const contextTag =
      tags.length > 0
        ? tags.join(', ')
        : override
          ? `Bahasa: ${override}`
          : ctx.fileName
            ? `File: ${ctx.fileName}`
            : 'Umum';

    // Sensor password di gelembung chat UI agar sandi tidak pernah tampak/tersimpan di riwayat tampilan
    const safeDisplayQuestion = effectiveQuestion.replace(
      /(\b(?:password|passwd|pass|sandi|pwd)\s*(?:=|:|adalah|nya)?\s*["']?)([^\s,"'<>]{1,120})(["']?)/gi,
      '$1[REDACTED]$3'
    );

    this.view?.webview.postMessage({
      type: 'userMessage',
      text: safeDisplayQuestion,
      contextTag,
      images: attachedImages.map((im) => ({ fileName: im.fileName, dataBase64: im.dataBase64 })),
    });
    this.view?.webview.postMessage({ type: 'loading', value: true });

    try {
      const flagCfg = this.callbacks.getFlagConfig();
      const response: ChatResponse = await this.apiClient.chat(effectiveQuestion, ctx, override, {
        sessionId: this.sessionId,
        images: attachedImages,
        cacheThresholdMb: thresholdMb,
        engineMode: flagCfg.engineMode,
        onlineDocsEnabled: flagCfg.onlineDocsEnabled,
        ollamaModel: flagCfg.ollamaModel,
        ollamaUrl: flagCfg.ollamaUrl,
        browserHeadless: flagCfg.browserHeadless,
        externalLlmUrl: flagCfg.externalLlmUrl,
        externalLlmModel: flagCfg.externalLlmModel,
        externalLlmApiKey: flagCfg.externalLlmApiKey,
      });
      const langConf = Math.round((response.analysis.language_confidence || 0) * 100);
      const intentConf = Math.round((response.analysis.intent_confidence || 0) * 100);
      const brainNote = response.brain_context
        ? ` • Brain: ${response.brain_context.turns_count} msg`
        : '';
      const meta = `Bahasa: ${response.analysis.language} (${langConf}%, ${response.analysis.language_source}) • Intent: ${response.analysis.intent} (${intentConf}%)${brainNote}`;

      if (response.brain_context) {
        this.lastCacheMb = response.brain_context.cache_mb;
        this.cacheExceedsThreshold = response.brain_context.exceeds_threshold;
        if (response.brain_context.exceeds_threshold) {
          void this.callbacks.onCacheThresholdCheck(
            response.brain_context.cache_mb,
            response.brain_context.threshold_mb
          );
        }
      }

      // Jika jawaban menghasilkan 1 atau banyak file (NEW / MODIFIED), LANGSUNG stage ke editor utama VS Code!
      const serializedProposals: SerializedProposal[] = [];
      if (Array.isArray(response.proposed_changes) && response.proposed_changes.length > 0) {
        for (const item of response.proposed_changes) {
          if (!item || !item.code || !item.code.trim()) {
            continue;
          }
          const created = await this.changeManager.createProposalFromCode({
            code: item.code,
            language: item.language || response.code_language || response.analysis.language,
            suggestedFileName: item.file_name,
            explicitTargetFile: item.target_path || undefined,
            actionHint: item.action_hint || 'create',
            replaceFull: item.replace_full !== false,
          });
          if (created) {
            serializedProposals.push(this.changeManager.serialize(created));
          }
        }
      } else if (response.code && response.code.trim() && response.proposed_change) {
        const hint = response.proposed_change;
        const primarySnippet =
          Array.isArray(ctx.selectedSnippets) && ctx.selectedSnippets.length > 0
            ? ctx.selectedSnippets[0]
            : undefined;
        const created = await this.changeManager.createProposalFromCode({
          code: response.code,
          language: response.code_language || response.analysis.language,
          suggestedFileName: hint.suggested_file_name,
          explicitTargetFile: hint.explicit_target_file || primarySnippet?.filePath || attachedFiles[0]?.filePath,
          actionHint: hint.action_hint || (attachedFiles.length > 0 || primarySnippet ? 'modify' : 'auto'),
          replaceFull: Boolean(hint.replace_full),
          selectedRange: primarySnippet
            ? {
                filePath: primarySnippet.filePath,
                startLine: primarySnippet.startLine,
                endLine: primarySnippet.endLine,
              }
            : undefined,
        });
        if (created) {
          serializedProposals.push(this.changeManager.serialize(created));
        }
      }

      const serializedProposal: SerializedProposal | null = serializedProposals[0] || null;
      this.lastInteraction = {
        id: response.interaction_id,
        query: effectiveQuestion,
        language: response.analysis?.language || override || ctx.languageId || 'general',
        code: response.code || '',
      };

      this.view?.webview.postMessage({
        type: 'assistantMessage',
        payload: {
          ...response,
          proposal: serializedProposal,
          proposals: serializedProposals,
          originalQuestion: question,
          meta,
        },
      });
    } catch (err) {
      const errMsg =
        err instanceof BackendApiError
          ? `${err.message}\n\nSolusi: ${err.solution}`
          : err instanceof Error
            ? err.message
            : String(err);

      this.view?.webview.postMessage({
        type: 'errorMessage',
        text: errMsg,
        isOffline: err instanceof BackendApiError && err.code === 'BACKEND_OFFLINE',
      });
      await this.callbacks.handleApiError(err);
    } finally {
      this.view?.webview.postMessage({ type: 'loading', value: false });
      await this.syncLiveStatus();
    }
  }

  private async insertCodeAtCursor(code: string, language?: string): Promise<void> {
    const editor = vscode.window.activeTextEditor;
    if (editor) {
      await editor.edit((editBuilder) => {
        if (editor.selection.isEmpty) {
          editBuilder.insert(editor.selection.active, code);
        } else {
          editBuilder.replace(editor.selection, code);
        }
      });
      vscode.window.showInformationMessage('Kode berhasil disisipkan ke editor.');
      return;
    }

    // Jika belum ada editor aktif, buat dokumen baru dengan syntax bahasa yang sesuai
    const doc = await vscode.workspace.openTextDocument({
      content: code,
      language: language || 'plaintext',
    });
    await vscode.window.showTextDocument(doc);
  }

  private async saveCodeToFile(code: string, language?: string): Promise<void> {
    const ext = LANGUAGE_EXT_MAP[(language || '').toLowerCase()] || '.txt';
    const wsFolder = vscode.workspace.workspaceFolders?.[0]?.uri;
    const defaultUri = wsFolder
      ? vscode.Uri.joinPath(wsFolder, `snippet${ext}`)
      : undefined;

    const targetUri = await vscode.window.showSaveDialog({
      defaultUri,
      saveLabel: 'Simpan Kode',
      filters: {
        'Source File': [ext.replace(/^\./, '')],
        'All Files': ['*'],
      },
    });

    if (!targetUri) {
      return;
    }

    fs.writeFileSync(targetUri.fsPath, code + '\n', 'utf-8');
    const doc = await vscode.workspace.openTextDocument(targetUri);
    await vscode.window.showTextDocument(doc);
    vscode.window.showInformationMessage(`Kode berhasil disimpan ke ${path.basename(targetUri.fsPath)}.`);
  }

  private buildHtml(webview: vscode.Webview): string {
    const htmlPath = path.join(this.extensionUri.fsPath, 'webview', 'index.html');
    const styleUri = webview.asWebviewUri(
      vscode.Uri.joinPath(this.extensionUri, 'webview', 'style.css')
    );
    const scriptUri = webview.asWebviewUri(
      vscode.Uri.joinPath(this.extensionUri, 'webview', 'script.js')
    );
    const nonce = crypto.randomBytes(16).toString('hex');

    let template = fs.readFileSync(htmlPath, 'utf-8');
    template = template
      .replace(/\{\{cspSource\}\}/g, webview.cspSource)
      .replace(/\{\{nonce\}\}/g, nonce)
      .replace(/\{\{styleUri\}\}/g, styleUri.toString())
      .replace(/\{\{scriptUri\}\}/g, scriptUri.toString());

    return template;
  }
}

