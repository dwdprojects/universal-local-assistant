/**
 * Entry point VS Code Extension: Universal Local Coding Assistant.
 *
 * Mendaftarkan seluruh 11 command pada Command Palette, Sidebar Webview,
 * Output Channel "Universal Assistant", Status Bar indicator, dan manajemen
 * konteks editor aktif (languageId, fileName, filePath, workspacePath, selectedText).
 */

import * as path from 'path';
import * as vscode from 'vscode';
import { ApiClient, BackendApiError, EditorContext, EngineMode } from './apiClient';
import { BackendManager, ServerState } from './backendManager';
import { ChangeManager } from './changeManager';
import { SidebarProvider } from './sidebarProvider';

export function activate(context: vscode.ExtensionContext): void {
  const outputChannel = vscode.window.createOutputChannel('Universal Assistant');
  const apiClient = new ApiClient();
  const backendManager = new BackendManager(context.extensionPath, outputChannel, apiClient);
  const changeManager = new ChangeManager();

  // Override bahasa manual (null = ikuti file aktif secara otomatis)
  let languageOverride: string | null = null;
  let lastCacheWarnAt = 0;

  const getCacheThresholdMb = (): number =>
    vscode.workspace.getConfiguration('universalAssistant').get<number>('cacheThresholdMb', 200);

  const getFlagConfig = (): {
    engineMode: EngineMode;
    onlineDocsEnabled: boolean;
    ollamaModel: string;
    ollamaUrl: string;
    browserHeadless: boolean;
    externalLlmUrl: string;
    externalLlmModel: string;
    externalLlmApiKey: string;
  } => {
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

  const checkAndNotifyCacheThreshold = async (cacheMb: number, thresholdMb: number): Promise<void> => {
    if (cacheMb < thresholdMb) {
      return;
    }
    const now = Date.now();
    // Hindari spam notifikasi: minimal jeda 2 menit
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
      await doManageBrainCache();
    } else if (action === 'Settings') {
      await vscode.commands.executeCommand(
        'workbench.action.openSettings',
        'universalAssistant.cacheThresholdMb'
      );
    }
  };

  // Status Bar di pojok bawah VS Code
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

    return {
      languageId: editor?.document.languageId,
      fileName: editor ? path.basename(editor.document.fileName) : undefined,
      filePath: editor?.document.uri.fsPath,
      workspacePath: wsFolder?.uri.fsPath,
      selectedText,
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
        await sidebarProvider.syncLiveStatus();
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

  // --- Implementasi aksi utama (dipakai Command Palette & tombol Webview) ---

  const doSyncKnowledge = async (): Promise<void> => {
    const ctx = getEditorContext();
    sidebarProvider.setSyncing(true);
    try {
      await vscode.window.withProgress(
        {
          location: vscode.ProgressLocation.Notification,
          title: 'Universal Assistant: Menjalankan Local Knowledge Sync...',
          cancellable: false,
        },
        async () => {
          const res = await apiClient.syncKnowledge({
            force: true,
            workspacePath: ctx.workspacePath,
          });
          sidebarProvider.setSyncing(false, res.stats.symbols_count, res.stats.documents_count);
          const summary = res.notifications.join(' | ');
          outputChannel.appendLine(`[SYNC] ${summary}`);
          vscode.window.showInformationMessage(`Sync selesai! ${summary}`);
          await sidebarProvider.postAssistantCard({
            title: 'Hasil Local Knowledge Sync',
            answer:
              res.notifications.map((n) => `- ${n}`).join('\n') +
              `\n\nTotal Indeks Lokal: **${res.stats.symbols_count}** simbol API, **${res.stats.documents_count}** dokumen, **${res.stats.changelog_count}** entri changelog.`,
            meta: `Disinkronkan pada ${res.synced_at}`,
          });
        }
      );
    } catch (err) {
      sidebarProvider.setSyncing(false);
      await handleApiError(err);
    }
  };

  const doTeachSomething = async (
    prefillQuestion?: string,
    prefillLang?: string
  ): Promise<void> => {
    try {
      const question = await vscode.window.showInputBox({
        prompt: 'Langkah 1/5 — Masukkan contoh pertanyaan yang ingin diajarkan ke bot',
        value: prefillQuestion || '',
        placeHolder: 'Contoh: cara buat koneksi sqlite di python',
        ignoreFocusOut: true,
      });
      if (!question) {
        return;
      }

      const ctx = getEditorContext();
      const defaultLang = prefillLang || languageOverride || ctx.languageId || 'python';
      const language = await vscode.window.showInputBox({
        prompt: 'Langkah 2/5 — Bahasa pemrograman (dart, python, javascript, go, rust, dll.)',
        value: defaultLang,
        ignoreFocusOut: true,
      });
      if (!language) {
        return;
      }

      const intent = await vscode.window.showQuickPick(
        [
          'general_qa',
          'create_function',
          'create_class',
          'create_ui',
          'http_request',
          'file_io',
          'concurrency',
          'database',
          'testing',
          'explain_error',
        ],
        {
          placeHolder: 'Langkah 3/5 — Pilih kategori intent',
          ignoreFocusOut: true,
        }
      );
      if (!intent) {
        return;
      }

      const answer = await vscode.window.showInputBox({
        prompt: 'Langkah 4/5 — Masukkan penjelasan jawaban (Bahasa Indonesia)',
        placeHolder: 'Penjelasan singkat dan jelas...',
        ignoreFocusOut: true,
      });
      if (!answer) {
        return;
      }

      const codeSnippet = await vscode.window.showInputBox({
        prompt: 'Langkah 5/5 — Snippet kode (opsional; gunakan teks terseleksi di editor bila ada)',
        value: ctx.selectedText || '',
        placeHolder: 'Kosongkan jika tidak ada kode',
        ignoreFocusOut: true,
      });

      const res = await apiClient.learn({
        question,
        answer,
        language,
        intent,
        code_snippet: codeSnippet || '',
      });

      vscode.window.showInformationMessage(res.message);
      outputChannel.appendLine(`[LEARN] ${res.message}`);
      await sidebarProvider.postAssistantCard({
        title: 'Mode Self-Learning Berhasil',
        answer: res.message,
        code: codeSnippet || '',
        code_language: language,
        sources: [{ label: `Sumber: Self-Learned Knowledge Base (ID: ${res.entry.id})` }],
      });
    } catch (err) {
      await handleApiError(err);
    }
  };

  const doSwitchLanguage = async (): Promise<void> => {
    try {
      const languages = await apiClient.getLanguages();
      const items: Array<vscode.QuickPickItem & { langId: string | null }> = [
        {
          label: '$(sparkle) Auto (Ikuti File Aktif VS Code)',
          description: 'Deteksi otomatis dari file aktif dan prompt',
          langId: null,
        },
        ...languages.map((l) => ({
          label: `${l.display_name} (${l.id})`,
          description: `${l.entries_count} entri KB • ${l.templates_count} template`,
          langId: l.id,
        })),
      ];

      const picked = await vscode.window.showQuickPick(items, {
        placeHolder: 'Pilih konteks bahasa pemrograman untuk Universal Assistant',
      });
      if (!picked) {
        return;
      }

      languageOverride = picked.langId;
      updateStatusBar();
      sidebarProvider.notifyContextChanged();
      vscode.window.showInformationMessage(
        languageOverride
          ? `Konteks bahasa diubah ke: ${languageOverride}`
          : 'Konteks bahasa dikembalikan ke mode Auto (mengikuti file aktif).'
      );
    } catch (err) {
      await handleApiError(err);
    }
  };

  const doShowVersions = async (): Promise<void> => {
    try {
      const res = await apiClient.getVersions();
      if (!res.versions.length) {
        vscode.window.showInformationMessage(
          'Belum ada SDK terdeteksi. Jalankan "Universal Assistant: Sync Knowledge".'
        );
        return;
      }

      const lines = res.versions.map((v) => {
        const status = v.needs_sync ? '⚠️ Perlu Sync' : '✅ Sinkron';
        return `- **${v.tool_name}** (\`${v.language}\`): versi lokal \`${v.current_version}\` | terindeks: \`${v.last_indexed_version || 'belum'}\` | ${v.symbols_count} API | ${status}`;
      });

      outputChannel.appendLine('=== Versi SDK Lokal ===');
      lines.forEach((l) => outputChannel.appendLine(l));

      await sidebarProvider.postAssistantCard({
        title: 'Versi SDK Lokal Terdeteksi',
        answer: lines.join('\n'),
        meta: `Total indeks: ${res.stats.symbols_count} simbol • ${res.stats.documents_count} dokumen`,
      });
    } catch (err) {
      await handleApiError(err);
    }
  };

  const doWhatsNew = async (): Promise<void> => {
    try {
      const ctx = getEditorContext();
      const filterLang = languageOverride || undefined;
      const res = await apiClient.getWhatsNew(filterLang);

      const sections: string[] = [];
      if (res.sync_history.length > 0) {
        sections.push(
          '**Riwayat Update & Sync Terbaru:**\n' +
            res.sync_history
              .slice(0, 5)
              .map((h) => `- [${h.language}] ${h.message}`)
              .join('\n')
        );
      }

      if (res.changelog_entries.length > 0) {
        sections.push(
          '**Perubahan CHANGELOG & Breaking Changes Lokal:**\n' +
            res.changelog_entries
              .slice(0, 10)
              .map((c) => `- [${c.category.toUpperCase()}] (${c.source_name} ${c.version}): ${c.summary}`)
              .join('\n')
        );
      }

      if (res.deprecated_apis.length > 0) {
        sections.push(
          '**API Deprecated Terdeteksi di SDK/Package Lokal:**\n' +
            res.deprecated_apis
              .slice(0, 8)
              .map(
                (d) =>
                  `- \`${d.symbol_name}\` (${d.source_name}): ${d.deprecated_replacement || 'Cek dokumentasi pengganti.'}`
              )
              .join('\n')
        );
      }

      const body =
        sections.length > 0
          ? sections.join('\n\n')
          : 'Belum ada data changelog lokal. Jalankan **Sync Knowledge** agar asisten memindai CHANGELOG.md dari SDK dan package lokal Anda.';

      await sidebarProvider.postAssistantCard({
        title: `What's New (${filterLang || ctx.languageId || 'Semua Bahasa'})`,
        answer: body,
      });
    } catch (err) {
      await handleApiError(err);
    }
  };

  const formatBytes = (bytes: number): string => {
    if (bytes >= 1024 * 1024) {
      return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
    }
    if (bytes >= 1024) {
      return `${(bytes / 1024).toFixed(1)} KB`;
    }
    return `${bytes} B`;
  };

  const doManageBrainCache = async (): Promise<void> => {
    try {
      const thresholdMb = getCacheThresholdMb();
      const [stats, sessions] = await Promise.all([
        apiClient.getBrainStats(thresholdMb),
        apiClient.getBrainSessions(),
      ]);

      const picked = await vscode.window.showQuickPick(
        [
          {
            label: `$(info) Ringkasan Brain & Cache: ${stats.cache_mb.toFixed(2)} MB / batas ${thresholdMb} MB`,
            description: `${stats.sessions_count} sesi • ${stats.media_files_count} gambar • index.db ${formatBytes(stats.index_db_bytes)}`,
            detail: `Lokasi: ${stats.brain_dir} | OCR lokal: ${stats.ocr_available ? 'Aktif (Tesseract)' : 'Belum terinstall'}`,
            action: 'summary',
          },
          {
            label: `$(file-media) Hapus Cache Gambar / Screenshot (${formatBytes(stats.media_bytes)})`,
            description: `${stats.media_files_count} file gambar di brain/*/media`,
            action: 'clear_media',
          },
          {
            label: `$(history) Hapus Sesi Brain Lama (${stats.sessions_count} sesi, ${formatBytes(stats.sessions_bytes)})`,
            description: 'Mempertahankan sesi chat aktif saat ini',
            action: 'clear_old_sessions',
          },
          {
            label: `$(output) Kosongkan Log Eksekusi (${formatBytes(stats.logs_bytes)})`,
            description: 'Bersihkan backend/data/execution.log',
            action: 'clear_logs',
          },
          {
            label: `$(trash) Bersihkan Semua Cache Brain (${formatBytes(stats.cache_bytes)})`,
            description: 'Hapus semua sesi + gambar + log (knowledge_base.json TETAP AMAN)',
            action: 'clear_all',
          },
          {
            label: '$(gear) Ubah Batas Threshold Cache di Settings',
            description: `Saat ini: ${thresholdMb} MB`,
            action: 'settings',
          },
        ],
        {
          placeHolder: 'Kelola Memori Brain & Cache Lokal Universal Assistant',
        }
      );

      if (!picked) {
        return;
      }

      if (picked.action === 'settings') {
        await vscode.commands.executeCommand(
          'workbench.action.openSettings',
          'universalAssistant.cacheThresholdMb'
        );
        return;
      }

      if (picked.action === 'summary') {
        const sessLines = sessions.slice(0, 8).map(
          (s) =>
            `- \`${s.session_id}\`: **${s.title}** (${s.turns_count} pesan, ${s.images_count} gambar, ${formatBytes(s.size_bytes)})`
        );
        await sidebarProvider.postAssistantCard({
          title: 'Status Brain & Cache Lokal',
          answer:
            `- **Folder Brain**: \`${stats.brain_dir}\`\n` +
            `- **Ukuran Cache Aktif**: **${stats.cache_mb.toFixed(2)} MB** (batas peringatan: ${thresholdMb} MB)\n` +
            `- **Rincian**: Sesi ${formatBytes(stats.sessions_bytes)} | Gambar ${formatBytes(stats.media_bytes)} | Log ${formatBytes(stats.logs_bytes)} | Indeks SDK ${formatBytes(stats.index_db_bytes)}\n` +
            `- **OCR Screenshot Lokal**: ${stats.ocr_available ? 'Aktif (Tesseract tersedia)' : 'Belum terinstall (`sudo apt install tesseract-ocr` untuk baca teks dari gambar)'}\n\n` +
            `**Sesi Tersimpan (${sessions.length}):**\n` +
            (sessLines.length ? sessLines.join('\n') : '- Belum ada sesi tersimpan.'),
        });
        return;
      }

      if (picked.action === 'clear_all') {
        const confirm = await vscode.window.showWarningMessage(
          `Bersihkan semua cache Brain (${formatBytes(stats.cache_bytes)})? Pengetahuan di knowledge_base.json tetap aman.`,
          { modal: true },
          'Bersihkan'
        );
        if (confirm !== 'Bersihkan') {
          return;
        }
        const res = await apiClient.clearBrainCache('all_cache');
        sidebarProvider.resetSessionAfterClear();
        vscode.window.showInformationMessage(
          `Cache Brain dibersihkan: ${res.freed_mb.toFixed(2)} MB dibebaskan (${res.removed_sessions} sesi, ${res.removed_files} gambar).`
        );
        await sidebarProvider.syncLiveStatus();
        return;
      }

      if (picked.action === 'clear_media') {
        const res = await apiClient.clearBrainCache('media');
        vscode.window.showInformationMessage(
          `Cache gambar dibersihkan: ${res.removed_files} file (${res.freed_mb.toFixed(2)} MB).`
        );
        await sidebarProvider.syncLiveStatus();
        return;
      }

      if (picked.action === 'clear_old_sessions') {
        const res = await apiClient.clearBrainCache('sessions', sidebarProvider.getSessionId());
        vscode.window.showInformationMessage(
          `${res.removed_sessions} sesi Brain lama dihapus (${res.freed_mb.toFixed(2)} MB dibebaskan).`
        );
        await sidebarProvider.syncLiveStatus();
        return;
      }

      if (picked.action === 'clear_logs') {
        await apiClient.clearBrainCache('logs');
        vscode.window.showInformationMessage('Log eksekusi lokal berhasil dikosongkan.');
        await sidebarProvider.syncLiveStatus();
      }
    } catch (err) {
      await handleApiError(err);
    }
  };

  const doBrowseOsFolder = async (): Promise<void> => {
    try {
      const sid = sidebarProvider.getSessionId();
      const osInfo = await apiClient.getOsInfo(sid);
      const ctx = getEditorContext();

      const items: Array<vscode.QuickPickItem & { targetPath?: string; pickDialog?: boolean }> = [
        {
          label: '$(folder-opened) Pilih Folder / Proyek Lain di OS...',
          description: `Buka dialog folder ${osInfo.os_label}`,
          detail: 'Pilih folder proyek mana pun (Flutter, Kotlin, Python, Go, Rust) untuk dibaca & diindeks',
          pickDialog: true,
        },
      ];

      if (osInfo.current_dir) {
        items.push({
          label: `$(location) Lokasi Aktif Sesi: ${osInfo.current_dir}`,
          description: 'Lihat ulang isi folder aktif saat ini',
          targetPath: osInfo.current_dir,
        });
      }

      for (const [key, folderPath] of Object.entries(osInfo.standard_folders || {})) {
        items.push({
          label: `$(folder) ${key.charAt(0).toUpperCase() + key.slice(1)}`,
          description: folderPath,
          targetPath: folderPath,
        });
      }

      const chosen = await vscode.window.showQuickPick(items, {
        placeHolder: `Jelajahi Folder OS (${osInfo.os_label})`,
      });
      if (!chosen) {
        return;
      }

      let targetPath = chosen.targetPath;
      let shouldIndex = false;
      if (chosen.pickDialog) {
        const picked = await vscode.window.showOpenDialog({
          canSelectFiles: false,
          canSelectFolders: true,
          canSelectMany: false,
          openLabel: 'Pilih Folder / Proyek Referensi',
        });
        if (!picked || picked.length === 0) {
          return;
        }
        targetPath = picked[0].fsPath;
        shouldIndex = true;
      }

      if (!targetPath) {
        return;
      }

      const res = await apiClient.browseOsFolder({
        path: targetPath,
        sessionId: sid,
        workspacePath: ctx.workspacePath,
        indexProject: shouldIndex,
      });

      let body = res.markdown;
      if (res.indexed && res.indexed.symbols_indexed > 0) {
        body += `\n\n**Otomatis Di-Index:** \`${res.indexed.symbols_indexed}\` simbol kode dari \`${res.indexed.files_scanned}\` file siap ditanyakan.`;
      }

      await sidebarProvider.postAssistantCard({
        title: `OS Navigator (${res.os.os_label})`,
        answer: body,
        sources: [{ label: `Sumber: OS Navigator (${res.directory.path})` }],
      });
      await sidebarProvider.syncLiveStatus();
    } catch (err) {
      await handleApiError(err);
    }
  };

  const pullOllamaModelInTerminal = (modelId: string): void => {
    const term = vscode.window.createTerminal({ name: `Ollama Pull (${modelId})` });
    term.show(true);
    term.sendText(`ollama pull ${modelId}`);
  };

  const doSelectOllamaModel = async (): Promise<void> => {
    try {
      const cfg = getFlagConfig();
      const specs = await apiClient.getSystemSpecs(cfg.ollamaUrl);
      const allCatalog = specs.recommendation.model_catalog || [];
      const supportedModels =
        specs.recommendation.supported_models || allCatalog.filter((m) => m.supported !== false && m.compatibility !== 'heavy');
      const lockedModels =
        specs.recommendation.locked_models || allCatalog.filter((m) => m.supported === false || m.compatibility === 'heavy');
      const installedSet = new Set(specs.ollama.models.map((m) => m.name.toLowerCase()));

      type ModelPickItem = vscode.QuickPickItem & {
        modelId?: string;
        installed?: boolean;
        pullCommand?: string;
        locked?: boolean;
        lockedReason?: string;
      };

      const items: ModelPickItem[] = [];

      // Jika model aktif saat ini termasuk kategori terkunci (mis. pernah dipilih manual di luar spek),
      // tampilkan tombol cepat kembali ke model rekomendasi di paling atas.
      const activeIsLocked = lockedModels.some(
        (lm) => lm.id.toLowerCase() === cfg.ollamaModel.toLowerCase()
      );
      if (activeIsLocked) {
        const recId = specs.recommendation.recommended_model;
        const recInstalled = installedSet.has(recId.toLowerCase());
        items.push({
          label: `$(warning) Model aktif (${cfg.ollamaModel}) melebihi spek laptop ini`,
          description: `Klik untuk kembali ke ${recId}`,
          detail: `Laptop ini berada di ${specs.recommendation.tier}. Model terlalu besar akan sangat lambat atau kehabisan memori.`,
          modelId: recId,
          installed: recInstalled,
          pullCommand: `ollama pull ${recId}`,
        });
      }

      items.push({
        label: `Model yang Didukung Spek Laptop Ini (${specs.recommendation.tier})`,
        kind: vscode.QuickPickItemKind.Separator,
      });

      for (const m of supportedModels) {
        const isCurrent = cfg.ollamaModel.toLowerCase() === m.id.toLowerCase();
        const icon = m.is_recommended
          ? '$(star-full)'
          : m.installed
            ? '$(check)'
            : '$(cloud-download)';
        const statusTag = m.installed ? 'Terpasang' : 'Siap diunduh';
        const activeTag = isCurrent ? ' · AKTIF' : '';
        items.push({
          label: `${icon} ${m.label} (${m.id})${activeTag}`,
          description: `${m.size_label} · ${m.compatibility_label} · ${statusTag}`,
          detail: `${m.estimated_speed} | ${m.best_for}`,
          modelId: m.id,
          installed: m.installed,
          pullCommand: m.pull_command,
        });
      }

      // Sertakan model kustom yang sudah terpasang di Ollama lokal (hanya jika tidak masuk daftar locked)
      const allCatalogIds = new Set(allCatalog.map((c) => c.id.toLowerCase()));
      for (const localModel of specs.ollama.models) {
        if (!allCatalogIds.has(localModel.name.toLowerCase())) {
          const isCurrent = cfg.ollamaModel.toLowerCase() === localModel.name.toLowerCase();
          items.push({
            label: `$(check) ${localModel.name}${isCurrent ? ' · AKTIF' : ''}`,
            description: `${localModel.size_gb} GB · Model Lokal Terpasang`,
            detail: 'Model kustom yang sudah terunduh di Ollama komputer Anda',
            modelId: localModel.name,
            installed: true,
            pullCommand: '',
          });
        }
      }

      // Tampilkan ringkasan 1 baris model kelas lebih tinggi yang TERKUNCI (tidak bisa dipilih/diunduh di spek ini)
      if (lockedModels.length > 0) {
        const lockedNames = lockedModels.map((lm) => lm.label.replace('Qwen2.5-Coder ', '')).join(', ');
        const minReqVram = Math.min(...lockedModels.map((lm) => lm.min_vram_gb || 8));
        items.push({
          label: 'Terkunci (Membutuhkan Spek Lebih Tinggi)',
          kind: vscode.QuickPickItemKind.Separator,
        });
        items.push({
          label: `$(lock) ${lockedModels.length} model kelas atas disembunyikan (${lockedNames})`,
          description: 'Tidak dapat diunduh pada spek saat ini',
          detail: `Otomatis terbuka & bisa diunduh saat Anda pindah ke laptop dengan GPU >= ${minReqVram} GB VRAM atau Apple Silicon >= 16 GB.`,
          locked: true,
          lockedReason:
            `Model ${lockedNames} dinonaktifkan untuk melindungi performa laptop Anda (${specs.recommendation.tier}, ${specs.gpu.name}). ` +
            `Model tersebut otomatis muncul dan dapat diunduh jika Anda menggunakan laptop dengan GPU >= ${minReqVram} GB VRAM atau Apple Silicon >= 16 GB.`,
        });
      }

      const picked = await vscode.window.showQuickPick(items, {
        title: `Pilih Coding Agent Ollama (${specs.recommendation.tier})`,
        placeHolder: `Hanya menampilkan model yang kuat dijalankan di laptop ini (Rekomendasi: ${specs.recommendation.recommended_model})`,
        matchOnDescription: true,
        matchOnDetail: true,
      });
      if (!picked) {
        return;
      }

      if (picked.locked || !picked.modelId) {
        vscode.window.showWarningMessage(
          picked.lockedReason || 'Model ini tidak didukung oleh spesifikasi hardware laptop Anda saat ini.'
        );
        return;
      }

      await vscode.workspace
        .getConfiguration('universalAssistant')
        .update('ollamaModel', picked.modelId, vscode.ConfigurationTarget.Global);
      sidebarProvider.notifyContextChanged();

      if (!picked.installed && !installedSet.has(picked.modelId.toLowerCase()) && picked.pullCommand) {
        const action = await vscode.window.showInformationMessage(
          `Model coding diatur ke ${picked.modelId} (sesuai spek laptop Anda), namun belum terunduh di Ollama lokal. Unduh sekarang?`,
          `Download (${picked.pullCommand})`,
          'Nanti Saja'
        );
        if (action && action.startsWith('Download')) {
          pullOllamaModelInTerminal(picked.modelId);
        }
      } else {
        vscode.window.showInformationMessage(
          `Model coding Ollama aktif diubah ke: ${picked.modelId}`
        );
      }
    } catch (err) {
      await handleApiError(err);
    }
  };

  let hardwareCheckedThisSession = false;
  const checkHardwareModelUpgrade = async (): Promise<void> => {
    if (hardwareCheckedThisSession) {
      return;
    }
    hardwareCheckedThisSession = true;
    try {
      const cfg = getFlagConfig();
      const specs = await apiClient.getSystemSpecs(cfg.ollamaUrl);
      const fp = specs.hardware_fingerprint;
      if (!fp) {
        return;
      }

      const lastDismissedFp = context.globalState.get<string>('ula.lastHardwareFp', '');
      const recModel = specs.recommendation.recommended_model;
      const tierId = specs.recommendation.tier_id;
      const currentModelLower = (cfg.ollamaModel || '').toLowerCase();

      // Cek apakah laptop ini hardware baru ATAU punya spek lebih tinggi (Tier >= 2)
      // sementara model aktif masih kecil (0.5b / 1.5b)
      const isUsingSmallModel =
        currentModelLower.includes('0.5b') || currentModelLower.includes('1.5b');
      const canUpgradeHigher =
        tierId >= 2 && isUsingSmallModel && recModel.toLowerCase() !== currentModelLower;
      const hardwareChanged = Boolean(lastDismissedFp && lastDismissedFp !== fp);

      if (!canUpgradeHigher && !hardwareChanged) {
        await context.globalState.update('ula.lastHardwareFp', fp);
        return;
      }
      if (lastDismissedFp === fp && !hardwareChanged) {
        return;
      }

      const choice = await vscode.window.showInformationMessage(
        `Spek komputer terdeteksi: ${specs.recommendation.tier} (${specs.gpu.name}, RAM ${specs.ram.total_gb} GB). Rekomendasi Coding Agent Ollama: ${recModel}.`,
        'Pilih Model Coding',
        `Pakai ${recModel}`,
        'Nanti Saja'
      );

      await context.globalState.update('ula.lastHardwareFp', fp);

      if (choice === 'Pilih Model Coding') {
        await doSelectOllamaModel();
      } else if (choice === `Pakai ${recModel}`) {
        await vscode.workspace
          .getConfiguration('universalAssistant')
          .update('ollamaModel', recModel, vscode.ConfigurationTarget.Global);
        sidebarProvider.notifyContextChanged();
        const isInstalled = specs.ollama.models.some(
          (m) => m.name.toLowerCase() === recModel.toLowerCase()
        );
        if (!isInstalled) {
          const dl = await vscode.window.showInformationMessage(
            `Model ${recModel} belum terunduh di Ollama lokal. Jalankan 'ollama pull ${recModel}' di Terminal sekarang?`,
            'Download Sekarang',
            'Nanti'
          );
          if (dl === 'Download Sekarang') {
            pullOllamaModelInTerminal(recModel);
          }
        } else {
          vscode.window.showInformationMessage(`Model coding Ollama aktif diubah ke ${recModel}.`);
        }
      }
    } catch {
      // Abaikan jika backend belum siap; akan dicek lagi jika user membuka Specs/Picker
      hardwareCheckedThisSession = false;
    }
  };

  const doConfigureLocalServer = async (): Promise<void> => {
    const cfg = vscode.workspace.getConfiguration('universalAssistant');
    const cur = getFlagConfig();
    let probeLines = '';
    try {
      const providers = await apiClient.getLocalProviders(cur.ollamaUrl, cur.externalLlmUrl);
      const active = providers.filter((p) => p.running);
      if (active.length > 0) {
        probeLines = `Aktif terdeteksi: ${active.map((p) => `${p.name} (${p.base_url})`).join(', ')}`;
      }
    } catch {
      // Abaikan jika backend belum menyala
    }

    const urlInput = await vscode.window.showInputBox({
      prompt: `URL Server AI Lokal/LAN OpenAI-Compatible (kosongkan = auto-detect). ${probeLines}`,
      value: cur.externalLlmUrl,
      placeHolder: 'http://127.0.0.1:1234/v1 (LM Studio) atau http://192.168.1.50:11434/v1 (Ollama LAN)',
      ignoreFocusOut: true,
    });
    if (urlInput === undefined) {
      return;
    }
    const modelInput = await vscode.window.showInputBox({
      prompt: 'Nama model pada server lokal/LAN (opsional, kosongkan agar otomatis memilih model aktif)',
      value: cur.externalLlmModel,
      placeHolder: 'Contoh: qwen2.5-coder-14b-instruct atau qwen2.5-coder:7b',
      ignoreFocusOut: true,
    });
    if (modelInput === undefined) {
      return;
    }

    await cfg.update('externalLlmUrl', urlInput.trim(), vscode.ConfigurationTarget.Global);
    await cfg.update('externalLlmModel', modelInput.trim(), vscode.ConfigurationTarget.Global);
    await cfg.update('engineMode', 'external_llm', vscode.ConfigurationTarget.Global);
    sidebarProvider.notifyContextChanged();
    vscode.window.showInformationMessage(
      `Opsi 3 (Local/LAN Server) aktif: ${urlInput.trim() || 'Auto-detect server lokal'}`
    );
  };

  const doRunBrowserAgent = async (): Promise<void> => {
    const url = await vscode.window.showInputBox({
      prompt: 'Langkah 1/3 — Masukkan URL web atau localhost yang ingin diaudit & direkam Browser Agent',
      placeHolder: 'Contoh: http://localhost:3000 atau https://example.com',
      ignoreFocusOut: true,
    });
    if (!url || !url.trim()) {
      return;
    }
    const username = await vscode.window.showInputBox({
      prompt: 'Langkah 2/3 — Username / Email untuk login (OPSIONAL — tekan Enter untuk lewati)',
      placeHolder: 'Kosongkan jika tidak perlu login',
      ignoreFocusOut: true,
    });
    if (username === undefined) {
      return;
    }
    let password = '';
    if (username.trim()) {
      const pw = await vscode.window.showInputBox({
        prompt: 'Langkah 3/3 — Password login (HANYA dipakai di RAM selama audit, tidak disimpan ke disk)',
        password: true,
        ignoreFocusOut: true,
      });
      if (pw === undefined) {
        return;
      }
      password = pw;
    }

    const promptText =
      username.trim() && password
        ? `coba analisis web ini ${url.trim()} username: ${username.trim()} password: ${password}`
        : `coba analisis web ini ${url.trim()}`;
    await sidebarProvider.askFromCommand(promptText);
  };

  const doRunCodingAgent = async (): Promise<void> => {
    const goal = await vscode.window.showInputBox({
      prompt: 'Masukkan tugas Autonomous Coding Agent (scan workspace + cari kode + jalankan CLI aman)',
      value: 'agent: audit proyek ini dan cek error pakai cli',
      placeHolder: 'Contoh: agent: jalankan flutter analyze dan diagnosa error',
      ignoreFocusOut: true,
    });
    if (!goal || !goal.trim()) {
      return;
    }
    const prefixed = /^\s*(?:\/agent|agent\s*:)/i.test(goal) ? goal.trim() : `agent: ${goal.trim()}`;
    await sidebarProvider.askFromCommand(prefixed);
  };

  const doViewBrowserRecordings = async (): Promise<void> => {
    try {
      const res = await apiClient.getBrowserRecordings(20);
      if (!res.recordings || res.recordings.length === 0) {
        vscode.window.showInformationMessage(
          'Belum ada rekaman Browser Agent. Jalankan "Browser Agent" atau kirim URL web ke chat terlebih dahulu.'
        );
        return;
      }
      const picked = await vscode.window.showQuickPick(
        res.recordings.map((r) => ({
          label: `$(device-camera-video) ${r.run_id}`,
          description: `${r.size_kb} KB · ${r.screenshots.length} screenshot`,
          detail: r.video_path || r.dir_path,
          item: r,
        })),
        { placeHolder: 'Pilih rekaman Browser Agent untuk dibuka' }
      );
      if (!picked) {
        return;
      }
      const targetPath = picked.item.video_path || picked.item.dir_path;
      await vscode.env.openExternal(vscode.Uri.file(targetPath));
    } catch (err) {
      await handleApiError(err);
    }
  };

  const doSwitchEngineMode = async (): Promise<void> => {
    const cur = getFlagConfig();
    type ModeChoice = EngineMode | 'pick_model' | 'config_local_server';
    const picked = await vscode.window.showQuickPick(
      [
        {
          label: `${cur.engineMode === 'auto' ? '$(check) ' : ''}$(sparkle) Auto AI (Rekomendasi · Mirip Antigravity)`,
          description: `Instan untuk file/folder/browser/kalkulator + otomatis pakai AI Lokal (${cur.ollamaModel}) untuk Flutter, Web, Backend/API & penalaran`,
          mode: 'auto' as ModeChoice,
        },
        {
          label: `${cur.engineMode === 'classic' ? '$(check) ' : ''}Flag: Opsi 1 | Classic Local (0% LLM)`,
          description: 'Instan (< 50 ms) tanpa LLM + Browser Agent + Coding Agent CLI + Web Search',
          mode: 'classic' as ModeChoice,
        },
        {
          label: `${cur.engineMode === 'hybrid_llm' ? '$(check) ' : ''}Flag: Opsi 2 | Hybrid Local Ollama (${cur.ollamaModel})`,
          description: 'Local LLM Ollama di laptop ini diperkaya fakta file, CLI, Browser Agent, & Web',
          mode: 'hybrid_llm' as ModeChoice,
        },
        {
          label: `${cur.engineMode === 'external_llm' ? '$(check) ' : ''}Flag: Opsi 3 | Local/LAN Fast Server (LM Studio / llama.cpp / GPU LAN)`,
          description: cur.externalLlmUrl
            ? `Endpoint: ${cur.externalLlmUrl} (${cur.externalLlmModel || 'auto'})`
            : 'Auto-detect server OpenAI-compatible lokal (LM Studio :1234 / llama.cpp :8080 / Ollama LAN)',
          mode: 'external_llm' as ModeChoice,
        },
        {
          label: `${cur.engineMode === 'compare' ? '$(check) ' : ''}Flag: Compare Mode (Opsi 1 vs Opsi 2)`,
          description: 'Jalankan keduanya sekaligus & bandingkan kualitas + latensi (ms) secara langsung',
          mode: 'compare' as ModeChoice,
        },
        {
          label: '$(star-full) Pilih / Upgrade Model Coding Ollama (Otomatis Sesuai Spek Laptop)...',
          description: `Saat ini: ${cur.ollamaModel} | Lihat opsi 0.5B / 1.5B / 3B / 7B / 14B / 32B`,
          mode: 'pick_model' as ModeChoice,
        },
        {
          label: '$(server) Konfigurasi Server AI Lokal/LAN (LM Studio / llama.cpp / Ollama GPU LAN)...',
          description: cur.externalLlmUrl || 'Belum diatur (mode auto-detect lokal)',
          mode: 'config_local_server' as ModeChoice,
        },
      ],
      { placeHolder: 'Pilih Flag Engine atau Konfigurasi Model AI Lokal' }
    );
    if (!picked) {
      return;
    }

    if (picked.mode === 'pick_model') {
      await doSelectOllamaModel();
      return;
    }
    if (picked.mode === 'config_local_server') {
      await doConfigureLocalServer();
      return;
    }

    await vscode.workspace
      .getConfiguration('universalAssistant')
      .update('engineMode', picked.mode, vscode.ConfigurationTarget.Global);
    sidebarProvider.notifyContextChanged();
    vscode.window.showInformationMessage(`Engine Flag diubah ke: ${picked.mode}`);
  };

  const doToggleOnlineDocs = async (): Promise<void> => {
    const cur = getFlagConfig();
    const next = !cur.onlineDocsEnabled;
    await vscode.workspace
      .getConfiguration('universalAssistant')
      .update('onlineDocsEnabled', next, vscode.ConfigurationTarget.Global);
    sidebarProvider.notifyContextChanged();
    vscode.window.showInformationMessage(
      next
        ? 'Flag Online Docs: AKTIF (mencari pub.dev, StackOverflow, & docs resmi + cache lokal).'
        : 'Flag Online Docs: NONAKTIF (100% offline murni).'
    );
  };

  const doShowSystemSpecs = async (): Promise<void> => {
    try {
      const cfg = getFlagConfig();
      const specs = await apiClient.getSystemSpecs(cfg.ollamaUrl);
      const installedModels =
        specs.ollama.models.length > 0
          ? specs.ollama.models.map((m) => `\`${m.name}\` (${m.size_gb} GB)`).join(', ')
          : 'belum ada model terunduh / Ollama belum berjalan';

      const prof = specs.recommendation.inference_profile;
      const supportedList = specs.recommendation.supported_models || (specs.recommendation.model_catalog || []).filter((m) => m.supported);
      const lockedList = specs.recommendation.locked_models || (specs.recommendation.model_catalog || []).filter((m) => !m.supported);

      const supportedLines = supportedList.map((m) => {
        const tag = m.is_recommended ? '[REKOMENDASI]' : m.installed ? '[Terpasang]' : '[Siap diunduh]';
        return `- \`${m.id}\` (${m.size_label}) ${tag} | ${m.estimated_speed} | ${m.compatibility_label}`;
      });
      const lockedNote =
        lockedList.length > 0
          ? `\n- **Model Terkunci (${lockedList.length} model kelas atas):** ${lockedList.map((m) => `\`${m.id}\``).join(', ')} *(tidak dapat diunduh di spek ini; otomatis terbuka bila pindah ke laptop dengan GPU >= 8 GB VRAM / Mac >= 16 GB)*`
          : '';

      const body =
        `- **CPU**: \`${specs.cpu.model}\` (${specs.cpu.logical_cores} threads)\n` +
        `- **RAM**: \`${specs.ram.total_gb} GB\` total (**${specs.ram.available_gb} GB** tersedia saat ini)\n` +
        `- **GPU**: \`${specs.gpu.name}\` (${specs.gpu.accelerator}${specs.gpu.vram_gb > 0 ? `, ${specs.gpu.vram_gb} GB VRAM` : ''})\n` +
        `- **Status Ollama Lokal**: ${specs.ollama.installed ? 'Terinstall' : 'Belum terinstall'} | Daemon: **${specs.ollama.running ? 'Running' : 'Stopped'}** (\`${specs.ollama.url}\`)\n` +
        `- **Model Aktif / Terpasang**: aktif \`${cfg.ollamaModel}\` | terpasang: ${installedModels}\n` +
        (prof ? `- **Auto-Tuning Konteks**: \`num_ctx=${prof.num_ctx}\`, \`num_predict=${prof.num_predict}\`\n` : '') +
        `\n**Profil Hardware (${specs.recommendation.tier}):**\n` +
        `- Model utama: \`${specs.recommendation.recommended_model}\` (unduh: \`${specs.recommendation.pull_command}\`)\n` +
        `- Catatan: ${specs.recommendation.note}\n\n` +
        (supportedLines.length > 0 ? `**Opsi Coding Agent yang Didukung Spek Laptop Ini:**\n${supportedLines.join('\n')}${lockedNote}` : '');

      await sidebarProvider.postAssistantCard({
        title: 'Spesifikasi Hardware & Pilihan Model Coding Ollama',
        answer: body,
        meta: `Flag aktif: ${cfg.engineMode} | Model: ${cfg.ollamaModel} | ${cfg.onlineDocsEnabled ? 'Online Docs' : 'Offline'}`,
      });

      const quickAct = await vscode.window.showInformationMessage(
        `Tier: ${specs.recommendation.tier} | Rekomendasi: ${specs.recommendation.recommended_model}`,
        'Pilih Model Coding'
      );
      if (quickAct === 'Pilih Model Coding') {
        await doSelectOllamaModel();
      }
    } catch (err) {
      await handleApiError(err);
    }
  };

  // --- Accuracy Engine + True Self-Learning Loop Commands (Bagian 6) ---

  const doRateAnswer = async (
    interactionId?: number,
    action?: 'up' | 'down',
    query?: string,
    language?: string
  ): Promise<void> => {
    try {
      const last = sidebarProvider.getLastInteraction();
      const targetId = interactionId ?? last?.id;
      const targetQuery = query ?? last?.query ?? '';
      const targetLang = language ?? last?.language ?? 'general';

      let chosenAction = action;
      if (!chosenAction) {
        const picked = await vscode.window.showQuickPick(
          [
            { label: '$(thumbsup) Up (Jawaban Benar / Membantu)', action: 'up' as const },
            { label: '$(thumbsdown) Down (Jawaban Salah / Perlu Koreksi)', action: 'down' as const },
          ],
          { placeHolder: `Beri rating untuk interaksi ${targetId ? `#${targetId}` : 'terakhir'}` }
        );
        if (!picked) {
          return;
        }
        chosenAction = picked.action;
      }

      const res = await apiClient.submitFeedback({
        action: chosenAction,
        interaction_id: targetId,
        query: targetQuery,
        language: targetLang,
      });
      vscode.window.showInformationMessage(res.message || `Rating '${chosenAction}' dicatat.`);
      outputChannel.appendLine(`[FEEDBACK] ${chosenAction} (interaction=${targetId ?? 'n/a'}): ${res.message || ''}`);
    } catch (err) {
      await handleApiError(err);
    }
  };

  const doCorrectAnswer = async (
    interactionId?: number,
    prefillQuery?: string,
    prefillLang?: string,
    prefillCode?: string
  ): Promise<void> => {
    try {
      const last = sidebarProvider.getLastInteraction();
      const ctx = getEditorContext();
      const targetId = interactionId ?? last?.id;
      const question = await vscode.window.showInputBox({
        prompt: 'Langkah 1/4 — Pertanyaan yang ingin dikoreksi / dikonfirmasi',
        value: prefillQuery ?? last?.query ?? '',
        ignoreFocusOut: true,
      });
      if (!question) {
        return;
      }

      const language = await vscode.window.showInputBox({
        prompt: 'Langkah 2/4 — Bahasa pemrograman (dart, python, javascript, go, rust, dll.)',
        value: prefillLang ?? last?.language ?? languageOverride ?? ctx.languageId ?? 'python',
        ignoreFocusOut: true,
      });
      if (!language) {
        return;
      }

      const correctedAnswer = await vscode.window.showInputBox({
        prompt: 'Langkah 3/4 — Jawaban koreksi yang akurat & terverifikasi',
        placeHolder: 'Jelaskan jawaban yang benar secara singkat dan jelas...',
        ignoreFocusOut: true,
      });
      if (!correctedAnswer) {
        return;
      }

      const correctedCode = await vscode.window.showInputBox({
        prompt: 'Langkah 4/4 — Potongan kode benar (opsional; akan diuji oleh CodeVerifier)',
        value: prefillCode ?? ctx.selectedText ?? last?.code ?? '',
        ignoreFocusOut: true,
      });

      const modePick = await vscode.window.showQuickPick(
        [
          { label: '$(verified) Verifikasi + Regression Gate + Langsung Promosikan', autoPromote: true },
          { label: '$(inbox) Simpan ke Antrian Pending (Konfirmasi Nanti)', autoPromote: false },
        ],
        { placeHolder: 'Pilih tindakan setelah validasi' }
      );
      if (!modePick) {
        return;
      }

      const res = await apiClient.submitFeedback({
        action: 'correct',
        interaction_id: targetId,
        query: question,
        language,
        corrected_answer: correctedAnswer,
        corrected_code: correctedCode || '',
        auto_promote: modePick.autoPromote,
      });

      vscode.window.showInformationMessage(res.message || 'Koreksi berhasil disimpan.');
      outputChannel.appendLine(`[CORRECT] ${res.message || ''}`);
      await sidebarProvider.postAssistantCard({
        title: res.promoted ? 'Koreksi Terverifikasi & Dipromosikan' : 'Koreksi Masuk Antrian Pending',
        answer: res.message || 'Koreksi tercatat.',
        code: correctedCode || '',
        code_language: language,
        meta: res.candidate_id ? `Candidate #${res.candidate_id}` : '',
      });
    } catch (err) {
      await handleApiError(err);
    }
  };

  const doConfirmPendingKnowledge = async (): Promise<void> => {
    try {
      const data = await apiClient.getPending('pending');
      const items: Array<
        vscode.QuickPickItem & { kindType: 'pending' | 'active'; candId?: number; query?: string; language?: string }
      > = [];

      for (const c of data.pending) {
        items.push({
          label: `$(inbox) [#${c.id}] [${c.language}] ${c.question}`,
          description: `code=${c.verification_status} | confirmed=${c.user_confirmed ? 'ya' : 'belum'}`,
          detail: c.answer.slice(0, 140),
          kindType: 'pending',
          candId: c.id,
        });
      }
      for (const q of data.active_learning_queue.slice(0, 6)) {
        items.push({
          label: `$(lightbulb) [Teach Queue] [${q.language}] ${q.query}`,
          description: `abstain=${q.abstain_hits} | down=${q.down_hits} | prio=${q.priority_score}`,
          detail: q.reason,
          kindType: 'active',
          query: q.query,
          language: q.language,
        });
      }

      if (items.length === 0) {
        vscode.window.showInformationMessage('Tidak ada kandidat pending maupun antrian Active Learning saat ini.');
        return;
      }

      const picked = await vscode.window.showQuickPick(items, {
        placeHolder: `Pilih kandidat untuk dikonfirmasi/dipromosikan (${data.pending.length} pending, ${data.active_learning_queue.length} antrian Teach Me)`,
      });
      if (!picked) {
        return;
      }

      if (picked.kindType === 'active') {
        await doCorrectAnswer(undefined, picked.query, picked.language, '');
        return;
      }

      const decision = await vscode.window.showQuickPick(
        [
          { label: '$(check) Confirm & Promote (Jalankan Verifikasi + Regression Gate)', action: 'promote' as const },
          { label: '$(trash) Tolak / Hapus Kandidat Ini', action: 'reject' as const },
        ],
        { placeHolder: `Tindakan untuk kandidat #${picked.candId}` }
      );
      if (!decision || !picked.candId) {
        return;
      }

      const promo = await apiClient.promoteCandidate({
        candidate_id: picked.candId,
        confirm: decision.action === 'promote',
        reject: decision.action === 'reject',
      });

      const msg = promo.promoted
        ? `Kandidat #${picked.candId} lulus verifikasi & Regression Gate -> dipromosikan (${promo.entry?.id || ''}).`
        : `Kandidat #${picked.candId}: ${promo.status} — ${promo.reason || 'selesai.'}`;
      vscode.window.showInformationMessage(msg);
      await sidebarProvider.postAssistantCard({
        title: promo.promoted ? 'Promosi Pengetahuan Berhasil' : 'Status Kandidat Pending',
        answer: msg,
      });
    } catch (err) {
      await handleApiError(err);
    }
  };

  const doRunEvaluation = async (): Promise<void> => {
    try {
      await vscode.window.withProgress(
        {
          location: vscode.ProgressLocation.Notification,
          title: 'Universal Assistant: Menjalankan Evaluasi Golden Set (100 kasus)...',
          cancellable: false,
        },
        async () => {
          const rep = await apiClient.runEval({ notes: 'Manual Run Evaluation dari VS Code' });
          const m = rep.metrics;
          const langRows = Object.entries(rep.per_language || {})
            .map(
              ([lg, st]) =>
                `- **${lg}**: precision@1=\`${(st.precision_at_1 * 100).toFixed(1)}%\` (${st.correct_at_1}/${st.in_domain}) · abstain=\`${st.abstained}\` · halusinasi=\`${st.hallucinations}\``
            )
            .join('\n');

          const body =
            `- **Precision@1**: \`${(m.precision_at_1 * 100).toFixed(1)}%\` | **Recall@k**: \`${(m.recall_at_k * 100).toFixed(1)}%\`\n` +
            `- **Coverage**: \`${(m.coverage * 100).toFixed(1)}%\` | **Abstain Accuracy**: \`${(m.abstain_accuracy * 100).toFixed(1)}%\`\n` +
            `- **Code Pass Rate**: \`${(m.code_pass_rate * 100).toFixed(1)}%\` (${m.code_passed ?? 0}/${m.code_tested ?? 0} snippet)\n` +
            `- **Hallucination Rate**: \`${(m.hallucination_rate * 100).toFixed(1)}%\` | **Calibration Error (ECE)**: \`${m.calibration_error}\`\n` +
            `- **Entry Terverifikasi**: \`${rep.verified_entries_count ?? '-'}\` | **Durasi**: \`${rep.duration_ms ?? 0} ms\`\n\n` +
            (langRows ? `**Rincian Per Bahasa:**\n${langRows}` : '');

          outputChannel.appendLine(`[EVAL #${rep.eval_id ?? '-'}] P@1=${m.precision_at_1} Halluc=${m.hallucination_rate} CodePass=${m.code_pass_rate}`);
          await sidebarProvider.postAssistantCard({
            title: `Hasil Evaluasi Golden Set (${rep.total_cases} kasus)`,
            answer: body,
            meta: `Eval #${rep.eval_id ?? '-'} • ${rep.duration_ms ?? 0} ms`,
          });
        }
      );
    } catch (err) {
      await handleApiError(err);
    }
  };

  const doShowAccuracyMetrics = async (): Promise<void> => {
    try {
      const data = await apiClient.getMetrics(true);
      const latest = data.latest_eval;
      const histLines = data.eval_history
        .slice(0, 6)
        .map(
          (h) =>
            `- Eval #${h.id}: P@1=\`${(h.precision_at_1 * 100).toFixed(1)}%\` · AbstainAcc=\`${(h.abstain_accuracy * 100).toFixed(1)}%\` · CodePass=\`${(h.code_pass_rate * 100).toFixed(1)}%\` · Halluc=\`${(h.hallucination_rate * 100).toFixed(1)}%\` · Verified=\`${h.verified_entries_count}\``
        )
        .join('\n');

      const body =
        `- **Brain Mode Aktif**: \`${data.brain_mode}\`\n` +
        `- **Entry Terverifikasi**: \`${data.verified_entries_count}\` dari \`${data.total_entries_count}\` (stale: \`${data.stale_entries_count}\`)\n` +
        `- **Antrian Pending / Quarantined**: \`${data.pending_candidates_count}\` pending · \`${data.quarantined_candidates_count}\` dikarantina\n` +
        `- **Statistik Interaksi**: \`${data.interaction_stats.total_interactions}\` total · \`${data.interaction_stats.abstained_count}\` abstain · 👍 \`${data.interaction_stats.positive_feedback}\` · 👎 \`${data.interaction_stats.negative_feedback}\` · koreksi \`${data.interaction_stats.corrected_count}\`\n\n` +
        (latest
          ? `**Evaluasi Terbaru (#${latest.id}):** P@1=\`${(latest.precision_at_1 * 100).toFixed(1)}%\`, Recall@k=\`${(latest.recall_at_k * 100).toFixed(1)}%\`, Code Pass=\`${(latest.code_pass_rate * 100).toFixed(1)}%\`, Hallucination=\`${(latest.hallucination_rate * 100).toFixed(1)}%\`, ECE=\`${latest.calibration_error}\`\n\n`
          : '') +
        (histLines ? `**Tren Evaluasi Seiring Waktu:**\n${histLines}` : '');

      await sidebarProvider.postAssistantCard({
        title: 'Accuracy Metrics & Tren Pembelajaran',
        answer: body,
        meta: `Brain: ${data.brain_mode} • Verified KB: ${data.verified_entries_count}`,
      });
    } catch (err) {
      await handleApiError(err);
    }
  };

  const doShowLearningReport = async (): Promise<void> => {
    try {
      const rep = await apiClient.getLearningReport(7);
      const evLines = rep.recent_events
        .slice(0, 8)
        .map((e) => `- [${e.event_type}] ${e.summary}`)
        .join('\n');
      const queueLines = rep.active_learning_queue
        .slice(0, 5)
        .map((q) => `- \`[${q.language}]\` ${q.query} *(abstain=${q.abstain_hits}, down=${q.down_hits})*`)
        .join('\n');

      const body =
        `- **Periode**: ${rep.period_days} hari terakhir\n` +
        `- **Entry Terverifikasi**: \`${rep.verified_entries_count}\` | **Stale (butuh cek SDK)**: \`${rep.stale_entries_count}\`\n` +
        `- **Dipromosikan**: \`${rep.promoted_recent_count}\` | **Pending / Dikarantina**: \`${rep.quarantined_or_pending_recent_count}\`\n` +
        `- **Tren Akurasi**: ${rep.accuracy_trend}\n\n` +
        (queueLines ? `**Prioritas Active Learning (Teach Me):**\n${queueLines}\n\n` : '') +
        (evLines ? `**Aktivitas Pembelajaran Terbaru:**\n${evLines}` : 'Belum ada aktivitas pembelajaran baru.');

      await sidebarProvider.postAssistantCard({
        title: `Laporan Pembelajaran (${rep.period_days} Hari)`,
        answer: body,
        meta: `Verified: ${rep.verified_entries_count} • Pending: ${rep.pending_candidates.length}`,
      });
    } catch (err) {
      await handleApiError(err);
    }
  };

  const doToggleBrainMode = async (): Promise<void> => {
    try {
      const cur = await apiClient.getBrainMode();
      const picked = await vscode.window.showQuickPick(
        [
          {
            label: `${cur.mode === 'from_scratch' ? '$(check) ' : ''}from_scratch (Default — Bebas Model Pre-trained)`,
            description: '0% LLM pre-trained, 0% jaringan AI, retrieval + grounding + abstain ketat',
            mode: 'from_scratch' as const,
          },
          {
            label: `${cur.mode === 'local_llm' ? '$(check) ' : ''}local_llm (Opt-In — Open-Weight Lokal Ollama / llama.cpp)`,
            description: 'Memakai bobot open-weight lokal di atas bukti terindeks & CodeVerifier',
            mode: 'local_llm' as const,
          },
        ],
        { placeHolder: `Brain Mode saat ini: ${cur.mode} — Pilih mode otak aktif` }
      );
      if (!picked) {
        return;
      }

      const cfg = getFlagConfig();
      const updated = await apiClient.setBrainMode({
        mode: picked.mode,
        backend: 'ollama',
        model: cfg.ollamaModel,
        url: cfg.ollamaUrl,
      });
      await vscode.workspace
        .getConfiguration('universalAssistant')
        .update('brainMode', updated.mode, vscode.ConfigurationTarget.Global);
      await sidebarProvider.syncLiveStatus();
      vscode.window.showInformationMessage(updated.notice);
      await sidebarProvider.postAssistantCard({
        title: `Brain Mode: ${updated.mode}`,
        answer: updated.notice,
        meta: `Pre-trained model: ${updated.uses_pretrained_model ? 'ON (opt-in lokal)' : 'OFF (isolated)'}`,
      });
    } catch (err) {
      await handleApiError(err);
    }
  };

  const doPullRemoteKnowledge = async (silent = false): Promise<void> => {
    try {
      const runPull = async () => {
        const res = await apiClient.pullRemoteKnowledge('origin', 'main');
        const msg =
          res.added_count > 0 || res.updated_count > 0
            ? `Pengetahuan GitHub (${res.remote}) tersinkron: +${res.added_count} entri baru, ${res.updated_count} diperbarui (total ${res.total_entries} entri).`
            : `Pengetahuan lokal sudah paling mutakhir terhadap ${res.remote || 'origin/main'} (total ${res.total_entries} entri).`;
        outputChannel.appendLine(`[REMOTE-PULL] ${msg}`);
        if (!silent || res.added_count > 0 || res.updated_count > 0) {
          vscode.window.showInformationMessage(msg);
        }
        if (!silent) {
          const ciNote = res.latest_ci_run?.run_at
            ? `\n- **Siklus GitHub Actions terakhir**: \`${res.latest_ci_run.run_at}\` (+${res.latest_ci_run.promoted_count ?? 0} entri terverifikasi)`
            : '';
          const addedPreview =
            res.added_ids && res.added_ids.length > 0
              ? `\n\n**Entri Baru Ditambahkan (Non-Destruktif):**\n${res.added_ids.slice(0, 10).map((id) => `- \`${id}\``).join('\n')}`
              : '';
          await sidebarProvider.postAssistantCard({
            title: 'Sinkronisasi Pengetahuan dari GitHub',
            answer: `${msg}${ciNote}${addedPreview}`,
            meta: `Remote: ${res.remote || 'origin/main'} • Total KB: ${res.total_entries}`,
          });
        }
        await sidebarProvider.syncLiveStatus();
      };

      if (silent) {
        await runPull();
      } else {
        await vscode.window.withProgress(
          {
            location: vscode.ProgressLocation.Notification,
            title: 'Universal Assistant: Menarik pengetahuan terverifikasi terbaru dari GitHub...',
            cancellable: false,
          },
          runPull
        );
      }
    } catch (err) {
      if (!silent) {
        await handleApiError(err);
      }
    }
  };

  // --- Sidebar Webview Provider ---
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
      onSyncKnowledge: doSyncKnowledge,
      onTeachSomething: doTeachSomething,
      onSwitchLanguage: doSwitchLanguage,
      onShowVersions: doShowVersions,
      onWhatsNew: doWhatsNew,
      onManageBrainCache: doManageBrainCache,
      onBrowseOsFolder: doBrowseOsFolder,
      onSwitchEngineMode: doSwitchEngineMode,
      onSelectOllamaModel: doSelectOllamaModel,
      onToggleOnlineDocs: doToggleOnlineDocs,
      onShowSystemSpecs: doShowSystemSpecs,
      onRunBrowserAgent: doRunBrowserAgent,
      onRunCodingAgent: doRunCodingAgent,
      onViewBrowserRecordings: doViewBrowserRecordings,
      onRateAnswer: doRateAnswer,
      onCorrectAnswer: doCorrectAnswer,
      onConfirmPendingKnowledge: doConfirmPendingKnowledge,
      onRunEvaluation: doRunEvaluation,
      onShowAccuracyMetrics: doShowAccuracyMetrics,
      onShowLearningReport: doShowLearningReport,
      onToggleBrainMode: doToggleBrainMode,
      onHardwareSpecsCheck: checkHardwareModelUpgrade,
      onCacheThresholdCheck: checkAndNotifyCacheThreshold,
      handleApiError,
    }
  );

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

  // --- Registrasi Command Palette (Bagian 5.1 + Open Panel di sisi kanan) ---

  // 0. Open Chat Panel (fokuskan Secondary Side Bar di sebelah kanan)
  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.openPanel', async () => {
      await vscode.commands.executeCommand('universalAssistant.chatView.focus');
    })
  );

  // 1. Ask Question
  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.askQuestion', async () => {
      const question = await vscode.window.showInputBox({
        prompt: 'Ajukan pertanyaan coding ke Universal Local Assistant',
        placeHolder: 'Contoh: buat fungsi baca file json',
      });
      if (question && question.trim()) {
        await sidebarProvider.askFromCommand(question.trim());
      }
    })
  );

  // 2. Generate Code Snippet
  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.generateSnippet', async () => {
      try {
        const templates = await apiClient.getTemplates(languageOverride || undefined);
        if (!templates.length) {
          vscode.window.showWarningMessage('Belum ada template tersedia di folder backend/templates/.');
          return;
        }

        const picked = await vscode.window.showQuickPick(
          templates.map((t) => ({
            label: `[${t.language}] ${t.name}`,
            description: t.description,
            detail: t.variables.length ? `Variabel: ${t.variables.join(', ')}` : undefined,
            template: t,
          })),
          { placeHolder: 'Pilih template kode Jinja2 yang ingin di-generate' }
        );
        if (!picked) {
          return;
        }

        const variables: Record<string, string> = {};
        for (const varName of picked.template.variables) {
          const val = await vscode.window.showInputBox({
            prompt: `Nilai untuk variabel "{{ ${varName} }}" (kosongkan untuk memakai default)`,
            placeHolder: varName,
          });
          if (val === undefined) {
            return; // Dibatalkan user
          }
          if (val.trim()) {
            variables[varName] = val.trim();
          }
        }

        const rendered = await apiClient.generateTemplate(
          picked.template.name,
          variables,
          picked.template.language
        );

        const proposal = await changeManager.createProposalFromCode({
          code: rendered.code,
          language: rendered.language,
          suggestedFileName: `${picked.template.name}`,
          actionHint: 'auto',
        });

        await sidebarProvider.postAssistantCard({
          title: `Snippet: ${picked.template.name}`,
          answer: picked.template.description,
          code: rendered.code,
          code_language: rendered.language,
          proposal: proposal ? changeManager.serialize(proposal) : undefined,
          sources: [{ label: `Sumber: Template Lokal (${rendered.template_path})` }],
        });
      } catch (err) {
        await handleApiError(err);
      }
    })
  );

  // 3. Run Current File
  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.runCurrentFile', async () => {
      const editor = vscode.window.activeTextEditor;
      if (!editor) {
        vscode.window.showWarningMessage('Buka file kode terlebih dahulu sebelum menjalankan Run Current File.');
        return;
      }

      await editor.document.save();
      const ctx = getEditorContext();
      try {
        outputChannel.show(true);
        outputChannel.appendLine(`[RUN] Menjalankan ${ctx.fileName}...`);
        const res = await apiClient.execute({
          action: 'run_file',
          filePath: ctx.filePath,
          language: languageOverride || ctx.languageId,
          workspacePath: ctx.workspacePath,
          confirmed: true,
        });

        outputChannel.appendLine(`$ ${res.command} (cwd: ${res.cwd})`);
        if (res.stdout) {
          outputChannel.appendLine(res.stdout);
        }
        if (res.stderr) {
          outputChannel.appendLine(`[STDERR]\n${res.stderr}`);
        }
        if (res.success) {
          vscode.window.showInformationMessage(
            `Berhasil menjalankan ${ctx.fileName} (${res.duration_ms} ms).`
          );
        } else {
          vscode.window.showErrorMessage(
            `Gagal menjalankan ${ctx.fileName}: ${res.error || 'Lihat Output Channel.'}`
          );
        }
      } catch (err) {
        await handleApiError(err);
      }
    })
  );

  // 4. Create New Project
  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.createProject', async () => {
      const ctx = getEditorContext();
      if (!ctx.workspacePath) {
        vscode.window.showWarningMessage('Buka sebuah folder workspace di VS Code terlebih dahulu.');
        return;
      }

      const langPick = await vscode.window.showQuickPick(
        [
          { label: 'Dart / Flutter (flutter create)', id: 'dart' },
          { label: 'Python Virtual Env (python3 -m venv)', id: 'python' },
          { label: 'Node.js / JavaScript (npm init -y)', id: 'javascript' },
          { label: 'Go Module (go mod init)', id: 'go' },
          { label: 'Rust Crate (cargo new)', id: 'rust' },
        ],
        { placeHolder: 'Pilih jenis proyek baru yang akan dibuat' }
      );
      if (!langPick) {
        return;
      }

      const projectName = await vscode.window.showInputBox({
        prompt: 'Masukkan nama proyek baru (huruf, angka, _, -)',
        placeHolder: 'my_local_app',
      });
      if (!projectName) {
        return;
      }

      const confirm = await vscode.window.showWarningMessage(
        `Buat proyek ${langPick.label} bernama "${projectName}" di ${ctx.workspacePath}?`,
        { modal: true },
        'Ya, Buat Proyek'
      );
      if (confirm !== 'Ya, Buat Proyek') {
        return;
      }

      try {
        outputChannel.show(true);
        const res = await apiClient.execute({
          action: 'create_project',
          language: langPick.id,
          projectName: projectName.trim(),
          workspacePath: ctx.workspacePath,
          confirmed: true,
        });
        outputChannel.appendLine(`$ ${res.command}`);
        if (res.stdout) {
          outputChannel.appendLine(res.stdout);
        }
        if (res.stderr) {
          outputChannel.appendLine(res.stderr);
        }
        if (res.success) {
          vscode.window.showInformationMessage(`Proyek "${projectName}" berhasil dibuat!`);
        } else {
          vscode.window.showErrorMessage(`Gagal membuat proyek: ${res.error}`);
        }
      } catch (err) {
        await handleApiError(err);
      }
    })
  );

  // 5. Start Backend Server
  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.startServer', async () => {
      await backendManager.startServer();
      await sidebarProvider.syncLiveStatus();
    })
  );

  // 6. Stop Backend Server
  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.stopServer', () => {
      backendManager.stopServer();
      updateStatusBar('stopped');
    })
  );

  // 7. Teach Me Something
  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.teachSomething', async () => {
      await doTeachSomething();
    })
  );

  // 8. Switch Language Context
  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.switchLanguage', async () => {
      await doSwitchLanguage();
    })
  );

  // 9. Sync Knowledge
  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.syncKnowledge', async () => {
      await doSyncKnowledge();
    })
  );

  // 10. Show Current SDK Versions
  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.showVersions', async () => {
      await doShowVersions();
    })
  );

  // 11. What's New
  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.whatsNew', async () => {
      await doWhatsNew();
    })
  );

  // 12. Manage Brain & Cache
  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.manageBrainCache', async () => {
      await doManageBrainCache();
    })
  );

  // 13. Browse OS Folder / Reference Project
  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.browseOsFolder', async () => {
      await doBrowseOsFolder();
    })
  );

  // 14. Switch Engine Flag (Classic / Ollama / Compare)
  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.switchEngineMode', async () => {
      await doSwitchEngineMode();
    })
  );

  // 15. Show Hardware Specs & Model Recommendation
  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.showSystemSpecs', async () => {
      await doShowSystemSpecs();
    })
  );

  // 16. Select Ollama Coding Model (Auto by Laptop Specs)
  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.selectOllamaModel', async () => {
      await doSelectOllamaModel();
    }),
    vscode.commands.registerCommand('universalAssistant.runBrowserAgent', async () => {
      await doRunBrowserAgent();
    }),
    vscode.commands.registerCommand('universalAssistant.runCodingAgent', async () => {
      await doRunCodingAgent();
    }),
    vscode.commands.registerCommand('universalAssistant.viewBrowserRecordings', async () => {
      await doViewBrowserRecordings();
    }),
    vscode.commands.registerCommand('universalAssistant.rateAnswer', async () => {
      await doRateAnswer();
    }),
    vscode.commands.registerCommand('universalAssistant.correctAnswer', async () => {
      await doCorrectAnswer();
    }),
    vscode.commands.registerCommand('universalAssistant.confirmPendingKnowledge', async () => {
      await doConfirmPendingKnowledge();
    }),
    vscode.commands.registerCommand('universalAssistant.runEvaluation', async () => {
      await doRunEvaluation();
    }),
    vscode.commands.registerCommand('universalAssistant.showAccuracyMetrics', async () => {
      await doShowAccuracyMetrics();
    }),
    vscode.commands.registerCommand('universalAssistant.showLearningReport', async () => {
      await doShowLearningReport();
    }),
    vscode.commands.registerCommand('universalAssistant.toggleBrainMode', async () => {
      await doToggleBrainMode();
    }),
    vscode.commands.registerCommand('universalAssistant.pullRemoteKnowledge', async () => {
      await doPullRemoteKnowledge(false);
    })
  );

  // 17. Antigravity-Style: Pilih Kode -> Chat (Ctrl+L) -> Chip `file#Lstart-end` di Composer
  const selectionHintDecoration = vscode.window.createTextEditorDecorationType({
    after: {
      contentText: '  Chat  Ctrl+L  ',
      margin: '0 0 0 14px',
      color: new vscode.ThemeColor('editorHoverWidget.foreground'),
      backgroundColor: new vscode.ThemeColor('editorHoverWidget.background'),
      border: '1px solid rgba(139, 148, 158, 0.45)',
      fontWeight: '600',
    },
    rangeBehavior: vscode.DecorationRangeBehavior.ClosedClosed,
  });

  const updateSelectionHint = (editor?: vscode.TextEditor): void => {
    const ed = editor || vscode.window.activeTextEditor;
    if (!ed) {
      return;
    }
    const sel = ed.selection;
    if (!sel || sel.isEmpty) {
      ed.setDecorations(selectionHintDecoration, []);
      return;
    }
    const anchorLine = Math.min(sel.start.line, ed.document.lineCount - 1);
    const lineEndPos = ed.document.lineAt(anchorLine).range.end;
    ed.setDecorations(selectionHintDecoration, [
      {
        range: new vscode.Range(lineEndPos, lineEndPos),
      },
    ]);
  };

  const doAddSelectionToChat = async (): Promise<void> => {
    const editor = vscode.window.activeTextEditor;
    if (!editor || editor.selection.isEmpty) {
      vscode.window.showInformationMessage(
        'Blok/pilih dulu potongan kode di editor, lalu tekan Ctrl+L atau klik Chat.'
      );
      return;
    }

    const sel = editor.selection;
    const doc = editor.document;
    const startLine = sel.start.line + 1;
    const endLine =
      sel.end.character === 0 && sel.end.line > sel.start.line
        ? sel.end.line
        : sel.end.line + 1;
    const selectedContent = doc.getText(sel).slice(0, 8000);
    const wsRoot =
      vscode.workspace.getWorkspaceFolder(doc.uri)?.uri.fsPath ||
      vscode.workspace.workspaceFolders?.[0]?.uri.fsPath ||
      '';
    const fsPath = doc.uri.fsPath;
    const fileName = path.basename(fsPath);
    const relativePath = (
      wsRoot && fsPath.startsWith(wsRoot) ? path.relative(wsRoot, fsPath) : fileName
    ).replace(/\\/g, '/');

    await vscode.commands.executeCommand('universalAssistant.chatView.focus');
    sidebarProvider.attachSelectedSnippet({
      id: `${fsPath}:${startLine}-${endLine}`,
      fileName,
      relativePath,
      filePath: fsPath,
      languageId: doc.languageId,
      startLine,
      endLine,
      content: selectedContent,
    });
  };

  context.subscriptions.push(
    selectionHintDecoration,
    vscode.window.onDidChangeTextEditorSelection((ev) => updateSelectionHint(ev.textEditor)),
    vscode.window.onDidChangeActiveTextEditor((ed) => updateSelectionHint(ed)),
    vscode.commands.registerCommand('universalAssistant.addSelectionToChat', async () => {
      await doAddSelectionToChat();
    }),
    // Hover button klik langsung `[Chat (Ctrl+L)]` tepat di atas kode yang diblok!
    vscode.languages.registerHoverProvider('*', {
      provideHover(document, position) {
        const editor = vscode.window.activeTextEditor;
        if (!editor || editor.document.uri.toString() !== document.uri.toString()) {
          return undefined;
        }
        const sel = editor.selection;
        if (sel.isEmpty || !sel.contains(position)) {
          return undefined;
        }
        const sLine = sel.start.line + 1;
        const eLine =
          sel.end.character === 0 && sel.end.line > sel.start.line ? sel.end.line : sel.end.line + 1;
        const refTag = `${path.basename(document.uri.fsPath)}#L${sLine}${eLine > sLine ? `-${eLine}` : ''}`;
        const md = new vscode.MarkdownString(
          `[$(comment-discussion) **Chat** \`Ctrl+L\`](command:universalAssistant.addSelectionToChat)  ·  \`${refTag}\` *(Universal Assistant)*`
        );
        md.isTrusted = true;
        md.supportThemeIcons = true;
        return new vscode.Hover(md, sel);
      },
    }),
    // Lampu Quick Fix pada baris terpilih agar juga mudah diklik 1x
    vscode.languages.registerCodeActionsProvider(
      '*',
      {
        provideCodeActions(_document, range) {
          if (range.isEmpty) {
            return undefined;
          }
          const action = new vscode.CodeAction(
            'Universal Assistant: Chat dengan Kode Terpilih (Ctrl+L)',
            vscode.CodeActionKind.QuickFix
          );
          action.command = {
            command: 'universalAssistant.addSelectionToChat',
            title: 'Chat with Selected Code (Ctrl+L)',
          };
          return [action];
        },
      },
      { providedCodeActionKinds: [vscode.CodeActionKind.QuickFix] }
    )
  );

  // Cek status backend saat aktivasi (dan auto-start jika diaktifkan di setting)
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
      void doPullRemoteKnowledge(true);
    }
  })();
}

export function deactivate(): void {
  // Cleanup ditangani oleh context.subscriptions (backendManager.dispose())
}

