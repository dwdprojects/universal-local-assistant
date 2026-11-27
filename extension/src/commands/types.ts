/**
 * Tipe bersama (shared runtime context) untuk seluruh modul command di `extension/src/commands/`.
 */

import * as vscode from 'vscode';
import { ApiClient, EditorContext, EngineMode } from '../apiClient';
import { BackendManager, ServerState } from '../backendManager';
import { ChangeManager } from '../changeManager';
import { SidebarProvider } from '../sidebarProvider';

export interface FlagConfig {
  engineMode: EngineMode;
  onlineDocsEnabled: boolean;
  ollamaModel: string;
  ollamaUrl: string;
  browserHeadless: boolean;
  externalLlmUrl: string;
  externalLlmModel: string;
  externalLlmApiKey: string;
}

export interface ExtensionRuntime {
  readonly context: vscode.ExtensionContext;
  readonly outputChannel: vscode.OutputChannel;
  readonly apiClient: ApiClient;
  readonly backendManager: BackendManager;
  readonly changeManager: ChangeManager;
  getSidebarProvider: () => SidebarProvider;
  getEditorContext: () => EditorContext;
  getFlagConfig: () => FlagConfig;
  getCacheThresholdMb: () => number;
  getLanguageOverride: () => string | null;
  setLanguageOverride: (lang: string | null) => void;
  updateStatusBar: (state?: ServerState) => void;
  handleApiError: (err: unknown) => Promise<void>;
}

