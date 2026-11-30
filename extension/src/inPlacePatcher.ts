/**
 * Smart In-Place Code Patcher bergaya Antigravity IDE.
 *
 * Menggantikan perilaku lama `originalContent + '\n\n' + newCode` (yang selalu menambah
 * duplikat di bagian bawah file & menaruh `import` di bawah class) dengan penggabungan cerdas:
 * 1. Exact duplicate guard -> kembalikan `noop_duplicate` bila kode persis sudah ada di file.
 * 2. Selected snippet range (`startLine..endLine`) -> ganti tepat pada baris terpilih & angkat `import` ke atas.
 * 3. Full-file detection -> ganti penuh bila kode baru merupakan file lengkap atau overlap >= 45%.
 * 4. In-place symbol replacement -> cari fungsi/class/method dengan nama sama di file lama
 *    (brace-balanced untuk Dart/JS/TS/Java/Kotlin/Go/Rust/C/PHP/CSS, indent-based untuk Python)
 *    lalu GANTI DI TEMPAT (in-place) dan hoist `import` baru ke bagian atas file tanpa duplikasi!
 */

export interface MergeCodeOptions {
  language?: string;
  replaceFull?: boolean;
  startLine?: number; // 1-based inclusive
  endLine?: number; // 1-based inclusive
}

export interface MergeCodeResult {
  content: string;
  changed: boolean;
  strategy:
    | 'replace_full'
    | 'replace_selection'
    | 'replace_symbol'
    | 'append'
    | 'noop_duplicate';
}

const IMPORT_LINE_RE =
  /^\s*(?:import\s+['"][^'"]+['"]\s*;|import\s+[\w*{},\s]+from\s+['"][^'"]+['"]\s*;?|import\s+[\w.]+(?:\s+as\s+\w+)?\s*;?|from\s+[\w.]+\s+import\s+.+|package\s+[\w.]+\s*;?|#include\s+[<"][^>"]+[>"])\s*$/;

const SYMBOL_DECL_PATTERNS: RegExp[] = [
  // Dart / Java / Kotlin / C# / TS class / enum / mixin / interface
  /^\s*(?:export\s+)?(?:abstract\s+|sealed\s+|final\s+|data\s+|public\s+|private\s+|internal\s+)?(?:class|enum|mixin|interface|struct|trait)\s+([A-Za-z_][A-Za-z0-9_]*)\b/,
  // Python def / async def
  /^\s*(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(/,
  // JS / TS function
  /^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(/,
  // Go func (including receiver)
  /^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*\(/,
  // Rust fn
  /^\s*(?:pub\s+)?(?:async\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*[<(]/,
  // Kotlin fun
  /^\s*(?:suspend\s+|private\s+|public\s+|internal\s+|override\s+)*fun\s+(?:<[^>]+>\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*\(/,
  // Dart / Java / C-like typed function: `Future<Map<String, dynamic>> readJsonFile(` or `void main(`
  /^\s*(?:static\s+|override\s+|final\s+|async\s+|public\s+|private\s+|protected\s+)*(?:[A-Za-z_][A-Za-z0-9_<>, ?\[\]]+)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(/,
];

const RESERVED_NON_SYMBOLS = new Set([
  'if',
  'for',
  'while',
  'switch',
  'catch',
  'return',
  'throw',
  'else',
  'try',
  'new',
  'const',
  'final',
  'var',
  'let',
  'await',
  'yield',
  'super',
  'this',
]);

function normalizeWs(text: string): string {
  return text
    .replace(/\r\n/g, '\n')
    .split('\n')
    .map((l) => l.trim())
    .filter((l) => l.length > 0)
    .join('\n');
}

function splitLeadingImports(code: string): { imports: string[]; body: string } {
  const lines = code.replace(/\r\n/g, '\n').split('\n');
  const imports: string[] = [];
  let idx = 0;
  while (idx < lines.length) {
    const line = lines[idx];
    if (line.trim() === '') {
      idx++;
      continue;
    }
    if (IMPORT_LINE_RE.test(line)) {
      imports.push(line.trim());
      idx++;
      continue;
    }
    break;
  }
  const body = lines.slice(idx).join('\n').trim();
  return { imports, body };
}

function hoistImportsToTop(fileText: string, newImports: string[]): string {
  if (newImports.length === 0) {
    return fileText;
  }
  const lines = fileText.replace(/\r\n/g, '\n').split('\n');
  const existingSet = new Set(lines.map((l) => l.trim()));
  const missing = newImports.filter((imp) => !existingSet.has(imp.trim()));
  if (missing.length === 0) {
    return fileText;
  }

  // Temukan posisi akhir blok import yang sudah ada di bagian atas file
  let insertAt = 0;
  let lastImportIdx = -1;
  for (let i = 0; i < Math.min(lines.length, 60); i++) {
    const trimmed = lines[i].trim();
    if (trimmed === '' || trimmed.startsWith('//') || trimmed.startsWith('#!') || trimmed.startsWith('/*')) {
      continue;
    }
    if (IMPORT_LINE_RE.test(lines[i])) {
      lastImportIdx = i;
      continue;
    }
    break;
  }
  insertAt = lastImportIdx >= 0 ? lastImportIdx + 1 : 0;

  const updated = [...lines];
  if (insertAt === 0) {
    updated.splice(0, 0, ...missing, '');
  } else {
    updated.splice(insertAt, 0, ...missing);
  }
  return updated.join('\n');
}

function extractPrimarySymbolName(codeBody: string): string | null {
  const lines = codeBody.replace(/\r\n/g, '\n').split('\n');
  for (const line of lines.slice(0, 12)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('//') || trimmed.startsWith('#') || trimmed.startsWith('@') || trimmed.startsWith('/*')) {
      continue;
    }
    for (const pat of SYMBOL_DECL_PATTERNS) {
      const m = pat.exec(line);
      if (m && m[1] && !RESERVED_NON_SYMBOLS.has(m[1].toLowerCase())) {
        return m[1];
      }
    }
  }
  return null;
}

function findBraceBlockRange(lines: string[], startIdx: number): { start: number; end: number } | null {
  let depth = 0;
  let seenOpen = false;
  for (let i = startIdx; i < lines.length; i++) {
    const line = lines[i];
    // Abaikan komentar baris sederhana & literal string untuk keseimbangan kurung kurawal
    const cleaned = line
      .replace(/\/\/.*$/, '')
      .replace(/'(?:\\.|[^'\\])*'/g, "''")
      .replace(/"(?:\\.|[^"\\])*"/g, '""');
    for (const ch of cleaned) {
      if (ch === '{') {
        depth++;
        seenOpen = true;
      } else if (ch === '}') {
        depth--;
      }
    }
    if (seenOpen && depth <= 0) {
      return { start: startIdx, end: i };
    }
    // Arrow single-expression declaration (mis. `int add(int a, int b) => a + b;`)
    if (!seenOpen && i === startIdx && /=>.*;\s*$/.test(cleaned)) {
      return { start: startIdx, end: i };
    }
  }
  return null;
}

function findPythonBlockRange(lines: string[], startIdx: number): { start: number; end: number } {
  const baseIndent = lines[startIdx].match(/^\s*/)?.[0].length ?? 0;
  let endIdx = startIdx;
  for (let i = startIdx + 1; i < lines.length; i++) {
    const raw = lines[i];
    if (raw.trim() === '') {
      continue;
    }
    const indent = raw.match(/^\s*/)?.[0].length ?? 0;
    if (indent <= baseIndent) {
      break;
    }
    endIdx = i;
  }
  return { start: startIdx, end: endIdx };
}

function findExistingSymbolBlock(
  lines: string[],
  symbolName: string,
  language: string
): { start: number; end: number } | null {
  const esc = symbolName.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const declRe = new RegExp(
    `(?:\\b(?:class|enum|mixin|interface|struct|trait|def|function|func|fn|fun)\\s+${esc}\\b|\\b${esc}\\s*\\()`
  );
  const isPy = language.toLowerCase() === 'python';

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('//') || trimmed.startsWith('#') || trimmed.startsWith('*')) {
      continue;
    }
    if (!declRe.test(line)) {
      continue;
    }
    // Pastikan bukan sekadar pemanggilan fungsi di dalam baris berindentasi dalam (mis. `final x = readJsonFile();`)
    if (!isPy && /=/.test(line.split(symbolName)[0] || '') && !/^\s*(?:class|function|const|let|var)\b/.test(line)) {
      continue;
    }
    // Sertakan anotasi / dekorator tepat di atas deklarasi (mis. `@override`, `@Composable`, `@app.get(...)`)
    let blockStart = i;
    while (blockStart > 0 && /^\s*@/.test(lines[blockStart - 1])) {
      blockStart--;
    }
    const range = isPy ? findPythonBlockRange(lines, i) : findBraceBlockRange(lines, i);
    if (range) {
      return { start: blockStart, end: range.end };
    }
  }
  return null;
}

/**
 * Menggabungkan kode hasil AI ke file eksisting secara in-place tanpa menduplikasi blok
 * dan tanpa menaruh statement `import` di tengah/bawah file.
 */
export function mergeCodeInPlace(
  originalContent: string,
  newCode: string,
  options: MergeCodeOptions = {}
): MergeCodeResult {
  const cleanOrig = (originalContent || '').replace(/\r\n/g, '\n');
  const cleanNew = (newCode || '').replace(/\r\n/g, '\n').trim();
  const lang = (options.language || '').toLowerCase();

  if (!cleanNew) {
    return { content: cleanOrig, changed: false, strategy: 'noop_duplicate' };
  }
  if (options.replaceFull || cleanOrig.trim() === '') {
    const out = cleanNew + '\n';
    return { content: out, changed: out !== cleanOrig, strategy: 'replace_full' };
  }

  // 1. Cek duplikasi persis (mencegah +19 baris kembar seperti pada screenshot user!)
  const normOrig = normalizeWs(cleanOrig);
  const normNew = normalizeWs(cleanNew);
  if (normNew && normOrig.includes(normNew)) {
    return { content: cleanOrig, changed: false, strategy: 'noop_duplicate' };
  }

  const { imports: newImports, body: newBody } = splitLeadingImports(cleanNew);

  // Cek juga apakah body tanpa import sudah persis ada di file!
  if (newBody && normalizeWs(newBody).length >= 25 && normOrig.includes(normalizeWs(newBody))) {
    const withHoisted = hoistImportsToTop(cleanOrig, newImports);
    if (normalizeWs(withHoisted) === normOrig) {
      return { content: cleanOrig, changed: false, strategy: 'noop_duplicate' };
    }
    return { content: withHoisted, changed: true, strategy: 'replace_symbol' };
  }

  // 2. Penggantian tepat pada rentang baris terpilih (`selectedSnippets` dari Ctrl+L)
  if (
    typeof options.startLine === 'number' &&
    typeof options.endLine === 'number' &&
    options.startLine >= 1 &&
    options.endLine >= options.startLine
  ) {
    const origLines = cleanOrig.split('\n');
    const sIdx = Math.min(origLines.length - 1, options.startLine - 1);
    const eIdx = Math.min(origLines.length - 1, options.endLine - 1);
    const replacement = newBody || cleanNew;
    origLines.splice(sIdx, eIdx - sIdx + 1, ...replacement.split('\n'));
    const merged = hoistImportsToTop(origLines.join('\n'), newImports);
    const finalOut = merged.endsWith('\n') ? merged : merged + '\n';
    return { content: finalOut, changed: finalOut !== cleanOrig, strategy: 'replace_selection' };
  }

  // 3. Deteksi file utuh (HTML/package lengkap, atau struktur dari simbol paling atas dengan overlap tinggi)
  const looksFullDoc = /^(?:<!DOCTYPE\s+html|<html\b|package\s+\w+)/i.test(cleanNew);
  const origNonEmpty = cleanOrig
    .split('\n')
    .map((l) => l.trim())
    .filter((l) => l.length >= 4);
  const newNonEmpty = cleanNew
    .split('\n')
    .map((l) => l.trim())
    .filter((l) => l.length >= 4);
  if (looksFullDoc && newNonEmpty.length >= Math.max(6, Math.floor(origNonEmpty.length * 0.5))) {
    const out = cleanNew + '\n';
    return { content: out, changed: out !== cleanOrig, strategy: 'replace_full' };
  }

  const origBody = splitLeadingImports(cleanOrig).body;
  const origPrimarySym = extractPrimarySymbolName(origBody || cleanOrig);
  const primarySym = extractPrimarySymbolName(newBody || cleanNew);
  const startsWithSameTopSymbol = !origPrimarySym || !primarySym || origPrimarySym === primarySym;

  if (
    startsWithSameTopSymbol &&
    origNonEmpty.length >= 6 &&
    newNonEmpty.length >= Math.floor(origNonEmpty.length * 0.7)
  ) {
    const origSet = new Set(origNonEmpty);
    const overlap = newNonEmpty.filter((l) => origSet.has(l)).length;
    if (overlap / origNonEmpty.length >= 0.55) {
      const out = cleanNew + '\n';
      return { content: out, changed: out !== cleanOrig, strategy: 'replace_full' };
    }
  }

  // 4. Smart In-Place Symbol Replacement (ubah fungsi/class yang sudah ada di tempatnya!)
  if (primarySym) {
    const origLines = cleanOrig.split('\n');
    const existingRange = findExistingSymbolBlock(origLines, primarySym, lang);
    if (existingRange) {
      const replacement = newBody || cleanNew;
      origLines.splice(
        existingRange.start,
        existingRange.end - existingRange.start + 1,
        ...replacement.split('\n')
      );
      const merged = hoistImportsToTop(origLines.join('\n'), newImports);
      const finalOut = merged.endsWith('\n') ? merged : merged + '\n';
      return { content: finalOut, changed: finalOut !== cleanOrig, strategy: 'replace_symbol' };
    }
  }

  // 5. Fallback bersih untuk simbol benar-benar baru: angkat import ke atas file, taruh body di akhir
  const bodyToAppend = newBody || cleanNew;
  const withHoisted = hoistImportsToTop(cleanOrig, newImports);
  const appended = withHoisted.trimEnd() + '\n\n' + bodyToAppend + '\n';
  return { content: appended, changed: true, strategy: 'append' };
}
