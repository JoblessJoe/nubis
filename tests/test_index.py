import zipfile
import fitz
import pytest
from src import index as index_mod
from src.extract import extract


def write_pdf(path, *pages):
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    for text in pages:
        doc.new_page().insert_textbox(fitz.Rect(50, 50, 550, 800), text)
    doc.save(path)


def test_extract_pdf(tmp_path):
    write_pdf(tmp_path / "a.pdf", "first page", "second page")
    assert extract(tmp_path / "a.pdf") == [{"text": "first page", "page": 1}, {"text": "second page", "page": 2}]


def test_extract_docx(tmp_path):
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    xml = (f'<w:document {w}><w:body><w:p><w:r><w:t>Erster</w:t><w:tab/><w:t>Absatz</w:t></w:r></w:p>'
           '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Zelle</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>')
    with zipfile.ZipFile(tmp_path / "notes.docx", "w") as z:
        z.writestr("word/document.xml", xml)
    assert extract(tmp_path / "notes.docx") == [{"text": "Erster\tAbsatz\nZelle", "page": 1}]


def test_extract_pptx_and_text(tmp_path):
    a = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    with zipfile.ZipFile(tmp_path / "talk.pptx", "w") as z:
        for n, text in ((10, "Ten"), (2, "Two"), (3, "")):
            body = f"<a:p><a:r><a:t>{text}</a:t></a:r></a:p>" if text else ""
            z.writestr(f"ppt/slides/slide{n}.xml", f"<p:sld {a}>{body}</p:sld>".replace("p:sld", "sld"))
    assert extract(tmp_path / "talk.pptx") == [{"text": "Two", "page": 2}, {"text": "Ten", "page": 10}]
    (tmp_path / "n.md").write_text("# Notes\n")
    assert extract(tmp_path / "n.md") == [{"text": "# Notes", "page": 1}]


def test_extract_xlsx_odf_csv(tmp_path):
    x = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    with zipfile.ZipFile(tmp_path / "t.xlsx", "w") as z:
        z.writestr("xl/sharedStrings.xml", f"<sst {x}><si><t>Name</t></si><si><r><t>Ada</t></r></si></sst>")
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {x}><sheetData><row><c t="s"><v>0</v></c>'
                   f'<c><v>42</v></c></row><row><c t="s"><v>1</v></c><c t="inlineStr"><is><t>hi</t></is></c>'
                   '</row></sheetData></worksheet>')
    assert extract(tmp_path / "t.xlsx") == [{"text": "Name\t42\nAda\thi", "page": 1}]
    ns = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
          'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
          'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"')
    with zipfile.ZipFile(tmp_path / "s.odp", "w") as z:
        z.writestr("content.xml", f"<office:document-content {ns}><office:body><office:presentation>"
                   "<draw:page><text:p>One <text:span>slide</text:span></text:p></draw:page><draw:page/>"
                   "<draw:page><text:h>Three</text:h></draw:page></office:presentation></office:body>"
                   "</office:document-content>")
    assert extract(tmp_path / "s.odp") == [{"text": "One slide", "page": 1}, {"text": "Three", "page": 3}]
    (tmp_path / "d.csv").write_text("a,b\n1,2\n")
    assert extract(tmp_path / "d.csv") == [{"text": "a,b\n1,2", "page": 1}]


def test_extract_image_ocr(tmp_path, monkeypatch):
    from src import extract as extract_mod
    fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 8, 8), False).save(tmp_path / "board.png")
    monkeypatch.setattr(extract_mod, "OCR_ENABLED", True)
    monkeypatch.setattr(extract_mod, "ocr", lambda page, prompt=None: "Whiteboard notes")
    assert extract(tmp_path / "board.png") == [{"text": "Whiteboard notes", "page": 1}]


def test_link(monkeypatch):
    assert index_mod.link("a.pdf") == ""
    monkeypatch.setattr(index_mod, "NEXTCLOUD_URL", "https://cloud.example.com")
    monkeypatch.setattr(index_mod, "NEXTCLOUD_DIR", "UNI")
    assert index_mod.link("Physik/Übung 1.pdf") == "\nOpen: https://cloud.example.com/apps/files/files?dir=/UNI/Physik"
    monkeypatch.setattr(index_mod, "NEXTCLOUD_DIR", "")
    assert index_mod.link("a b/x.pdf").endswith("?dir=/a%20b")


def test_figures(tmp_path, monkeypatch):
    from src import extract as extract_mod
    png = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 8, 8), False).tobytes("png")
    logo = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, 4, 4), False).tobytes("png")
    doc = fitz.open()
    for n in range(3):
        page = doc.new_page()
        page.insert_text((50, 50), f"Slide {n} text that is long enough")
        page.insert_image(fitz.Rect(500, 780, 540, 820), stream=logo)  # same logo on every page
        if n == 1:
            page.insert_image(fitz.Rect(100, 100, 500, 500), stream=png)  # a real figure
    doc.save(tmp_path / "s.pdf")
    monkeypatch.setattr(extract_mod, "FIGURES_ENABLED", True)
    monkeypatch.setattr(extract_mod, "ocr", lambda page, prompt=None: "A bar chart")
    pages = extract(tmp_path / "s.pdf")
    assert [("[Figure] A bar chart" in p["text"]) for p in pages] == [False, True, False]


def test_folder():
    assert index_mod.folder("Physik/Folien/VL1.pdf") == "Physik"
    assert index_mod.folder("a.pdf") == ""


@pytest.fixture
def idx(tmp_path, monkeypatch):
    docs = tmp_path / "docs"
    docs.mkdir()
    monkeypatch.setattr(index_mod, "DOCS_DIR", str(docs))
    monkeypatch.setattr(index_mod, "METADATA_DIR", str(tmp_path / "meta"))
    monkeypatch.setattr(index_mod, "EXCLUDE_DIRS", ["Private"])
    # Fake embedding: similar text -> similar vector is not needed, only the plumbing
    monkeypatch.setattr(index_mod, "embed", lambda texts: [[float("rag" in t.lower()), 1.0] for t in texts])
    monkeypatch.setattr(index_mod, "rerank", lambda q, texts: [0.0] * len(texts))  # keep RRF order
    return index_mod.Index(), docs


def test_ingest_search_purge(idx):
    index, docs = idx
    write_pdf(docs / "AI" / "Slides" / "rag.pdf", "RAG means retrieval augmented generation. " * 60)
    write_pdf(docs / "Private" / "id.pdf", "secret")

    assert index.ingest()["new"] == 1
    assert index.ingest()["skipped"] == 1  # unchanged: skipped by mtime/size
    assert index.list_documents() == "Indexed documents (1):\nAI/Slides/rag.pdf"
    hit = index.search("rag", top_k=1, folder="AI")
    assert "File: AI/Slides/rag.pdf (page 1, folder AI)" in hit and "retrieval augmented" in hit

    (docs / "AI" / "Slides" / "rag.pdf").unlink()
    index.ingest()
    assert index.db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 0
    assert index.list_documents() == "No documents found."

    # Paths outside the root are refused
    assert index.ingest("../")["errors"] == 1


def test_keyword_hits_and_dedupe(idx):
    index, docs = idx
    write_pdf(docs / "Math" / "a.pdf", "Some general notes about algebra. " * 40)
    write_pdf(docs / "Math" / "b.pdf", "Proof of Theorem 3.2: the kernel is a subspace.")
    index.ingest()

    # The fake vectors can't tell the files apart; BM25 finds the exact term
    hits = index.search("Theorem 3.2", top_k=2)
    assert hits.index("Math/b.pdf") < hits.index("Math/a.pdf")
    # a.pdf has many child chunks per parent passage, but each passage is returned once
    hits = index.search("algebra", top_k=10).split("--- Result")[1:]
    assert len(hits) == len(set(hits))
    assert index.search("unknownword", top_k=3, folder="Nope") == "No documents found matching the query."


def test_rerank_reorders(idx, monkeypatch):
    index, docs = idx
    write_pdf(docs / "Math" / "a.pdf", "Theorem 3.2 is stated here without proof.")
    write_pdf(docs / "Math" / "b.pdf", "The kernel is a subspace, which proves the claim.")
    index.ingest()
    monkeypatch.setattr(index_mod, "rerank", lambda q, texts: [float("kernel" in t) for t in texts])
    hits = index.search("Theorem 3.2", top_k=2)
    assert hits.index("Math/b.pdf") < hits.index("Math/a.pdf")


def test_symlink_out_of_root_not_indexed(idx, tmp_path):
    index, docs = idx
    write_pdf(tmp_path / "outside" / "secret.pdf", "outside the root")
    (docs / "link.pdf").symlink_to(tmp_path / "outside" / "secret.pdf")
    assert index.ingest()["new"] == 0


def test_ocr_loop_counts_as_no_text(monkeypatch):
    import io
    import urllib.error
    from src import extract as extract_mod

    def looping(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 500, "", {}, io.BytesIO(b'{"error":"token repeat limit reached"}'))
    monkeypatch.setattr(extract_mod.urllib.request, "urlopen", looping)
    page = fitz.open()
    page.new_page(width=4000, height=1000)
    assert extract_mod.ocr(page[0]) == ""
