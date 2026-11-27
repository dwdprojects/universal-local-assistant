/**
 * Command manajemen cache Brain lokal & OS Folder Navigator.
 */

import * as vscode from 'vscode';
import { ExtensionRuntime } from './types';

export interface BrainOsCommandHandlers {
  doManageBrainCache: () => Promise<void>;
  doBrowseOsFolder: () => Promise<void>;
}

const formatBytes = (bytes: number): string => {
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }
  if (bytes >= 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${bytes} B`;
};

export function createBrainOsCommands(rt: ExtensionRuntime): BrainOsCommandHandlers {
  const { apiClient, getCacheThresholdMb, getEditorContext, handleApiError } = rt;

  const doManageBrainCache = async (): Promise<void> => {
    try {
      const sidebarProvider = rt.getSidebarProvider();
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
            detail: `Lokasi: ${stats.brain_dir} | OCR lokal: ${stats.ocr_available ? 'Aktif (RapidOCR / Tesseract)' : 'Belum terinstall'}`,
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
            `- **OCR Screenshot Lokal**: ${stats.ocr_available ? 'Aktif' : 'Belum terinstall (`pip install -r backend/requirements-optional.txt`)'}\n\n` +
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
      const sidebarProvider = rt.getSidebarProvider();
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

  return { doManageBrainCache, doBrowseOsFolder };
}

