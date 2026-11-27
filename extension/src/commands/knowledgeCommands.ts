/**
 * Command sinkronisasi pengetahuan, Self-Learning (/learn), bahasa, SDK versions, What's New, & GitHub Pull.
 */

import * as vscode from 'vscode';
import { ExtensionRuntime } from './types';

export interface KnowledgeCommandHandlers {
  doSyncKnowledge: () => Promise<void>;
  doTeachSomething: (prefillQuestion?: string, prefillLang?: string) => Promise<void>;
  doSwitchLanguage: () => Promise<void>;
  doShowVersions: () => Promise<void>;
  doWhatsNew: () => Promise<void>;
  doPullRemoteKnowledge: (silent?: boolean) => Promise<void>;
}

export function createKnowledgeCommands(rt: ExtensionRuntime): KnowledgeCommandHandlers {
  const { apiClient, outputChannel, getEditorContext, handleApiError } = rt;

  const doSyncKnowledge = async (): Promise<void> => {
    const ctx = getEditorContext();
    const sidebarProvider = rt.getSidebarProvider();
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
      const defaultLang = prefillLang || rt.getLanguageOverride() || ctx.languageId || 'python';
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
      await rt.getSidebarProvider().postAssistantCard({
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

      rt.setLanguageOverride(picked.langId);
      rt.updateStatusBar();
      rt.getSidebarProvider().notifyContextChanged();
      vscode.window.showInformationMessage(
        picked.langId
          ? `Konteks bahasa diubah ke: ${picked.langId}`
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

      await rt.getSidebarProvider().postAssistantCard({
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
      const filterLang = rt.getLanguageOverride() || undefined;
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

      await rt.getSidebarProvider().postAssistantCard({
        title: `What's New (${filterLang || ctx.languageId || 'Semua Bahasa'})`,
        answer: body,
      });
    } catch (err) {
      await handleApiError(err);
    }
  };

  const doPullRemoteKnowledge = async (silent = false): Promise<void> => {
    try {
      const sidebarProvider = rt.getSidebarProvider();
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

  return {
    doSyncKnowledge,
    doTeachSomething,
    doSwitchLanguage,
    doShowVersions,
    doWhatsNew,
    doPullRemoteKnowledge,
  };
}

