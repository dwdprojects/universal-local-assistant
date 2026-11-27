/**
 * Command pemilihan model Ollama sesuai spek hardware, Engine Flag, Local/LAN Server, Online Docs, & System Specs.
 */

import * as vscode from 'vscode';
import { EngineMode } from '../apiClient';
import { ExtensionRuntime } from './types';

export interface ModelEngineCommandHandlers {
  doSelectOllamaModel: () => Promise<void>;
  checkHardwareModelUpgrade: () => Promise<void>;
  doConfigureLocalServer: () => Promise<void>;
  doSwitchEngineMode: () => Promise<void>;
  doToggleOnlineDocs: () => Promise<void>;
  doShowSystemSpecs: () => Promise<void>;
}

const pullOllamaModelInTerminal = (modelId: string): void => {
  const term = vscode.window.createTerminal({ name: `Ollama Pull (${modelId})` });
  term.show(true);
  term.sendText(`ollama pull ${modelId}`);
};

export function createModelEngineCommands(rt: ExtensionRuntime): ModelEngineCommandHandlers {
  const { context, apiClient, getFlagConfig, handleApiError } = rt;

  const doSelectOllamaModel = async (): Promise<void> => {
    try {
      const cfg = getFlagConfig();
      const specs = await apiClient.getSystemSpecs(cfg.ollamaUrl);
      const allCatalog = specs.recommendation.model_catalog || [];
      const supportedModels =
        specs.recommendation.supported_models ||
        allCatalog.filter((m) => m.supported !== false && m.compatibility !== 'heavy');
      const lockedModels =
        specs.recommendation.locked_models ||
        allCatalog.filter((m) => m.supported === false || m.compatibility === 'heavy');
      const installedSet = new Set(specs.ollama.models.map((m) => m.name.toLowerCase()));

      type ModelPickItem = vscode.QuickPickItem & {
        modelId?: string;
        installed?: boolean;
        pullCommand?: string;
        locked?: boolean;
        lockedReason?: string;
      };

      const items: ModelPickItem[] = [];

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
      rt.getSidebarProvider().notifyContextChanged();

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
        vscode.window.showInformationMessage(`Model coding Ollama aktif diubah ke: ${picked.modelId}`);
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
        rt.getSidebarProvider().notifyContextChanged();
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
    rt.getSidebarProvider().notifyContextChanged();
    vscode.window.showInformationMessage(
      `Opsi 3 (Local/LAN Server) aktif: ${urlInput.trim() || 'Auto-detect server lokal'}`
    );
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
    rt.getSidebarProvider().notifyContextChanged();
    vscode.window.showInformationMessage(`Engine Flag diubah ke: ${picked.mode}`);
  };

  const doToggleOnlineDocs = async (): Promise<void> => {
    const cur = getFlagConfig();
    const next = !cur.onlineDocsEnabled;
    await vscode.workspace
      .getConfiguration('universalAssistant')
      .update('onlineDocsEnabled', next, vscode.ConfigurationTarget.Global);
    rt.getSidebarProvider().notifyContextChanged();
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
      const supportedList =
        specs.recommendation.supported_models ||
        (specs.recommendation.model_catalog || []).filter((m) => m.supported);
      const lockedList =
        specs.recommendation.locked_models ||
        (specs.recommendation.model_catalog || []).filter((m) => !m.supported);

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
        (supportedLines.length > 0
          ? `**Opsi Coding Agent yang Didukung Spek Laptop Ini:**\n${supportedLines.join('\n')}${lockedNote}`
          : '');

      await rt.getSidebarProvider().postAssistantCard({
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

  return {
    doSelectOllamaModel,
    checkHardwareModelUpgrade,
    doConfigureLocalServer,
    doSwitchEngineMode,
    doToggleOnlineDocs,
    doShowSystemSpecs,
  };
}

