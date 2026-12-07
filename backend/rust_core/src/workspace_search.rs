//! Parallel Multi-Core Workspace Symbol Extractor & Code Searcher (`rayon`).
//!
//! Memindai file kode proyek secara paralel lintas CPU core dengan proteksi ketat:
//! - Otomatis melewati folder build/vendor (`.git`, `node_modules`, `.venv`, `target`, `.dart_tool`, dll.).
//! - Memblokir file rahasia/sensitif (`.env`, `.pem`, `.key`, `id_rsa`, `id_ed25519`, `.p12`, `.jks`).
//! - Membatasi ukuran file maks 256 KB & melewati file biner (berisi null byte).

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};

use rayon::prelude::*;

use crate::bm25::tokenize_text;

const SKIP_DIRS: &[&str] = &[
    ".git",
    ".hg",
    ".svn",
    ".vscode",
    ".idea",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "build",
    "dist",
    "out",
    "target",
    ".dart_tool",
    ".gradle",
    ".next",
    ".nuxt",
    "coverage",
    "Pods",
];

const SENSITIVE_NAMES: &[&str] = &[
    ".env",
    ".env.local",
    ".env.production",
    ".env.development",
    "id_rsa",
    "id_ed25519",
    "credentials.json",
    "secrets.json",
];

const SENSITIVE_EXTS: &[&str] = &["pem", "key", "p12", "pfx", "keystore", "jks"];

const MAX_FILE_BYTES: u64 = 256 * 1024;
const MAX_DEPTH: usize = 8;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct WorkspaceSymbol {
    pub file: String,
    pub line: usize,
    pub kind: String,
    pub name: String,
    pub language: String,
}

#[derive(Clone, Debug)]
pub struct WorkspaceCodeHit {
    pub file: String,
    pub line: usize,
    pub score: f64,
    pub language: String,
    pub snippet: String,
    pub is_symbol: bool,
}

fn detect_language(path: &Path) -> Option<&'static str> {
    let ext = path.extension()?.to_str()?.to_ascii_lowercase();
    match ext.as_str() {
        "dart" => Some("dart"),
        "py" => Some("python"),
        "rs" => Some("rust"),
        "go" => Some("go"),
        "ts" | "tsx" => Some("typescript"),
        "js" | "jsx" | "mjs" | "cjs" => Some("javascript"),
        "kt" | "kts" => Some("kotlin"),
        "java" => Some("java"),
        "php" => Some("php"),
        "swift" => Some("swift"),
        "rb" => Some("ruby"),
        "cs" => Some("csharp"),
        "cpp" | "cc" | "cxx" | "hpp" => Some("cpp"),
        "c" | "h" => Some("c"),
        "sql" => Some("sql"),
        "sh" | "bash" => Some("bash"),
        "html" | "htm" => Some("html"),
        "css" | "scss" => Some("css"),
        "vue" => Some("vue"),
        "svelte" => Some("svelte"),
        _ => None,
    }
}

fn is_sensitive_file(path: &Path) -> bool {
    if let Some(name) = path.file_name().and_then(|n| n.to_str()) {
        let low = name.to_ascii_lowercase();
        if low.starts_with(".env") || SENSITIVE_NAMES.iter().any(|&s| s == low) {
            return true;
        }
    }
    if let Some(ext) = path.extension().and_then(|e| e.to_str()) {
        let low = ext.to_ascii_lowercase();
        if SENSITIVE_EXTS.iter().any(|&s| s == low) {
            return true;
        }
    }
    false
}

fn collect_code_files(root: &Path, max_files: usize) -> Vec<(PathBuf, &'static str)> {
    let mut files = Vec::new();
    let mut stack: Vec<(PathBuf, usize)> = vec![(root.to_path_buf(), 0)];

    while let Some((dir, depth)) = stack.pop() {
        if depth > MAX_DEPTH || files.len() >= max_files {
            continue;
        }
        let Ok(read_dir) = fs::read_dir(&dir) else {
            continue;
        };
        let mut subdirs = Vec::new();
        for entry in read_dir.flatten() {
            if files.len() >= max_files {
                break;
            }
            let path = entry.path();
            let Ok(ft) = entry.file_type() else {
                continue;
            };
            if ft.is_symlink() {
                continue;
            }
            if ft.is_dir() {
                if let Some(name) = path.file_name().and_then(|n| n.to_str()) {
                    if !name.starts_with('.') && !SKIP_DIRS.contains(&name) {
                        subdirs.push((path, depth + 1));
                    }
                }
            } else if ft.is_file() {
                if is_sensitive_file(&path) {
                    continue;
                }
                if let Some(lang) = detect_language(&path) {
                    if let Ok(meta) = entry.metadata() {
                        if meta.len() > 0 && meta.len() <= MAX_FILE_BYTES {
                            files.push((path, lang));
                        }
                    }
                }
            }
        }
        subdirs.sort_by(|a, b| b.0.cmp(&a.0));
        stack.extend(subdirs);
    }
    files
}

fn take_ident(s: &str) -> Option<&str> {
    let bytes = s.as_bytes();
    if bytes.is_empty() || !(bytes[0].is_ascii_alphabetic() || bytes[0] == b'_') {
        return None;
    }
    let mut end = 1;
    while end < bytes.len() && (bytes[end].is_ascii_alphanumeric() || bytes[end] == b'_') {
        end += 1;
    }
    let ident = &s[..end];
    if ident.len() < 2 {
        return None;
    }
    Some(ident)
}

fn is_reserved_word(ident: &str) -> bool {
    matches!(
        ident,
        "if" | "for"
            | "while"
            | "switch"
            | "catch"
            | "return"
            | "throw"
            | "else"
            | "try"
            | "new"
            | "const"
            | "final"
            | "var"
            | "let"
            | "await"
            | "yield"
            | "match"
            | "loop"
    )
}

/// Ekstraktor deklarasi simbol cepat lintas bahasa tanpa overhead regex engine.
pub fn extract_symbol_from_line(line: &str, lang: &str) -> Option<(&'static str, String)> {
    let trimmed = line.trim();
    if trimmed.is_empty()
        || trimmed.starts_with("//")
        || trimmed.starts_with('#')
        || trimmed.starts_with("/*")
        || trimmed.starts_with('*')
    {
        return None;
    }

    // Cek keyword deklarasi standar lintas bahasa (class, struct, enum, interface, trait, def, fn, func, fun, function)
    let mut rest = trimmed;
    loop {
        let mut stripped_any = false;
        for modifier in [
            "export ", "default ", "public ", "private ", "protected ", "internal ", "pub ",
            "pub(crate) ", "abstract ", "sealed ", "final ", "open ", "data ", "async ",
            "suspend ", "static ", "override ", "const ", "unsafe ",
        ] {
            if let Some(after) = rest.strip_prefix(modifier) {
                rest = after.trim_start();
                stripped_any = true;
            }
        }
        if !stripped_any {
            break;
        }
    }

    for (kw, kind) in [
        ("class ", "class"),
        ("struct ", "struct"),
        ("enum ", "enum"),
        ("interface ", "interface"),
        ("trait ", "trait"),
        ("mixin ", "mixin"),
        ("def ", "function"),
        ("fn ", "function"),
        ("fun ", "function"),
        ("function ", "function"),
    ] {
        if let Some(after) = rest.strip_prefix(kw) {
            if let Some(name) = take_ident(after.trim_start()) {
                if !is_reserved_word(name) {
                    return Some((kind, name.to_string()));
                }
            }
        }
    }

    // Go `func (r *Recv) Name(` atau `func Name(`
    if lang == "go" {
        if let Some(after) = rest.strip_prefix("func ") {
            let mut target = after.trim_start();
            if target.starts_with('(') {
                if let Some(close_idx) = target.find(')') {
                    target = target[close_idx + 1..].trim_start();
                }
            }
            if let Some(name) = take_ident(target) {
                if !is_reserved_word(name) {
                    return Some(("function", name.to_string()));
                }
            }
        }
    }

    // Dart / Java / C-like typed top-level function (baris tanpa indentasi dalam): `Future<...> readJsonFile(`
    if matches!(lang, "dart" | "java" | "csharp" | "cpp" | "c")
        && !line.starts_with("    ")
        && !line.starts_with('\t')
    {
        if let Some(paren_idx) = rest.find('(') {
            let before_paren = rest[..paren_idx].trim_end();
            if !before_paren.contains('=') && !before_paren.contains('.') {
                if let Some(last_space) = before_paren.rfind(' ') {
                    let cand = before_paren[last_space + 1..].trim();
                    if let Some(name) = take_ident(cand) {
                        if name == cand && !is_reserved_word(name) {
                            return Some(("function", name.to_string()));
                        }
                    }
                }
            }
        }
    }

    None
}

pub fn scan_workspace_symbols_native(
    root_path: &str,
    max_files: usize,
    max_symbols: usize,
) -> Vec<WorkspaceSymbol> {
    let root = Path::new(root_path);
    if !root.is_dir() || max_symbols == 0 {
        return Vec::new();
    }

    let files = collect_code_files(root, max_files.clamp(1, 5000));
    let budget = max_symbols.saturating_mul(2).max(40);
    let collected_count = AtomicUsize::new(0);
    let mut all_syms: Vec<WorkspaceSymbol> = files
        .par_iter()
        .flat_map(|(path, lang)| {
            if collected_count.load(Ordering::Relaxed) >= budget {
                return Vec::new();
            }
            let Ok(bytes) = fs::read(path) else {
                return Vec::new();
            };
            if bytes.iter().take(512).any(|&b| b == 0) {
                return Vec::new();
            }
            let text = String::from_utf8_lossy(&bytes);
            let rel = path
                .strip_prefix(root)
                .unwrap_or(path)
                .to_string_lossy()
                .replace('\\', "/");

            let mut local_syms = Vec::new();
            for (idx, line) in text.lines().enumerate() {
                if let Some((kind, name)) = extract_symbol_from_line(line, lang) {
                    local_syms.push(WorkspaceSymbol {
                        file: rel.clone(),
                        line: idx + 1,
                        kind: kind.to_string(),
                        name,
                        language: (*lang).to_string(),
                    });
                    if local_syms.len() >= 40 {
                        break;
                    }
                }
            }
            collected_count.fetch_add(local_syms.len(), Ordering::Relaxed);
            local_syms
        })
        .collect();

    all_syms.sort_by(|a, b| a.file.cmp(&b.file).then_with(|| a.line.cmp(&b.line)));
    all_syms.truncate(max_symbols);
    all_syms
}

pub fn search_workspace_code_native(
    root_path: &str,
    query: &str,
    max_files: usize,
    max_hits: usize,
) -> Vec<WorkspaceCodeHit> {
    let root = Path::new(root_path);
    if !root.is_dir() || max_hits == 0 {
        return Vec::new();
    }
    let raw_terms = tokenize_text(query);
    let terms: Vec<String> = raw_terms
        .into_iter()
        .filter(|t| {
            t.len() >= 3
                && !matches!(
                    t.as_str(),
                    "cara"
                        | "apa"
                        | "yang"
                        | "dan"
                        | "untuk"
                        | "dari"
                        | "pada"
                        | "file"
                        | "kode"
                        | "code"
                        | "the"
                        | "with"
                        | "how"
                        | "what"
                        | "dimana"
                        | "mana"
                        | "ada"
                )
        })
        .collect();
    if terms.is_empty() {
        return Vec::new();
    }

    let files = collect_code_files(root, max_files.clamp(1, 5000));
    let mut hits: Vec<WorkspaceCodeHit> = files
        .par_iter()
        .flat_map(|(path, lang)| {
            let Ok(bytes) = fs::read(path) else {
                return Vec::new();
            };
            if bytes.iter().take(512).any(|&b| b == 0) {
                return Vec::new();
            }
            let text = String::from_utf8_lossy(&bytes);
            let rel = path
                .strip_prefix(root)
                .unwrap_or(path)
                .to_string_lossy()
                .replace('\\', "/");
            let rel_low = rel.to_ascii_lowercase();

            let mut file_hits: Vec<WorkspaceCodeHit> = Vec::new();
            for (idx, line) in text.lines().enumerate() {
                let line_low = line.to_ascii_lowercase();
                let mut matched = 0usize;
                let mut exact_symbol_bonus = 0.0_f64;

                for t in &terms {
                    if line_low.contains(t.as_str()) {
                        matched += 1;
                    }
                }
                if matched == 0 {
                    continue;
                }

                let sym = extract_symbol_from_line(line, lang);
                let is_symbol = sym.is_some();
                if let Some((_, ref sym_name)) = sym {
                    let sym_low = sym_name.to_ascii_lowercase();
                    for t in &terms {
                        if sym_low == *t {
                            exact_symbol_bonus += 2.0;
                        } else if sym_low.contains(t.as_str()) {
                            exact_symbol_bonus += 0.9;
                        }
                    }
                }

                let path_bonus = terms
                    .iter()
                    .filter(|t| rel_low.contains(t.as_str()))
                    .count() as f64
                    * 0.35;

                let coverage = (matched as f64) / (terms.len() as f64);
                let score = (matched as f64) + coverage + exact_symbol_bonus + path_bonus;
                let trimmed = line.trim();
                let snippet: String = trimmed.chars().take(160).collect();

                file_hits.push(WorkspaceCodeHit {
                    file: rel.clone(),
                    line: idx + 1,
                    score: (score * 1000.0).round() / 1000.0,
                    language: (*lang).to_string(),
                    snippet,
                    is_symbol,
                });
            }

            // Simpan maks 3 hit terbaik per file agar hasil lintas-file tetap beragam
            file_hits.sort_by(|a, b| {
                b.score
                    .partial_cmp(&a.score)
                    .unwrap_or(std::cmp::Ordering::Equal)
            });
            file_hits.truncate(3);
            file_hits
        })
        .collect();

    hits.sort_by(|a, b| {
        b.score
            .partial_cmp(&a.score)
            .unwrap_or(std::cmp::Ordering::Equal)
            .then_with(|| a.file.cmp(&b.file))
            .then_with(|| a.line.cmp(&b.line))
    });
    hits.truncate(max_hits);
    hits
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn test_extract_symbols_across_languages() {
        assert_eq!(
            extract_symbol_from_line("class AuthCubit extends Cubit<AuthState> {", "dart"),
            Some(("class", "AuthCubit".to_string()))
        );
        assert_eq!(
            extract_symbol_from_line("Future<Map<String, dynamic>> readJsonFile({", "dart"),
            Some(("function", "readJsonFile".to_string()))
        );
        assert_eq!(
            extract_symbol_from_line("pub async fn handle_request(req: Req) {", "rust"),
            Some(("function", "handle_request".to_string()))
        );
        assert_eq!(
            extract_symbol_from_line("func (s *Server) LoadSettings(path string) error {", "go"),
            Some(("function", "LoadSettings".to_string()))
        );
        assert_eq!(
            extract_symbol_from_line("async def verify_token(token: str):", "python"),
            Some(("function", "verify_token".to_string()))
        );
    }

    #[test]
    fn test_parallel_workspace_scan_and_secret_exclusion() {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("ula_rust_ws_test_{nanos}"));
        fs::create_dir_all(dir.join("lib")).unwrap();
        fs::write(
            dir.join("lib/auth_cubit.dart"),
            "class AuthCubit {}\nFuture<void> loginUser() async {}\n",
        )
        .unwrap();
        fs::write(dir.join(".env"), "API_SECRET=super_secret_token\n").unwrap();

        let syms = scan_workspace_symbols_native(dir.to_str().unwrap(), 100, 20);
        assert!(syms.iter().any(|s| s.name == "AuthCubit"));
        assert!(syms.iter().any(|s| s.name == "loginUser"));

        let hits = search_workspace_code_native(dir.to_str().unwrap(), "AuthCubit loginUser", 100, 5);
        assert!(!hits.is_empty());
        assert_eq!(hits[0].file, "lib/auth_cubit.dart");

        // Pastikan file `.env` tidak pernah terindeks/terbocorkan
        let secret_hits = search_workspace_code_native(dir.to_str().unwrap(), "super_secret_token", 100, 5);
        assert!(secret_hits.is_empty());

        let _ = fs::remove_dir_all(&dir);
    }
}
