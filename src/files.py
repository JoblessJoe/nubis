import os
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
import fitz  # PyMuPDF
from src.config import DOCS_DIR, EXCLUDE_DIRS, OCR_ENABLED
from src.extract import docx_text, ocr, pptx_slides, xlsx_sheets, odf_pages

# Read-only file access below DOCS_DIR. Every path goes through safe_path().
MAX_ENTRIES = 2000
MAX_CHARS = 200_000
MAX_PAGES = 50
TEXT_SUFFIXES = {".txt", ".md", ".csv", ".tsv", ".py", ".json", ".tex", ".java", ".c", ".h", ".cpp",
                 ".js", ".ts", ".html", ".css", ".xml", ".yaml", ".yml", ".sql", ".r", ".m", ".sh", ".log"}
# PyMuPDF opens these as one-page documents, so render_page and OCR work on them like on a PDF page
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp"}
MAX_IMAGE_PX = 1600


def _root() -> Path:
    return Path(DOCS_DIR).resolve()


def _excluded(rel: str) -> bool:
    return any(rel == d or rel.startswith(d + "/") for d in EXCLUDE_DIRS)


def safe_path(path: str) -> Path:
    """Resolve path against the root; refuse anything outside it (.., absolute, symlinks) or excluded."""
    root = _root()
    p = (root / path.strip()).resolve()
    if p != root and root not in p.parents:
        raise ValueError(f"Path outside the document root: {path}")
    if _excluded(p.relative_to(root).as_posix()):
        raise ValueError(f"Path not accessible: {path}")
    return p


def _rel(p: Path) -> str:
    return p.relative_to(_root()).as_posix()


def _fmt_entry(p: Path) -> str:
    if p.is_dir():
        return _rel(p) + "/"
    st = p.stat()
    return f"{_rel(p)}  ({st.st_size / 1024:.0f} KB, {datetime.fromtimestamp(st.st_mtime):%Y-%m-%d %H:%M})"


def _truncated(lines: list[str]) -> str:
    if len(lines) > MAX_ENTRIES:
        return "\n".join(lines[:MAX_ENTRIES]) + f"\n[... truncated: showing {MAX_ENTRIES} of {len(lines)}+ entries]"
    return "\n".join(lines) if lines else "(empty)"


def list_folder(path: str = "", recursive: bool = False, max_depth: int = 3) -> str:
    base = safe_path(path)
    if not base.is_dir():
        raise ValueError(f"Not a folder: {path}")
    lines = []

    def walk(d: Path, depth: int):
        for e in sorted(os.scandir(d), key=lambda e: (not e.is_dir(), e.name.lower())):
            if len(lines) > MAX_ENTRIES:
                return
            p = Path(e.path)
            try:
                safe_path(_rel(p))  # skips excluded dirs and symlinks pointing outside
            except ValueError:
                continue
            lines.append(_fmt_entry(p))
            # follow_symlinks=False: no walking into linked trees
            if recursive and depth < max_depth and e.is_dir(follow_symlinks=False):
                walk(p, depth + 1)

    walk(base, 1)
    return _truncated(lines)


def find_files(pattern: str, path: str = "") -> str:
    base = safe_path(path)
    if ".." in Path(pattern).parts:
        raise ValueError("Pattern must not contain '..'")
    # A bare name pattern like "*Blatt*" searches all subfolders
    matches = base.glob(pattern) if "/" in pattern else base.rglob(pattern)
    lines = []
    for p in matches:
        try:
            safe_path(str(p.relative_to(_root())))
        except ValueError:
            continue
        lines.append(_fmt_entry(p))
        if len(lines) > MAX_ENTRIES:
            break
    return _truncated(sorted(lines))


def _page_range(pages: str, total: int) -> tuple[int, int, str]:
    if not pages.strip():
        last = min(total, MAX_PAGES)
        note = f"\n[Showing pages 1-{last} of {total}. Use pages=\"{last + 1}-...\" for more.]" if total > last else ""
        return 1, last, note
    m = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+))?\s*", pages)
    if not m:
        raise ValueError(f'Invalid pages "{pages}", use e.g. "3" or "1-10"')
    start, end = int(m[1]), int(m[2] or m[1])
    if not 1 <= start <= end <= total:
        raise ValueError(f"Pages {pages} out of range (document has {total} pages)")
    return start, end, ""


def _cap(text: str) -> str:
    if len(text) > MAX_CHARS:
        return text[:MAX_CHARS] + f"\n[... truncated at {MAX_CHARS} of {len(text)} characters]"
    return text


def read_document(path: str, pages: str = "") -> str:
    p = safe_path(path)
    if not p.is_file():
        raise ValueError(f"Not a file: {path}")
    suffix = p.suffix.lower()
    if suffix == ".pdf":
        with fitz.open(p) as doc:
            start, end, note = _page_range(pages, doc.page_count)
            parts = []
            for i in range(start - 1, end):
                text = doc[i].get_text("text").strip() or "[no text layer - use render_page to see this page]"
                parts.append(f"--- Page {i + 1} ---\n{text}")
        return _cap("\n\n".join(parts)) + note
    if suffix == ".docx":
        text = docx_text(p)
        return _cap(text) if text else "(no text)"
    if suffix == ".pptx":
        return _cap("\n\n".join(f"--- Slide {s['page']} ---\n{s['text']}" for s in pptx_slides(p)))
    if suffix in (".xlsx", ".ods", ".odp", ".odt"):
        found = xlsx_sheets(p) if suffix == ".xlsx" else odf_pages(p)
        label = "Slide" if suffix == ".odp" else "Sheet" if suffix in (".xlsx", ".ods") else "Page"
        return _cap("\n\n".join(f"--- {label} {s['page']} ---\n{s['text']}" for s in found)) or "(no text)"
    if suffix == ".epub":
        with fitz.open(p) as doc:
            return _cap("\n\n".join(pg.get_text("text").strip() for pg in doc)) or "(no text)"
    if suffix in IMAGE_SUFFIXES:
        if not OCR_ENABLED:
            raise ValueError("OCR is disabled; use render_page to view the image")
        with fitz.open(p) as doc:
            text = ocr(doc[0]).strip()
        return _cap(f"[OCR text of image, may contain errors; render_page shows the original]\n{text}")
    if suffix in TEXT_SUFFIXES:
        return _cap(p.read_text(encoding="utf-8", errors="replace"))
    raise ValueError(f"Unsupported file type {suffix}: PDF, Office, OpenDocument, EPUB, images and text files can be read")


def render_page(path: str, page: int, dpi: int = 110) -> bytes:
    p = safe_path(path)
    suffix = p.suffix.lower()
    if (suffix != ".pdf" and suffix not in IMAGE_SUFFIXES) or not p.is_file():
        raise ValueError(f"Not a PDF or image file: {path}")
    with fitz.open(p) as doc:
        if not 1 <= page <= doc.page_count:
            raise ValueError(f"Page {page} out of range (document has {doc.page_count} pages)")
        pg = doc[page - 1]
        # Clamp dpi so a single call can't produce a huge image; photos/screenshots are capped by pixels
        zoom = max(36, min(dpi, 200)) / 72
        # Huge pages (posters, plans) and photos are capped by pixels instead
        if suffix in IMAGE_SUFFIXES or max(pg.rect.width, pg.rect.height) * zoom > MAX_IMAGE_PX * 2:
            zoom = (MAX_IMAGE_PX if suffix in IMAGE_SUFFIXES else MAX_IMAGE_PX * 2) / max(pg.rect.width, pg.rect.height)
        return pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom)).tobytes("png")
