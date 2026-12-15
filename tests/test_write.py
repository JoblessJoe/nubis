import pytest
from src import files, write
from src.extract import docx_text


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "DOCS_DIR", str(tmp_path))
    monkeypatch.setattr(files, "EXCLUDE_DIRS", ["Projects/secret"])
    monkeypatch.setattr(write, "WRITE_DIRS", ["Projects"])
    (tmp_path / "Projects").mkdir()
    calls = []

    def fake_dav(method, rel, body=None):
        calls.append((method, rel))
        if method == "DELETE":
            (tmp_path / rel).unlink()
        elif method == "MKCOL":
            (tmp_path / rel).mkdir()
        else:
            (tmp_path / rel).write_bytes(body)
    monkeypatch.setattr(write, "_dav", fake_dav)
    return tmp_path, calls


def test_sandbox(root):
    for bad in ("notes.md", "Projects/../x.md", "../Projects/x.md", "Projects/a.pdf",
                "Projects/secret/x.md", "ProjectsX/a.md"):
        with pytest.raises(ValueError):
            write.writable(bad)
    assert write.writable("/Projects/./a/b.md") == "Projects/a/b.md"


def test_write_and_edit(root):
    tmp, calls = root
    write.write_file("Projects/thesis/ch1.md", "Intro\nold line\n")
    assert calls == [("MKCOL", "Projects/thesis"), ("PUT", "Projects/thesis/ch1.md")]
    with pytest.raises(ValueError, match="exists"):
        write.write_file("Projects/thesis/ch1.md", "x")
    write.edit_file("Projects/thesis/ch1.md", "old line", "new line")
    assert (tmp / "Projects/thesis/ch1.md").read_text() == "Intro\nnew line\n"
    with pytest.raises(ValueError, match="0 times"):
        write.edit_file("Projects/thesis/ch1.md", "missing", "x")


def test_docx(root):
    tmp, _ = root
    write.write_file("Projects/a.docx", "# Title\nText with <b> & ü")
    assert docx_text(tmp / "Projects/a.docx") == "Title\nText with <b> & ü"


def test_revoked_password_forgets_login(tmp_path, monkeypatch):
    import io, urllib.error
    monkeypatch.setattr(write, "AUTH_FILE", tmp_path / "nc.json")
    monkeypatch.setattr(write, "NEXTCLOUD_URL", "https://cloud.example.com")
    (tmp_path / "nc.json").write_text('{"user": "u", "password": "p"}')
    def deny(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO())
    monkeypatch.setattr(write.urllib.request, "urlopen", deny)
    with pytest.raises(ValueError, match="revoked"):
        write._dav("PUT", "Projects/a.md", b"x")
    assert not write.connected()


def test_delete(root):
    tmp, calls = root
    write.write_file("Projects/d.md", "x")
    (tmp / "Projects/d.md").write_text("x")
    write.delete_file("Projects/d.md")
    assert calls[-1] == ("DELETE", "Projects/d.md")
    with pytest.raises(ValueError):
        write.delete_file("Projects/a.pdf")


def test_upload_and_folder(root):
    tmp, calls = root
    write.write_file("Projects/b/x.py", "print(1)\n")
    write.make_folder("Projects/b/c")
    assert (tmp / "Projects/b/c").is_dir()
    write.upload_file("Projects/b/c/f.pdf", "JVBERg==")
    assert (tmp / "Projects/b/c/f.pdf").read_bytes() == b"%PDF"
    for bad in ("Projects/e.exe", "Projects/secret/f.pdf"):
        with pytest.raises(ValueError):
            write.upload_file(bad, "JVBERg==")
    with pytest.raises(ValueError, match="base64"):
        write.upload_file("Projects/g.pdf", "not base64!")
    with pytest.raises(ValueError):
        write.edit_file("Projects/b/c/f.pdf", "a", "b")
