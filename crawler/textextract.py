"""Text out of HTML and PDF, stored in page_text, with the free filter deciding what AI reads."""
import contextlib
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

from selectolax.lexbor import LexborHTMLParser

from crawler import keptfiles

PDF_MAX_PAGES = 1000  # 2026-11-12: was 800, which cut an 808-page Delta drive manual (parse issue 544, user); 2026-11-08: was 400, which cut 14 manuals of 405-690 pages; all 21 cut ones read whole in 25-155 s
# on the Mac with at most 545 MB (user); 2026-11-06: was 300, which cut 17 manuals (user); 2026-10-29: was 200, which cut Ruud docs 799, 800 and 604
PDF_TIMEOUT_SECONDS = 240  # 2026-11-06: was 180, raised with the 400-page limit (user); big Ruud manuals took 63-109 s to read; 60 s cut them off
PDF_SECONDS_PER_PAGE = 5  # 2026-11-08: the crawl read's limit grows with its pages, from PDF_TIMEOUT_SECONDS up (a dense
# 71-page Evapco spec PDF takes about 2.4 s a page on the Mac, a 400-page York manual 0.5 s); kb.read_original uses it too
CHILD_START_SECONDS = 30  # the reader's own limit starts once it has opened the PDF; the parent waits this much longer
LAYOUT_TIMEOUT_SECONDS = 180  # the floor; kb.read_original allows more per page
PDF_MEMORY_BYTES = 1024 ** 3
NEEDS_PASSWORD = "the PDF needs a password to open"  # its parse issue is 'needs_password', not 'open' (issues.record)
PDF_MAX_OUTPUT_BYTES = 20 * 1024 * 1024
DRAWN_TEXT_SHARE = 0.2  # this share of a PDF's text lines drawn as shapes: its text layer is fragments, treat as a scan
DRAWN_TEXT_MIN_LINES = 5
OCR_VERSION = "3"  # results are kept in the library under this version; a new reader gets a new key (2: column order, 3: confidence)
OCR_SECONDS_BASE = 30
OCR_SECONDS_PER_PAGE = 20  # Tesseract at 300 dpi takes 2-5 s a page; the rest is headroom
OCR_ADD_CONFIDENCE = 70  # an OCR line added to a page that has a caption or header (_added)

_LIGATURES = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl",
                            "ﬅ": "st", "ﬆ": "st", " ": " "})
_SKIP_TAGS = {"script", "style", "noscript", "template", "head", "svg", "nav", "footer"}
_BLOCK_TAGS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "ul", "ol", "br", "section", "article",
               "header", "footer", "table", "thead", "tbody", "tfoot", "pre", "blockquote", "hr", "form", "dl",
               "dt", "dd", "caption", "main", "nav", "aside", "figure", "fieldset", "address", "body", "html"}
_CELL_TAGS = {"td", "th"}


class ExtractError(Exception):
    """detail: the reader's own last words (its stderr), for the parse issue a fix starts from."""

    def __init__(self, message, detail=None):
        super().__init__(message)
        self.detail = detail


@dataclass
class Extracted:
    pages: list = field(default_factory=list)
    title: str = None
    drawn_text: bool = False  # text drawn as shapes: the pages with drawn lines are left empty (drawn_pages)
    ocr_pages: set = field(default_factory=set)  # page indexes whose text came from OCR
    page_total: int = None  # the PDF's own page count; more than len(pages) when it was cut at max_pages
    left_out: set = field(default_factory=set)  # page indexes OCR read as Spanish or French, left empty (English only)


def clean(text):
    """Ligatures fixed, glyphs with no text map (`(cid:31)`) dropped, runs of spaces collapsed per line, blank lines dropped. Same words give the same text."""
    text = re.sub(r"\(cid:\d+\)", "", text.translate(_LIGATURES).replace("\x00", ""))  # a glyph with no text
    text = text.encode("utf-8", "ignore").decode("utf-8")
    lines = []
    for line in text.splitlines():
        cells = [re.sub(r"[ \f\v\r]+", " ", cell).strip() for cell in line.split("\t")]
        line = "\t".join(cells).strip("\t ")
        if line.strip():
            lines.append(line)
    return "\n".join(lines)


class _EndOfBlock:
    pass


_END = _EndOfBlock()


def extract_html(body):
    try:
        tree = LexborHTMLParser(body)
        title_node = tree.css_first("title")
        title = clean(title_node.text()) if title_node is not None else None
        out = []
        stack = [tree.body or tree.root]
        while stack:
            node = stack.pop()
            if node is _END:
                out.append("\n")
                continue
            tag = node.tag
            if tag == "-text":
                out.append(re.sub(r"\s+", " ", node.text_content or ""))
                continue
            if tag in _SKIP_TAGS or tag.startswith(("-", "!")):
                continue
            if tag == "tr":
                cells = [c.text(deep=True, separator=" ", strip=True) for c in _children(node) if c.tag in _CELL_TAGS]
                out.append("\n" + "\t".join(re.sub(r"\s+", " ", c) for c in cells) + "\n")
                continue
            if tag in _BLOCK_TAGS:
                out.append("\n")
                stack.append(_END)
            stack.extend(reversed(list(_children(node))))
        text = clean("".join(out))
    except Exception as exc:  # hostile markup must not stop a run
        raise ExtractError(f"could not read the page: {exc}") from exc
    return Extracted(pages=[text] if text else [], title=title or None)


def _children(node):
    child = node.child
    while child is not None:
        yield child
        child = child.next


def extract_layout(data, max_pages=PDF_MAX_PAGES, timeout=LAYOUT_TIMEOUT_SECONDS, memory=PDF_MEMORY_BYTES, per_page=0):
    """Per page, the text lines with font size and boldness, and the ruled tables, in reading order (for sections).
    The reader's answer is kept in the library (_kept_layout), so a sectioner change does not read every PDF again.
    per_page: the reader's limit grows with the pages it finds (_read), for a PDF whose page count is not known."""
    raw = _read(data, max_pages, timeout, memory, per_page)
    try:
        layout = raw["layout"]
    except KeyError as exc:
        raise ExtractError("the PDF reader gave an unusable answer") from exc
    blank = drawn_pages(raw.get("rows")) | garbled(
        ["\n".join(i.get("text", "") for i in page if i.get("kind") != "table") for page in layout[:max_pages]])
    pages = []
    for number, page in enumerate(layout[:max_pages]):
        items = []
        if number in blank:
            pages.append(items)
            continue
        for item in page:
            if item.get("kind") == "table":
                items.append({"kind": "table", "rows": [[clean(c) for c in row] for row in item.get("rows", [])]})
            else:
                text = clean(item.get("text", ""))
                if text:
                    items.append({"kind": "text", "text": text, "size": float(item.get("size") or 0),
                                  "bold": bool(item.get("bold"))})
        pages.append(items)
    wanted = [n for n, items in enumerate(pages)  # a table is text; a captioned drawing keeps its caption
              if not items or (all(i["kind"] == "text" for i in items)
                               and caption_only("\n".join(i["text"] for i in items)))
              or unreadable_font("\n".join(i.get("text", "") for i in layout[n] if i.get("kind") != "table"))]
    read = ocr_pages(data, wanted, memory, strict=True)
    for n, lines in read.items():
        lines = [dict(line, text=clean(line["text"]).strip("| ")) for line in lines]  # a ruling beside a line reads as "|"
        pages[n] = pages[n] + [{"kind": "text", "text": line["text"], "size": float(line.get("size") or 0),
                                "bold": False, "ocr": True, "confidence": line.get("confidence", 100)}
                               for line in _added(lines, [i["text"] for i in pages[n]])]
    return pages


def _layout_reader():
    """What the kept layout depends on: the reader's code and the PDF libraries it uses. Any change reads PDFs again."""
    from importlib.metadata import version
    code = hashlib.sha256(Path(__file__).with_name("pdfchild.py").read_bytes()).hexdigest()[:16]
    return f"{code}/pdfplumber {version('pdfplumber')}/pypdfium2 {version('pypdfium2')}"


def reader_version():
    """Everything that reads a PDF's text: the layout reader, the OCR reader and this file. A parse issue of the
    reader is taken again when this changes (crawler/issues.py). An edit of this file that reads every PDF as before keeps
    the version: keptfiles.SAME_READING."""
    code = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    readers = "|".join((_layout_reader(), _ocr_reader(), keptfiles.SAME_READING.get(code, code)))
    return hashlib.sha256(readers.encode()).hexdigest()[:12]


def _ocr_reader():
    """What kept OCR results depend on: OCR_VERSION and ocrchild.py's code. Any change reads scanned pages again."""
    code = hashlib.sha256(Path(__file__).with_name("ocrchild.py").read_bytes()).hexdigest()[:16]
    return f"{OCR_VERSION}/{code}"


def _layout_path(data):
    folder = os.environ.get("DOCS_DIR")
    return Path(folder) / ".layout" / f"{hashlib.sha256(data).hexdigest()}.json" if folder else None


def _kept_layout(data, max_pages):
    """The kept answer for this PDF, or None (none kept, another reader, cut at another page limit, or the file is
    damaged). A PDF read whole (fewer pages than the limit it was read under) serves any limit: extract_layout cuts."""
    path = _layout_path(data)
    try:
        saved = keptfiles.read_json(path) if path else None
    except (OSError, ValueError):
        return None
    if not isinstance(saved, dict) or saved.get("reader") != _layout_reader():
        return None
    raw, limit = saved.get("raw"), saved.get("max_pages")
    if limit == max_pages:
        return raw
    try:
        whole = len(raw["layout"]) < limit
    except (KeyError, TypeError):
        return None
    return raw if whole else None


def _keep_layout(data, max_pages, raw):
    path = _layout_path(data)
    if path is None:
        return
    keptfiles.write_json(path, {"reader": _layout_reader(), "max_pages": max_pages, "raw": raw})


def _write_whole(path, value):
    """A kept answer in the library, written to a side file and then renamed: a reader never sees half a file, and a
    failed write leaves the earlier one as it was. A library that cannot be written is only slower."""
    part = path.with_suffix(f".{os.getpid()}-{threading.get_ident()}.part")
    try:
        path.parent.mkdir(exist_ok=True)
        part.write_text(json.dumps(value))
        part.replace(path)
    except OSError:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)


def _read(data, max_pages, timeout, memory, per_page=0):
    """The reader's answer for this PDF: the kept one, else one layout read, kept. One read serves the crawl's text
    (extract_pdf) and the section build's layout (extract_layout) (user, 2026-11-02: a new PDF was read twice).
    per_page: the reader sets its own limit, timeout or per_page seconds a page read when that is more, and the parent
    waits for the longest that can be (PDF_MAX_PAGES pages)."""
    raw = _kept_layout(data, max_pages)
    if raw is None:
        args, wait = [str(max_pages), "layout"], timeout
        if per_page:
            args, wait = args + [str(timeout), str(per_page)], max(timeout, per_page * max_pages) + CHILD_START_SECONDS
        try:
            raw = _run_child(data, args, wait, memory)
        except ExtractError as exc:
            if str(exc) == NEEDS_PASSWORD:
                raise
            # A big PDF the full reader cannot finish (the 1 GB limit, or out of time) is read again by pdfium alone:
            # plain lines, no tables, but its text instead of nothing (user, 2026-11-12; parse issues 187, 258, 265,
            # 504, 835: pdfium read the 119-page Grohe book in 4 s with 275 MB). If that fails too, the first error stands.
            try:
                raw = _run_child(data, args + ["pdfium"], wait, memory)
            except ExtractError:
                raise exc from None
        _keep_layout(data, max_pages, raw)
    return raw


def extract_pdf(data, max_pages=PDF_MAX_PAGES, timeout=PDF_TIMEOUT_SECONDS, memory=PDF_MEMORY_BYTES,
                per_page=PDF_SECONDS_PER_PAGE):
    """Parsed in a child process with a time and memory limit (growing with the pages, _read); over-long documents are
    cut. Pages with no text layer (empty, or text drawn as shapes) are read with OCR when Tesseract is there."""
    raw = _read(data, max_pages, timeout, memory, per_page)
    blank = drawn_pages(raw.get("rows"))
    pages = ["" if n in blank else clean(p) for n, p in enumerate(raw["pages"][:max_pages])]
    unwords = garbled(pages)
    pages = ["" if n in unwords else p for n, p in enumerate(pages)]
    left_out = set()
    read = ocr_pages(data, [n for n, text in enumerate(pages)
                            if not text or caption_only(text) or unreadable_font(raw["pages"][n])], memory,
                     left_out=left_out)
    for n, lines in read.items():
        pages[n] = clean("\n".join([pages[n]] + [line["text"] for line in _added(lines, pages[n].splitlines())]))
    return Extracted(pages=pages, title=None, drawn_text=bool(blank), ocr_pages=set(read),
                     page_total=raw.get("page_total"), left_out=left_out)


def ocr_pages(data, indexes, memory=PDF_MEMORY_BYTES, strict=False, left_out=None):
    """{page index: [line, ...]} for the pages OCR could read in English (user, 2026-10-28: English only; a page that
    reads as Spanish or French is left out, and its index added to the left_out set when one is given). Nothing when Tesseract is not installed or OCR fails. Results are kept in
    the library (DOCS_DIR/.ocr/<sha>.json), so `reread` and `sections` read a page once. When the reader fails on a
    set of pages, each is read alone; a page that fails alone is kept as empty for this reader (_ocr_reader)."""
    import shutil
    from crawler.sections import _language
    if not indexes or shutil.which("tesseract") is None:
        return {}
    cache, path = {}, None
    folder = os.environ.get("DOCS_DIR")
    if folder:
        path = Path(folder) / ".ocr" / f"{hashlib.sha256(data).hexdigest()}.json"
        try:
            saved = json.loads(path.read_text())
            if saved.get("version") == _ocr_reader():
                cache = saved.get("pages", {})
        except (OSError, ValueError):
            pass
    missing = [n for n in indexes if str(n) not in cache]
    if missing:
        try:
            cache.update(_ocr_child(data, missing, memory))
        except ExtractError:
            read = {}
            if len(missing) > 1:  # one page the reader cannot finish must not cost the others: read each alone
                for n in missing:
                    with contextlib.suppress(ExtractError):
                        read.update(_ocr_child(data, [n], memory))
            if not read:  # OCR itself may be broken: remember nothing, so the next run tries again
                if strict:  # sections: a build without its scanned pages must not replace a good one (kb._build_one)
                    raise
                return {}  # crawl and reread: the page stays without text and a later reread tries again
            cache.update(read)  # a page that failed alone is kept below as read with no text, not tried every run
        for n in missing:
            cache.setdefault(str(n), [])
        if path is not None:
            _write_whole(path, {"version": _ocr_reader(), "pages": cache})
    out = {}
    for n in indexes:
        lines = [line for line in cache.get(str(n), []) if clean(line.get("text", ""))]
        if not lines:
            continue
        if _language(" ".join(line["text"] for line in lines)) not in ("es", "fr"):
            out[n] = lines
        elif left_out is not None:
            left_out.add(n)
    return out


def _added(lines, layer):
    """The OCR lines that add to a page's text layer (its caption or header). On a page with no text layer, every line.
    On a page with one, a line must bring a word the layer does not have (OCR re-reads the caption, sometimes in another
    order) and be read with OCR_ADD_CONFIDENCE: sideways or stylized caption text comes back as garble ("spsemdn dull",
    53-60), real text in a picture reads 75 and up."""
    layer = [line for line in layer if line.strip()]
    if not layer:
        return [line for line in lines if line["text"]]
    caption = {_squash(line) for line in layer}
    words = {w.lower() for line in layer for w in _WORD.findall(line)}
    return [line for line in lines
            if line["text"] and _squash(line["text"]) not in caption
            and line.get("confidence", 100) >= OCR_ADD_CONFIDENCE
            and any(w.lower() not in words for w in _WORD.findall(line["text"]))]


def _ocr_child(data, indexes, memory):
    timeout = OCR_SECONDS_BASE + OCR_SECONDS_PER_PAGE * len(indexes)
    return _run_child(data, [",".join(str(n) for n in indexes)], timeout, memory, child="ocrchild.py")["pages"]


def drawn_pages(rows):
    """Indexes of the pages whose text layer is fragments: when the document has drawn text (drawn_text), each page with
    any drawn line. A Ruud IOM's English pages are real text while its Spanish and French pages are outlines; the
    warranty that started this has drawn lines on every page."""
    if not drawn_text(rows):
        return set()
    return {n for n, row in enumerate(rows or []) if int(row[0] or 0) > 0}


def garbled(texts):
    """Indexes of the pages whose text layer is not words (issues.garbled_pages): a font that maps its letters to the
    wrong ones ("Tpcqq rfgq `srrml" for "Press this button", Gree's service manual, parse issue 645). Their text is
    dropped and the page read with OCR."""
    from crawler.issues import garbled_pages
    return {number - 1 for number, _, _ in garbled_pages(texts)}


def drawn_text(rows):
    """True when enough of the PDF's text lines are drawn as shapes (pdfchild.drawn_rows) that its text is fragments.
    Decided for the whole document: a page of a few drawn labels on a diagram is normal."""
    try:
        drawn = sum(int(d) for d, _ in rows or [])
        real = sum(int(r) for _, r in rows or [])
    except (TypeError, ValueError):
        return False
    return drawn >= DRAWN_TEXT_MIN_LINES and drawn >= DRAWN_TEXT_SHARE * (drawn + real)


_running = set()  # reader processes now running, so an interrupted run can end them (stop_children)
_running_lock = threading.Lock()
_reader_slots = None  # limit_readers: a semaphore while the nightly run's crawl workers go


def limit_readers(n):
    """At most n readers (PDF or OCR) at once across threads; None lifts the limit. The nightly run's five crawl
    workers read one at a time: the server has 4 GB and a read may use PDF_MEMORY_BYTES (user 2026-11-06)."""
    global _reader_slots
    _reader_slots = threading.BoundedSemaphore(n) if n else None


def stop_children():
    """End every running reader at once: each runs in its own session, so Ctrl-C does not reach it."""
    with _running_lock:
        running = list(_running)
    for proc in running:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)


def _run_child(data, args, timeout, memory, child="pdfchild.py"):
    """The child sets its own memory limit (CHILD_MEMORY_BYTES) first thing: preexec_fn is not safe once `sections`
    starts readers from threads."""
    child = Path(__file__).with_name(child)
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8",  # none of the container's secrets
           "OMP_THREAD_LIMIT": "1",  # Tesseract: one thread keeps its memory inside the child's limit
           "CHILD_MEMORY_BYTES": str(memory)}
    with _reader_slots or contextlib.nullcontext():  # the wait for a turn is not part of the read's timeout
        try:
            proc = subprocess.Popen([sys.executable, "-I", str(child), *args], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, start_new_session=True)
        except OSError as exc:
            raise ExtractError(f"could not start the PDF reader: {exc}") from exc
        with _running_lock:
            _running.add(proc)
        try:
            out, err = proc.communicate(data, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            raise ExtractError("the PDF took too long to read", f"{child.name}: over {timeout} seconds") from exc
        finally:
            with _running_lock:
                _running.discard(proc)
    if proc.returncode == -signal.SIGALRM:  # the reader's own time limit (pdfchild.main), named on its stderr
        raise ExtractError("the PDF took too long to read", err.decode("utf-8", "replace").strip()[-300:] or None)
    if proc.returncode != 0:
        tail = err.decode("utf-8", "replace").strip()[-1500:] if err else ""
        if "Incorrect password" in tail:  # PDFium: the maker locked it with an open password; no fix can read it
            raise ExtractError(NEEDS_PASSWORD, f"{child.name} exit {proc.returncode}: {tail[-300:]}")
        raise ExtractError("could not read the PDF", f"{child.name} exit {proc.returncode}: {tail}" if tail
                           else f"{child.name} exit {proc.returncode} (killed: memory limit or a crash)")
    if len(out) > PDF_MAX_OUTPUT_BYTES:
        raise ExtractError("the PDF has too much text")
    try:
        answer = json.loads(out)
        answer["pages"]
    except (ValueError, KeyError, TypeError) as exc:
        raise ExtractError("the PDF reader gave an unusable answer") from exc
    return answer


_WORD = re.compile(r"[A-Za-z]{2,}")


_NOT_A_CAPTION = re.compile(r"(notes?|memo|page|espa[ñn]ol|fran[çc]ais|english|intentionally ?left ?(blank|empty))\b.*",
                            re.I)


UNREADABLE_GLYPHS = 20  # a logo or symbol in a font with no text map is a few; a page of text in one is hundreds
CAPTION_MAX_WORDS = 8  # a running header and a short caption ("OPERATION Remote Control 42"); a page of text has more


def caption_only(text):
    """A page whose text layer is only a caption over a drawing ("9. WIRING DIAGRAM", "3. UNIT DIMENSION", "OPERATION
    Remote Control 42"): at most CAPTION_MAX_WORDS real words, one of them 4+ letters, and not a Notes or blank page, a
    page number or a language header, nor Arabic (user, 2026-10-28: OCR those, not the others; 2026-10-29: up to 8
    words, as the Floating Air manuals print their remote control and error-code pages as pictures under a header)."""
    if not text or len(_WORD.findall(text)) > CAPTION_MAX_WORDS or re.search(r"[\u0600-\u06FF]", text):
        return False
    words = " ".join(re.findall(r"[^\W\d_]+", text))
    return bool(re.search(r"[^\W\d_]{4,}", words)) and not _NOT_A_CAPTION.match(words)


def unreadable_font(raw):
    """A page's text layer mostly in a font with no text map: its glyphs come out as (cid:N) and clean drops them, so
    only a few labels may be left ("A 1 D B" on CaptiveAire's clearance sheets, 2026-11-08). At least UNREADABLE_GLYPHS
    such glyphs and more than the letters kept: read the page with OCR."""
    dropped = len(re.findall(r"\(cid:\d+\)", raw or ""))
    return dropped >= UNREADABLE_GLYPHS and dropped > len(re.findall(r"[^\W\d_]", clean(raw)))


def _squash(text):
    return re.sub(r"\W+", "", text).lower()


def has_text(text):
    """False for a page with no real text layer (a scan): fewer than three words of two or more letters."""
    return len(_WORD.findall(text)) >= 3


def index_page(conn, page_id, body, *, is_pdf, found=None):
    """Store the page's text (one row per page of the document) and decide: queue it for AI, or skip it.
    found: the text already read from this body (the same PDF at several addresses is read once)."""
    from crawler import extract

    if found is None:
        try:
            found = extract_pdf(body) if is_pdf else extract_html(body)
        except ExtractError as exc:
            _exec(conn, "UPDATE pages SET extraction_status = 'failed' WHERE id = %s", (page_id,))
            if is_pdf:
                from crawler import issues
                issues.record(conn, hashlib.sha256(body).hexdigest(), "unreadable",
                              {"error": str(exc), "reader said": exc.detail, "bytes": len(body), "page_id": page_id})
            return
    texts = found.pages
    if is_pdf and found.page_total and found.page_total > len(texts):
        from crawler import issues
        issues.record(conn, hashlib.sha256(body).hexdigest(), "cut_at_page_limit",
                      {"pages_in_pdf": found.page_total, "pages_read": len(texts), "limit": PDF_MAX_PAGES,
                       "bytes": len(body)})
    for number, text in enumerate(texts, start=1):
        _exec(conn,
              "INSERT INTO page_text (page_id, page_number, title, text_sha, body, has_text, left_out) "
              "VALUES (%s, %s, %s, %s, %s, %s, %s) "
              "ON CONFLICT (page_id, page_number) DO UPDATE SET title = EXCLUDED.title, text_sha = EXCLUDED.text_sha, "
              "body = EXCLUDED.body, has_text = EXCLUDED.has_text, left_out = EXCLUDED.left_out",
              (page_id, number, (found.title or "")[:500] or None, hashlib.sha256(text.encode("utf-8")).hexdigest(), text,
               has_text(text), "language" if number - 1 in found.left_out and not has_text(text) else None))
    chosen = extract.pick_pages(texts) if is_pdf else []  # only PDFs are read by the AI
    if not chosen:
        status = "skipped"
    else:
        row = _rows(conn, "SELECT extraction_status, ai_extracted_sha, ai_extractor_version, ai_pending_sha FROM pages "
                          "WHERE id = %s", (page_id,))[0]
        sha = extract.doc_sha(texts, chosen)
        current = row[2] == extract.EXTRACTOR_VERSION
        if row[0] == "extracted" and row[1] == sha and current:
            status = "extracted"
        elif row[0] == "failed" and row[3] == sha and current:
            status = "failed"  # it failed on exactly this text already; only a change of text reopens it
        else:
            status = "waiting"
    _exec(conn, "UPDATE pages SET page_count = %s, extraction_status = %s"
                + ("" if status == "failed" else ", ai_retry_at = NULL") + " WHERE id = %s",
          (len(texts), status, page_id))


def _rows(conn, sql, args=()):
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchall()


def _exec(conn, sql, args=()):
    with conn.cursor() as cur:
        cur.execute(sql, args)
