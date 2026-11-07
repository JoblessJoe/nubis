# <img src="assets/nubis.svg" width="48" align="center" alt=""> Nubis

Use the documents on your own server from Claude. Nubis is a remote MCP server that indexes a folder (for example your Nextcloud files) and gives Claude semantic search and read access to it, plus optional writing to folders you choose.

- **Hybrid search** over PDF, Office (DOCX, PPTX, XLSX), OpenDocument, EPUB, Markdown, CSV and LaTeX files, plus photos and scans when OCR is on: multilingual embeddings plus BM25 keywords (exact terms, codes, "Theorem 3.2"), runs locally (GPU optional)
- **OCR for scans and handwriting** with a local vision model (Ollama, `qwen2.5vl`)
- **Read and view files**: full text of PDF, DOCX, PPTX, text and code files; PDF pages and images as pictures, so Claude sees diagrams
- **Stays in sync**: rescans on file changes, purges deleted files, skips unchanged files without reading them (NAS disks can sleep)
- **Read-only mount**, no WebDAV or Nextcloud credentials needed
- **Private by default**: GitHub or any OpenID Connect login (Authentik, Keycloak, Authelia, Google ...) with an allowlist; the server refuses to start in HTTP mode without it

## Quick start (Docker Compose)

You need Docker, a public HTTPS URL that reaches the server (reverse proxy or a tunnel such as Cloudflare Tunnel), and a GitHub account (or your own OpenID Connect provider, see below).

1. Create a GitHub OAuth App (GitHub → Settings → Developer settings → OAuth Apps):
   - Homepage URL: `https://mcp.example.com`
   - Callback URL: `https://mcp.example.com/auth/callback`
2. Configure and start:
   ```sh
   git clone https://github.com/JoblessJoe/nubis && cd nubis
   cp .env.example .env   # set DOCS_PATH, BASE_URL, GITHUB_*, ALLOWED_USERS
   docker compose up -d --build
   docker compose logs -f nubis
   ```
3. Point your proxy or tunnel at `127.0.0.1:8770`.
4. In Claude, add a custom connector with the URL `https://mcp.example.com/mcp` and log in with GitHub.

Rebuilding locally? This skips compressing the ~5 GB image, which is most of the build time:
`docker build --output type=image,name=ghcr.io/joblessjoe/nubis:latest,compression=uncompressed,force-compression=true,unpack=true .`

**OpenID Connect instead of GitHub:** create a confidential client with the redirect URI `https://mcp.example.com/auth/callback`, then set `OIDC_CONFIG_URL` (the provider's `.well-known/openid-configuration` URL), `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET`. `ALLOWED_USERS` then lists values of `OIDC_USER_CLAIM` (default `email`; unverified emails are rejected). Providers with opaque access tokens, such as Google, also need `OIDC_VERIFY_ID_TOKEN=true`.

The first scan indexes everything in the background; ask Claude for `get_ingest_status` to see progress.

### GPU

With an NVIDIA GPU and the NVIDIA container toolkit, uncomment `COMPOSE_FILE` and `GPU_ID` in `.env`. Embeddings and OCR then run on the GPU. 6 GB of VRAM is enough for both.

### OCR

Set `OCR_ENABLED=true` and pull the model once:

```sh
docker compose exec ocr ollama pull qwen2.5vl:3b
```

Pages with almost no text layer but an image are then sent to the vision model. This is slow on CPU.

With `FIGURES_ENABLED=true`, PDF pages that have text and a large image (at least `FIGURE_MIN_AREA`, default 10% of the page) also get a short description of the figure, so charts and diagrams are searchable. Logos and template images that repeat on many pages are skipped, and so are plots drawn as vector graphics. Files indexed before you turn it on need `ingest_new_documents(force_reindex=True)`.

### Nextcloud

Mount the user's files folder, e.g. `DOCS_PATH=/var/www/nextcloud/data/<user>/files`. The container runs as uid 33 (`www-data`), so it can read Nextcloud's data. Use `EXCLUDE_DIRS` for folders Claude must never see. Set `NEXTCLOUD_URL` and `NEXTCLOUD_DIR` to get a link to each hit's folder in Nextcloud Files.

### Writing files

Set `WRITE_DIRS` (e.g. `Projects`) and `NEXTCLOUD_URL` to let agents save `.md`, `.txt`, `.tex` and `.docx` files. Nubis uploads through Nextcloud's WebDAV, so Nextcloud sees the file at once, keeps old versions and syncs it. The docs mount stays read-only.

Setup happens in the chat: the agent calls `connect_nextcloud` and shows a link, you click "Grant access", and Nubis stores the app password in `state/nextcloud.json`. That password opens the whole account, so Nubis only writes below `WRITE_DIRS` (never in `EXCLUDE_DIRS`) and never deletes. Revoke it any time under Nextcloud Settings → Security. For a hard limit, connect a separate Nextcloud user that only has your project folders shared.

## Tools

| Tool | What it does |
|---|---|
| `search_documents` | Semantic search, optionally within one folder |
| `cross_topic_search` | One query across several folders |
| `list_documents` | Indexed files, filtered by path |
| `list_folder`, `find_files` | Browse the folder tree, find files by glob |
| `read_document` | Full text of a file or a page range |
| `render_page` | A PDF page or image as PNG |
| `connect_nextcloud`, `write_file`, `edit_file` | Save or edit files below `WRITE_DIRS` (only when enabled) |
| `get_index_stats`, `get_ingest_status`, `ingest_new_documents` | Index size, scan progress, manual rescan |

## Configuration

All settings are environment variables, see [`.env.example`](.env.example) and [`src/config.py`](src/config.py). Useful extras:

| Variable | Default | |
|---|---|---|
| `EMBEDDING_MODEL` | `paraphrase-multilingual-mpnet-base-v2` | Baked into the image at build time (build arg of the same name) |
| `RERANK_MODEL` | `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` | Cross-encoder that re-orders search hits; empty disables it. Baked in like `EMBEDDING_MODEL` |
| `RESCAN_DEBOUNCE` | `60` | Seconds of quiet after a file change before a rescan |
| `RESCAN_INTERVAL` | `86400` | Full safety rescan interval in seconds |

## Local use (stdio)

Without `MCP_TRANSPORT=http`, Nubis speaks MCP over stdio and needs no auth, e.g. for Claude Desktop:

```json
{
  "mcpServers": {
    "nubis": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/nubis", "nubis"],
      "env": { "DOCS_DIR": "/path/to/documents" }
    }
  }
}
```

## Development

```sh
uv sync
uv run pytest
```

## License

[AGPL-3.0](LICENSE). If you want to use Nubis under different terms, commercial licenses are available on request: open an issue or contact the author.
