<div align="center">

<img src="assets/nubis.svg" width="96" alt="Nubis logo">

# Nubis

**Your own documents, searchable from Claude. Self-hosted, private, no cloud upload.**

Nubis is a remote [MCP](https://modelcontextprotocol.io) server. It indexes a folder on your server (for example your Nextcloud files) and lets Claude, or any MCP client, search, read and view it. It can also write to folders you choose.

[Quick install](#quick-install) · [Features](#features) · [For AI agents](#for-ai-agents) · [Configuration](#configuration) · [Contributing](#contributing) · [License](#license)

![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue)
![MCP](https://img.shields.io/badge/MCP-remote%20server-8A2BE2)
![Docker](https://img.shields.io/badge/runs%20on-Docker-2496ED)

</div>

---

## Features

| | |
|---|---|
| 🔎 **Hybrid search** | Multilingual embeddings plus BM25 keywords (exact terms, codes, "Theorem 3.2"), re-ranked by a cross-encoder. Runs locally, GPU optional. |
| 📄 **Many formats** | PDF, DOCX, PPTX, XLSX, ODT/ODP/ODS, EPUB, Markdown, CSV, LaTeX and text. Photos and scans too when OCR is on. |
| ✍️ **OCR for scans and handwriting** | A local vision model (Ollama, `qwen2.5vl`) reads pages without a text layer. It can also describe diagrams so they become searchable. |
| 👀 **Read and view** | Full text of any file, and PDF pages or images as pictures, so Claude sees formulas and figures. |
| 🔄 **Stays in sync** | Rescans on file changes, drops deleted files, skips unchanged ones without reading them, so NAS disks can sleep. |
| 🔗 **Nextcloud links** | Each search hit links to its folder in Nextcloud Files. |
| 📝 **Optional writing** | Agents can save notes to folders you allow, through Nextcloud WebDAV with version history. They can never delete. |
| 🔒 **Private by default** | Read-only mount. Login with GitHub or any OpenID Connect provider plus an allowlist. In HTTP mode the server won't start without auth. |

## Quick install

You need **Docker**, a **public HTTPS URL** that reaches the server (a reverse proxy, or a tunnel such as Cloudflare Tunnel) and a **GitHub account** (or your own OIDC provider).

**1. Create a GitHub OAuth App** under GitHub → Settings → Developer settings → OAuth Apps:

| Field | Value |
|---|---|
| Homepage URL | `https://mcp.example.com` |
| Authorization callback URL | `https://mcp.example.com/auth/callback` |

**2. Configure and start:**

```sh
git clone https://github.com/JoblessJoe/nubis && cd nubis
cp .env.example .env
# edit .env: DOCS_PATH, BASE_URL, GITHUB_CLIENT_ID, GITHUB_CLIENT_SECRET, ALLOWED_USERS
docker compose up -d --build
docker compose logs -f nubis
```

**3. Expose it:** point your proxy or tunnel at `127.0.0.1:8770`.

**4. Connect Claude:** Settings → Connectors → *Add custom connector*, enter `https://mcp.example.com/mcp`, and log in.

The first scan indexes everything in the background. Ask Claude *"what's the ingest status?"* to see progress.

<details>
<summary><b>Use your own OpenID Connect provider instead of GitHub</b></summary>

Works with Authentik, Keycloak, Authelia, Pocket ID, Google and others. Create a confidential client with the redirect URI `https://mcp.example.com/auth/callback`, then set the following in `.env`:

```sh
OIDC_CONFIG_URL=https://auth.example.com/.well-known/openid-configuration
OIDC_CLIENT_ID=...
OIDC_CLIENT_SECRET=...
ALLOWED_USERS=you@example.com      # values of OIDC_USER_CLAIM (default: email)
#OIDC_VERIFY_ID_TOKEN=true         # for providers with opaque access tokens, e.g. Google
```

Unverified email addresses are rejected.
</details>

<details>
<summary><b>NVIDIA GPU</b></summary>

With the NVIDIA container toolkit installed, uncomment `COMPOSE_FILE` and `GPU_ID` in `.env`. Compose then uses the `:cuda` image (larger, with CUDA) instead of the CPU-only `:latest`. Embeddings and OCR run on the GPU, and 6 GB of VRAM is enough for both.
</details>

<details>
<summary><b>OCR for scans, handwriting and photos</b></summary>

Set `OCR_ENABLED=true` and pull the model once:

```sh
docker compose exec ocr ollama pull qwen2.5vl:3b
```

PDF pages with almost no text layer but an image, plus image files, then go to the vision model. This is slow on CPU.

With `FIGURES_ENABLED=true`, PDF pages that have text and a large image (at least `FIGURE_MIN_AREA`, default 10% of the page) also get a short description of the figure. Logos and repeating template images are skipped, and so are plots drawn as vector graphics. Files indexed before you turn this on need `ingest_new_documents(force_reindex=True)`.
</details>

<details>
<summary><b>Nextcloud</b></summary>

Mount the user's files folder, e.g. `DOCS_PATH=/var/www/nextcloud/data/<user>/files`. The container runs as uid 33 (`www-data`), so it can read Nextcloud's data. Use `EXCLUDE_DIRS` for folders Claude must never see. Set `NEXTCLOUD_URL` and `NEXTCLOUD_DIR` to get a link to each hit's folder.
</details>

<details>
<summary><b>Letting agents write files</b></summary>

Set `WRITE_DIRS` to a dedicated folder (e.g. `AI-outbox`; recommended, so a prompt-injected document can only damage that folder. `/` allows everything below `NEXTCLOUD_DIR` and logs a warning) and `NEXTCLOUD_URL` to let agents save text and code files (`.md`, `.txt`, `.tex`, `.py`, `.json`, `.csv`, `.docx` and more). Binary files (`.pdf`, images, `.xlsx`, `.pptx`, `.zip`, max 20 MB) go through `upload_file` as base64, and `make_folder` creates folders. Nubis uploads through Nextcloud's WebDAV, so Nextcloud sees the file at once, keeps old versions and syncs it. The tool descriptions tell agents to be careful: read before editing, prefer new file names over overwriting, and only delete files they created or you named. The docs mount stays read-only.

Setup happens in the chat: the agent calls `connect_nextcloud` and shows a link, you click "Grant access", and Nubis stores the app password in `state/nextcloud.json`. That password opens the whole account, so Nubis only writes below `WRITE_DIRS` (never in `EXCLUDE_DIRS`) and only deletes files you could write (they go to the Nextcloud trash). Revoke it any time under Nextcloud Settings → Security. For a hard limit, connect a separate Nextcloud user that only has your project folders shared.
</details>

<details>
<summary><b>Local use without a server (stdio)</b></summary>

Without `MCP_TRANSPORT=http`, Nubis speaks MCP over stdio and needs no auth, e.g. for Claude Desktop. With Docker:

```json
{
  "mcpServers": {
    "nubis": {
      "command": "docker",
      "args": ["run", "-i", "--rm", "-v", "/path/to/documents:/docs:ro", "-v", "nubis-state:/state",
               "ghcr.io/joblessjoe/nubis:latest"]
    }
  }
}
```

Or from a checkout with uv:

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
</details>

## For AI agents

### Using Nubis

Paths are always relative to the document root, e.g. `Physics/Lecture 3.pdf`.

1. **Start with `search_documents`** for any question about the user's documents. Pass `folder` to stay inside one course or project. Hits show the file, page, a snippet and a Nextcloud link.
2. **Read around the hit** with `read_document(path, pages="12-14")` instead of quoting only the snippet.
3. **Look at the page** with `render_page` when it holds formulas, diagrams, tables or handwriting. The text layer often garbles those.
4. **Browse when search isn't the right tool:** `list_folder` for the tree, `find_files("*.pdf", "Physics")` for globs, `list_documents` for what's indexed.
5. **Compare topics** across folders with `cross_topic_search(query, folders=[...])`.
6. **Missing a new file?** Check `get_ingest_status`. Run `ingest_new_documents(path)` only if the file still isn't indexed after a minute; rescans run on their own.
7. **Writing** (only if `write_file` exists): the first call may return a login link from `connect_nextcloud`. Show it to the user and retry after they grant access. Be careful: these are real files. Read before editing, prefer a new name over `overwrite=True`, delete only files you created or the user named. Use `edit_file` for small changes; `delete_file` moves a file to the Nextcloud trash.

### Installing Nubis for a user

1. Check Docker: `docker compose version`.
2. Clone the repo, run `cp .env.example .env`, and fill in `DOCS_PATH`, `BASE_URL` and the login settings. **Ask the user for secrets; never invent or log them.** Keep `.env` at `chmod 600`.
3. GPU? If `nvidia-smi` works, set `COMPOSE_FILE=compose.yaml:compose.gpu.yaml` and `GPU_ID` (index or UUID from `nvidia-smi -L`).
4. Run `docker compose up -d --build`, then wait for `Scan finished` in `docker compose logs nubis`.
5. The user still has to route the public URL to port `8770` and add the connector in Claude themselves.

| Tool | What it does |
|---|---|
| `search_documents` | Hybrid search, optionally within one folder |
| `cross_topic_search` | One query across several folders |
| `read_document` | Full text of a file or a page range |
| `render_page` | A PDF page or image as PNG |
| `list_folder`, `find_files`, `list_documents` | Browse the tree, glob search, list indexed files |
| `get_index_stats`, `get_ingest_status`, `ingest_new_documents` | Index size, scan progress, manual rescan |
| `connect_nextcloud`, `write_file`, `upload_file`, `make_folder`, `edit_file`, `delete_file` | Save or edit files below `WRITE_DIRS` (only when enabled) |

## Configuration

All settings are environment variables; see [`.env.example`](.env.example) for the common ones and [`src/config.py`](src/config.py) for all of them.

| Variable | Default | |
|---|---|---|
| `DOCS_PATH` | | Host folder with your documents, mounted read-only |
| `EXCLUDE_DIRS` | | Folders that are never indexed or readable, comma-separated |
| `ALLOWED_USERS` | | GitHub logins or OIDC claim values allowed in |
| `EMBEDDING_MODEL` | `paraphrase-multilingual-mpnet-base-v2` | Baked into the image at build time (build arg of the same name) |
| `RERANK_MODEL` | `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` | Cross-encoder that re-orders hits; empty disables it |
| `RESCAN_DEBOUNCE` | `60` | Seconds of quiet after a file change before a rescan |
| `RESCAN_INTERVAL` | `86400` | Full safety rescan interval in seconds |

Rebuilding locally? This skips compressing the image, which is most of the build time. Add `--build-arg TORCH_INDEX=https://download.pytorch.org/whl/cu126` and the name `nubis:cuda` for the GPU image:

```sh
docker build --output type=image,name=ghcr.io/joblessjoe/nubis:latest,compression=uncompressed,force-compression=true,unpack=true .
```

## Contributing

Issues and pull requests are welcome. For anything bigger than a small fix, open an issue first so we can agree on the approach.

```sh
uv sync
uv run pytest      # tests
uv run ruff check  # lint
```

Keep changes small and focused, add a test for new behaviour, and describe what you tested in the PR. Report security problems privately through GitHub's "Report a vulnerability" button, not in a public issue.

## License

[AGPL-3.0](LICENSE). Want to use Nubis under different terms? Commercial licenses are available on request: open an issue or contact the author.
