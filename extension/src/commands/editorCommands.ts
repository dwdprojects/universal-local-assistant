/**
 * Registrasi command editor/workspace VS Code: openPanel, askQuestion, generateSnippet,
 * runCurrentFile, createProject, start/stop server, & Ctrl+L selection chat + Hover/QuickFix.
 */

import * as path from 'path';
import * as vscode from 'vscode';
import { ExtensionRuntime } from './types';

export function registerEditorAndWorkspaceCommands(rt: ExtensionRuntime): void {
  const { context, outputChannel, apiClient, backendManager, changeManager, getEditorContext, handleApiError } = rt;

  context.subscriptions.push(
    vscode.commands.registerCommand('universalAssistant.openPanel', async () => {
      await vscode.commands.executeCommand('universalAssistant.chatView.focus');
    }),

    vscode.commands.registerCommand('universalAssistant.askQuestion', async () => {
      const question = await vscode.window.showInputBox({
        prompt: 'Ajukan pertanyaan coding ke Universal Local Assistant',
        placeHolder: 'Contoh: buat fungsi baca file json',
      });
      if (question && question.trim()) {
        await rt.getSidebarProvider().askFromCommand(question.trim());
      }
    }),

    vscode.commands.registerCommand('universalAssistant.generateSnippet', async () => {
      try {
        const templates = await apiClient.getTemplates(rt.getLanguageOverride() || undefined);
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
            return;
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

        await rt.getSidebarProvider().postAssistantCard({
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
    }),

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
          language: rt.getLanguageOverride() || ctx.languageId,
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
    }),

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
    }),

    vscode.commands.registerCommand('universalAssistant.startServer', async () => {
      await backendManager.startServer();
      await rt.getSidebarProvider().syncLiveStatus();
    }),

    vscode.commands.registerCommand('universalAssistant.stopServer', () => {
      backendManager.stopServer();
      rt.updateStatusBar('stopped');
    })
  );

  // Pilih Kode -> Chat (Ctrl+L) -> Chip `file#Lstart-end` di Composer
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
      { range: new vscode.Range(lineEndPos, lineEndPos) },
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
    rt.getSidebarProvider().attachSelectedSnippet({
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
}

