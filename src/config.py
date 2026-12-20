import os
import sys
from functools import partial
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", "data"))
DOCS_DIR = os.environ.get("DOCS_DIR", str(DATA_DIR / "docs"))
METADATA_DIR = os.environ.get("METADATA_DIR", str(DATA_DIR / "metadata"))

# Remote (HTTP) mode. Without MCP_TRANSPORT=http the server keeps the local stdio behaviour.
MCP_TRANSPORT = os.environ.get("MCP_TRANSPORT", "stdio")
MCP_HOST = os.environ.get("MCP_HOST", "0.0.0.0")
MCP_PORT = int(os.environ.get("MCP_PORT", "8000"))
BASE_URL = os.environ.get("BASE_URL")  # public URL, e.g. https://mcp.example.com

# Login: GitHub OAuth, or any OpenID Connect provider when OIDC_CONFIG_URL is set.
# Only users listed in ALLOWED_USERS (GitHub logins, or values of OIDC_USER_CLAIM) may use the server.
GITHUB_CLIENT_ID = os.environ.get("GITHUB_CLIENT_ID")
GITHUB_CLIENT_SECRET = os.environ.get("GITHUB_CLIENT_SECRET")
# e.g. https://auth.example.com/application/o/nubis/.well-known/openid-configuration
OIDC_CONFIG_URL = os.environ.get("OIDC_CONFIG_URL")
OIDC_CLIENT_ID = os.environ.get("OIDC_CLIENT_ID")
OIDC_CLIENT_SECRET = os.environ.get("OIDC_CLIENT_SECRET")
OIDC_USER_CLAIM = os.environ.get("OIDC_USER_CLAIM", "email")
# Providers with opaque (non-JWT) access tokens, e.g. Google, need the id_token checked instead
OIDC_VERIFY_ID_TOKEN = os.environ.get("OIDC_VERIFY_ID_TOKEN", "false").lower() == "true"
# ALLOWED_GITHUB_USERS is the old name and still read
ALLOWED_USERS = {
    u.strip().lower()
    for u in os.environ.get("ALLOWED_USERS", os.environ.get("ALLOWED_GITHUB_USERS", "")).split(",") if u.strip()
}

# Comma-separated folders (relative to DOCS_DIR) that are never indexed, e.g. personal paperwork
EXCLUDE_DIRS = [d.strip().strip("/") for d in os.environ.get("EXCLUDE_DIRS", "").split(",") if d.strip()]

# Nextcloud links in search hits: the server URL and where DOCS_DIR sits in the user's files (e.g. /UNI).
# Nextcloud can't open a file by path, so the link opens the file's folder. Empty URL: no links.
NEXTCLOUD_URL = os.environ.get("NEXTCLOUD_URL", "").rstrip("/")
NEXTCLOUD_DIR = os.environ.get("NEXTCLOUD_DIR", "/").strip("/")

# Folders (relative to DOCS_DIR) agents may write to, comma-separated; "/" means everywhere.
# Empty: no write tools. Writes go through Nextcloud WebDAV, so NEXTCLOUD_URL/NEXTCLOUD_DIR must be set.
WRITE_DIRS = [d.strip().strip("/") for d in os.environ.get("WRITE_DIRS", "").split(",") if d.strip()]

# OCR for pages without a text layer (scans, handwriting) via a vision model in Ollama
OCR_ENABLED = os.environ.get("OCR_ENABLED", "false").lower() == "true"
OCR_MODEL = os.environ.get("OCR_MODEL", "qwen2.5vl:7b")
# Longest side of a page or image sent to the OCR model, in pixels
OCR_MAX_PX = int(os.environ.get("OCR_MAX_PX", "1600"))
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
OCR_MIN_CHARS = int(os.environ.get("OCR_MIN_CHARS", "20"))
# Figure descriptions: pages with text and a large image get a short description from the same
# vision model, so diagrams become searchable. Slow (one model call per such page), so opt-in.
FIGURES_ENABLED = os.environ.get("FIGURES_ENABLED", "false").lower() == "true"
FIGURE_MIN_AREA = float(os.environ.get("FIGURE_MIN_AREA", "0.1"))  # share of the page; skips logos/icons

# Rescans run only after file-change events (quiet for RESCAN_DEBOUNCE seconds),
# plus a full safety rescan every RESCAN_INTERVAL seconds. Periodic tree walks wake NAS disks.
RESCAN_INTERVAL = int(os.environ.get("RESCAN_INTERVAL", "86400"))
RESCAN_DEBOUNCE = int(os.environ.get("RESCAN_DEBOUNCE", "60"))

# stdout carries the MCP protocol in stdio mode, so logs go to stderr
log = partial(print, file=sys.stderr, flush=True)

if "" in WRITE_DIRS:
    log("WARNING: WRITE_DIRS=/ lets agents edit and delete everything; prefer a dedicated folder, e.g. WRITE_DIRS=AI-outbox")
