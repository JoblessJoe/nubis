import hashlib
import sqlite3
import threading
from pathlib import Path, PurePosixPath
from urllib.parse import quote
import numpy as np
from langchain_text_splitters import RecursiveCharacterTextSplitter
from src.config import DOCS_DIR, METADATA_DIR, EXCLUDE_DIRS, NEXTCLOUD_URL, NEXTCLOUD_DIR, OCR_ENABLED, log
from src.embed import embed, rerank
from src.extract import extract

DOC_SUFFIXES = (".pdf", ".docx", ".pptx", ".xlsx", ".odt", ".odp", ".ods", ".epub",
                ".md", ".txt", ".csv", ".tsv", ".tex")
# Photos and scans of notes have no text layer, so they are only worth indexing with OCR
if OCR_ENABLED:
    DOC_SUFFIXES += (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp")

# Folder names that describe material type, not the topic; skipped when picking a file's folder
GENERIC_DIRS = {
    "folien", "slides", "übungen", "uebungen", "übung", "übungsblätter", "blätter", "lösungen",
    "vorlesung", "vorlesungen", "skript", "skripte", "tutorium", "tutorien", "material",
    "altklausuren", "klausuren", "_unsortiert", "unsortiert",
}

# Small chunks are embedded for precise matching; a hit returns its larger parent chunk as context
PARENT = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=0)
CHILD = RecursiveCharacterTextSplitter(chunk_size=200, chunk_overlap=50)
# Hybrid search: candidates from each side, fused by reciprocal rank (RRF_K is the usual constant)
CANDIDATES = 20
RRF_K = 60


def chunk(pages: list[dict]) -> list[tuple[str, str, int]]:
    """(child text, parent text, page) for every child chunk."""
    return [(child, parent, page["page"])
            for page in pages
            for parent in PARENT.split_text(page["text"])
            for child in CHILD.split_text(parent)]


def link(rel: str) -> str:
    """Nextcloud Files link to the folder holding the file, or "" when NEXTCLOUD_URL is unset."""
    if not NEXTCLOUD_URL:
        return ""
    folder = PurePosixPath("/", NEXTCLOUD_DIR, rel).parent
    return f"\nOpen: {NEXTCLOUD_URL}/apps/files/files?dir={quote(str(folder))}"


def excluded(rel: str) -> bool:
    return any(rel == d or rel.startswith(d + "/") for d in EXCLUDE_DIRS)


def folder(rel: str) -> str:
    # Nearest parent folder that isn't a generic name like "Slides" or "Übungen"
    dirs = Path(rel).parts[:-1]
    return next((d for d in reversed(dirs) if d.lower() not in GENERIC_DIRS), dirs[-1] if dirs else "")


class Index:
    """sqlite holds files, chunks with their vectors, and the keyword index; vectors are searched in memory."""

    def __init__(self):
        self.root = Path(DOCS_DIR).resolve()
        Path(METADATA_DIR).mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(Path(METADATA_DIR) / "index.db", check_same_thread=False)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS indexed_files (filepath TEXT PRIMARY KEY, file_hash TEXT,
                                                      indexed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS file_stats (filepath TEXT PRIMARY KEY, mtime REAL, size INTEGER);
            -- One row per child chunk; vec is the unit-length float32 embedding
            CREATE TABLE IF NOT EXISTS chunks (id TEXT PRIMARY KEY, path TEXT, folder TEXT, page INTEGER,
                                               parent TEXT, vec BLOB);
            CREATE INDEX IF NOT EXISTS chunks_path ON chunks (path);
            -- Keyword index (BM25) next to the vectors: finds exact terms like "Theorem 3.2" or course codes
            CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                child, id UNINDEXED, path UNINDEXED, folder UNINDEXED, page UNINDEXED, parent UNINDEXED);
        """)
        # Vectors as one matrix for brute-force search; rebuilt from sqlite on the next search after a write
        # ponytail: full reload (~1 s per 100k chunks), switch to append-in-place if scans and searches overlap a lot
        self._matrix = None
        # Background rescans and the ingest tool may overlap; only one scan at a time
        self.lock = threading.Lock()
        # Progress of the current/last scan, read by the get_ingest_status tool
        self.status = {"running": False, "total": 0, "done": 0, "new": 0, "skipped": 0, "errors": 0, "failed": []}

    # --- Scanning ---

    def ingest(self, path: str = "", force: bool = False) -> dict:
        with self.lock:
            self.status.update(running=True, total=0, done=0, new=0, skipped=0, errors=0, failed=[])
            try:
                self._scan(path, force)
            finally:
                self.status["running"] = False
        log(f"Scan finished: {self.status}")
        return {**self.status, "failed": list(self.status["failed"])}

    def _scan(self, path: str, force: bool):
        base = (self.root / path).resolve()
        # Never index anything outside DOCS_DIR, even if a tool call asks for another path
        if base != self.root and self.root not in base.parents:
            log(f"Refusing to scan outside {self.root}: {base}")
            self.status["errors"] += 1
            return
        # ~$ files are Word's lock files, not documents
        # A symlink must not pull in a file from outside the root
        files = {p.relative_to(self.root).as_posix(): p for p in base.rglob("*")
                 if p.suffix.lower() in DOC_SUFFIXES and p.is_file() and not p.name.startswith("~$")
                 and self.root in p.resolve().parents}
        files = {rel: p for rel, p in files.items() if not excluded(rel)}
        if base == self.root:
            self._purge(set(files))
        self.status["total"] = len(files)
        for rel, p in files.items():
            try:
                self.status[self._index_file(rel, p, force)] += 1
            except Exception as e:
                self.status["errors"] += 1
                self.status["failed"].append(f"{rel}: {str(e)[:200]}")
                log(f"Error indexing {rel}: {e}")
            self.status["done"] += 1

    def _index_file(self, rel: str, p: Path, force: bool) -> str:
        st = p.stat()
        # Skip unchanged files by mtime/size without reading them (keeps NAS disks asleep)
        known = self.db.execute("SELECT mtime, size FROM file_stats WHERE filepath = ?", (rel,)).fetchone()
        if not force and known == (st.st_mtime, st.st_size):
            return "skipped"
        md5 = hashlib.md5(p.read_bytes()).hexdigest()
        same = self.db.execute("SELECT 1 FROM indexed_files WHERE filepath = ? AND file_hash = ?", (rel, md5))
        result = "skipped"
        if force or not same.fetchone():
            chunks = chunk(extract(p))
            self._forget_chunks(rel)
            self.db.execute("DELETE FROM indexed_files WHERE filepath = ?", (rel,))
            if chunks:
                self._store(rel, md5, chunks)
                self.db.execute("INSERT INTO indexed_files (filepath, file_hash) VALUES (?, ?)", (rel, md5))
                log(f"Indexed {rel} ({len(chunks)} chunks)")
                result = "new"
        self.db.execute("INSERT OR REPLACE INTO file_stats VALUES (?, ?, ?)", (rel, st.st_mtime, st.st_size))
        self.db.commit()
        return result

    def _store(self, rel: str, md5: str, chunks: list[tuple[str, str, int]]):
        vectors = np.asarray(embed([c[0] for c in chunks]), dtype=np.float32)
        vectors /= np.linalg.norm(vectors, axis=1, keepdims=True) + 1e-12
        path_key = hashlib.md5(rel.encode()).hexdigest()[:8]
        ids = [f"{md5}_{path_key}_{n}" for n in range(len(chunks))]
        fold = folder(rel)
        self.db.executemany("INSERT OR REPLACE INTO chunks VALUES (?, ?, ?, ?, ?, ?)",
                            [(id_, rel, fold, page, parent, vec.tobytes())
                             for id_, (_, parent, page), vec in zip(ids, chunks, vectors)])
        self.db.executemany("INSERT INTO chunks_fts VALUES (?, ?, ?, ?, ?, ?)",
                            [(child, id_, rel, fold, page, parent)
                             for id_, (child, parent, page) in zip(ids, chunks)])
        self._matrix = None

    def _forget_chunks(self, rel: str):
        if self.db.execute("DELETE FROM chunks WHERE path = ?", (rel,)).rowcount:
            self.db.execute("DELETE FROM chunks_fts WHERE path = ?", (rel,))
            self._matrix = None

    def _purge(self, present: set[str]):
        """Drop files that were deleted, moved or excluded since they were indexed."""
        known = {r for (r,) in self.db.execute("SELECT filepath FROM indexed_files UNION SELECT filepath FROM file_stats")}
        gone = known - present
        missing = {r for r in gone if not excluded(r)}
        # Guard against a hiccup in the mount (empty/partial listing) wiping the index
        if len(missing) > max(20, len(present) // 2):
            log(f"Not purging {len(missing)} missing files (looks like a mount problem)")
            gone -= missing
        for rel in gone:
            self._forget_chunks(rel)
            self.db.execute("DELETE FROM indexed_files WHERE filepath = ?", (rel,))
            self.db.execute("DELETE FROM file_stats WHERE filepath = ?", (rel,))
            log(f"Removed {rel} from the index")
        self.db.commit()

    # --- Queries (blocking; the server runs them in a thread) ---

    def search(self, query: str, top_k: int = 5, folder: str | None = None) -> str:
        """Vector and keyword (BM25) search, fused by reciprocal rank, reranked; one hit per parent passage."""
        vector_hits = self._vector_search(query, folder)
        scores, hits = {}, {}
        for ranked in (vector_hits, self._keyword_search(query, folder)):
            # Children of one parent are the same passage; only its best rank in each list counts
            keys = list(dict.fromkeys((hit[0], hit[3]) for hit in ranked))
            hits.update(((hit[0], hit[3]), hit) for hit in ranked)
            for rank, key in enumerate(keys):
                scores[key] = scores.get(key, 0) + 1 / (RRF_K + rank)
        # The cross-encoder reads query and passage together and re-orders the fused candidates
        fused = sorted(scores, key=scores.get, reverse=True)[:CANDIDATES]
        ce = dict(zip(fused, rerank(query, [hits[k][3] for k in fused])))
        best = sorted(fused, key=ce.get, reverse=True)[:top_k]
        out = [f"--- Result {n} ---\nFile: {path} (page {page}, folder {fold}){link(path)}\n{text}\n"
               for n, (path, fold, page, text) in enumerate((hits[k] for k in best), 1)]
        return "\n".join(out) or "No documents found matching the query."

    def _vector_search(self, query: str, folder: str | None) -> list[tuple]:
        matrix = self._matrix  # local ref: a scan may reset it meanwhile
        if matrix is None:
            rows = self.db.execute("SELECT rowid, folder, vec FROM chunks").fetchall()
            matrix = self._matrix = (np.array([r[0] for r in rows], dtype=np.int64),
                            np.array([r[1] for r in rows], dtype=object),
                            np.frombuffer(b"".join(r[2] for r in rows), dtype=np.float32).reshape(len(rows), -1)
                            if rows else np.zeros((0, 0), np.float32))
        rowids, folders, mat = matrix
        if not len(rowids):
            return []
        q = np.asarray(embed([query])[0], dtype=np.float32)
        scores = mat @ (q / (np.linalg.norm(q) + 1e-12))  # cosine: stored vectors are unit length
        if folder:
            scores = np.where(folders == folder, scores, -np.inf)
        top = np.argsort(-scores)[:CANDIDATES]
        top = [int(rowids[i]) for i in top if scores[i] > -np.inf]
        found = {r[0]: r[1:] for r in self.db.execute(
            f"SELECT rowid, path, folder, page, parent FROM chunks WHERE rowid IN ({','.join('?' * len(top))})", top)}
        return [found[r] for r in top]

    def _keyword_search(self, query: str, folder: str | None) -> list[tuple]:
        # Quote every term so FTS5 syntax characters in the query (".", "-", ":") are plain text
        terms = " OR ".join('"' + t.replace('"', '""') + '"' for t in query.split())
        if not terms:
            return []
        sql = "SELECT path, folder, page, parent FROM chunks_fts WHERE chunks_fts MATCH ?"
        args = [terms]
        if folder:
            sql += " AND folder = ?"
            args.append(folder)
        return self.db.execute(sql + " ORDER BY rank LIMIT ?", (*args, CANDIDATES)).fetchall()

    def list_documents(self, filter: str = "") -> str:
        # Matches the folder or any part of the path
        docs = [r for (r,) in self.db.execute("SELECT filepath FROM indexed_files ORDER BY filepath")
                if filter.lower() in r.lower()]
        return f"Indexed documents ({len(docs)}):\n" + "\n".join(docs) if docs else "No documents found."

    def stats(self) -> str:
        files = self.db.execute("SELECT COUNT(*) FROM indexed_files").fetchone()[0]
        chunks = self.db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        return f"{chunks} chunks from {files} files indexed."
