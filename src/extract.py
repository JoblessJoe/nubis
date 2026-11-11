import base64
import json
import re
import urllib.error
import urllib.request
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
import fitz  # PyMuPDF
from src.config import OCR_ENABLED, OCR_MAX_PX, OCR_MODEL, OLLAMA_URL, OCR_MIN_CHARS, FIGURES_ENABLED, FIGURE_MIN_AREA, log

OCR_PROMPT = (
    "Read this scanned page and write down all of its text as plain text, including handwriting. "
    "Keep the original language. Write formulas inline, e.g. F = m*a or x^2. "
    "Do not add a document preamble, explanations or anything that is not on the page."
)
FIGURE_PROMPT = (
    "Describe the diagrams, charts, photos or drawings on this slide or page in a few sentences: what they "
    "show, their labels, axes and key values. Use the language of the page. Ignore the running text, "
    "logos and decoration. If there is no real figure, answer only: none"
)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
ODF = "{urn:oasis:names:tc:opendocument:xmlns:%s:1.0}"
TEXT_DOCS = (".md", ".txt", ".csv", ".tsv", ".tex")


def extract(path: Path) -> list[dict]:
    """Text per page as [{"text", "page"}], pages without text left out."""
    suffix = path.suffix.lower()
    if suffix == ".pptx":
        return pptx_slides(path)
    if suffix == ".xlsx":
        return xlsx_sheets(path)
    if suffix in (".odt", ".odp", ".ods"):
        return odf_pages(path)
    if suffix == ".docx" or suffix in TEXT_DOCS:
        text = docx_text(path) if suffix == ".docx" else path.read_text(encoding="utf-8", errors="replace").strip()
        # Word and text files have no fixed pages, so the whole document is page 1
        return [{"text": text, "page": 1}] if text else []
    # PDF, EPUB, and images (one page each, so OCR reads them)
    pages = []
    is_image = suffix not in (".pdf", ".epub")  # an opened image reports no embedded images
    with fitz.open(path) as doc:
        template = template_images(doc) if FIGURES_ENABLED else set()
        for n, page in enumerate(doc, 1):
            text = page.get_text("text").strip()
            # Pages without a text layer (scans, handwriting) go through OCR. It raises on
            # failure, so the file counts as an error and is retried on the next scan.
            if len(text) < OCR_MIN_CHARS and OCR_ENABLED and (is_image or page.get_images(full=False)):
                text = ocr(page).strip()
                if text:
                    log(f"OCR {path.name} p{n}: {len(text)} chars")
            elif FIGURES_ENABLED and has_figure(page, template):
                figure = ocr(page, FIGURE_PROMPT).strip()
                if figure and figure.lower().strip(".") != "none":
                    text += f"\n[Figure] {figure}"
                    log(f"Figure {path.name} p{n}: {len(figure)} chars")
            if text:
                pages.append({"text": text, "page": n})
    return pages


def docx_text(path: Path) -> str:
    # docx is zipped XML; w:p covers body paragraphs and table cells in document order
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    paragraphs = []
    for p in root.iter(W + "p"):
        parts = [(t.text or "") if t.tag == W + "t" else "\t" if t.tag == W + "tab" else "\n"
                 for t in p.iter() if t.tag in (W + "t", W + "tab", W + "br")]
        paragraphs.append("".join(parts))
    return "\n".join(paragraphs).strip()


def pptx_slides(path: Path) -> list[dict]:
    # pptx is zipped XML like docx; a:p paragraphs per slide, the slide number is the page
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
        slides = []
        for n in sorted(names, key=lambda n: int(re.search(r"\d+", n)[0])):
            root = ET.fromstring(z.read(n))
            paras = ["".join(t.text or "" for t in para.iter(A + "t")) for para in root.iter(A + "p")]
            text = "\n".join(x for x in paras if x)
            if text:
                slides.append({"text": text, "page": int(re.search(r"\d+", n)[0])})
    return slides


def xlsx_sheets(path: Path) -> list[dict]:
    # xlsx is zipped XML too; one row per line, cells tab-separated, the sheet number is the page
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            shared = ["".join(t.text or "" for t in si.iter(X + "t"))
                      for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(X + "si")]
        sheets = []
        for n in sorted((n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)),
                        key=lambda n: int(re.search(r"\d+", n)[0])):
            rows = []
            for row in ET.fromstring(z.read(n)).iter(X + "row"):
                cells = []
                for c in row.iter(X + "c"):
                    v = c.find(X + "v")
                    if c.get("t") == "s" and v is not None:
                        cells.append(shared[int(v.text)])
                    elif c.get("t") == "inlineStr":
                        cells.append("".join(t.text or "" for t in c.iter(X + "t")))
                    else:
                        cells.append(v.text or "" if v is not None else "")
                if any(cells):
                    rows.append("\t".join(cells))
            if rows:
                sheets.append({"text": "\n".join(rows), "page": int(re.search(r"\d+", n)[0])})
    return sheets


def odf_pages(path: Path) -> list[dict]:
    # OpenDocument: content.xml; slides (odp) and sheets (ods) are pages, a text document (odt) is page 1
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("content.xml"))
    text_ns, table_ns = ODF % "text", ODF % "table"

    def lines(el):
        if el.tag == table_ns + "table":
            return ["\t".join("".join(c.itertext()) for c in row.iter(table_ns + "table-cell"))
                    for row in el.iter(table_ns + "table-row")]
        return ["".join(p.itertext()) for p in el.iter() if p.tag in (text_ns + "p", text_ns + "h")]

    parts = list(root.iter(ODF % "drawing" + "page")) or list(root.iter(table_ns + "table"))
    if path.suffix.lower() == ".odt" or not parts:
        parts = [root]
    pages = []
    for n, part in enumerate(parts, 1):
        text = "\n".join(x for x in lines(part) if x.strip()).strip()
        if text:
            pages.append({"text": text, "page": n})
    return pages


def template_images(doc) -> set[int]:
    # Images on more than two pages are slide template art (logos, backgrounds), not figures
    seen = {}
    for page in doc:
        for xref in {img[0] for img in page.get_images(full=False)}:
            seen[xref] = seen.get(xref, 0) + 1
    return {x for x, count in seen.items() if count > 2}


def has_figure(page, template: set[int]) -> bool:
    # ponytail: raster images only; plots drawn as vector graphics are not detected
    area = abs(page.rect)
    return any(info["xref"] not in template and abs(fitz.Rect(info["bbox"]) & page.rect) >= FIGURE_MIN_AREA * area
               for info in page.get_image_info(xrefs=True))


def ocr(page, prompt: str = OCR_PROMPT) -> str:
    # 150 dpi is enough for the vision model; the long side is capped so big photos and screenshots
    # aren't upscaled into thousands of image tokens
    zoom = min(150 / 72, OCR_MAX_PX / max(page.rect.width, page.rect.height))
    png = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom)).tobytes("png")
    body = json.dumps({
        "model": OCR_MODEL,
        "prompt": prompt,
        "images": [base64.b64encode(png).decode()],
        "stream": False,
        "options": {"temperature": 0, "num_predict": 2048, "repeat_penalty": 1.15},
    }).encode()
    req = urllib.request.Request(
        f"{OLLAMA_URL}/api/generate", data=body, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=600) as resp:
            return json.loads(resp.read())["response"]
    except urllib.error.HTTPError as e:
        # On pictures without text (plots, photos) the model can loop; Ollama aborts it. Not worth a retry.
        if b"repeat limit" in e.read():
            return ""
        raise
