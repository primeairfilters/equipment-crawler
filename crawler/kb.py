"""The serving layer's lifecycle: build sections, publish one build live, hide and unhide, and check (D48, D51, D53,
D56).

- build: cut a tagged document into sections (crawler/sections.py) as a new build next to earlier ones, with its
  filters copied onto every row and its codes in section_terms. Nothing goes live. The same text makes no new build.
- publish: in one step, one build's sections go live and every other build of that document goes dark; the version
  it replaces is retired. The gate refuses a hidden document, a hidden or switched-off manufacturer, an untagged
  document and anything tagged not_equipment, so a later crawl can never bring hidden content back.
- hide / unhide: the only way to switch visibility. Each sets the flag, flips is_live and writes visibility_log in
  one step. unhide puts back only the live build.
- check: a read-only health report.

Nothing here deletes a row. Callers commit.
"""
import re
import traceback
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations

from crawler import clock, library, textextract
from crawler.brands import UnknownTarget
from crawler.sections import SECTIONER_VERSION, build_sections, terms
from crawler.filereaders import layout as file_layout
from crawler.sheets import SHEET_TYPES, sheet_sections
from crawler.store import alias_key
from crawler.textextract import LAYOUT_TIMEOUT_SECONDS, ExtractError, extract_layout
from crawler.uploads import UPLOADS_HOST

LAYOUT_SECONDS_PER_PAGE = textextract.PDF_SECONDS_PER_PAGE  # one rate for the crawl read and the layout read

FILTERS = ("manufacturer_id", "trade", "equipment_type", "doc_type", "language")


def _rows(conn, sql, args=()):
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchall() if cur.description else []


def _exec(conn, sql, args=()):
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return cur.rowcount


# ---------------------------------------------------------------- build

def build_version():
    """What a build is stamped with: the sectioner's version and a key for everything that reads the PDF (the layout
    reader with its library versions, the OCR reader, textextract.py's own code), so a change to any of them makes
    `sections` take every document again (one whose sections come out the same only takes the new stamp)."""
    return f"{SECTIONER_VERSION}/{textextract.reader_version()[:8]}"


def document_pages(conn, document_id, problems=None, original=None):
    """Layout items per page: from the original PDF (with font sizes) when the library has it, else from the stored
    page text, one line per text line and no sizes (which makes the sectioner fall back to windows). When the original
    could not be read, (document id, why) goes into problems: a fallback loses headings and tables, so it must show.
    original: read_original's answer when the caller read it already (build_and_publish reads ahead)."""
    if original is None:
        sha, page_count, file_type = _rows(conn, "SELECT content_sha, page_count, file_type FROM documents WHERE id = %s",
                                           (document_id,))[0]
        original = read_original(sha, page_count, file_type)
    if isinstance(original, ExtractError):
        if problems is not None:
            problems.append((document_id, str(original)))
    elif original is not NO_ORIGINAL:
        return original
    page = _rows(conn, "SELECT du.page_id FROM document_urls du WHERE du.document_id = %s ORDER BY du.last_seen_at DESC "
                       "LIMIT 1", (document_id,))
    if not page:
        return []
    texts = _rows(conn, "SELECT body FROM page_text WHERE page_id = %s ORDER BY page_number", (page[0][0],))
    return [[{"kind": "text", "text": line, "size": 0, "bold": False} for line in body.splitlines() if line.strip()]
            for (body,) in texts]


NO_ORIGINAL = object()  # read_original: the library does not have the PDF


class ReaderCrashed(ExtractError):
    """The reader's own code raised on this file (a bug, not a PDF it gave up on). Handled like any failed read, so
    one file never ends the build of every document after it (prod 2026-12-26: a KeyError on one PDF ended a brand's
    whole build each run, for 72 brands), and always recorded as a parse issue: nothing else would show it."""


def read_original(sha, page_count, file_type="pdf"):
    """The PDF's layout from the library, the ExtractError when it could not be read, or NO_ORIGINAL. Needs no database,
    so several can run at once. The time limit grows with the page count (a 69-page capacity chart takes about 140 s).
    Any other uploaded file gives its layout from crawler/filereaders.py (a spreadsheet: its lines per sheet)."""
    data = library.read(sha, file_type) if library.configured() else None
    if data is None:
        return NO_ORIGINAL
    try:
        if file_type != "pdf":
            return file_layout(data, file_type)
        # the reader sets its own limit from the pages it finds: a PDF whose crawl read failed has no page count, and
        # the 180 s floor cut off a 259-page Ruud manual that reads in about 80 s (parse issue 834)
        return extract_layout(data, timeout=max(LAYOUT_TIMEOUT_SECONDS, LAYOUT_SECONDS_PER_PAGE * (page_count or 0)),
                              per_page=LAYOUT_SECONDS_PER_PAGE)
    except ExtractError as exc:
        return exc
    except Exception as exc:
        return ReaderCrashed(f"the PDF reader crashed: {exc.__class__.__name__}: {exc}", traceback.format_exc()[-2000:])


def _own_language(section):
    return next((f[5:] for f in section.flags if f.startswith("lang:")), None)


def build(conn, document_id, *, pages=None, problems=None, original=None):
    """Make a new build of this document's sections. Returns its number, or None when the latest build already holds
    exactly these sections (text, pages, path, kind, flags and search terms): under a newer sectioner version that build
    only takes the new version, keeping its rows, so it stays live and keeps its vectors. original: the PDF already
    read (see document_pages)."""
    doc = _rows(conn, "SELECT manufacturer_id, trade, equipment_type, doc_type, language, state, file_type FROM documents "
                      "WHERE id = %s", (document_id,))
    if not doc:
        raise UnknownTarget(f"No document {document_id}.")
    filters = dict(zip(FILTERS, doc[0][:5]))
    cut = sheet_sections if doc[0][6] in SHEET_TYPES else build_sections  # a spreadsheet: its rows under each sheet
    sections = cut(document_pages(conn, document_id, problems=problems, original=original) if pages is None else pages)
    own = "(SELECT substr(f, 6) FROM unnest(flags) f WHERE f LIKE 'lang:%%' LIMIT 1)"  # a section's own language wins
    _exec(conn, f"UPDATE sections SET manufacturer_id = %s, trade = %s, equipment_type = %s, doc_type = %s, "
                f"language = COALESCE({own}, %s) WHERE document_id = %s AND (manufacturer_id, trade, equipment_type, "
                f"doc_type, language) IS DISTINCT FROM (%s, %s, %s, %s, COALESCE({own}, %s))",
          (*filters.values(), document_id, *filters.values()))  # tags changed since a build: keep the copies true
    latest = _rows(conn, "SELECT COALESCE(MAX(build), 0) FROM sections WHERE document_id = %s", (document_id,))[0][0]
    version = build_version()  # it hashes three files: once per build, not per section
    if latest and _same_sections(conn, document_id, latest, sections):
        _exec(conn, "UPDATE sections SET sectioner_version = %s WHERE document_id = %s AND build = %s "
                    "AND sectioner_version <> %s", (version, document_id, latest, version))
        return None
    if not sections:
        return None
    number = latest + 1
    _exec(conn, "SAVEPOINT build_sections")
    try:
        for n, s in enumerate(sections, start=1):
            section_id = _rows(
                conn,
                "INSERT INTO sections (document_id, build, section_no, page_from, page_to, heading_path, kind, body, body_sha, "
                "token_count, flags, manufacturer_id, trade, equipment_type, doc_type, language, sectioner_version) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (document_id, number, n, s.page_from, s.page_to, s.heading_path, s.kind, s.body, s.body_sha, s.token_count,
                 list(s.flags), *list(filters.values())[:4], _own_language(s) or filters["language"],
                 version))[0][0]
            for term in sorted(terms(s.heading_path + "\n" + s.body)):
                _exec(conn, "INSERT INTO section_terms (term, section_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                      (term, section_id))
        _exec(conn, "UPDATE documents SET state = 'built', updated_at = (now() AT TIME ZONE 'UTC') "
                    "WHERE id = %s AND state IN ('new', 'tagged')", (document_id,))
    except Exception:
        _exec(conn, "ROLLBACK TO SAVEPOINT build_sections")
        raise
    _exec(conn, "RELEASE SAVEPOINT build_sections")
    return number


def _same_sections(conn, document_id, build_number, sections):
    before = _rows(conn, "SELECT s.body_sha, s.page_from, s.page_to, s.heading_path, s.kind, s.flags, "
                         "ARRAY(SELECT st.term FROM section_terms st WHERE st.section_id = s.id ORDER BY st.term) "
                         "FROM sections s WHERE s.document_id = %s AND s.build = %s ORDER BY s.section_no",
                   (document_id, build_number))
    now = [(s.body_sha, s.page_from, s.page_to, s.heading_path, s.kind, list(s.flags),
            sorted(terms(s.heading_path + "\n" + s.body))) for s in sections]
    return [(r[0], r[1], r[2], r[3], r[4], list(r[5]), sorted(r[6])) for r in before] == now


# ---------------------------------------------------------------- publish

def blocked(conn, document_id, lock=False):
    """Why this document may not go live, or None. lock=True holds the document and its manufacturer rows until the
    caller's transaction ends, so a hide in another session can't slip in between this check and the switch."""
    if lock:
        maker = _rows(conn, "SELECT manufacturer_id FROM documents WHERE id = %s FOR UPDATE", (document_id,))
        if maker and maker[0][0] is not None:
            _rows(conn, "SELECT 1 FROM manufacturers WHERE id = %s FOR SHARE", (maker[0][0],))
    row = _rows(conn, "SELECT d.hidden_at, d.doc_type, m.hidden_at, m.content_use FROM documents d "
                      "LEFT JOIN manufacturers m ON m.id = d.manufacturer_id WHERE d.id = %s", (document_id,))
    if not row:
        return "no such document"
    hidden, doc_type, maker_hidden, content_use = row[0]
    if hidden is not None:
        return "the document is hidden"
    if maker_hidden is not None:
        return "its manufacturer is hidden"
    if content_use == "off":
        return "its manufacturer's content is switched off"
    if doc_type is None:
        return "the document is not tagged yet"
    if doc_type == "not_equipment":
        return "the document is not about equipment"
    if _rows(conn, "SELECT 1 FROM documents d WHERE d.id = %s AND " + _OFF_TRADE, (document_id,)):
        return OFF_TRADE_REASON
    if _rows(conn, "SELECT 1 FROM documents d JOIN documents w ON " + _SAME_FORM + " AND w.state = 'live' "
                   "AND (w.form_rev, w.id) > (d.form_rev, d.id) WHERE d.id = %s LIMIT 1", (document_id,)):
        return "a newer revision of its form is live"
    return None


# P23 (D88): a manual whose tagged trade is none of its brands' trades stays out of Breeze. The brands are the ones
# whose crawl found it; a brand with no trades (one added before P23, the uploads brand) takes any trade. A manual
# someone uploaded takes any trade too (user 2026-11-05): it was picked on purpose.
OFF_TRADE_REASON = "its trade is not one of its brand's trades"
_OFF_TRADE = ("d.trade IS NOT NULL AND EXISTS (SELECT 1 FROM document_urls du JOIN pages p ON p.id = du.page_id "
              "WHERE du.document_id = d.id) AND NOT EXISTS (SELECT 1 FROM document_urls du JOIN pages p ON p.id = "
              "du.page_id JOIN brands b ON b.id = p.brand_id JOIN hosts h ON h.id = p.host_id WHERE du.document_id = "
              f"d.id AND (cardinality(b.trades) = 0 OR d.trade = ANY (b.trades) OR h.host = '{UPLOADS_HOST}'))")
TRADES_BY = "trades"  # visibility_log.by_whom for what follow_trades does
# A live manual Breeze cannot use (check, and the no_sections parse issue). One follow_trades took out is not: it left
# Breeze on purpose and keeps its build (prod parse issues 57-61, 2026-11-02).
LIVE_WITHOUT_SECTIONS = ("d.state = 'live' AND d.hidden_at IS NULL AND d.doc_type IS DISTINCT FROM 'not_equipment' "
                         "AND NOT EXISTS (SELECT 1 FROM sections s WHERE s.document_id = d.id AND s.is_live) "
                         "AND (SELECT v.by_whom FROM visibility_log v WHERE v.target_type = 'document' AND v.target_id = "
                         f"d.id ORDER BY v.id DESC LIMIT 1) IS DISTINCT FROM '{TRADES_BY}'")


def follow_trades(conn):
    """After the brands' trades changed (P23): a live manual now outside them leaves Breeze, and one this took out
    comes back once its trade is in again. Its build is kept either way, so coming back needs no tagging or build.
    Only manuals this function took out are brought back (their last visibility_log line is by TRADES_BY)."""
    out = {"withdrawn": 0, "restored": 0}
    for (document_id,) in _rows(conn, "SELECT d.id FROM documents d WHERE d.state = 'live' AND EXISTS (SELECT 1 FROM "
                                      "sections s WHERE s.document_id = d.id AND s.is_live) AND " + _OFF_TRADE +
                                " ORDER BY d.id"):
        _exec(conn, "UPDATE sections SET is_live = false WHERE document_id = %s AND is_live", (document_id,))
        _log(conn, "document", document_id, True, OFF_TRADE_REASON, TRADES_BY)
        out["withdrawn"] += 1
    for document_id, build_number in _rows(
            conn, "SELECT d.id, d.live_build FROM documents d WHERE d.state = 'live' AND d.live_build IS NOT NULL AND "
                  "NOT EXISTS (SELECT 1 FROM sections s WHERE s.document_id = d.id AND s.is_live) AND (SELECT v.by_whom "
                  "FROM visibility_log v WHERE v.target_type = 'document' AND v.target_id = d.id ORDER BY v.id DESC "
                  "LIMIT 1) = %s ORDER BY d.id", (TRADES_BY,)):
        if blocked(conn, document_id, lock=True) is None:
            _exec(conn, "UPDATE sections SET is_live = true WHERE document_id = %s AND build = %s",
                  (document_id, build_number))
            _log(conn, "document", document_id, False, "its trade is one of its brand's trades again", TRADES_BY)
            out["restored"] += 1
    return out


# another version of d's form (migration 0008): same manufacturer, form base and language
_SAME_FORM = ("w.id <> d.id AND w.manufacturer_id = d.manufacturer_id AND w.form_base = d.form_base "
              "AND w.language IS NOT DISTINCT FROM d.language")


def publish(conn, document_id, build=None):
    """(True, None) when the build (default: the newest) is live, else (False, why). Why is kept on the document
    (held_reason) until it goes live, for the admin page's "Held back" (control.upload_live)."""
    reason = blocked(conn, document_id, lock=True)
    if build is None and not reason:
        build = _rows(conn, "SELECT MAX(build) FROM sections WHERE document_id = %s", (document_id,))[0][0]
    if not reason and (build is None or not _rows(conn, "SELECT 1 FROM sections WHERE document_id = %s AND build = %s "
                                                        "LIMIT 1", (document_id, build))):
        reason = "it has no sections in that build"
    if reason:
        _exec(conn, "UPDATE documents SET held_reason = %s WHERE id = %s AND held_reason IS DISTINCT FROM %s",
              (reason, document_id, reason))
        return False, reason
    _exec(conn, "SAVEPOINT publish")
    try:
        _exec(conn, "UPDATE sections SET is_live = (build = %s) WHERE document_id = %s AND is_live IS DISTINCT FROM (build = %s)",
              (build, document_id, build))
        _exec(conn, "UPDATE documents SET live_build = %s, state = 'live', held_reason = NULL, "
                    "updated_at = (now() AT TIME ZONE 'UTC') WHERE id = %s", (build, document_id))
        old = _rows(conn, "SELECT replaces_id FROM documents WHERE id = %s", (document_id,))[0][0]
        # the version it replaces, and every lower revision of its form still live (one found after it, doc 840)
        retire = {old} - {None} | {r[0] for r in _rows(
            conn, "SELECT w.id FROM documents d JOIN documents w ON " + _SAME_FORM + " AND w.state = 'live' "
                  "AND (w.form_rev, w.id) < (d.form_rev, d.id) WHERE d.id = %s", (document_id,))}
        for old in sorted(retire):
            _exec(conn, "UPDATE sections SET is_live = false WHERE document_id = %s AND is_live", (old,))
            _exec(conn, "UPDATE documents SET state = 'retired', updated_at = (now() AT TIME ZONE 'UTC') WHERE id = %s", (old,))
    except Exception:
        _exec(conn, "ROLLBACK TO SAVEPOINT publish")
        raise
    _exec(conn, "RELEASE SAVEPOINT publish")
    return True, None


def build_and_publish(conn, *, brand_id=None, after_document=None, workers=1):
    """Every tagged document whose sections are missing or from an older sectioner: build, then publish. A build that
    was held back earlier (hidden, switched off) is tried again, so it goes live once the reason is gone. A document
    whose sections come out the same only takes the new version ("unchanged"). workers: originals read at once; the
    database work stays in document order on this connection."""
    docs = _rows(conn,
                 "SELECT d.id FROM documents d WHERE d.state IN ('tagged', 'built', 'live') AND d.doc_type IS NOT NULL "
                 + ("AND EXISTS (SELECT 1 FROM document_urls du JOIN pages p ON p.id = du.page_id WHERE du.document_id = d.id "
                    "AND p.brand_id = %s) " if brand_id else "")
                 + "AND NOT EXISTS (SELECT 1 FROM sections s WHERE s.document_id = d.id AND s.sectioner_version = %s "
                   "AND s.build = (SELECT MAX(l.build) FROM sections l WHERE l.document_id = d.id)) "  # the latest build
                 # a live manual this reader already failed on keeps its build: not read again every night, only
                 # once the reader changes (issues.retry) or the problem is reopened
                 "AND NOT EXISTS (SELECT 1 FROM parse_issues i WHERE i.document_id = d.id AND i.kind = 'unreadable' "
                 "AND i.state IN ('open', 'wont_fix') AND i.seen_version = %s AND i.detail ? 'live_build_kept') "
                 # never built first: Breeze finds nothing in them, while one due a rebuild still has its old sections
                 "ORDER BY d.state <> 'tagged', d.id", ((brand_id,) if brand_id else ()) + (build_version(), textextract.reader_version()))
    summary = {"built": 0, "unchanged": 0, "kept": [], "live": 0, "held": 0, "empty": 0, "fallback": []}
    held = _rows(conn, "SELECT d.id FROM documents d WHERE d.state = 'built' AND EXISTS "
                       "(SELECT 1 FROM sections s WHERE s.document_id = d.id AND s.sectioner_version = %s "
                       "AND s.build = (SELECT MAX(l.build) FROM sections l WHERE l.document_id = d.id))"
                 + (" AND EXISTS (SELECT 1 FROM document_urls du JOIN pages p ON p.id = du.page_id WHERE du.document_id = "
                    "d.id AND p.brand_id = %s)" if brand_id else "") + " ORDER BY d.id",
                 (build_version(),) + ((brand_id,) if brand_id else ()))
    for (document_id,) in held:
        ok, _ = publish(conn, document_id)
        summary["live" if ok else "held"] += 1
        if after_document:
            after_document()
    files = {d: r for d, *r in _rows(conn, "SELECT id, content_sha, page_count, file_type FROM documents WHERE id = ANY(%s)",
                                       ([d for (d,) in docs],))}
    workers = max(1, workers)
    pool = ThreadPoolExecutor(max_workers=workers)  # each read is its own child process
    ahead = deque()
    try:
        for (document_id,) in docs:  # keep at most twice the workers read ahead: finished layouts wait in memory
            if clock.time_up():  # P24: at 6 AM no new manual is started; the rest are still due tomorrow
                break
            ahead.append((document_id, pool.submit(read_original, *files[document_id])))
            if len(ahead) < 2 * workers:
                continue
            _next_from(ahead, conn, summary, after_document)
        while ahead:
            _next_from(ahead, conn, summary, after_document)
    except BaseException:
        textextract.stop_children()  # Ctrl-C or an error: end the running reads instead of waiting for them
        raise
    finally:
        pool.shutdown(wait=True, cancel_futures=True)  # on an error or Ctrl-C: drop the reads not started
    return summary


def _next_from(ahead, conn, summary, after_document):
    document_id, future = ahead.popleft()
    _build_one(conn, document_id, future.result(), summary)
    if after_document:
        after_document()


def _build_one(conn, document_id, original, summary):
    live = bool(_rows(conn, "SELECT 1 FROM documents WHERE id = %s AND state = 'live'", (document_id,)))
    if live and isinstance(original, ExtractError):
        # the stored text has no headings or tables: never put it over a good live build
        summary["kept"].append((document_id, str(original)))
        # and say so: an open reader problem (Parse issues, the nightly report), so it is not silently read every night
        from crawler import issues
        sha = _rows(conn, "SELECT content_sha FROM documents WHERE id = %s", (document_id,))[0][0]
        issues.record(conn, sha, "unreadable", {"error": str(original), "reader said": original.detail,
                                                "live_build_kept": True}, document_id=document_id)
        return
    if isinstance(original, ReaderCrashed):  # built from its stored text below; the crash goes on the fix list
        from crawler import issues
        sha = _rows(conn, "SELECT content_sha FROM documents WHERE id = %s", (document_id,))[0][0]
        issues.record(conn, sha, "unreadable", {"error": str(original), "reader said": original.detail},
                      document_id=document_id)
    number = build(conn, document_id, problems=summary["fallback"], original=original)
    if number is not None:
        summary["built"] += 1
        ok, _ = publish(conn, document_id, number)
        summary["live" if ok else "held"] += 1
    elif not _rows(conn, "SELECT 1 FROM sections s WHERE s.document_id = %s AND s.sectioner_version = %s AND s.build = "
                         "(SELECT MAX(l.build) FROM sections l WHERE l.document_id = s.document_id) LIMIT 1",
                   (document_id, build_version())):
        summary["empty"] += 1  # no sections now: an earlier build (if any) stays, and the next run tries again
    elif live:
        summary["unchanged"] += 1  # its live build stays as it is (even one switched back to by hand)
    else:
        ok, _ = publish(conn, document_id)
        summary["unchanged" if ok else "held"] += 1


# ---------------------------------------------------------------- hide / unhide

def _target(conn, target_type, target):
    if target_type == "document":
        found = _rows(conn, "SELECT id FROM documents WHERE id = %s", (int(target),)) if str(target).isdigit() else []
        if not found:
            raise UnknownTarget(f"No manual with id {target}.")
        return found[0][0]
    if target_type == "manufacturer":
        found = _rows(conn, "SELECT manufacturer_id FROM manufacturer_aliases WHERE alias_key = %s", (alias_key(target),))
        if not found:
            raise UnknownTarget(f"No manufacturer called {target}.")
        return found[0][0]
    raise ValueError("hide a manual or a manufacturer")


def _log(conn, target_type, target_id, hidden, reason, by_whom):
    _exec(conn, "INSERT INTO visibility_log (target_type, target_id, hidden, reason, by_whom) VALUES (%s, %s, %s, %s, %s)",
          (target_type, target_id, hidden, reason, by_whom))


def hide(conn, target_type, target, *, reason, by_whom):
    target_id = _target(conn, target_type, target)
    if target_type == "document":
        _exec(conn, "UPDATE documents SET hidden_at = (now() AT TIME ZONE 'UTC'), hidden_reason = %s WHERE id = %s",
              (reason, target_id))
        _exec(conn, "UPDATE sections SET is_live = false WHERE document_id = %s AND is_live", (target_id,))
    else:
        _exec(conn, "UPDATE manufacturers SET hidden_at = (now() AT TIME ZONE 'UTC'), hidden_reason = %s WHERE id = %s",
              (reason, target_id))
        _exec(conn, "UPDATE sections SET is_live = false WHERE manufacturer_id = %s AND is_live", (target_id,))
    _log(conn, target_type, target_id, True, reason, by_whom)
    return target_id


def unhide(conn, target_type, target, *, reason, by_whom):
    target_id = _target(conn, target_type, target)
    if target_type == "document":
        _exec(conn, "UPDATE documents SET hidden_at = NULL, hidden_reason = NULL WHERE id = %s", (target_id,))
        docs = [target_id]
    else:
        _exec(conn, "UPDATE manufacturers SET hidden_at = NULL, hidden_reason = NULL WHERE id = %s", (target_id,))
        docs = [r[0] for r in _rows(conn, "SELECT id FROM documents WHERE manufacturer_id = %s", (target_id,))]
    for document_id in docs:
        live = _rows(conn, "SELECT live_build FROM documents WHERE id = %s AND state = 'live'", (document_id,))
        if live and live[0][0] is not None and blocked(conn, document_id, lock=True) is None:
            _exec(conn, "UPDATE sections SET is_live = true WHERE document_id = %s AND build = %s", (document_id, live[0][0]))
    _log(conn, target_type, target_id, False, reason, by_whom)
    return target_id


def refresh_word_rarity(conn):
    """kb.word_rarity (migration 0036) counted again from the live sections. Run after anything that turns sections on
    or off. CONCURRENTLY, so a Breeze search reads the old counts until the new ones are in, never waits."""
    _exec(conn, "REFRESH MATERIALIZED VIEW CONCURRENTLY kb.word_rarity")


# ---------------------------------------------------------------- tags set by hand

def set_tags(conn, document_id, *, doc_type=None, equipment_type=None, trade=None):
    """Set a document's tags by hand (`./crawl tag`): the AI tags from the first pages and gets some wrong (doc 800, a
    255-page manual, as spec_sheet). Only values the AI may use. The live sections take the tags at once (their vectors
    follow by trigger), and the fields are kept in user_tags, so the AI tagging the document again leaves them alone.
    Tagged not_equipment, the manual leaves Breeze; tagged back, its live build returns (as unhide). Returns the
    fields set."""
    from crawler.extract import DOC_TYPES, EQUIPMENT_TYPES, TRADES  # extract imports kb
    wanted = {"doc_type": (doc_type, DOC_TYPES), "equipment_type": (equipment_type, EQUIPMENT_TYPES),
              "trade": (trade, TRADES)}
    values = {field: value for field, (value, allowed) in wanted.items() if value is not None}
    if not values:
        raise ValueError("nothing to set: give a doc_type, an equipment_type or a trade")
    for field, value in values.items():
        if value not in wanted[field][1]:
            raise ValueError(f"{field} {value!r} is not one of: {', '.join(wanted[field][1])}")
    found = _rows(conn, "SELECT doc_type FROM documents WHERE id = %s FOR UPDATE", (document_id,))
    if not found:
        raise UnknownTarget(f"No document with id {document_id}.")
    was_off = found[0][0] == "not_equipment"
    sets = ", ".join(f"{field} = %s" for field in values)
    _exec(conn, f"UPDATE documents SET {sets}, user_tags = ARRAY(SELECT DISTINCT unnest(user_tags || %s::text[]) "
                f"ORDER BY 1), updated_at = (now() AT TIME ZONE 'UTC') WHERE id = %s",
          (*values.values(), list(values), document_id))
    _exec(conn, "UPDATE sections s SET trade = d.trade, equipment_type = d.equipment_type, doc_type = d.doc_type, "
                "is_live = s.is_live AND d.doc_type IS DISTINCT FROM 'not_equipment' FROM documents d "
                "WHERE d.id = %s AND s.document_id = d.id", (document_id,))
    if was_off and values.get("doc_type", "not_equipment") != "not_equipment":
        live = _rows(conn, "SELECT live_build FROM documents WHERE id = %s AND state = 'live'", (document_id,))
        if live and live[0][0] is not None and blocked(conn, document_id, lock=True) is None:
            _exec(conn, "UPDATE sections SET is_live = true WHERE document_id = %s AND build = %s",
                  (document_id, live[0][0]))
    return values


def not_duplicates(conn, one, two, *, reason, by_whom="user"):
    """Mark two manuals as different products (`./crawl not-duplicates`), so `check` stops listing them."""
    first, second = sorted((int(one), int(two)))
    if first == second:
        raise ValueError("give two different manuals")
    if len(_rows(conn, "SELECT id FROM documents WHERE id IN (%s, %s)", (first, second))) < 2:
        raise UnknownTarget(f"No manual with id {first} or {second}.")
    _exec(conn, "INSERT INTO not_duplicates (first_id, second_id, reason, decided_by) VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (first_id, second_id) DO UPDATE SET reason = EXCLUDED.reason, "
                "decided_by = EXCLUDED.decided_by, decided_at = (now() AT TIME ZONE 'UTC')",
          (first, second, reason, by_whom))
    return first, second


# ---------------------------------------------------------------- check

def _missing_originals(conn):
    """Live documents whose original (<sha>.<file type>) is not in the library (S3 or the local folder): they cannot be
    rebuilt."""
    if not library.configured():
        return []
    stored = library.stored_keys()
    return [d for d, sha, file_type in _rows(conn, "SELECT id, content_sha, file_type FROM documents WHERE state = 'live' "
                                                   "ORDER BY id")
            if f"{sha}.{file_type}" not in stored]


DUPLICATE_OVERLAP = 0.6  # Ruud 2026-10-29: real pairs share 0.64-0.99 of their text, a shared generic title 0.29-0.52


def _text_runs(conn, document_id):
    """The manual's 5-word runs (live sections)."""
    text = " ".join(r[0] for r in _rows(conn, "SELECT body FROM sections WHERE document_id = %s AND is_live", (document_id,)))
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {" ".join(words[i:i + 5]) for i in range(len(words) - 4)}


def _shared_text(one, two):
    """The share of the shorter manual's 5-word runs found in the other: a newer edition rewords a little and keeps most,
    two products under one generic title ("USE AND INSTALLATION INSTRUCTIONS") share about half."""
    return len(one & two) / max(min(len(one), len(two)), 1)


def _likely_duplicates(conn):
    """Pairs of live manuals with the same maker, title and models that share most of their text. Grouped first, and each
    manual read once: pair by pair, prod compared 1,461,709 pairs and read 6,339 manuals 54,340 times (2026-12-26)."""
    different = {tuple(r) for r in _rows(conn, "SELECT first_id, second_id FROM not_duplicates")}
    pairs = []
    for (ids,) in _rows(
            conn, "SELECT array_agg(id ORDER BY id) FROM (SELECT d.id, d.manufacturer_id, d.title, (SELECT "
                  "array_agg(m.model_key ORDER BY m.model_key) FROM document_models m WHERE m.document_id = d.id) AS models "
                  "FROM documents d WHERE d.state = 'live' AND d.manufacturer_id IS NOT NULL AND d.title IS NOT NULL) x "
                  "GROUP BY manufacturer_id, title, models HAVING COUNT(*) > 1"):
        runs = {document_id: _text_runs(conn, document_id) for document_id in ids}
        pairs += [(one, two) for one, two in combinations(ids, 2)
                  if (one, two) not in different and _shared_text(runs[one], runs[two]) >= DUPLICATE_OVERLAP]
    return sorted(pairs)


def check(conn):
    """Read only. Problems (document ids) and counts of live documents and sections per manufacturer and trade."""
    return {
        "live_without_sections": [r[0] for r in _rows(
            conn, "SELECT d.id FROM documents d WHERE " + LIVE_WITHOUT_SECTIONS + " ORDER BY d.id")],
        "hidden_but_live": [r[0] for r in _rows(
            conn, "SELECT DISTINCT s.document_id FROM sections s JOIN documents d ON d.id = s.document_id "
                  "LEFT JOIN manufacturers m ON m.id = d.manufacturer_id WHERE s.is_live AND (d.hidden_at IS NOT NULL "
                  "OR m.hidden_at IS NOT NULL OR m.content_use = 'off' OR d.doc_type = 'not_equipment') ORDER BY 1")],
        "live_but_not_current": [r[0] for r in _rows(
            conn, "SELECT DISTINCT s.document_id FROM sections s JOIN documents d ON d.id = s.document_id "
                  "WHERE s.is_live AND (d.state <> 'live' OR s.build IS DISTINCT FROM d.live_build) ORDER BY 1")],
        "likely_duplicates": _likely_duplicates(conn),
        "marked_different": _rows(conn, "SELECT COUNT(*) FROM not_duplicates")[0][0],
        "needs_ocr": _rows(conn, "SELECT COUNT(*) FROM documents WHERE needs_ocr")[0][0],
        "missing_originals": _missing_originals(conn),
        "user_tags": [(r[0], {field: r[1][field] for field in r[2]}) for r in _rows(  # set by hand: easy to review
            conn, "SELECT id, json_build_object('doc_type', doc_type, 'equipment_type', equipment_type, 'trade', trade), "
                  "user_tags FROM documents WHERE user_tags <> '{}' ORDER BY id")],
        "live_without_vectors": _rows(  # P13: Breeze's meaning search cannot find these yet (text search can)
            conn, "SELECT COUNT(*) FROM sections s WHERE s.is_live AND NOT EXISTS "
                  "(SELECT 1 FROM section_vectors_te3s_1536 v WHERE v.section_id = s.id)")[0][0],
        "counts": [tuple(r) for r in _rows(
            conn, "SELECT COALESCE(m.name, '(none)'), COALESCE(d.trade, '(none)'), COUNT(DISTINCT d.id), COUNT(s.id) "
                  "FROM documents d LEFT JOIN manufacturers m ON m.id = d.manufacturer_id "
                  "LEFT JOIN sections s ON s.document_id = d.id AND s.is_live WHERE d.state = 'live' "
                  "GROUP BY 1, 2 ORDER BY 1, 2")],
    }


# ---------------------------------------------------------------- prune (user, 2026-10-27: clean up while nothing is live)

_STALE = ("SELECT s.id FROM sections s JOIN documents d ON d.id = s.document_id WHERE "
          "d.state = 'retired' "  # a replaced version: its replacement is the live one
          "OR (d.live_build IS NOT NULL AND s.build < d.live_build) "  # older than the live build; newer ones may be on their way
          "OR (d.live_build IS NULL AND s.build < (SELECT MAX(build) FROM sections n WHERE n.document_id = d.id))")


def prune(conn):
    """Delete section builds that can never be live again, with their terms. Needs the migrate role: the runtime role
    cannot delete. Returns {"sections": n, "terms": n, "vectors": n}. Builds can always be made again from the kept
    originals. Run embed before prune: a rebuilt section reuses its old twin's vector only while the twin is kept."""
    vectors = _rows(conn, f"WITH gone AS (DELETE FROM section_vectors_te3s_1536 WHERE section_id IN ({_STALE}) "
                          "RETURNING 1) SELECT COUNT(*) FROM gone")[0][0]
    terms = _rows(conn, f"WITH gone AS (DELETE FROM section_terms WHERE section_id IN ({_STALE}) RETURNING 1) "
                        "SELECT COUNT(*) FROM gone")[0][0]
    sections = _rows(conn, f"WITH gone AS (DELETE FROM sections WHERE id IN ({_STALE}) RETURNING 1) "
                           "SELECT COUNT(*) FROM gone")[0][0]
    return {"sections": sections, "terms": terms, "vectors": vectors}
