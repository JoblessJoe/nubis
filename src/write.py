import base64
import io
import json
import os
import posixpath
import re
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import quote, urlencode
from xml.sax.saxutils import escape, unescape
from src.config import METADATA_DIR, NEXTCLOUD_DIR, NEXTCLOUD_URL, WRITE_DIRS, log
from src.files import safe_path

# Agents write by uploading through Nextcloud WebDAV, so Nextcloud keeps versions and syncs the file.
# The app password comes from Nextcloud's Login Flow v2 and is never returned by a tool.
# It opens the whole account, so the WRITE_DIRS check below is the sandbox.
TEXT_SUFFIXES = (".md", ".txt", ".tex", ".py", ".ipynb", ".json", ".csv", ".tsv", ".yaml", ".yml",
                 ".toml", ".html", ".css", ".js", ".ts", ".sql", ".sh", ".bib", ".rst")
WRITE_SUFFIXES = TEXT_SUFFIXES + (".docx",)
BINARY_SUFFIXES = (".pdf", ".png", ".jpg", ".jpeg", ".xlsx", ".pptx", ".zip")  # only via upload_file
MAX_UPLOAD = 20 * 1024 * 1024
AUTH_FILE = Path(METADATA_DIR).parent / "nextcloud.json"
LOGIN_TIMEOUT = 20 * 60  # Nextcloud drops the poll token after 20 min


def writable(path: str, suffixes: tuple | None = WRITE_SUFFIXES) -> str:
    """Path relative to the root, if it lies inside WRITE_DIRS and has an allowed type (None: a folder)."""
    rel = posixpath.normpath(path.strip().strip("/"))
    if rel == "." or rel.split("/")[0] == "..":
        raise ValueError(f"Invalid path: {path}")
    if not any(d == "" or rel.startswith(d + "/") for d in WRITE_DIRS):
        raise ValueError(f"Writing is only allowed below: {', '.join(d + '/' for d in WRITE_DIRS)}")
    if suffixes and not rel.lower().endswith(suffixes):
        raise ValueError(f"Only {', '.join(suffixes)} files can be written here")
    safe_path(rel)  # EXCLUDE_DIRS and symlinks out of the root
    return rel


# --- Login Flow v2: the user clicks "Grant access", Nubis receives an app password ---

def _post(url: str, data: bytes = b"") -> dict:
    req = urllib.request.Request(url, data=data, method="POST", headers={"User-Agent": "Nubis"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def connect() -> str:
    flow = _post(f"{NEXTCLOUD_URL}/index.php/login/v2")
    threading.Thread(target=_poll, args=(flow["poll"],), daemon=True).start()
    return flow["login"]


def _poll(poll: dict):
    deadline = time.monotonic() + LOGIN_TIMEOUT
    while time.monotonic() < deadline:
        time.sleep(3)
        try:
            creds = _post(poll["endpoint"], urlencode({"token": poll["token"]}).encode())
        except urllib.error.HTTPError as e:
            if e.code == 404:  # not granted yet
                continue
            log(f"Nextcloud login failed: {e}")
            return
        except OSError as e:
            log(f"Nextcloud login poll error: {e}")
            continue
        fd = os.open(AUTH_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"user": creds["loginName"], "password": creds["appPassword"]}, f)
        log(f"Connected to Nextcloud as {creds['loginName']}")
        return
    log("Nextcloud login timed out")


def connected() -> bool:
    return AUTH_FILE.is_file()


# --- WebDAV ---

def _dav(method: str, rel: str, body: bytes | None = None):
    try:
        creds = json.loads(AUTH_FILE.read_text())
    except FileNotFoundError:
        raise ValueError("Not connected to Nextcloud yet: call connect_nextcloud first") from None
    path = posixpath.join(NEXTCLOUD_DIR, rel)
    url = f"{NEXTCLOUD_URL}/remote.php/dav/files/{quote(creds['user'])}/{quote(path)}"
    token = base64.b64encode(f"{creds['user']}:{creds['password']}".encode()).decode()
    req = urllib.request.Request(url, data=body, method=method,
                                 headers={"Authorization": f"Basic {token}", "User-Agent": "Nubis"})
    try:
        with urllib.request.urlopen(req, timeout=60):
            pass
    except urllib.error.HTTPError as e:
        if e.code == 401:  # app password revoked in Nextcloud: forget it so the user can reconnect
            AUTH_FILE.unlink(missing_ok=True)
            raise ValueError("Nextcloud access was revoked: call connect_nextcloud again") from None
        raise


def _mkdirs(rel: str):
    parts = rel.split("/")
    for n in range(1, len(parts) + 1):
        folder = "/".join(parts[:n])
        if not safe_path(folder).is_dir():
            _dav("MKCOL", folder)


def _upload(rel: str, body: bytes):
    _mkdirs(posixpath.dirname(rel)) if "/" in rel else None
    _dav("PUT", rel, body)


def docx_bytes(text: str) -> bytes:
    # ponytail: plain paragraphs, "#" lines become bold headings; python-docx if real styles are needed
    paras = []
    for line in text.split("\n"):
        heading = line.startswith("#")
        rpr = '<w:rPr><w:b/><w:sz w:val="32"/></w:rPr>' if heading else ""
        t = escape(line.lstrip("#").strip() if heading else line)
        paras.append(f'<w:p><w:r>{rpr}<w:t xml:space="preserve">{t}</w:t></w:r></w:p>')
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/'
                   'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Target="word/document.xml" Type="http://schemas.openxmlformats.org/'
                   'officeDocument/2006/relationships/officeDocument"/></Relationships>')
        z.writestr("word/document.xml", f'<w:document xmlns:w="{w}"><w:body>{"".join(paras)}</w:body></w:document>')
    return buf.getvalue()


# Office files are zips of XML: (part regex, paragraph regex, text-node tag) per format
OOXML = {
    ".docx": (r"word/(document|header\d*|footer\d*)\.xml", r"<w:p[ >].*?</w:p>", "w:t"),
    ".pptx": (r"ppt/slides/slide\d+\.xml", r"<a:p[ >].*?</a:p>", "a:t"),
    ".xlsx": (r"xl/sharedStrings\.xml", r"<si>.*?</si>", "t"),  # cell text lives in shared strings
}


def ooxml_replace(data: bytes, suffix: str, old: str, new: str) -> bytes:
    """Replace one passage in a .docx/.pptx/.xlsx, keeping styles, images and other parts.
    Matches inside one paragraph (or cell), even across runs."""
    part_re, para_re, tag = OOXML[suffix]
    para, run = re.compile(para_re, re.S), re.compile(rf"<{tag}(?: [^>]*)?>([^<]*)</{tag}>")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        parts = [(i, z.read(i.filename)) for i in z.infolist()]
    hit = lambda n: re.fullmatch(part_re, n)
    count = sum(unescape("".join(run.findall(p))).count(old)
                for i, c in parts if hit(i.filename) for p in para.findall(c.decode("utf-8")))
    if count != 1:
        raise ValueError(f"old text found {count} times; it must match exactly once (within one paragraph or cell)")

    def fix(m):
        p = m.group(0)
        ts = list(run.finditer(p))
        texts = [unescape(t.group(1)) for t in ts]
        i = "".join(texts).find(old)
        if i < 0:
            return p
        j, pos, out, placed = i + len(old), 0, [], False
        for tx in texts:
            lo, hi = min(max(i - pos, 0), len(tx)), min(max(j - pos, 0), len(tx))
            ins = new if not placed and i < pos + len(tx) else ""
            placed = placed or i < pos + len(tx)
            out.append(tx[:lo] + ins + tx[hi:])
            pos += len(tx)
        res, last = [], 0
        for t, tx in zip(ts, out):
            res.append(p[last:t.start()] + f'<{tag} xml:space="preserve">{escape(tx)}</{tag}>')
            last = t.end()
        return "".join(res) + p[last:]

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for info, c in parts:
            z.writestr(info, para.sub(fix, c.decode("utf-8")).encode("utf-8") if hit(info.filename) else c)
    return buf.getvalue()


def write_file(path: str, content: str, overwrite: bool = False) -> str:
    rel = writable(path)
    if safe_path(rel).exists() and not overwrite:
        raise ValueError(f"{rel} exists; pass overwrite=True (Nextcloud keeps the old version)")
    body = docx_bytes(content) if rel.lower().endswith(".docx") else content.encode()
    _upload(rel, body)
    return f"Saved {rel} ({len(body)} bytes)."


def edit_file(path: str, old: str, new: str) -> str:
    rel = writable(path)
    p = safe_path(rel)
    if not p.is_file():
        raise ValueError(f"Not a file: {rel}")
    suffix = posixpath.splitext(rel.lower())[1]
    if suffix in OOXML:
        _upload(rel, ooxml_replace(p.read_bytes(), suffix, old, new))
        return f"Edited {rel}."
    text = p.read_text(encoding="utf-8")
    count = text.count(old)
    if count != 1:
        raise ValueError(f"old text found {count} times; it must match exactly once")
    _upload(rel, text.replace(old, new).encode())
    return f"Edited {rel}."


def delete_file(path: str) -> str:
    rel = writable(path)
    if not safe_path(rel).is_file():
        raise ValueError(f"Not a file: {rel}")
    _dav("DELETE", rel)  # lands in the Nextcloud trash, so it can be restored
    return f"Deleted {rel} (restorable from the Nextcloud trash)."


def upload_file(path: str, content_base64: str, overwrite: bool = False) -> str:
    rel = writable(path, BINARY_SUFFIXES + TEXT_SUFFIXES)
    if safe_path(rel).exists() and not overwrite:
        raise ValueError(f"{rel} exists; pass overwrite=True (Nextcloud keeps the old version)")
    try:
        body = base64.b64decode(content_base64, validate=True)
    except ValueError:
        raise ValueError("content_base64 is not valid base64") from None
    if len(body) > MAX_UPLOAD:
        raise ValueError(f"File too large (max {MAX_UPLOAD // 2**20} MB)")
    _upload(rel, body)
    return f"Uploaded {rel} ({len(body)} bytes)."


def make_folder(path: str) -> str:
    rel = writable(path, None)
    _mkdirs(rel)
    return f"Folder {rel} is ready."
