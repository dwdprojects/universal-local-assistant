//! Native Rust Okapi BM25 Inverted Index (paritas numerik 100% dengan `_BM25Index` Python).
//!
//! Fitur kunci:
//! - Tokenizer zero-regex yang identik dengan `[a-zA-Z0-9_+#.-]{2,}` (lowercase).
//! - Inverted posting list `HashMap<String, Vec<(usize, u32)>>` dengan kompleksitas query `O(sum(df))`.
//! - Melepas GIL Python (`py.allow_threads`) saat `fit` dan `score_*` agar request Flask paralel tidak saling mengunci.

use std::collections::HashMap;

#[cfg(feature = "extension-module")]
use pyo3::prelude::*;

#[inline]
fn is_token_byte(b: u8) -> bool {
    b.is_ascii_alphanumeric() || matches!(b, b'_' | b'+' | b'#' | b'.' | b'-')
}

/// Tokenisasi cepat identik dengan `re.findall(r"[a-zA-Z0-9_+#.-]{2,}", text.lower())`.
pub fn tokenize_text(text: &str) -> Vec<String> {
    let bytes = text.as_bytes();
    let len = bytes.len();
    let mut out = Vec::with_capacity(len / 6 + 4);
    let mut i = 0;
    while i < len {
        while i < len && !is_token_byte(bytes[i]) {
            i += 1;
        }
        let start = i;
        while i < len && is_token_byte(bytes[i]) {
            i += 1;
        }
        if i - start >= 2 {
            let mut tok = String::with_capacity(i - start);
            for &b in &bytes[start..i] {
                tok.push((b as char).to_ascii_lowercase());
            }
            out.push(tok);
        }
    }
    out
}

#[cfg_attr(feature = "extension-module", pyclass)]
#[derive(Clone, Debug)]
pub struct RustBM25Index {
    pub k1: f64,
    pub b: f64,
    pub avg_dl: f64,
    pub n_docs: usize,
    postings: HashMap<String, Vec<(usize, u32)>>,
    doc_lens: Vec<u32>,
}

impl RustBM25Index {
    pub fn create(k1: f64, b: f64) -> Self {
        Self {
            k1,
            b,
            avg_dl: 1.0,
            n_docs: 0,
            postings: HashMap::new(),
            doc_lens: Vec::new(),
        }
    }
    pub fn fit_native(&mut self, corpus: &[String]) {
        self.postings.clear();
        self.doc_lens.clear();
        self.doc_lens.reserve(corpus.len());

        let mut total_len: usize = 0;
        let mut tf_buf: HashMap<String, u32> = HashMap::new();

        for (idx, doc) in corpus.iter().enumerate() {
            tf_buf.clear();
            let toks = tokenize_text(doc);
            let dl = toks.len();
            total_len += dl;
            self.doc_lens.push(dl as u32);

            for tok in toks {
                *tf_buf.entry(tok).or_insert(0) += 1;
            }
            for (term, freq) in tf_buf.drain() {
                self.postings.entry(term).or_default().push((idx, freq));
            }
        }

        self.n_docs = corpus.len();
        self.avg_dl = if self.n_docs > 0 {
            (total_len as f64) / (self.n_docs as f64)
        } else {
            1.0
        };
    }

    pub fn score_sparse_native(&self, q_tokens: &[String]) -> HashMap<usize, f64> {
        if self.n_docs == 0 || q_tokens.is_empty() {
            return HashMap::new();
        }
        let mut scores: HashMap<usize, f64> = HashMap::new();
        let avg_dl = self.avg_dl.max(1.0);
        let k1 = self.k1;
        let b = self.b;
        let n_f = self.n_docs as f64;

        for term in q_tokens {
            let Some(posting) = self.postings.get(term.as_str()) else {
                continue;
            };
            let df = posting.len() as f64;
            let idf = (1.0 + (n_f - df + 0.5) / (df + 0.5)).ln();
            for &(idx, freq) in posting {
                let f = freq as f64;
                let dl = self.doc_lens[idx] as f64;
                let denom = f + k1 * (1.0 - b + b * (dl / avg_dl));
                let add = idf * ((f * (k1 + 1.0)) / denom.max(1e-9));
                *scores.entry(idx).or_insert(0.0) += add;
            }
        }

        if scores.is_empty() {
            return scores;
        }
        let ceiling = (q_tokens.len().min(4) as f64 * 2.15).max(3.6);
        for val in scores.values_mut() {
            *val = (*val / ceiling).min(1.0);
        }
        scores
    }

    pub fn score_all_native(&self, q_tokens: &[String]) -> Vec<f64> {
        if self.n_docs == 0 {
            return Vec::new();
        }
        let mut out = vec![0.0; self.n_docs];
        let sparse = self.score_sparse_native(q_tokens);
        for (idx, val) in sparse {
            if idx < out.len() {
                out[idx] = val;
            }
        }
        out
    }
}

#[cfg(feature = "extension-module")]
#[pymethods]
impl RustBM25Index {
    #[new]
    #[pyo3(signature = (k1=1.5, b=0.75))]
    pub fn new(k1: f64, b: f64) -> Self {
        Self::create(k1, b)
    }

    #[getter]
    pub fn k1(&self) -> f64 {
        self.k1
    }

    #[getter]
    pub fn b(&self) -> f64 {
        self.b
    }

    #[getter]
    pub fn avg_dl(&self) -> f64 {
        self.avg_dl
    }

    #[getter]
    pub fn n_docs(&self) -> usize {
        self.n_docs
    }

    /// Membangun ulang indeks BM25 dari korpus string (melepas GIL Python).
    pub fn fit(&mut self, py: Python<'_>, corpus: Vec<String>) {
        py.allow_threads(|| self.fit_native(&corpus));
    }

    /// Menghitung skor BM25 sparse untuk daftar token query yang sudah difilter stopword.
    pub fn score_sparse_tokens(
        &self,
        py: Python<'_>,
        q_tokens: Vec<String>,
    ) -> HashMap<usize, f64> {
        py.allow_threads(|| self.score_sparse_native(&q_tokens))
    }

    /// Menghitung skor BM25 dense untuk seluruh dokumen.
    pub fn score_all_tokens(&self, py: Python<'_>, q_tokens: Vec<String>) -> Vec<f64> {
        py.allow_threads(|| self.score_all_native(&q_tokens))
    }

    /// Mengecek apakah term ada di inverted posting list.
    pub fn has_term(&self, term: &str) -> bool {
        self.postings.contains_key(term)
    }

    /// Mengambil posting list `[(doc_idx, tf), ...]` untuk satu term (kompatibel dengan test/inspeksi).
    pub fn get_posting(&self, term: &str) -> Vec<(usize, u32)> {
        self.postings.get(term).cloned().unwrap_or_default()
    }

    /// Mengembalikan salinan penuh dictionary posting list (hanya bila diminta properti `.postings`).
    pub fn postings_map(&self) -> HashMap<String, Vec<(usize, u32)>> {
        self.postings.clone()
    }

    /// Jumlah term unik di indeks.
    pub fn vocab_size(&self) -> usize {
        self.postings.len()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_tokenizer_matches_python_regex_contract() {
        let toks = tokenize_text("Flutter BLoC c++ node.js read_json_file a b-2");
        assert_eq!(
            toks,
            vec!["flutter", "bloc", "c++", "node.js", "read_json_file", "b-2"]
        );
    }

    #[test]
    fn test_bm25_ranks_target_document_first() {
        let mut idx = RustBM25Index::create(1.5, 0.75);
        let mut corpus: Vec<String> = (0..200)
            .map(|i| format!("dokumen catatan harian nomor {i}"))
            .collect();
        corpus[142] = "flutter bloc cubit emit state management async await".to_string();
        idx.fit_native(&corpus);

        assert_eq!(idx.n_docs, 200);
        assert!(idx.postings.contains_key("cubit"));
        let q = vec![
            "flutter".to_string(),
            "bloc".to_string(),
            "cubit".to_string(),
            "emit".to_string(),
        ];
        let scores = idx.score_sparse_native(&q);
        assert!(scores.contains_key(&142));
        assert!(!scores.contains_key(&0));
        assert!(scores[&142] > 0.35);
    }
}
