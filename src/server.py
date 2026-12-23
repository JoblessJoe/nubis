import asyncio
import threading
import time
from fastmcp import FastMCP
from fastmcp.utilities.types import Image
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer
from src import files, write
from src.index import Index, DOC_SUFFIXES
from src.config import (
    log, MCP_TRANSPORT, MCP_HOST, MCP_PORT, BASE_URL, DOCS_DIR,
    GITHUB_CLIENT_ID, GITHUB_CLIENT_SECRET, ALLOWED_USERS, RESCAN_INTERVAL, RESCAN_DEBOUNCE,
    NEXTCLOUD_URL, WRITE_DIRS, OIDC_CONFIG_URL, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET, OIDC_USER_CLAIM,
    OIDC_VERIFY_ID_TOKEN,
)


def _build_auth():
    # Remote mode must never run without auth: the index holds private documents
    if MCP_TRANSPORT == "stdio":
        return None
    from src import auth
    if OIDC_CONFIG_URL:
        if not (OIDC_CLIENT_ID and OIDC_CLIENT_SECRET and BASE_URL):
            raise RuntimeError("OIDC login needs OIDC_CLIENT_ID, OIDC_CLIENT_SECRET and BASE_URL")
        return auth.oidc(
            config_url=OIDC_CONFIG_URL,
            client_id=OIDC_CLIENT_ID,
            client_secret=OIDC_CLIENT_SECRET,
            base_url=BASE_URL,
            verify_id_token=OIDC_VERIFY_ID_TOKEN,
            user_claim=OIDC_USER_CLAIM,
            allowed_users=ALLOWED_USERS,
        )
    if not (GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET and BASE_URL):
        raise RuntimeError("HTTP mode needs BASE_URL plus GITHUB_CLIENT_ID/SECRET or OIDC_CONFIG_URL/CLIENT_ID/SECRET")
    return auth.github(
        client_id=GITHUB_CLIENT_ID,
        client_secret=GITHUB_CLIENT_SECRET,
        base_url=BASE_URL,
        allowed_users=ALLOWED_USERS,
    )


INSTRUCTIONS = """Nubis searches and reads the user's own documents. Paths are relative to the document root.
Start with search_documents (pass folder to stay in one course or project), then read_document with a page
range around a hit. Use render_page for formulas, diagrams, tables or handwriting. Use list_folder/find_files
to browse. Rescans run on their own; check get_ingest_status before calling ingest_new_documents.
If write_file returns a login link, show it to the user and retry after they grant access.
Write with care: these are the user's real files. Never overwrite or delete a file you did not create in this task unless the user asked for that exact file. Read before you edit. Prefer a new file name over overwrite=True. Delete only clearly outdated files you wrote (for example old memory or plan versions), and say what you deleted."""

mcp = FastMCP("Nubis", instructions=INSTRUCTIONS, auth=_build_auth())
index = Index()


# --- Semantic search over the index ---

@mcp.tool()
async def search_documents(query: str, top_k: int = 5, folder: str | None = None) -> str:
    """
    Semantic search over the indexed documents. Returns relevant passages with file path and page.

    Args:
        query: Question or topic to search for
        top_k: Number of results (default: 5)
        folder: Only search documents in this folder (optional, see list_documents)
    """
    return await asyncio.to_thread(index.search, query, top_k, folder)

@mcp.tool()
async def cross_topic_search(query: str, folders: list[str], top_k_per_folder: int = 3) -> str:
    """Search one topic in several folders at once, to connect concepts across subjects."""
    parts = [f"=== {f} ===\n" + await asyncio.to_thread(index.search, query, top_k_per_folder, f) for f in folders]
    return "\n".join(parts)

@mcp.tool()
async def list_documents(filter: str = "") -> str:
    """List all indexed documents. filter matches any part of the path, e.g. a folder name."""
    return await asyncio.to_thread(index.list_documents, filter)

@mcp.tool()
async def get_index_stats() -> str:
    """Index statistics: number of files and chunks indexed."""
    return await asyncio.to_thread(index.stats)

@mcp.tool()
async def ingest_new_documents(path: str = "", force_reindex: bool = False) -> str:
    """
    Start a background scan for new or changed documents (normally automatic).
    Returns at once; check progress with get_ingest_status.
    """
    # A running scan holds the lock; waiting on it (on the event loop) froze the whole server
    if index.lock.locked():
        return "A scan is already running; new files will be picked up by it or the next one."
    threading.Thread(target=index.ingest, args=(path, force_reindex), daemon=True).start()
    return "Scan started in the background. Check progress with get_ingest_status."

@mcp.tool()
async def get_ingest_status() -> str:
    """Status of the current or last scan: running/finished, files processed and pending, and which files failed."""
    s = index.status
    state = "running" if s["running"] else "finished"
    return (f"Scan {state}: {s['done']}/{s['total']} files processed, {s['total'] - s['done']} pending "
            f"({s['new']} new, {s['skipped']} unchanged, {s['errors']} errors)."
            + "".join(f"\nFailed: {f}" for f in s["failed"][:50]))


# --- Direct read-only file access below the document root ---

@mcp.tool()
async def list_folder(path: str = "", recursive: bool = False, max_depth: int = 3) -> str:
    """
    List files and folders below the document root. Folders end with "/", files show size and date.

    Args:
        path: Folder relative to the root ("" = root)
        recursive: Include subfolders
        max_depth: Depth limit when recursive
    """
    return await asyncio.to_thread(files.list_folder, path, recursive, max_depth)

@mcp.tool()
async def read_document(path: str, pages: str = "") -> str:
    """
    Read a file's full text. PDF pages are separated by "--- Page N ---".
    Supports PDF, DOCX, PPTX, text files (.txt, .md, .csv, .py, ...) and images (OCR, slow).

    Args:
        path: File path relative to the root
        pages: PDF pages, e.g. "3" or "1-10" (default: all, at most the first 50)
    """
    return await asyncio.to_thread(files.read_document, path, pages)

@mcp.tool()
async def render_page(path: str, page: int, dpi: int = 110) -> Image:
    """Show one PDF page or an image file (png, jpg, ...) as a PNG, to see diagrams and figures. page starts at 1."""
    return Image(data=await asyncio.to_thread(files.render_page, path, page, dpi), format="png")

@mcp.tool()
async def find_files(pattern: str, path: str = "") -> str:
    """Find files by glob, e.g. "*Sheet*" (any subfolder) or "**/*.pdf", below the root or path."""
    return await asyncio.to_thread(files.find_files, pattern, path)


# --- Writing, only below WRITE_DIRS, uploaded through Nextcloud ---

if WRITE_DIRS and NEXTCLOUD_URL:
    @mcp.tool()
    async def connect_nextcloud() -> str:
        """
        Connect Nubis to Nextcloud so it can save files. Returns a link: the user opens it and clicks
        "Grant access". Only needed once (or after access was revoked in Nextcloud).
        """
        if write.connected():
            return "Already connected to Nextcloud."
        link = await asyncio.to_thread(write.connect)
        return f"Ask the user to open this link and grant access (valid 20 minutes):\n{link}"

    @mcp.tool()
    async def write_file(path: str, content: str, overwrite: bool = False) -> str:
        """
        Save a text file (.md, .txt, .tex, .py, .ipynb, .json, .csv, .yaml, .html, .sql, ... or .docx). Allowed only below the folders the user enabled for writing.
        Missing folders are created. For .docx, content is plain text; lines starting with "#" become headings.

        Args:
            path: File path relative to the root
            content: Full file content
            overwrite: Replace an existing file (Nextcloud keeps the old version). Only for files you wrote yourself or the user named
        """
        return await asyncio.to_thread(write.write_file, path, content, overwrite)

    @mcp.tool()
    async def edit_file(path: str, old: str, new: str) -> str:
        """
        Replace one exact text passage in an existing text file, .docx, .pptx or .xlsx (old must occur exactly once; in Office files within one paragraph or cell, formatting and images are kept).
        Read the file first with read_document.
        """
        return await asyncio.to_thread(write.edit_file, path, old, new)

    @mcp.tool()
    async def upload_file(path: str, content_base64: str, overwrite: bool = False) -> str:
        """
        Upload a binary file (.pdf, .png, .jpg, .xlsx, .pptx, .zip, or any text type) given as base64. Max 20 MB.
        For text and code files (.py, .md, .json, ...) use write_file instead. Be careful with overwrite=True.
        """
        return await asyncio.to_thread(write.upload_file, path, content_base64, overwrite)

    @mcp.tool()
    async def make_folder(path: str) -> str:
        """Create a folder (and missing parents) below the write folders. Does nothing if it exists."""
        return await asyncio.to_thread(write.make_folder, path)

    @mcp.tool()
    async def delete_file(path: str) -> str:
        """Delete one .md, .txt, .tex or .docx file below the write folders. Goes to the Nextcloud trash. Be careful: only delete files you created or the user named, and tell the user which one."""
        return await asyncio.to_thread(write.delete_file, path)


# --- Rescans ---
# File-change events mark the index dirty; a rescan runs once the folder has been quiet for
# RESCAN_DEBOUNCE s (disks are awake from the write anyway). No timed tree walks, so NAS disks
# can spin down. A full rescan still runs at startup and every RESCAN_INTERVAL s.

last_change = None


class ChangeHandler(FileSystemEventHandler):
    def on_any_event(self, event):
        global last_change
        if event.event_type in ("opened", "closed_no_write"):
            return
        paths = [event.src_path, getattr(event, "dest_path", "") or ""]
        if event.is_directory or any(p.lower().endswith(DOC_SUFFIXES) for p in paths):
            last_change = time.monotonic()


def rescan_loop():
    global last_change
    last_full = None
    while True:
        now = time.monotonic()
        changed = last_change is not None and now - last_change >= RESCAN_DEBOUNCE
        if changed or last_full is None or now - last_full >= RESCAN_INTERVAL:
            last_change = None
            try:
                index.ingest()
            except Exception as e:
                log(f"Rescan failed: {e}")
            last_full = now  # every scan walks the whole tree
        time.sleep(5)


def main():
    observer = Observer()
    observer.schedule(ChangeHandler(), DOCS_DIR, recursive=True)
    observer.start()
    # Scans run in a thread so the MCP handshake is answered right away
    # (scanning before mcp.run() made Claude time out on large folders)
    threading.Thread(target=rescan_loop, daemon=True).start()
    if MCP_TRANSPORT == "stdio":
        mcp.run()
    else:
        log(f"Starting MCP server on {MCP_HOST}:{MCP_PORT} ({BASE_URL})...")
        mcp.run(transport="http", host=MCP_HOST, port=MCP_PORT)


if __name__ == "__main__":
    main()
