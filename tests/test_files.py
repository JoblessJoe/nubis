import os
import fitz
import pytest
from src import files


@pytest.fixture
def root(tmp_path, monkeypatch):
    docs = tmp_path / "docs"
    (docs / "Kurs" / "Folien").mkdir(parents=True)
    (docs / "Private").mkdir()
    (tmp_path / "secret.txt").write_text("secret")
    os.symlink(tmp_path / "secret.txt", docs / "link.txt")
    doc = fitz.open()
    for i in range(3):
        doc.new_page().insert_text((72, 72), f"Hallo Seite {i + 1}")
    doc.save(docs / "Kurs" / "Folien" / "VL1.pdf")
    monkeypatch.setattr(files, "DOCS_DIR", str(docs))
    monkeypatch.setattr(files, "EXCLUDE_DIRS", ["Private"])
    return docs


@pytest.mark.parametrize("bad", ["../secret.txt", "/etc/passwd", "Kurs/../../secret.txt", "link.txt", "Private"])
def test_rejects_outside_paths(root, bad):
    with pytest.raises(ValueError):
        files.safe_path(bad)


def test_list_folder(root):
    out = files.list_folder("", recursive=True)
    assert "Kurs/" in out and "Kurs/Folien/VL1.pdf  (" in out
    assert "link.txt" not in out and "Private" not in out


def test_read_and_render(root):
    out = files.read_document("Kurs/Folien/VL1.pdf", pages="2-3")
    assert "--- Page 2 ---\nHallo Seite 2" in out and "Page 1 ---" not in out
    assert files.render_page("Kurs/Folien/VL1.pdf", 1).startswith(b"\x89PNG")
    with pytest.raises(ValueError):
        files.render_page("Kurs/Folien/VL1.pdf", 4)


def test_render_image(root):
    fitz.open(root / "Kurs" / "Folien" / "VL1.pdf")[0].get_pixmap().save(root / "Kurs" / "board.png")
    assert files.render_page("Kurs/board.png", 1).startswith(b"\x89PNG")


def test_find_files(root):
    assert "Kurs/Folien/VL1.pdf" in files.find_files("*VL*")
    with pytest.raises(ValueError):
        files.find_files("../*")
