/**
 * Command Accuracy Engine & Self-Learning Loop: rating, koreksi, pending promotion, eval, metrics, & brain mode.
 */

import * as vscode from 'vscode';
import { ExtensionRuntime } from './types';

export interface AccuracyCommandHandlers {
  doRateAnswer: (
    interactionId?: number,
    action?: 'up' | 'down',
    query?: string,
    language?: string
  ) => Promise<void>;
  doCorrectAnswer: (
    interactionId?: number,
    prefillQuery?: string,
    prefillLang?: string,
    prefillCode?: string
  ) => Promise<void>;
  doConfirmPendingKnowledge: () => Promise<void>;
  doRunEvaluation: () => Promise<void>;
  doShowAccuracyMetrics: () => Promise<void>;
  doShowLearningReport: () => Promise<void>;
  doToggleBrainMode: () => Promise<void>;
}

export function createAccuracyCommands(rt: ExtensionRuntime): AccuracyCommandHandlers {
  const { apiClient, outputChannel, getEditorContext, getFlagConfig, handleApiError } = rt;

  const doRateAnswer = async (
    interactionId?: number,
    action?: 'up' | 'down',
    query?: string,
    language?: string
  ): Promise<void> => {
    try {
      const last = rt.getSidebarProvider().getLastInteraction();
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
      const sidebarProvider = rt.getSidebarProvider();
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
        value: prefillLang ?? last?.language ?? rt.getLanguageOverride() ?? ctx.languageId ?? 'python',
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
      await rt.getSidebarProvider().postAssistantCard({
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
          await rt.getSidebarProvider().postAssistantCard({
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

      await rt.getSidebarProvider().postAssistantCard({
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

      await rt.getSidebarProvider().postAssistantCard({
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
      const sidebarProvider = rt.getSidebarProvider();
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

  return {
    doRateAnswer,
    doCorrectAnswer,
    doConfirmPendingKnowledge,
    doRunEvaluation,
    doShowAccuracyMetrics,
    doShowLearningReport,
    doToggleBrainMode,
  };
}

