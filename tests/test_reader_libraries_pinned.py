"""Every library named in the reader's version is pinned: on 2026-12-27 a deploy that changed no reader code rebuilt the
image, pip took the pypdfium2 released the day before, and every document on prod came due to be read and cut again."""
import re
from pathlib import Path


def test_every_library_in_the_reader_version_is_pinned():
    from crawler.textextract import _layout_reader
    pinned = dict(re.findall(r"^([\w.-]+)(?:\[\w+\])?==(\S+)$", (Path(__file__).parent.parent / "requirements.txt").read_text(), re.M))
    libraries = [part.split(" ")[0] for part in _layout_reader().split("/")[1:]]
    assert libraries == ["pdfplumber", "pypdfium2"]
    assert [name for name in libraries if name not in pinned] == []
    assert pinned["pypdfium2"] == "5.15.2"  # prod's library was read with it; moving it rebuilds every document once
