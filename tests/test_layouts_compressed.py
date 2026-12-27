"""The kept PDF layouts are gzipped (12 GB on prod 2026-12-26, 5 times smaller on the Mac's 669), and that must not make
every document due to be read and cut again: reader_version() hashes textextract.py, where they are kept."""
import gzip
import json

from p3support import make_pdf
from test_layout_cache import PDF, no_reader


def kept(tmp_path):
    return sorted(p.name.split(".", 1)[1] for p in (tmp_path / ".layout").iterdir())


def as_before(tmp_path):
    """The kept file as it was written until 2026-12-27: plain JSON."""
    for path in (tmp_path / ".layout").glob("*.json.gz"):
        path.with_name(path.name[:-3]).write_bytes(gzip.decompress(path.read_bytes()))
        path.unlink()


def test_a_new_layout_is_kept_compressed(tmp_path, monkeypatch):
    import crawler.textextract as t
    monkeypatch.setenv("DOCS_DIR", str(tmp_path))
    first = t.extract_layout(PDF)
    assert kept(tmp_path) == ["json.gz"]
    monkeypatch.setattr(t, "_run_child", no_reader)
    assert t.extract_layout(PDF) == first


def test_a_layout_kept_before_is_still_used(tmp_path, monkeypatch):
    import crawler.textextract as t
    monkeypatch.setenv("DOCS_DIR", str(tmp_path))
    first = t.extract_layout(PDF)
    as_before(tmp_path)
    monkeypatch.setattr(t, "_run_child", no_reader)
    assert t.extract_layout(PDF) == first


def test_the_ones_kept_before_are_compressed_and_say_the_same(tmp_path, monkeypatch):
    import crawler.textextract as t
    from crawler.keptfiles import compress
    monkeypatch.setenv("DOCS_DIR", str(tmp_path))
    other = make_pdf([["Service Manual", "Turn off the power before you open the panel."]])
    before = [t.extract_layout(PDF), t.extract_layout(other)]
    as_before(tmp_path)
    assert compress(lambda: True)["done"] == 2 and kept(tmp_path) == ["json.gz", "json.gz"]
    monkeypatch.setattr(t, "_run_child", no_reader)
    assert [t.extract_layout(PDF), t.extract_layout(other)] == before
    assert compress(lambda: True)["done"] == 0


def test_compressing_stops_when_told_and_leaves_the_rest_as_it_was(tmp_path, monkeypatch):
    from crawler.keptfiles import compress
    monkeypatch.setenv("DOCS_DIR", str(tmp_path))
    (tmp_path / ".layout").mkdir()
    for n in range(3):
        (tmp_path / ".layout" / f"{n}.json").write_text("{}")
    turns = iter([True, False])
    assert compress(lambda: next(turns))["done"] == 1
    assert kept(tmp_path) == ["json", "json", "json.gz"]


def test_a_file_that_cannot_be_written_keeps_its_original(tmp_path, monkeypatch):
    import crawler.keptfiles as k
    monkeypatch.setenv("DOCS_DIR", str(tmp_path))
    (tmp_path / ".layout").mkdir()
    (tmp_path / ".layout" / "a.json").write_text('{"x": 1}')
    monkeypatch.setattr(k.gzip, "compress", lambda *a, **kw: b"\x1f\x8b broken")
    assert k.compress(lambda: True)["done"] == 0
    assert json.loads((tmp_path / ".layout" / "a.json").read_text()) == {"x": 1} and kept(tmp_path) == ["json"]


def test_the_reader_version_is_the_one_prods_library_was_read_with():
    """Fails after ANY change to textextract.py, pdfchild.py or ocrchild.py. Does the change read any PDF differently?
    Yes: put the new version here, and say that every document is due again. No: add the new file's hash to
    keptfiles.SAME_READING, and this passes as it is."""
    from crawler.textextract import reader_version
    assert reader_version() == "5dcd69aa1302"
