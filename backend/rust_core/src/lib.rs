//! Native Rust Acceleration Core (`ula_rust_core`) untuk Universal Local Coding Assistant.
//!
//! Mengekspos akselerator deterministik 100% offline (tanpa model ML pre-trained) ke Python via PyO3:
//! 1. `RustBM25Index` — Indeks Okapi BM25 berbasis inverted posting list (rilis GIL saat fit & score).
//! 2. `scan_workspace_symbols` — Ekstraktor deklarasi class/fungsi/widget lintas-file paralel (`rayon`).
//! 3. `search_workspace_code` — Pencarian kode & simbol lintas workspace berkecepatan native (`rayon`).

pub mod bm25;
pub mod workspace_search;

#[cfg(feature = "extension-module")]
mod py_bindings {
    use pyo3::prelude::*;
    use pyo3::types::{PyDict, PyList};

    use crate::bm25::RustBM25Index;
    use crate::workspace_search;

    /// Mengembalikan metadata engine native Rust (versi, jumlah thread Rayon, dan kapabilitas).
    #[pyfunction]
    fn engine_info(py: Python<'_>) -> PyResult<PyObject> {
        let info = PyDict::new(py);
        info.set_item("name", "ula_rust_core")?;
        info.set_item("version", env!("CARGO_PKG_VERSION"))?;
        info.set_item("backend", "rust_pyo3")?;
        info.set_item("rayon_threads", rayon::current_num_threads())?;
        info.set_item(
            "capabilities",
            vec![
                "bm25_inverted_index",
                "parallel_workspace_symbols",
                "parallel_code_search",
            ],
        )?;
        Ok(info.into())
    }

    /// Memindai deklarasi simbol (class, function, struct, widget, dll.) secara paralel di seluruh workspace.
    #[pyfunction]
    #[pyo3(signature = (root_path, max_files=1500, max_symbols=120))]
    fn scan_workspace_symbols(
        py: Python<'_>,
        root_path: String,
        max_files: usize,
        max_symbols: usize,
    ) -> PyResult<PyObject> {
        let hits = py.allow_threads(|| {
            workspace_search::scan_workspace_symbols_native(&root_path, max_files, max_symbols)
        });
        let py_list = PyList::empty(py);
        for sym in hits {
            let d = PyDict::new(py);
            d.set_item("file", sym.file)?;
            d.set_item("line", sym.line)?;
            d.set_item("kind", sym.kind)?;
            d.set_item("name", sym.name)?;
            d.set_item("language", sym.language)?;
            py_list.append(d)?;
        }
        Ok(py_list.into())
    }

    /// Mencari potongan kode & simbol paling relevan di seluruh workspace secara paralel multi-core.
    #[pyfunction]
    #[pyo3(signature = (root_path, query, max_files=1500, max_hits=10))]
    fn search_workspace_code(
        py: Python<'_>,
        root_path: String,
        query: String,
        max_files: usize,
        max_hits: usize,
    ) -> PyResult<PyObject> {
        let hits = py.allow_threads(|| {
            workspace_search::search_workspace_code_native(&root_path, &query, max_files, max_hits)
        });
        let py_list = PyList::empty(py);
        for h in hits {
            let d = PyDict::new(py);
            d.set_item("file", h.file)?;
            d.set_item("line", h.line)?;
            d.set_item("score", h.score)?;
            d.set_item("language", h.language)?;
            d.set_item("snippet", h.snippet)?;
            d.set_item("is_symbol", h.is_symbol)?;
            py_list.append(d)?;
        }
        Ok(py_list.into())
    }

    #[pymodule]
    fn ula_rust_core(m: &Bound<'_, PyModule>) -> PyResult<()> {
        m.add_class::<RustBM25Index>()?;
        m.add_function(wrap_pyfunction!(engine_info, m)?)?;
        m.add_function(wrap_pyfunction!(scan_workspace_symbols, m)?)?;
        m.add_function(wrap_pyfunction!(search_workspace_code, m)?)?;
        Ok(())
    }
}
