/**
 * Manajer Proposal Perubahan File & Live Editor Staging gaya Antigravity IDE.
 *
 * Alur kerja:
 * - File eksisting (`modify`): perubahan LANGSUNG diterapkan ke buffer editor VS Code
 *   dengan highlight hijau pada baris tambahan/perubahan (kode panjang tidak menumpuk di chat!).
 *   - Klik `Accept` -> simpan permanen ke disk & hapus highlight.
 *   - Klik `Reject` -> otomatis kembalikan (revert) file ke `originalContent` semula.
 *   - Klik `Diff`   -> buka Side-by-Side Diff Editor asli VS Code (`vscode.diff`).
 * - File baru (`create`): preview langsung dibuka di editor utama VS Code; file baru
 *   ditulis ke disk saat klik `Accept File`, atau dibatalkan bersih saat klik `Reject`.
 */

import * as crypto from 'crypto';
import * as fs from 'fs';
import * as path from 'path';
import * as vscode from 'vscode';
import { mergeCodeInPlace } from './inPlacePatcher';

export type ChangeMode = 'create' | 'modify';
export type ChangeStatus = 'pending' | 'accepted' | 'rejected';

export interface DiffLine {
  type: 'context' | 'add' | 'del';
  oldLine?: number;
  newLine?: number;
  text: string;
}

export interface FileProposal {
  id: string;
  targetPath: string;
  displayPath: string;
  fileName: string;
  language: string;
  mode: ChangeMode;
  status: ChangeStatus;
  stagedInEditor: boolean;
  originalContent: string;
  proposedContent: string;
  addedCount: number;
  removedCount: number;
  addedLineNumbers: number[]; // Nomor baris 1-based yang baru/diubah untuk highlight editor
  summaryNote: string;
}

export interface SerializedProposal {
  id: string;
  targetPath: string;
  displayPath: string;
  fileName: string;
  language: string;
  mode: ChangeMode;
  status: ChangeStatus;
  stagedInEditor: boolean;
  addedCount: number;
  removedCount: number;
  summaryNote: string;
}

const LANGUAGE_EXT_MAP: Record<string, string> = {
  dart: '.dart',
  kotlin: '.kt',
  python: '.py',
  javascript: '.js',
  typescript: '.ts',
  go: '.go',
  rust: '.rs',
  java: '.java',
  cpp: '.cpp',
  php: '.php',
  swift: '.swift',
  elixir: '.ex',
  html: '.html',
  css: '.css',
  json: '.json',
};

/**
 * Menghitung diff baris-per-baris berbasis LCS (Longest Common Subsequence).
 * Mengembalikan jumlah baris ditambah/dihapus + daftar nomor baris 1-based yang berubah
 * untuk diberi dekorasi hijau langsung di editor VS Code.
 */
export function computeLineDiff(
  originalText: string,
  proposedText: string
): { addedCount: number; removedCount: number; addedLineNumbers: number[] } {
  const oldLines = originalText === '' ? [] : originalText.replace(/\r\n/g, '\n').split('\n');
  const newLines = proposedText === '' ? [] : proposedText.replace(/\r\n/g, '\n').split('\n');

  if (oldLines.length === 0) {
    return {
      addedCount: newLines.length,
      removedCount: 0,
      addedLineNumbers: newLines.map((_, idx) => idx + 1),
    };
  }

  let prefix = 0;
  while (
    prefix < oldLines.length &&
    prefix < newLines.length &&
    oldLines[prefix] === newLines[prefix]
  ) {
    prefix++;
  }

  let oldEnd = oldLines.length - 1;
  let newEnd = newLines.length - 1;
  while (oldEnd >= prefix && newEnd >= prefix && oldLines[oldEnd] === newLines[newEnd]) {
    oldEnd--;
    newEnd--;
  }

  const midOld = oldLines.slice(prefix, oldEnd + 1);
  const midNew = newLines.slice(prefix, newEnd + 1);

  let addedCount = 0;
  let removedCount = 0;
  const addedLineNumbers: number[] = [];

  if (midOld.length * midNew.length <= 160_000) {
    const m = midOld.length;
    const n = midNew.length;
    const dp: Int32Array[] = Array.from({ length: m + 1 }, () => new Int32Array(n + 1));

    for (let i = m - 1; i >= 0; i--) {
      for (let j = n - 1; j >= 0; j--) {
        if (midOld[i] === midNew[j]) {
          dp[i][j] = dp[i + 1][j + 1] + 1;
        } else {
          dp[i][j] = dp[i + 1][j] >= dp[i][j + 1] ? dp[i + 1][j] : dp[i][j + 1];
        }
      }
    }

    let i = 0;
    let j = 0;
    while (i < m && j < n) {
      if (midOld[i] === midNew[j]) {
        i++;
        j++;
      } else if (dp[i + 1][j] >= dp[i][j + 1]) {
        removedCount++;
        i++;
      } else {
        addedCount++;
        addedLineNumbers.push(prefix + j + 1);
        j++;
      }
    }
    while (i < m) {
      removedCount++;
      i++;
    }
    while (j < n) {
      addedCount++;
      addedLineNumbers.push(prefix + j + 1);
      j++;
    }
  } else {
    removedCount = midOld.length;
    addedCount = midNew.length;
    for (let j = 0; j < midNew.length; j++) {
      addedLineNumbers.push(prefix + j + 1);
    }
  }

  return { addedCount, removedCount, addedLineNumbers };
}

export class ChangeManager implements vscode.TextDocumentContentProvider {
  public static readonly scheme = 'ula-diff';

  private readonly proposals = new Map<string, FileProposal>();
  private readonly virtualContents = new Map<string, string>();
  private readonly onDidChangeDocEmitter = new vscode.EventEmitter<vscode.Uri>();
  public readonly onDidChange = this.onDidChangeDocEmitter.event;

  private readonly onDidUpdateEmitter = new vscode.EventEmitter<SerializedProposal[]>();
  public readonly onDidUpdate = this.onDidUpdateEmitter.event;

  private readonly addedLineDecoration: vscode.TextEditorDecorationType;
  private readonly editorListeners: vscode.Disposable[] = [];

  constructor() {
    this.addedLineDecoration = vscode.window.createTextEditorDecorationType({
      isWholeLine: true,
      backgroundColor: 'rgba(46, 160, 67, 0.18)',
      overviewRulerColor: '#3fb950',
      overviewRulerLane: vscode.OverviewRulerLane.Right,
      borderWidth: '0 0 0 3px',
      borderStyle: 'solid',
      borderColor: '#3fb950',
    });

    this.editorListeners.push(
      vscode.window.onDidChangeActiveTextEditor(() => this.refreshAllEditorDecorations()),
      vscode.window.onDidChangeVisibleTextEditors(() => this.refreshAllEditorDecorations())
    );
  }

  public provideTextDocumentContent(uri: vscode.Uri): string {
    return this.virtualContents.get(uri.toString()) ?? '';
  }

  public getPendingSerialized(): SerializedProposal[] {
    return Array.from(this.proposals.values())
      .filter((p) => p.status === 'pending')
      .map((p) => this.serialize(p));
  }

  public getProposal(id: string): FileProposal | undefined {
    return this.proposals.get(id);
  }

  public serialize(p: FileProposal): SerializedProposal {
    return {
      id: p.id,
      targetPath: p.targetPath,
      displayPath: p.displayPath,
      fileName: p.fileName,
      language: p.language,
      mode: p.mode,
      status: p.status,
      stagedInEditor: p.stagedInEditor,
      addedCount: p.addedCount,
      removedCount: p.removedCount,
      summaryNote: p.summaryNote,
    };
  }

  /**
   * Membuat proposal dan LANGSUNG menerapkannya di editor utama VS Code:
   * - Untuk `modify`: langsung edit buffer file asli + highlight hijau pada baris baru
   *   (bisa langsung dibatalkan/revert penuh jika klik Reject).
   * - Untuk `create`: langsung buka preview di editor utama VS Code (file baru ditulis
   *   ke disk hanya setelah klik Accept File).
   */
  public async createProposalFromCode(params: {
    code: string;
    language: string;
    suggestedFileName?: string;
    explicitTargetFile?: string | null;
    actionHint?: 'create' | 'modify' | 'auto';
    replaceFull?: boolean;
    forceMode?: 'create' | 'modify_active';
    selectedRange?: { filePath?: string; startLine: number; endLine: number };
  }): Promise<FileProposal | null> {
    const cleanCode = (params.code || '').trimEnd();
    if (!cleanCode) {
      return null;
    }

    const editor = vscode.window.activeTextEditor;
    const wsFolder =
      (editor
        ? vscode.workspace.getWorkspaceFolder(editor.document.uri)
        : vscode.workspace.workspaceFolders?.[0]) ?? vscode.workspace.workspaceFolders?.[0];
    const baseDir = wsFolder?.uri.fsPath || (editor ? path.dirname(editor.document.uri.fsPath) : '');

    const ext = LANGUAGE_EXT_MAP[(params.language || '').toLowerCase()] || '.txt';
    const fallbackName = params.suggestedFileName || `snippet_${params.language || 'code'}${ext}`;

    let targetPath = '';
    let originalContent = '';
    let proposedContent = cleanCode + '\n';
    let mode: ChangeMode = 'create';
    let summaryNote = 'Preview file baru dibuka di editor';

    const activeMatchesLang = Boolean(
      editor &&
        !editor.document.isUntitled &&
        (editor.document.languageId.toLowerCase() === params.language.toLowerCase() ||
          path.extname(editor.document.fileName).toLowerCase() === ext.toLowerCase())
    );

    const applySmartModify = (targetFsPath: string, origText: string): string | null => {
      const selMatchesTarget = Boolean(
        params.selectedRange &&
          (!params.selectedRange.filePath ||
            path.resolve(params.selectedRange.filePath) === path.resolve(targetFsPath))
      );
      if (
        editor &&
        !editor.document.isUntitled &&
        path.resolve(editor.document.uri.fsPath) === path.resolve(targetFsPath) &&
        !editor.selection.isEmpty
      ) {
        const endLine =
          editor.selection.end.character === 0 && editor.selection.end.line > editor.selection.start.line
            ? editor.selection.end.line
            : editor.selection.end.line + 1;
        const res = mergeCodeInPlace(origText, cleanCode, {
          language: params.language,
          replaceFull: Boolean(params.replaceFull),
          startLine: editor.selection.start.line + 1,
          endLine,
        });
        return res.changed ? res.content : null;
      }
      const res = mergeCodeInPlace(origText, cleanCode, {
        language: params.language,
        replaceFull: Boolean(params.replaceFull),
        startLine: selMatchesTarget ? params.selectedRange?.startLine : undefined,
        endLine: selMatchesTarget ? params.selectedRange?.endLine : undefined,
      });
      return res.changed ? res.content : null;
    };

    if (params.forceMode === 'modify_active' && editor && !editor.document.isUntitled) {
      targetPath = editor.document.uri.fsPath;
      originalContent = this.getTrueOriginalContent(targetPath);
      mode = 'modify';
      const merged = applySmartModify(targetPath, originalContent);
      if (merged === null) {
        return null;
      }
      proposedContent = merged;
      summaryNote = 'Perubahan diterapkan langsung di tempat (klik Accept untuk simpan atau Reject untuk batal)';
    } else if (params.explicitTargetFile && (baseDir || path.isAbsolute(params.explicitTargetFile))) {
      targetPath = path.isAbsolute(params.explicitTargetFile)
        ? params.explicitTargetFile
        : path.resolve(baseDir, params.explicitTargetFile);

      if (fs.existsSync(targetPath)) {
        originalContent = this.getTrueOriginalContent(targetPath);
        mode = 'modify';
        const merged = applySmartModify(targetPath, originalContent);
        if (merged === null) {
          return null;
        }
        proposedContent = merged;
        summaryNote = 'Perubahan diterapkan langsung di tempat (klik Accept untuk simpan atau Reject untuk batal)';
      } else {
        mode = 'create';
        originalContent = '';
        proposedContent = cleanCode + '\n';
        summaryNote = 'Preview file baru dibuka di editor (klik Accept File untuk membuat file)';
      }
    } else if (
      params.forceMode !== 'create' &&
      params.actionHint !== 'create' &&
      activeMatchesLang &&
      editor
    ) {
      targetPath = editor.document.uri.fsPath;
      originalContent = this.getTrueOriginalContent(targetPath);
      mode = 'modify';
      const merged = applySmartModify(targetPath, originalContent);
      if (merged === null) {
        return null;
      }
      proposedContent = merged;
      summaryNote = 'Perubahan diterapkan langsung di tempat (klik Accept untuk simpan atau Reject untuk batal)';
    } else {
      const rootDir = baseDir || process.cwd();
      targetPath = path.resolve(rootDir, fallbackName);
      // Jika intent eksplisit membuat file baru tanpa nama target tertentu, jangan menimpa/menyisipkan ke file lama!
      if ((params.actionHint === 'create' || params.forceMode === 'create') && fs.existsSync(targetPath)) {
        const parsedPath = path.parse(targetPath);
        for (let idx = 2; idx < 100; idx++) {
          const cand = path.join(parsedPath.dir, `${parsedPath.name}_${idx}${parsedPath.ext}`);
          if (!fs.existsSync(cand)) {
            targetPath = cand;
            break;
          }
        }
      }
      if (fs.existsSync(targetPath)) {
        originalContent = this.getTrueOriginalContent(targetPath);
        mode = 'modify';
        const merged = applySmartModify(targetPath, originalContent);
        if (merged === null) {
          return null;
        }
        proposedContent = merged;
        summaryNote = 'Perubahan diterapkan langsung di tempat (klik Accept untuk simpan atau Reject untuk batal)';
      } else {
        mode = 'create';
        originalContent = '';
        proposedContent = cleanCode + '\n';
        summaryNote = 'Preview file baru dibuka di editor (klik Accept File untuk membuat file)';
      }
    }

    // Jika sebelumnya sudah ada proposal pending untuk file yang sama, tandai digantikan
    for (const prev of this.proposals.values()) {
      if (prev.status === 'pending' && prev.targetPath === targetPath) {
        prev.status = 'rejected';
        prev.stagedInEditor = false;
      }
    }

    const displayPath = baseDir
      ? path.relative(baseDir, targetPath) || path.basename(targetPath)
      : targetPath;
    const diff = computeLineDiff(originalContent, proposedContent);
    const id = `chg_${Date.now()}_${crypto.randomBytes(3).toString('hex')}`;

    const proposal: FileProposal = {
      id,
      targetPath,
      displayPath: displayPath.replace(/\\/g, '/'),
      fileName: path.basename(targetPath),
      language: params.language || 'plaintext',
      mode,
      status: 'pending',
      stagedInEditor: false,
      originalContent,
      proposedContent,
      addedCount: diff.addedCount,
      removedCount: diff.removedCount,
      addedLineNumbers: diff.addedLineNumbers,
      summaryNote,
    };

    this.proposals.set(id, proposal);
    this.syncVirtualDocs(proposal);

    // LANGSUNG tampilkan perubahan di editor utama VS Code (bukan menumpuk di chat!)
    if (mode === 'modify') {
      await this.stageInRealEditor(proposal);
    } else {
      await this.openNewFilePreview(proposal);
    }

    this.emitUpdate();
    return proposal;
  }

  /**
   * Jika file sedang punya pending staged edit, ambil `originalContent` sejati
   * sebelum staging agar Reject tetap kembali ke kondisi asli sebelum diedit bot.
   */
  private getTrueOriginalContent(fsPath: string): string {
    for (const p of this.proposals.values()) {
      if (p.status === 'pending' && p.targetPath === fsPath && p.stagedInEditor) {
        return p.originalContent;
      }
    }
    return this.readFileOrOpenDoc(fsPath);
  }

  private readFileOrOpenDoc(fsPath: string): string {
    const openDoc = vscode.workspace.textDocuments.find((d) => d.uri.fsPath === fsPath);
    if (openDoc) {
      return openDoc.getText();
    }
    try {
      return fs.readFileSync(fsPath, 'utf-8');
    } catch {
      return '';
    }
  }

  /**
   * Menulis perubahan langsung ke buffer editor file eksisting + memberi highlight hijau
   * pada baris baru (tanpa langsung save ke disk sebelum user klik Accept!).
   */
  private async stageInRealEditor(proposal: FileProposal): Promise<void> {
    const targetUri = vscode.Uri.file(proposal.targetPath);
    const doc = await vscode.workspace.openTextDocument(targetUri);
    const edit = new vscode.WorkspaceEdit();
    const lastLine = Math.max(0, doc.lineCount - 1);
    const lastChar = doc.lineCount > 0 ? doc.lineAt(lastLine).text.length : 0;
    edit.replace(targetUri, new vscode.Range(0, 0, lastLine, lastChar), proposal.proposedContent);
    const ok = await vscode.workspace.applyEdit(edit);
    if (ok) {
      proposal.stagedInEditor = true;
      const shownEditor = await vscode.window.showTextDocument(doc, {
        preview: false,
        preserveFocus: true,
      });
      this.applyDecorationsToEditor(shownEditor, proposal);
      if (proposal.addedLineNumbers.length > 0) {
        const firstAdded = Math.max(0, proposal.addedLineNumbers[0] - 1);
        shownEditor.revealRange(
          new vscode.Range(firstAdded, 0, firstAdded, 0),
          vscode.TextEditorRevealType.InCenterIfOutsideViewport
        );
      }
    }
  }

  /**
   * Membuka preview file baru langsung di editor utama VS Code (menggunakan virtual doc)
   * sehingga isi file sepanjang apa pun tetap terbaca lega di editor, bukan di chat!
   */
  private async openNewFilePreview(proposal: FileProposal): Promise<void> {
    const { rightUri } = this.getVirtualUris(proposal);
    const doc = await vscode.workspace.openTextDocument(rightUri);
    const shownEditor = await vscode.window.showTextDocument(doc, {
      preview: true,
      preserveFocus: true,
    });
    this.applyDecorationsToEditor(shownEditor, proposal);
  }

  private applyDecorationsToEditor(editor: vscode.TextEditor, proposal: FileProposal): void {
    const ranges: vscode.Range[] = [];
    const maxLine = editor.document.lineCount;
    for (const lineNo of proposal.addedLineNumbers) {
      const zeroIdx = lineNo - 1;
      if (zeroIdx >= 0 && zeroIdx < maxLine) {
        ranges.push(new vscode.Range(zeroIdx, 0, zeroIdx, 0));
      }
    }
    editor.setDecorations(this.addedLineDecoration, ranges);
  }

  private refreshAllEditorDecorations(): void {
    for (const editor of vscode.window.visibleTextEditors) {
      const uriStr = editor.document.uri.toString();
      const fsPath = editor.document.uri.fsPath;

      let matched: FileProposal | undefined;
      for (const p of this.proposals.values()) {
        if (p.status !== 'pending') {
          continue;
        }
        if (p.mode === 'modify' && p.stagedInEditor && p.targetPath === fsPath) {
          matched = p;
          break;
        }
        if (p.mode === 'create' && this.getVirtualUris(p).rightUri.toString() === uriStr) {
          matched = p;
          break;
        }
      }

      if (matched) {
        this.applyDecorationsToEditor(editor, matched);
      } else {
        editor.setDecorations(this.addedLineDecoration, []);
      }
    }
  }

  private getVirtualUris(proposal: FileProposal): { leftUri: vscode.Uri; rightUri: vscode.Uri } {
    const safeName = encodeURIComponent(proposal.fileName);
    const leftUri = vscode.Uri.parse(`${ChangeManager.scheme}://original/${proposal.id}/${safeName}`);
    const rightUri = vscode.Uri.parse(`${ChangeManager.scheme}://proposed/${proposal.id}/${safeName}`);
    return { leftUri, rightUri };
  }

  private syncVirtualDocs(proposal: FileProposal): void {
    const { leftUri, rightUri } = this.getVirtualUris(proposal);
    this.virtualContents.set(leftUri.toString(), proposal.originalContent);
    this.virtualContents.set(rightUri.toString(), proposal.proposedContent);
    this.onDidChangeDocEmitter.fire(leftUri);
    this.onDidChangeDocEmitter.fire(rightUri);
  }

  /**
   * Membuka VS Code Native Side-by-Side Diff Editor (merah/hijau) untuk perbandingan penuh.
   */
  public async openDiff(id: string): Promise<void> {
    const proposal = this.proposals.get(id);
    if (!proposal) {
      vscode.window.showWarningMessage('Proposal perubahan tidak ditemukan.');
      return;
    }

    this.syncVirtualDocs(proposal);
    const { leftUri, rightUri } = this.getVirtualUris(proposal);
    const title =
      proposal.mode === 'create'
        ? `[NEW FILE] ${proposal.displayPath} (Preview)`
        : `[DIFF] ${proposal.displayPath} (Sebelum vs Sesudah)`;

    await vscode.commands.executeCommand('vscode.diff', leftUri, rightUri, title, {
      preview: true,
    });
  }

  /**
   * Mengizinkan user mengubah path tujuan file sebelum klik Accept.
   */
  public async changeTargetPath(id: string): Promise<FileProposal | null> {
    const proposal = this.proposals.get(id);
    if (!proposal || proposal.status !== 'pending') {
      return null;
    }

    const wsRoot =
      vscode.workspace.workspaceFolders?.[0]?.uri.fsPath || path.dirname(proposal.targetPath);
    const input = await vscode.window.showInputBox({
      prompt: 'Masukkan path file tujuan (relatif terhadap workspace atau path absolut)',
      value: proposal.displayPath,
      ignoreFocusOut: true,
    });
    if (!input || !input.trim()) {
      return null;
    }

    // Jika file sebelumnya sudah di-stage di editor, kembalikan dulu ke isi aslinya
    if (proposal.mode === 'modify' && proposal.stagedInEditor) {
      await this.revertStagedEditor(proposal);
    }

    const resolved = path.isAbsolute(input.trim())
      ? input.trim()
      : path.resolve(wsRoot, input.trim());

    const exists = fs.existsSync(resolved);
    const originalContent = exists ? this.getTrueOriginalContent(resolved) : '';
    const rawNewBlock =
      proposal.mode === 'create'
        ? proposal.proposedContent.trimEnd()
        : proposal.proposedContent.replace(proposal.originalContent.trimEnd(), '').trim() ||
          proposal.proposedContent.trimEnd();

    const mode: ChangeMode = exists ? 'modify' : 'create';
    const proposedContent =
      exists && originalContent.trim() !== ''
        ? originalContent.trimEnd() + '\n\n' + rawNewBlock + '\n'
        : rawNewBlock + '\n';

    const diff = computeLineDiff(originalContent, proposedContent);
    proposal.targetPath = resolved;
    proposal.displayPath = (path.relative(wsRoot, resolved) || path.basename(resolved)).replace(/\\/g, '/');
    proposal.fileName = path.basename(resolved);
    proposal.mode = mode;
    proposal.stagedInEditor = false;
    proposal.originalContent = originalContent;
    proposal.proposedContent = proposedContent;
    proposal.addedCount = diff.addedCount;
    proposal.removedCount = diff.removedCount;
    proposal.addedLineNumbers = diff.addedLineNumbers;
    proposal.summaryNote = exists
      ? 'Perubahan diterapkan langsung di editor (klik Accept untuk simpan atau Reject untuk batal)'
      : 'Preview file baru dibuka di editor (klik Accept File untuk membuat file)';

    this.syncVirtualDocs(proposal);
    if (mode === 'modify') {
      await this.stageInRealEditor(proposal);
    } else {
      await this.openNewFilePreview(proposal);
    }

    this.emitUpdate();
    return proposal;
  }

  private async revertStagedEditor(proposal: FileProposal): Promise<void> {
    if (!fs.existsSync(proposal.targetPath)) {
      return;
    }
    const targetUri = vscode.Uri.file(proposal.targetPath);
    const doc = await vscode.workspace.openTextDocument(targetUri);
    const edit = new vscode.WorkspaceEdit();
    const lastLine = Math.max(0, doc.lineCount - 1);
    const lastChar = doc.lineCount > 0 ? doc.lineAt(lastLine).text.length : 0;
    edit.replace(targetUri, new vscode.Range(0, 0, lastLine, lastChar), proposal.originalContent);
    await vscode.workspace.applyEdit(edit);
    await doc.save();
    proposal.stagedInEditor = false;
  }

  /**
   * Accept: menyimpan perubahan permanen ke disk (atau membuat file baru) & menghapus highlight hijau.
   */
  public async acceptChange(id: string): Promise<FileProposal | null> {
    const proposal = this.proposals.get(id);
    if (!proposal || proposal.status !== 'pending') {
      return null;
    }

    const targetUri = vscode.Uri.file(proposal.targetPath);
    fs.mkdirSync(path.dirname(proposal.targetPath), { recursive: true });

    if (proposal.mode === 'create' || !proposal.stagedInEditor) {
      const edit = new vscode.WorkspaceEdit();
      if (!fs.existsSync(proposal.targetPath)) {
        edit.createFile(targetUri, { ignoreIfExists: true });
        edit.insert(targetUri, new vscode.Position(0, 0), proposal.proposedContent);
      } else {
        const doc = await vscode.workspace.openTextDocument(targetUri);
        const lastLine = Math.max(0, doc.lineCount - 1);
        const lastChar = doc.lineCount > 0 ? doc.lineAt(lastLine).text.length : 0;
        edit.replace(targetUri, new vscode.Range(0, 0, lastLine, lastChar), proposal.proposedContent);
      }
      const applied = await vscode.workspace.applyEdit(edit);
      if (!applied) {
        vscode.window.showErrorMessage(`Gagal menerapkan perubahan ke ${proposal.displayPath}.`);
        return null;
      }
    }

    const doc = await vscode.workspace.openTextDocument(targetUri);
    await doc.save();
    await vscode.window.showTextDocument(doc, { preview: false });

    proposal.status = 'accepted';
    proposal.stagedInEditor = false;
    this.refreshAllEditorDecorations();
    this.emitUpdate();

    vscode.window.showInformationMessage(
      proposal.mode === 'create'
        ? `File baru dibuat: ${proposal.displayPath}`
        : `Perubahan disimpan ke: ${proposal.displayPath}`
    );
    return proposal;
  }

  /**
   * Reject: otomatis mengembalikan (revert) isi file di editor ke `originalContent` semula.
   */
  public async rejectChange(id: string): Promise<FileProposal | null> {
    const proposal = this.proposals.get(id);
    if (!proposal || proposal.status !== 'pending') {
      return null;
    }

    if (proposal.mode === 'modify' && proposal.stagedInEditor) {
      await this.revertStagedEditor(proposal);
    }

    proposal.status = 'rejected';
    proposal.stagedInEditor = false;
    this.refreshAllEditorDecorations();
    this.emitUpdate();
    return proposal;
  }

  public async acceptAll(): Promise<FileProposal[]> {
    const results: FileProposal[] = [];
    for (const p of Array.from(this.proposals.values())) {
      if (p.status === 'pending') {
        const res = await this.acceptChange(p.id);
        if (res) {
          results.push(res);
        }
      }
    }
    return results;
  }

  public async rejectAll(): Promise<FileProposal[]> {
    const results: FileProposal[] = [];
    for (const p of Array.from(this.proposals.values())) {
      if (p.status === 'pending') {
        const res = await this.rejectChange(p.id);
        if (res) {
          results.push(res);
        }
      }
    }
    return results;
  }

  public async openFile(id: string): Promise<void> {
    const proposal = this.proposals.get(id);
    if (!proposal) {
      return;
    }
    if (proposal.status === 'pending' && proposal.mode === 'create') {
      await this.openNewFilePreview(proposal);
      return;
    }
    if (!fs.existsSync(proposal.targetPath)) {
      return;
    }
    const doc = await vscode.workspace.openTextDocument(vscode.Uri.file(proposal.targetPath));
    await vscode.window.showTextDocument(doc, { preview: false });
  }

  private emitUpdate(): void {
    this.onDidUpdateEmitter.fire(this.getPendingSerialized());
  }

  public dispose(): void {
    this.addedLineDecoration.dispose();
    for (const l of this.editorListeners) {
      l.dispose();
    }
    this.onDidChangeDocEmitter.dispose();
    this.onDidUpdateEmitter.dispose();
  }
}
