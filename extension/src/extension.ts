/**
 * Entry point VS Code Extension: Universal Local Coding Assistant.
 *
 * Berperan sebagai composition root tipis (~215 baris) yang:
 * - Menginisialisasi ApiClient, BackendManager, ChangeManager, StatusBar, & SidebarProvider.
 * - Menyambungkan seluruh modul command di `src/commands/` tanpa menumpuk logika di satu file.
 * - Melakukan pengecekan kesehatan backend & auto-pull pengetahuan GitHub saat aktivasi.
 */

import * as path from 'path';
import * as vscode from 'vscode';
import { ApiClient, BackendApiError, EditorContext, EngineMode } from './apiClient';
import { BackendManager, ServerState } from './backendManager';
import { ChangeManager } from './changeManager';
import { createAccuracyCommands } from './commands/accuracyCommands';
import { createAgentCommands } from './commands/agentCommands';
import { createBrainOsCommands } from './commands/brainOsCommands';
import { registerEditorAndWorkspaceCommands } from './commands/editorCommands';
import { createKnowledgeCommands } from './commands/knowledgeCommands';
import { createModelEngineCommands } from './commands/modelEngineCommands';
import { ExtensionRuntime, FlagConfig } from './commands/types';
import { SidebarProvider } from './sidebarProvider';

export function activate(context: vscode.ExtensionContext): void {
  const outputChannel = vscode.window.createOutputChannel('Universal Assistant');
  const apiClient = new ApiClient();
  const backendManager = new BackendManager(context.extensionPath, outputChannel, apiClient);
  const changeManager = new ChangeManager();

  let languageOverride: string | null = null;
  let lastCacheWarnAt = 0;
  let sidebarProviderRef: SidebarProvider | null = null;

  const getCacheThresholdMb = (): number =>
    vscode.workspace.getConfiguration('universalAssistant').get<number>('cacheThresholdMb', 200);

  const getFlagConfig = (): FlagConfig => {
    const cfg = vscode.workspace.getConfiguration('universalAssistant');
    const mode = cfg.get<string>('engineMode', 'auto');
    const engineMode: EngineMode =
      mode === 'classic' || mode === 'hybrid_llm' || mode === 'external_llm' || mode === 'compare'
        ? mode
        : 'auto';
    return {
      engineMode,
      onlineDocsEnabled: cfg.get<boolean>('onlineDocsEnabled', false),
      ollamaModel: cfg.get<string>('ollamaModel', 'qwen2.5-coder:1.5b'),
      ollamaUrl: cfg.get<string>('ollamaUrl', 'http://127.0.0.1:11434'),
      browserHeadless: cfg.get<boolean>('browserHeadless', false),
      externalLlmUrl: cfg.get<string>('externalLlmUrl', ''),
      externalLlmModel: cfg.get<string>('externalLlmModel', ''),
      externalLlmApiKey: cfg.get<string>('externalLlmApiKey', ''),
    };
  };

  const statusBarItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 100);
  statusBarItem.command = 'universalAssistant.switchLanguage';
  statusBarItem.tooltip = 'Universal Local Coding Assistant — Klik untuk ganti konteks bahasa';
  statusBarItem.show();

  const getEditorContext = (): EditorContext => {
    const editor = vscode.window.activeTextEditor;
    const wsFolder =
      (editor
        ? vscode.workspace.getWorkspaceFolder(editor.document.uri)
        : vscode.workspace.workspaceFolders?.[0]) ?? vscode.workspace.workspaceFolders?.[0];

    const selectedText =
      editor && !editor.selection.isEmpty
        ? editor.document.getText(editor.selection).slice(0, 1500)
        : undefined;

    const diagnostics: NonNullable<EditorContext['diagnostics']> = [];
    if (editor && editor.document.uri.scheme === 'file') {
      const rawDiags = vscode.languages.getDiagnostics(editor.document.uri);
      for (const d of rawDiags) {
        if (
          d.severity !== vscode.DiagnosticSeverity.Error &&
          d.severity !== vscode.DiagnosticSeverity.Warning
        ) {
          continue;
        }
        diagnostics.push({
          fileName: path.basename(editor.document.fileName),
          filePath: editor.document.uri.fsPath,
          line: d.range.start.line + 1,
          severity: d.severity === vscode.DiagnosticSeverity.Error ? 'error' : 'warning',
          message: d.message.slice(0, 240),
          source: d.source || undefined,
        });
        if (diagnostics.length >= 15) {
          break;
        }
      }
    }

    return {
      languageId: editor?.document.languageId,
      fileName: editor ? path.basename(editor.document.fileName) : undefined,
      filePath: editor?.document.uri.fsPath,
      workspacePath: wsFolder?.uri.fsPath,
      selectedText,
      diagnostics: diagnostics.length > 0 ? diagnostics : undefined,
    };
  };

  const updateStatusBar = (state: ServerState = backendManager.getState()): void => {
    const icon = state === 'running' ? '$(check)' : state === 'starting' ? '$(sync~spin)' : '$(circle-slash)';
    const stateLabel = state === 'running' ? 'Online' : state === 'starting' ? 'Starting' : 'Offline';
    const ctx = getEditorContext();
    const langLabel = languageOverride || ctx.languageId || 'auto';
    statusBarItem.text = `${icon} ULA: ${stateLabel} [${langLabel}]`;
  };

  const handleApiError = async (err: unknown): Promise<void> => {
    if (err instanceof BackendApiError && err.code === 'BACKEND_OFFLINE') {
      const choice = await vscode.window.showErrorMessage(
        `${err.message} ${err.solution}`,
        'Start Server'
      );
      if (choice === 'Start Server') {
        await backendManager.startServer();
        await sidebarProviderRef?.syncLiveStatus();
      }
      return;
    }

    if (err instanceof BackendApiError) {
      vscode.window.showErrorMessage(`Universal Assistant: ${err.message} (${err.solution})`);
      outputChannel.appendLine(`[ERROR] ${err.code}: ${err.message} | Solusi: ${err.solution}`);
      return;
    }

    const msg = err instanceof Error ? err.message : String(err);
    vscode.window.showErrorMessage(`Universal Assistant Error: ${msg}`);
    outputChannel.appendLine(`[ERROR] ${msg}`);
  };

  const runtime: ExtensionRuntime = {
    context,
    outputChannel,
    apiClient,
    backendManager,
    changeManager,
    getSidebarProvider: () => {
      if (!sidebarProviderRef) {
        throw new Error('SidebarProvider belum diinisialisasi.');
      }
      return sidebarProviderRef;
    },
    getEditorContext,
    getFlagConfig,
    getCacheThresholdMb,
    getLanguageOverride: () => languageOverride,
    setLanguageOverride: (lang) => {
      languageOverride = lang;
    },
    updateStatusBar,
    handleApiError,
  };

  const knowledgeCmds = createKnowledgeCommands(runtime);
  const brainOsCmds = createBrainOsCommands(runtime);
  const modelCmds = createModelEngineCommands(runtime);
  const agentCmds = createAgentCommands(runtime);
  const accuracyCmds = createAccuracyCommands(runtime);

  const checkAndNotifyCacheThreshold = async (cacheMb: number, thresholdMb: number): Promise<void> => {
    if (cacheMb < thresholdMb) {
      return;
    }
    const now = Date.now();
    if (now - lastCacheWarnAt < 120_000) {
      return;
    }
    lastCacheWarnAt = now;
    const action = await vscode.window.showWarningMessage(
      `Cache size (${cacheMb.toFixed(1)} MB) exceeds threshold (${thresholdMb} MB).`,
      'View & Clean',
      'Settings'
    );
    if (action === 'View & Clean') {
      await brainOsCmds.doManageBrainCache();
    } else if (action === 'Settings') {
      await vscode.commands.executeCommand(
        'workbench.action.openSettings',
        'universalAssistant.cacheThresholdMb'
      );
    }
  };

  const sidebarProvider = new SidebarProvider(
    context.extensionUri,
    apiClient,
    backendManager,
    changeManager,
    {
      getEditorContext,
      getLanguageOverride: () => languageOverride,
      getCacheThresholdMb,
      getFlagConfig,
      onStartServer: async () => {
        await backendManager.startServer();
      },
      onStopServer: () => backendManager.stopServer(),
      onSyncKnowledge: knowledgeCmds.doSyncKnowledge,
      onTeachSomething: knowledgeCmds.doTeachSomething,
      onSwitchLanguage: knowledgeCmds.doSwitchLanguage,
      onShowVersions: knowledgeCmds.doShowVersions,
      onWhatsNew: knowledgeCmds.doWhatsNew,
      onManageBrainCache: brainOsCmds.doManageBrainCache,
      onBrowseOsFolder: brainOsCmds.doBrowseOsFolder,
      onSwitchEngineMode: modelCmds.doSwitchEngineMode,
      onSelectOllamaModel: modelCmds.doSelectOllamaModel,
      onToggleOnlineDocs: modelCmds.doToggleOnlineDocs,
      onShowSystemSpecs: modelCmds.doShowSystemSpecs,
      onRunBrowserAgent: agentCmds.doRunBrowserAgent,
      onRunCodingAgent: agentCmds.doRunCodingAgent,
      onViewBrowserRecordings: agentCmds.doViewBrowserRecordings,
      onRateAnswer: accuracyCmds.doRateAnswer,
      onCorrectAnswer: accuracyCmds.doCorrectAnswer,
      onConfirmPendingKnowledge: accuracyCmds.doConfirmPendingKnowledge,
      onRunEvaluation: accuracyCmds.doRunEvaluation,
      onShowAccuracyMetrics: accuracyCmds.doShowAccuracyMetrics,
      onShowLearningReport: accuracyCmds.doShowLearningReport,
      onToggleBrainMode: accuracyCmds.doToggleBrainMode,
      onHardwareSpecsCheck: modelCmds.checkHardwareModelUpgrade,
      onCacheThresholdCheck: checkAndNotifyCacheThreshold,
      handleApiError,
    }
  );
  sidebarProviderRef = sidebarProvider;

  context.subscriptions.push(
    outputChannel,
    statusBarItem,
    backendManager,
    changeManager,
    vscode.workspace.registerTextDocumentContentProvider(ChangeManager.scheme, changeManager),
    vscode.window.registerWebviewViewProvider(SidebarProvider.viewType, sidebarProvider, {
      webviewOptions: { retainContextWhenHidden: true },
    }),
    backendManager.onStateChanged((st) => updateStatusBar(st)),
    vscode.window.onDidChangeActiveTextEditor(() => {
      updateStatusBar();
      sidebarProvider.notifyContextChanged();
    })
  );

  // Registrasi command editor/workspace & Ctrl+L
  registerEditorAndWorkspaceCommands(runtime);

  // Registrasi command domain
  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.teachSomething', () => knowledgeCmds.doTeachSomething()),
    vscode.commands.registerCommand('universalAssistant.switchLanguage', () => knowledgeCmds.doSwitchLanguage()),
    vscode.commands.registerCommand('universalAssistant.syncKnowledge', () => knowledgeCmds.doSyncKnowledge()),
    vscode.commands.registerCommand('universalAssistant.showVersions', () => knowledgeCmds.doShowVersions()),
    vscode.commands.registerCommand('universalAssistant.whatsNew', () => knowledgeCmds.doWhatsNew()),
    vscode.commands.registerCommand('universalAssistant.manageBrainCache', () => brainOsCmds.doManageBrainCache()),
    vscode.commands.registerCommand('universalAssistant.browseOsFolder', () => brainOsCmds.doBrowseOsFolder()),
    vscode.commands.registerCommand('universalAssistant.switchEngineMode', () => modelCmds.doSwitchEngineMode()),
    vscode.commands.registerCommand('universalAssistant.showSystemSpecs', () => modelCmds.doShowSystemSpecs()),
    vscode.commands.registerCommand('universalAssistant.selectOllamaModel', () => modelCmds.doSelectOllamaModel()),
    vscode.commands.registerCommand('universalAssistant.runBrowserAgent', () => agentCmds.doRunBrowserAgent()),
    vscode.commands.registerCommand('universalAssistant.runCodingAgent', () => agentCmds.doRunCodingAgent()),
    vscode.commands.registerCommand('universalAssistant.viewBrowserRecordings', () => agentCmds.doViewBrowserRecordings()),
    vscode.commands.registerCommand('universalAssistant.rateAnswer', () => accuracyCmds.doRateAnswer()),
    vscode.commands.registerCommand('universalAssistant.correctAnswer', () => accuracyCmds.doCorrectAnswer()),
    vscode.commands.registerCommand('universalAssistant.confirmPendingKnowledge', () => accuracyCmds.doConfirmPendingKnowledge()),
    vscode.commands.registerCommand('universalAssistant.runEvaluation', () => accuracyCmds.doRunEvaluation()),
    vscode.commands.registerCommand('universalAssistant.showAccuracyMetrics', () => accuracyCmds.doShowAccuracyMetrics()),
    vscode.commands.registerCommand('universalAssistant.showLearningReport', () => accuracyCmds.doShowLearningReport()),
    vscode.commands.registerCommand('universalAssistant.toggleBrainMode', () => accuracyCmds.doToggleBrainMode()),
    vscode.commands.registerCommand('universalAssistant.pullRemoteKnowledge', () => knowledgeCmds.doPullRemoteKnowledge(false))
  );

  // Cek status backend saat aktivasi (dan auto-start / auto-pull jika diaktifkan di setting)
  void (async () => {
    const isUp = await backendManager.refreshHealth();
    updateStatusBar();
    const autoStart = vscode.workspace
      .getConfiguration('universalAssistant')
      .get<boolean>('autoStartBackend', false);
    if (!isUp && autoStart) {
      await backendManager.startServer();
    }
    await sidebarProvider.syncLiveStatus();
    const autoPull = vscode.workspace
      .getConfiguration('universalAssistant')
      .get<boolean>('autoPullKnowledgeOnStart', false);
    if (autoPull && backendManager.getState() === 'running') {
      void knowledgeCmds.doPullRemoteKnowledge(true);
    }
  })();
}

export function deactivate(): void {
  // Cleanup ditangani oleh context.subscriptions (backendManager.dispose())
}
