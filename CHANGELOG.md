# Changelog

## 0.1.1 (2026-12-23)

- `edit_file` now edits `.docx`, `.pptx` and `.xlsx` in place (formatting and images are kept)

## 0.1.0 (2026-12-20)

First public release.

- Hybrid search (embeddings + BM25 via SQLite FTS5, fused with RRF), re-ranked by a multilingual cross-encoder
- Indexes PDF, DOCX, PPTX, XLSX, ODT/ODP/ODS, EPUB, Markdown, text, CSV and LaTeX; images when OCR is on
- Local OCR for scans and handwriting, optional figure descriptions (Ollama, `qwen2.5vl`)
- Read files, render PDF pages and images for the model
- Rescans on file changes, skips unchanged files, purges deleted ones
- Nextcloud folder links in search hits
- Optional writing through Nextcloud WebDAV (Login Flow v2, sandboxed to `WRITE_DIRS`; write, edit and delete, deletes go to the Nextcloud trash)
- Login with GitHub or any OpenID Connect provider, plus an allowlist
