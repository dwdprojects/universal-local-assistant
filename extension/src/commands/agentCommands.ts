/**
 * Command Autonomous Browser Agent, Coding Agent, dan arsip rekaman browser.
 */

import * as vscode from 'vscode';
import { ExtensionRuntime } from './types';

export interface AgentCommandHandlers {
  doRunBrowserAgent: () => Promise<void>;
  doRunCodingAgent: () => Promise<void>;
  doViewBrowserRecordings: () => Promise<void>;
}

export function createAgentCommands(rt: ExtensionRuntime): AgentCommandHandlers {
  const { apiClient, handleApiError } = rt;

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
    await rt.getSidebarProvider().askFromCommand(promptText);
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
    await rt.getSidebarProvider().askFromCommand(prefixed);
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

  return { doRunBrowserAgent, doRunCodingAgent, doViewBrowserRecordings };
}

