"""run: crawl each active brand, inside the limits, and record every link and why it was or wasn't fetched (D57-D62).

Since 2026-12-06 (CRAWLER_WORK_LIST.md) a brand's turn takes its work from `pages` (_BrandTurn, at the end of this
file): new PDFs, then new pages, then rechecks, and links are followed only on pages fetched in the turn, each page
keeping the most steps any start address allows (its depth). Feed start addresses keep the per-start walk
(_StartCrawl): pages taken shallowest first; within a depth, PDFs go first, then links the rules like, then the rest.
Every link is kept in page_links with its text. A link past the depth or the limit, or skipped by a keyword, a rule,
the AI or the user, is recorded with that reason and never requested. Links the rules are unsure about go to the AI
link check, one call per page; with no AI (no key, or the cap reached) they wait as ask_ai. Every original is kept in
the library, and every PDF becomes a document. A feed start address is a JSON document API, walked without a browser.
"""
import hashlib
import heapq
import re
import time
from datetime import timedelta
from urllib.parse import quote, unquote, urldefrag, urljoin, urlsplit, urlunsplit

from selectolax.lexbor import LexborHTMLParser

from crawler.clock import time_up
from crawler import language, library, zendesk
from crawler.brands import UnknownTarget, find_brand
from crawler.documents import record_pdf
from crawler.feeds import feed_links, feed_prefix
from crawler.fetch import RECHECK_AFTER, RETRY_FAILED_AFTER
from crawler.hosts import in_scope, normalize_host
from crawler.rules import (LEARN_AFTER, PDF_LINK_SQL, Decision, Keyword, decide, is_not_document, is_pdf_link, is_valid_keyword,
                           load_keywords, parent_folder)
from crawler.language import foreign_section
from crawler.samefile import file_key, learn
from crawler.textextract import index_page

PDF_FIRST, PREFERRED, OTHER = 0, 1, 2
# This many 403s in a row on one page's filtered versions (its address with a ?) end them for the turn: www.hayward.com
# answers 403 to every pool-pumps.html?total_hp=... and 200 to every plain address (prod 2026-12-26: 7,828 failed, 17,516
# queued, 77% of its 3-hour turns). A few are asked again each turn, so a site that opens up is noticed.
TURNED_AWAY_AFTER = 5
# This many addresses of one site leading to sites not approved end that site for the turn, if it has never given the brand
# a page: Tripp Lite's 750 all lead to www.eaton.com, 2 h 18 min of requests (prod 2026-12-27). The next turn asks others.
LED_AWAY_AFTER = 5
# This many bot checks in a row (fetch.py is_bot_check) end a site for the turn: all 1,029 of Lutron's pages were one.
BOT_CHECKS_AFTER = 5
_ARTICLE_LD = re.compile(r'"@type"\s*:\s*"(NewsArticle|BlogPosting|Article)"')


# where a page may name a document other than a link's href; a picture's src, alt or title only mentions one
_NOT_AN_ADDRESS = {"href", "alt", "title", "aria-label", "class", "id", "name", "content", "style", "value", "placeholder"}
_QUOTED = re.compile(r"""['"]([^'"<>]+)['"]""")


def _named_pdfs(tree):
    """(address, text) for each PDF an element opens without being a link: a click on a table row (Blue Star), a data-
    attribute (Avanti's data-mce-src) or a frame."""
    for node in tree.css("*"):
        for name, value in node.attributes.items():
            if not value or name in _NOT_AN_ADDRESS or ".pdf" not in value.lower():
                continue
            found = _QUOTED.findall(value) if name.startswith("on") else [value.strip()]
            for address in found:
                if is_pdf_link(address) and "{" not in address and (
                        "/" in address or not re.search(r"[\s:]", address)):
                    near = node.text(deep=True, separator=" ", strip=True)
                    if not near and node.parent is not None and node.parent.tag not in ("body", "html"):
                        near = node.parent.text(deep=True, separator=" ", strip=True)
                    yield address, near


def extract_links(body, base_url):
    """(absolute http(s) link, link text) for each link in an HTML page, fragments removed, in page order; then the PDFs it
    opens in other ways."""
    tree = LexborHTMLParser(body)
    found = []
    for node in tree.css("a[href]"):
        found.append((node.attributes.get("href") or "", node.text(deep=True, separator=" ", strip=True)
                      or node.attributes.get("title") or node.attributes.get("aria-label") or ""))
    if b".pdf" in body.lower():
        found += _named_pdfs(tree)
    links = []
    for href, text in found:
        href = href.strip()
        if not href:
            continue
        try:
            url = urldefrag(urljoin(base_url, href))[0]
            if urlsplit(url).scheme not in ("http", "https"):
                continue
        except ValueError:
            continue
        links.append((url, " ".join(text.split())[:500]))
    return links


def page_context(body, url):
    """What the AI sees about the page a link is on: its address, title and first heading, and whether it is an article."""
    tree = LexborHTMLParser(body)
    title = tree.css_first("title")
    heading = tree.css_first("h1")
    og = tree.css_first('meta[property="og:type"]')
    article = bool(og is not None and (og.attributes.get("content") or "").lower() == "article")
    for script in tree.css('script[type="application/ld+json"]'):
        if _ARTICLE_LD.search(script.text() or ""):
            article = True
    return {"url": url, "title": title.text(strip=True)[:300] if title is not None else "",
            "heading": heading.text(strip=True)[:300] if heading is not None else "", "article": article}


def _seen_key(url):
    """/x and /x/ are one page, and so are a path written plain and percent-encoded ("/A B®" and "/A%20B%C2%AE"); the
    root stays as it is."""
    parts = urlsplit(url)
    path = unquote(parts.path)
    if len(path) > 1 and path.endswith("/"):
        path = path[:-1]
    return urlunsplit(parts._replace(path=path))


def _spellings(url):
    """The ways one page's address may have been stored: as given, plain, percent-encoded, each with and without the
    trailing slash (Ruud links the same product page both ways)."""
    parts = urlsplit(url)
    plain = unquote(parts.path)
    forms = [url] + [urlunsplit(parts._replace(path=path))
                     for path in (plain, quote(plain, safe="/:@!$&'()*+,;=-._~"))]
    out = []
    for form in forms:
        out += [form, _other_slash(form)]
    return [f for f in dict.fromkeys(out) if f is not None]


def _other_slash(url):
    parts = urlsplit(url)
    if len(parts.path) > 1 and parts.path.endswith("/"):
        return urlunsplit(parts._replace(path=parts.path[:-1]))
    if parts.path and parts.path != "/":
        return urlunsplit(parts._replace(path=parts.path + "/"))
    return None


def _sha(url):
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def _rows(conn, sql, args=()):
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchall() if cur.description else []


def run(conn, fetcher, *, brand=None, max_pages=2000, after_page=None, link_checker=None, run_id=None):
    """Each active brand's turn (CRAWLER_WORK_LIST.md): its work comes from `pages`, and links are followed only on pages
    fetched in the turn. max_pages caps the brand's turn (None: no cap, the automatic run's 3-hour turn ends it). Feed
    start addresses (JSON document APIs) keep the walk below, start by start."""
    summary = {"fetched": 0, "not_modified": 0, "failed": 0, "refused": 0, "seconds": {"reading": 0, "link check": 0}}
    before = dict(fetcher.seconds)  # the worker's fetcher goes on from brand to brand
    if brand is not None:
        brand_id = find_brand(conn, brand)
        if brand_id is None:
            raise UnknownTarget(f"No brand called {brand}.")
        brands = _rows(conn, "SELECT id FROM brands WHERE id = %s AND status = 'active'", (brand_id,))
    else:
        brands = _rows(conn, "SELECT id FROM brands WHERE status = 'active' ORDER BY id")

    apply_rules_version(conn)
    for (brand_id,) in brands:
        keywords = load_keywords(conn, brand_id)
        _BrandTurn(conn, fetcher, brand_id, keywords, link_checker, max_pages, after_page, summary, run_id).go()
        feeds = _rows(conn, "SELECT id, url, depth, kind FROM start_urls WHERE brand_id = %s AND status = 'active' "
                            "AND kind = 'feed' ORDER BY id", (brand_id,))
        for start_id, url, depth, kind in feeds:
            if not _active(conn, brand_id, start_id) or time_up():
                break
            _StartCrawl(conn, fetcher, brand_id, start_id, url, depth, kind, keywords, set(), link_checker,
                        max_pages or 2000, after_page, summary).go()
    summary["seconds"].update({part: took - before[part] for part, took in fetcher.seconds.items()})
    return summary


def _active(conn, brand_id, start_id):
    """False once `./crawl stop` has stopped the brand or this start address (a run checks before each page)."""
    return bool(_rows(conn, "SELECT 1 FROM brands b JOIN start_urls s ON s.brand_id = b.id WHERE b.id = %s AND s.id = %s "
                            "AND b.status = 'active' AND s.status = 'active'", (brand_id, start_id)))


class _StartCrawl:
    def __init__(self, conn, fetcher, brand_id, start_id, start_url, depth, kind, keywords, seen, link_checker,
                 max_pages, after_page, summary):
        self.conn, self.fetcher, self.brand_id, self.start_id = conn, fetcher, brand_id, start_id
        self.start_url, self.max_depth, self.kind = urldefrag(start_url)[0], depth, kind
        self.keywords, self.seen, self.link_checker = keywords, seen, link_checker
        self.max_pages, self.after_page, self.summary = max_pages, after_page, summary
        self.prefix = feed_prefix(self.start_url) if kind == "feed" else None
        self.approved = fetcher._approved(brand_id)
        # the brand's start addresses: a link to one is crawled by rule, never sent to the paid link check (2026-11-21:
        # 653 start pages on prod had been judged by it, and a start is crawled whatever it says)
        self.starts = _starts(conn, brand_id)
        self._limits()
        self.heap, self.order = [], 0
        self.search_hosts = set()  # hosts whose search form is already kept

    def _limits(self):
        """Hosts the crawler approved itself (P18): PDFs only, and while on trial only the trial's PDFs."""
        from crawler.hostjudge import trials
        self.pdf_only = {r[0] for r in _rows(self.conn, "SELECT host FROM brand_domains WHERE brand_id = %s "
                                                        "AND status = 'approved' AND scope = 'pdf'", (self.brand_id,))}
        self.trial = trials(self.conn, self.brand_id)
        # another company's site the user approved for this brand's pages only (control.host_answers)
        self.near = {r[0] for r in _rows(self.conn, "SELECT host FROM brand_domains WHERE brand_id = %s "
                                                    "AND status = 'approved' AND scope = 'near'", (self.brand_id,))}
        if self.near:
            from crawler.control import brand_word
            self.brand_word = brand_word(_rows(self.conn, "SELECT name FROM brands WHERE id = %s", (self.brand_id,))[0][0])

    def _too_far(self, url, from_url):
        """True for a web page of another company's site that is not this brand's: not a start address, not linked from one,
        and its address does not name the brand. Its PDFs are taken from the pages that are read."""
        if not self.near or is_pdf_link(url):
            return False
        try:
            parts = urlsplit(url)
            if normalize_host(parts.hostname or "") not in self.near:
                return False
        except ValueError:
            return False
        if any(_sha(form) in self.starts for page in (url, from_url or "") for form in _spellings(page)):
            return False
        path = re.sub(r"[^a-z0-9/]", "", parts.path.lower())
        return not any(word in path for word in self.brand_word)

    def _held_back(self, url, row_id=None):
        """True for a link a PDF-only host may not give: its web pages, or a PDF outside its trial."""
        try:
            host = normalize_host(urlsplit(url).hostname or "")
        except ValueError:
            return False
        if host in self.pdf_only and not is_pdf_link(url):
            return True
        return host in self.trial and row_id not in self.trial[host]

    # ------------------------------------------------------------ the frontier

    def push(self, url, depth, parent_id, kind, priority):
        self.order += 1
        heapq.heappush(self.heap, (depth, priority, self.order, url, depth, parent_id, kind))

    def go(self):
        started = self.fetcher.now()
        run_id = _rows(self.conn, "INSERT INTO crawl_runs (started_at, brand_id, start_url_id) VALUES (%s, %s, %s) "
                                  "RETURNING id", (started, self.brand_id, self.start_id))[0][0]
        self.push(self.start_url, 0, None, "json" if self.kind == "feed" else "page", PDF_FIRST)
        fetched, limit_hit, left = 0, False, 0
        while self.heap:
            _, priority, _, url, depth, parent_id, kind = heapq.heappop(self.heap)
            if _seen_key(url) in self.seen:
                continue
            if fetched >= self.max_pages:
                limit_hit = True
                left = self._over_limit([url] + [item[3] for item in self.heap])
                break
            if not _active(self.conn, self.brand_id, self.start_id):
                break
            if time_up():  # P24: 6 AM; the pages not fetched are still due, so the next run carries on
                break
            if self._newly_approved():
                self.push(url, depth, parent_id, kind, priority)  # judged again after the PDFs that came into scope
                continue
            self.seen.add(_seen_key(url))
            fetched += self._visit(url, depth, parent_id, kind)
        _rows(self.conn, "UPDATE crawl_runs SET finished_at = %s, pages_fetched = %s, limit_hit = %s, links_left = %s "
                         "WHERE id = %s AND started_at = %s", (self.fetcher.now(), fetched, limit_hit, left, run_id, started))

    def _newly_approved(self):
        """A host approved since the run started reaches it: its PDF links recorded as out of scope are queued (within
        the depth limit). True when any were queued."""
        approved = self.fetcher._approved(self.brand_id)
        if set(approved) <= set(self.approved):
            return False
        self.approved, queued = approved, False
        self._limits()
        for row_id, url, depth, parent_id in _rows(
                self.conn, "SELECT id, url, depth, parent_id FROM pages WHERE brand_id = %s AND fetch_state = 'out_of_scope' "
                           "ORDER BY id", (self.brand_id,)):
            if (in_scope(url, approved) and (depth or 0) <= self.max_depth and _seen_key(url) not in self.seen
                    and not self._held_back(url, row_id)):
                _rows(self.conn, "UPDATE pages SET fetch_state = 'queued' WHERE id = %s", (row_id,))
                self.push(url, depth or 0, parent_id, "page", PDF_FIRST)
                queued = True
        return queued

    def _over_limit(self, urls):
        left = set()
        for url in urls:
            if _seen_key(url) in self.seen or _seen_key(url) in left:
                continue
            left.add(_seen_key(url))
            _rows(self.conn, "UPDATE pages SET fetch_state = 'over_limit' WHERE brand_id = %s AND url_sha = %s "
                             "AND fetched_at IS NULL", (self.brand_id, _sha(url)))
        return len(left)

    # ------------------------------------------------------------ one page

    def _visit(self, url, depth, parent_id, kind):
        """Fetch (if due) and walk one page. Returns 1 when a request was attempted, else 0."""
        due, page_id = self.fetcher.due_info(self.brand_id, url)
        links, context, attempted = [], {"url": url, "title": "", "heading": "", "article": False}, 0
        if not due:
            links = self._known_children(page_id)
        else:
            result = self.fetcher.fetch(url, self.brand_id, depth=depth, start_url_id=self.start_id, parent_id=parent_id,
                                        kind=kind)
            self.summary[result.outcome] += 1
            attempted = 0 if result.outcome == "refused" else 1
            page_id = result.page_id
            if result.url and _seen_key(result.url) != _seen_key(url):
                self.seen.add(_seen_key(result.url))  # a redirect's target is not fetched again this run
            if result.outcome == "refused":
                self._refused(url, depth, parent_id, (result.reason or "")[:40] or None,
                              result.url if result.asked else None)
            began = time.monotonic()
            new_pdf = result.outcome == "fetched" and result.is_pdf  # kept once its text says it is English
            if result.body and result.mime and not new_pdf and (result.outcome == "fetched" or result.is_pdf):
                library.keep(self.conn, result.body, result.mime)
            if result.outcome == "fetched":
                if kind == "json":
                    _rows(self.conn, "UPDATE pages SET extraction_status = 'skipped', page_count = 0 WHERE id = %s",
                          (page_id,))
                    links = feed_links(result.body, result.url)
                elif library.EXTENSIONS.get(result.mime) in ("xlsx", "docx"):
                    self._office(page_id, url, result.body, library.EXTENSIONS[result.mime])
                else:
                    index_page(self.conn, page_id, result.body, is_pdf=result.is_pdf)
                    if result.is_pdf:
                        if not self._other_language(page_id, result.body):
                            library.keep(self.conn, result.body, result.mime)
                            record_pdf(self.conn, self.brand_id, page_id, url, result.body)
                    else:
                        links = extract_links(result.body, result.url)
                        context = page_context(result.body, result.url)
                        self._search_form(result.url or url, result.body)
            elif result.same_as is not None:  # a redirect to a page already read: its links, if this one reaches deeper
                if self._deeper(result.same_as):
                    page_id, links = result.same_as, self._known_children(result.same_as)
            elif result.outcome == "not_modified":
                if result.is_pdf and result.body:
                    record_pdf(self.conn, self.brand_id, page_id, url, result.body)
                # an unchanged web page that came whole is searched again: links are read in more places than when it was new
                links = extract_links(result.body, result.url) if result.body and result.mime == "text/html" else \
                    self._known_children(page_id)
            self.summary["seconds"]["reading"] += time.monotonic() - began  # kept, its text read, its links taken out
        if page_id is not None and links:
            if not context["title"]:
                title = _rows(self.conn, "SELECT title FROM page_text WHERE page_id = %s AND page_number = 1", (page_id,))
                context["title"] = (title[0][0] or "") if title else ""
            self._children(page_id, depth + 1, links, context, kind)
        if due and self.after_page is not None:
            self.after_page()  # once per page read, after its links are recorded, so a stop mid-run keeps them
        return attempted

    def _other_language(self, page_id, body):
        """True when a PDF or office file is not English (user, 2026-12-27): its text is dropped, no document is made, and it is not asked
        for again. One the library already has stays as it is."""
        if _rows(self.conn, "SELECT 1 FROM documents WHERE content_sha = %s", (hashlib.sha256(body).hexdigest(),)):
            return False
        rows = _rows(self.conn, "SELECT body, left_out FROM page_text WHERE page_id = %s ORDER BY page_number", (page_id,))
        other = language.not_english([r[0] for r in rows])
        if other is None and any(r[1] for r in rows) and not any((r[0] or "").strip() for r in rows):
            other = "es/fr"  # every page a scan OCR read as Spanish or French (textextract.ocr_pages)
        if other is None:
            return False
        _rows(self.conn, "UPDATE page_text SET body = '', has_text = false WHERE page_id = %s", (page_id,))
        _rows(self.conn, "UPDATE pages SET extraction_status = 'skipped', decision = 'skip', decided_by = 'rule', "
                         "decision_reason = %s, next_check_at = %s WHERE id = %s",
              (f"not English ({other})", self.fetcher.now() + NEVER, page_id))
        return True

    def _office(self, page_id, url, body, file_type):
        """A spreadsheet or Word file from a brand site, read like an upload (filereaders.py) and tagged like a PDF. A
        price list is left out, as for uploads (2026-11-21: 479 .xlsx and 339 .docx had been thrown away)."""
        from crawler.filereaders import extract as read_file, nothing_to_read
        from crawler.sheets import SHEET_TYPES, price_sheet
        from crawler.textextract import ExtractError
        name = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
        if file_type in SHEET_TYPES and price_sheet(name):
            _rows(self.conn, "UPDATE pages SET extraction_status = 'skipped', page_count = 0 WHERE id = %s", (page_id,))
            return
        try:
            found = read_file(body, file_type)
        except ExtractError as exc:
            from crawler import issues
            _rows(self.conn, "UPDATE pages SET extraction_status = 'failed' WHERE id = %s", (page_id,))
            issues.record(self.conn, hashlib.sha256(body).hexdigest(), "unreadable",
                          {"error": str(exc), "reader said": exc.detail, "bytes": len(body), "page_id": page_id,
                           "file_type": file_type})
            return
        if nothing_to_read(found, file_type):
            _rows(self.conn, "UPDATE pages SET extraction_status = 'skipped', page_count = 0 WHERE id = %s", (page_id,))
            return
        # is_pdf=True here means "a document the AI tags", as for uploads; found is given, so nothing is read again
        index_page(self.conn, page_id, body, is_pdf=True, found=found)
        if self._other_language(page_id, body):
            return
        record_pdf(self.conn, self.brand_id, page_id, url, body, file_type=file_type)

    def _search_form(self, url, body):
        """The first search form on each of the brand's hosts is kept for site search (P20, crawler/coverage.py)."""
        host = (urlsplit(url).hostname or "").lower()
        if host in self.search_hosts:
            return
        from crawler.coverage import record_search_form
        if record_search_form(self.conn, self.brand_id, url, body) or _rows(
                self.conn, "SELECT 1 FROM site_search_templates WHERE brand_id = %s AND host = %s", (self.brand_id, host)):
            self.search_hosts.add(host)

    def _deeper(self, page_id):
        return True  # the walk goes by depth, not by steps kept on the page (_BrandTurn)

    def _known_children(self, page_id):
        """The links already recorded on this page, so a page that is not read again still leads to its children."""
        if page_id is None:
            return []
        return [tuple(r) for r in _rows(
            self.conn, "SELECT t.url, l.link_text FROM page_links l JOIN pages t ON t.id = l.to_page_id "
                       "WHERE l.from_page_id = %s ORDER BY t.id", (page_id,))]

    def _refused(self, url, depth, parent_id, why, landed=None):
        """A refused fetch (robots.txt, a site not approved, a resting site) keeps a 'refused' row saying why. A start
        address had no row, so it looked never visited forever and the reason was lost (2026-12-26 prod: 1,024 start
        addresses on 80 brands). A page fetched before keeps its row as it is. It is tried again on the next turn.

        landed: where a request that went out was refused (a redirect to a site not approved). Asking again costs a
        request each time (prod run 88: Tripp Lite's 750 addresses, 2 h 18 min, nothing fetched), so it waits, also for a
        page fetched before, and landed is kept: approving that site ends the wait (_release_refused)."""
        again = None
        if landed is not None:
            again = self.fetcher.now() + (RECHECK_AFTER if why == "scope" else RETRY_FAILED_AFTER)
            landed = landed[:2000]
            if _rows(self.conn, "UPDATE pages SET fail_reason = %s, final_url = %s, next_check_at = %s WHERE brand_id = %s "
                                "AND url_sha = %s AND fetched_at IS NOT NULL RETURNING 1",
                     (why, landed, again, self.brand_id, _sha(url))):
                return
        try:
            host_id = self.fetcher._host_row(normalize_host(urlsplit(url).hostname or ""))["id"]
        except ValueError:  # not an address with a host name: only an existing row is marked
            _rows(self.conn, "UPDATE pages SET fetch_state = 'refused', fail_reason = %s WHERE brand_id = %s "
                             "AND url_sha = %s AND fetched_at IS NULL", (why, self.brand_id, _sha(url)))
            return
        _rows(self.conn,
              "INSERT INTO pages (brand_id, host_id, start_url_id, parent_id, url, url_sha, depth, fetch_state, fail_reason, "
              "final_url, next_check_at) VALUES (%s, %s, %s, %s, %s, %s, %s, 'refused', %s, %s, %s) "
              "ON CONFLICT (brand_id, url_sha) DO UPDATE SET fetch_state = 'refused', fail_reason = EXCLUDED.fail_reason, "
              "final_url = EXCLUDED.final_url, next_check_at = EXCLUDED.next_check_at WHERE pages.fetched_at IS NULL",
              (self.brand_id, host_id, self.start_id, parent_id, url, _sha(url), depth, why, landed, again))

    def _release_refused(self):
        """Pages waiting because they redirect to a site not approved are due now if that site has been approved since."""
        now = self.fetcher.now()
        ready = [row_id for row_id, landed in _rows(
            self.conn, "SELECT id, final_url FROM pages WHERE brand_id = %s AND fetch_state IN ('refused', 'fetched') "
                       "AND fail_reason = 'scope' AND final_url IS NOT NULL AND next_check_at > %s", (self.brand_id, now))
            if in_scope(landed, self.approved)]
        if ready:
            _rows(self.conn, "UPDATE pages SET next_check_at = %s WHERE id = ANY (%s)", (now, ready))

    # ------------------------------------------------------------ links

    def _row(self, url, depth, parent_id, state="queued"):
        """The page row for a link, made if new. Its slash twin and its plain or encoded spelling count as the same page
        (_spellings); of several stored, the one already fetched."""
        found = _rows(self.conn, "SELECT id, fetch_state, decision, decided_by, fetched_at IS NOT NULL, url FROM pages "
                                 "WHERE brand_id = %s AND url_sha = ANY (%s) ORDER BY fetched_at IS NULL, id",
                      (self.brand_id, [_sha(c) for c in _spellings(url)]))
        if found:
            return found[0]
        host_id = self.fetcher._host_row(normalize_host(urlsplit(url).hostname or ""))["id"]
        return _rows(self.conn,
                     "INSERT INTO pages (brand_id, host_id, start_url_id, parent_id, url, url_sha, depth, fetch_state) "
                     "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (brand_id, url_sha) DO UPDATE SET url = pages.url "
                     "RETURNING id, fetch_state, decision, decided_by, fetched_at IS NOT NULL, url",
                     (self.brand_id, host_id, self.start_id, parent_id, url, _sha(url), depth, state))[0]

    def _link(self, from_id, to_id, text):
        _rows(self.conn, "INSERT INTO page_links (from_page_id, to_page_id, link_text, first_seen_at) VALUES (%s, %s, %s, %s) "
                         "ON CONFLICT (from_page_id, to_page_id) DO NOTHING",
              (from_id, to_id, text or None, self.fetcher.now()))

    def _set(self, row_id, fetched, decision, state=None):
        """Store a decision. A page fetched before keeps fetch_state 'fetched'; the decision still rules future runs. A
        failed page still to be crawled stays 'failed' (its retry wait is in next_check_at), so status counts it."""
        _rows(self.conn, "UPDATE pages SET decision = %s, decided_by = %s, decision_reason = %s"
                         + ("" if fetched else ", fetch_state = CASE WHEN fetch_state = 'failed' AND %s = 'queued' "
                                               "THEN fetch_state ELSE %s END") + " WHERE id = %s",
              (("crawl" if decision.verdict == "crawl" else "skip"), decision.by, (decision.reason or "")[:500] or None,
               *(() if fetched else (state, state)), row_id))

    def _child_kind(self, from_kind, url):
        if from_kind == "json" and not is_pdf_link(url) and self.prefix:
            parts = urlsplit(url)
            if (parts.hostname or "") == (urlsplit(self.start_url).hostname or "") and parts.path.startswith(self.prefix):
                return "json"
        return "page"

    def _children(self, from_id, depth, links, context, from_kind):
        unsure, first_text = [], {}
        for url, text in links:
            first_text.setdefault(_seen_key(url), (url, text))
        for url, text in first_text.values():
            kind = self._child_kind(from_kind, url)
            if from_kind == "json" and kind == "page" and not is_pdf_link(url):
                continue  # a feed is walked for its own API and its documents, nothing else
            if not in_scope(url, self.approved):
                if is_pdf_link(url):
                    try:
                        row = self._row(url, depth, from_id, state="out_of_scope")
                    except ValueError:
                        continue  # an address with no usable host name: nothing to record
                    self._link(from_id, row[0], text)
                continue
            if self._too_far(url, context.get("url")):
                continue
            if self._held_back(url):  # a web page of a PDF-only host, or a PDF of a host on trial
                if not is_pdf_link(url):
                    continue
                row = self._row(url, depth, from_id, state="out_of_scope")
                if self._held_back(url, row[0]):  # not one of the trial's PDFs: it waits, still out of scope
                    self._link(from_id, row[0], text)
                    continue
            row = self._row(url, depth, from_id)
            row_id, _, stored_decision, decided_by, fetched, url = row
            self._link(from_id, row_id, text)
            if _seen_key(url) in self.seen:
                continue
            # a PDF one step past the depth is still taken: a dead end, linked from a page already read (2026-11-21:
            # 10,343 PDF links sat as beyond_depth on prod)
            if depth > self.max_depth and not (depth == self.max_depth + 1 and is_pdf_link(url)):
                if not fetched:
                    _rows(self.conn, "UPDATE pages SET fetch_state = 'beyond_depth' WHERE id = %s "
                                     "AND fetch_state IN ('queued', 'over_limit', 'ask_ai')", (row_id,))
                continue
            if decided_by == "user":
                decision = Decision(stored_decision, "your verdict", "user", "skipped_user")
            elif from_kind == "json":
                decision = Decision("crawl", "listed in a document feed", "rule")
            elif any(_sha(form) in self.starts for form in _spellings(url)):
                decision = Decision("crawl", "a start address", "rule")
            elif is_not_document(url):  # before a stored AI yes, which would keep it retried for weeks
                decision = decide(url, text, keywords=self.keywords)
            elif decided_by == "ai" and stored_decision:
                decision = Decision(stored_decision, None, "ai", "skipped_ai")
            else:
                decision = decide(url, text, keywords=self.keywords, page_is_article=context.get("article", False))
            if decision.verdict == "unsure":
                unsure.append((url, text, row_id, fetched))
                continue
            if decision.reason is not None or decision.by != "ai":
                self._set(row_id, fetched, decision, "queued" if decision.verdict == "crawl" else decision.state)
            if decision.verdict == "crawl":
                self._enqueue(url, depth, from_id, kind, decision)
        if unsure:
            self._ask(from_id, depth, unsure, context)

    def _enqueue(self, url, depth, from_id, kind, decision):
        if is_pdf_link(url):
            priority = PDF_FIRST
        elif kind == "json" or decision.preferred:
            priority = PREFERRED
        else:
            priority = OTHER
        self.push(url, depth, from_id, kind, priority)

    def _ask(self, from_id, depth, unsure, context):
        asked = [(url, text) for url, text, _, _ in unsure]
        answers = {}
        began = time.monotonic()
        if self.link_checker is not None:
            answers = self.link_checker.check(self.conn, self.brand_id, from_id,
                                              {k: context.get(k, "") for k in ("url", "title", "heading")}, asked)
        self.summary["seconds"]["link check"] += time.monotonic() - began
        touched = set()
        for url, text, row_id, fetched in unsure:
            answer = answers.get(url)
            if answer is None:
                if not fetched:
                    _rows(self.conn, "UPDATE pages SET fetch_state = 'ask_ai', decision = NULL, decided_by = NULL "
                                     "WHERE id = %s", (row_id,))
                continue
            crawl, reason = answer
            decision = Decision("crawl" if crawl else "skip", reason, "ai", None if crawl else "skipped_ai")
            self._set(row_id, fetched, decision, "queued" if crawl else "skipped_ai")
            touched.add(((urlsplit(url).hostname or "").lower(), parent_folder(url)))
            if crawl:
                self._enqueue(url, depth, from_id, "page", decision)
        for host, folder in touched:
            self._learn(host, folder)

    def _learn(self, host, folder):
        """After LEARN_AFTER matching AI answers for one host's folder, and none the other way, a rule decides for free."""
        if not folder or not all(is_valid_keyword(part) and not part.endswith("*") for part in folder.split("/")):
            return
        if any(k.host == host and k.keyword == folder for k in self.keywords):
            return
        votes = {"crawl": 0, "skip": 0}
        for url, decision in _rows(
                self.conn, "SELECT p.url, p.decision FROM pages p JOIN hosts h ON h.id = p.host_id "
                           "WHERE p.brand_id = %s AND h.host = %s AND p.decided_by = 'ai' AND p.decision IS NOT NULL",
                (self.brand_id, host)):
            if parent_folder(url) == folder:
                votes[decision] += 1
        for verdict, other in (("crawl", "skip"), ("skip", "crawl")):
            if votes[verdict] >= LEARN_AFTER and votes[other] == 0:
                effect = "prefer" if verdict == "crawl" else "skip"
                made = _rows(self.conn, "INSERT INTO crawl_keywords (keyword, effect, brand_id, host, source, note) "
                                        "VALUES (%s, %s, %s, %s, 'learned', %s) ON CONFLICT ON CONSTRAINT "
                                        "crawl_keywords_one_rule DO NOTHING RETURNING id",
                             (folder, effect, self.brand_id, host, f"learned from {votes[verdict]} AI answers"))
                if made:  # a rule the user switched off stays off
                    self.keywords.append(Keyword(folder, effect, host, "learned"))
                    self._learned(host, folder)

    def _learned(self, host, folder):
        """A folder rule was just made: the stored links it covers are decided again now (CRAWLER_WORK_LIST.md D2)."""
        redecide(self.conn, self.brand_id, host=host, folder=folder)


# ------------------------------------------------------------ the work list (CRAWLER_WORK_LIST.md, locked 2026-12-06)
#
# The walk above rebuilt each turn's work by walking every known page from every start address (prod run 63: 18.7 of 39
# worker hours fetched nothing; `pages` had 88.9 M row updates). A brand's turn now takes its work from `pages` and
# follows links only on pages it fetches. The walk's other jobs are done where they happen instead: a rule change, a
# rules-code change and a host approval decide the stored rows they reach at once (D2), and each page keeps "steps
# left", the most link-steps any start address still allows below it (D9).

RELINK, NEW_PDF, NEW_PAGE, RECHECK, REFUSED = -1, 0, 1, 2, 3  # D10: new PDFs, new pages, then rechecks


def _steps_ok(steps, url):
    """Links are followed while steps are left, and a PDF one step past (a dead end linked from a page already read)."""
    return steps is not None and (steps >= 0 or (steps == -1 and is_pdf_link(url)))


def _filtered_list(url):
    """The address without its ? part, for a web page asked for with one; None for any other address."""
    page, asked, _ = url.partition("?")
    return page if asked and not is_pdf_link(url) else None


def _brand_active(conn, brand_id):
    return bool(_rows(conn, "SELECT 1 FROM brands WHERE id = %s AND status = 'active'", (brand_id,)))


def apply_rules_version(conn):
    """D2: when crawler/rules.py's RULES_VERSION moves, every stored rule decision is made again, once. The row update
    is the claim: of several workers starting together, one does it."""
    from crawler.rules import RULES_VERSION
    if _rows(conn, "UPDATE rules_applied SET rules_version = %s WHERE id = 1 AND rules_version <> %s RETURNING 1",
             (RULES_VERSION, RULES_VERSION)):
        redecide(conn)


NEVER = timedelta(days=3650)  # the next check of a file that is not asked for again


def _starts(conn, brand_id):
    """The brand's active start addresses (their hashes), without the ones a sitemap listed in another language."""
    return {sha for sha, url, found_by in _rows(
        conn, "SELECT url_sha, url, found_by FROM start_urls WHERE brand_id = %s AND status = 'active'", (brand_id,))
        if found_by != "sitemap" or not foreign_section(url)}


def redecide(conn, brand_id=None, *, host=None, folder=None):
    """D2: decide again the stored links a rule change can reach: one host folder (a learned rule), a brand, or every
    brand. Only rows the rules decided or nobody decided yet; the user's and the AI's verdicts stand. Returns the rows
    that are now waiting to be fetched: (id, url, steps, depth, parent_id, start_url_id)."""
    now_waiting = []
    brands = [brand_id] if brand_id is not None else [r[0] for r in _rows(conn, "SELECT id FROM brands ORDER BY id")]
    for bid in brands:
        keywords = load_keywords(conn, bid)
        starts = _starts(conn, bid)
        sql = ("SELECT p.id, p.url, p.fetch_state, p.decision, p.fetched_at IS NOT NULL, l.link_text, "
               "COALESCE(p.steps_left, COALESCE(s.depth, 3) - p.depth), p.depth, p.parent_id, p.start_url_id "
               "FROM pages p LEFT JOIN start_urls s ON s.id = p.start_url_id "
               "LEFT JOIN page_links l ON l.from_page_id = p.parent_id AND l.to_page_id = p.id "
               "WHERE p.brand_id = %s AND p.start_url_id IS NOT NULL "
               "AND (p.decided_by = 'rule' OR (p.decided_by IS NULL AND p.fetch_state IN ('queued', 'over_limit', 'ask_ai')))")
        args = [bid]
        if host is not None:
            sql += " AND p.host_id = (SELECT id FROM hosts WHERE host = %s)"
            args.append(host)
        for row_id, url, state, stored, fetched, text, steps, depth, parent_id, start_id in _rows(conn, sql, args):
            if folder is not None and parent_folder(url) != folder:
                continue
            if any(_sha(form) in starts for form in _spellings(url)):
                decision = Decision("crawl", "a start address", "rule")
            else:
                decision = decide(url, text, keywords=keywords)
            if decision.verdict == "unsure":
                if not fetched and state != "ask_ai":
                    _rows(conn, "UPDATE pages SET fetch_state = 'ask_ai', decision = NULL, decided_by = NULL, "
                                "decision_reason = NULL WHERE id = %s", (row_id,))
                continue
            verdict = "crawl" if decision.verdict == "crawl" else "skip"
            reason = (decision.reason or "")[:500] or None
            if fetched:  # a page read before keeps fetch_state 'fetched'; the decision still rules its recheck
                if stored != verdict:
                    _rows(conn, "UPDATE pages SET decision = %s, decided_by = %s, decision_reason = %s WHERE id = %s",
                          (verdict, decision.by, reason, row_id))
                continue
            if verdict == "crawl":
                target = state if state in ("queued", "over_limit", "failed", "refused") else (
                    "queued" if _steps_ok(steps, url) else "beyond_depth")
            else:
                target = decision.state
            if stored != verdict or state != target:
                _rows(conn, "UPDATE pages SET decision = %s, decided_by = %s, decision_reason = %s, fetch_state = %s "
                            "WHERE id = %s", (verdict, decision.by, reason, target, row_id))
                if target == "queued":
                    now_waiting.append((row_id, url, steps, depth, parent_id, start_id))
    return now_waiting


class _BrandTurn(_StartCrawl):
    """One brand's turn: what `pages` says is waiting, in D10's order, until the turn ends or the list is empty."""

    def __init__(self, conn, fetcher, brand_id, keywords, link_checker, max_pages, after_page, summary, run_id=None):
        self.conn, self.fetcher, self.brand_id, self.start_id = conn, fetcher, brand_id, None
        self.start_url, self.max_depth, self.kind, self.prefix = None, None, "page", None
        self.keywords, self.seen, self.link_checker = keywords, set(), link_checker
        self.max_pages, self.after_page, self.summary, self.run_id = max_pages, after_page, summary, run_id
        self.approved = fetcher._approved(brand_id)
        self.starts = _starts(conn, brand_id)
        self._limits()
        self.heap, self.order = [], 0
        self.search_hosts = set()
        self.steps, self.child_steps, self.child_depth = 1, 0, 1  # of the page being taken; of its links
        self.resting, self.held = {}, {}  # host -> when its rest ends; host -> the turn's items waiting for that
        self.codes, self.files = {}, {}  # _known_files: a file's key -> [its row, its address, may take a newer address]
        self.turned_away = {}  # a page's address without its ? part -> 403s in a row on its filtered versions
        self.led_away, self.only_leads_away = {}, set()  # host -> its addresses that led elsewhere; hosts left for the turn
        self.bot_checks = {}  # host -> bot checks in a row

    # ------------------------------------------------------------ the list

    def _put(self, group, rank, preference, url, steps, depth, parent_id, start_id, relink_id=None):
        self.order += 1
        heapq.heappush(self.heap, (group, rank, preference, self.order, url, steps, depth, parent_id, start_id, relink_id))

    def _put_waiting(self, url, steps, depth, parent_id, start_id, fetched, refused=False, preferred=False):
        if fetched:  # a file with a code goes last: a page read before it may give it a newer one (_same_file)
            self._put(RECHECK, 0 if file_key(url, self.codes) is None else 1, 0, url, steps, depth, parent_id, start_id)
        elif refused:
            self._put(REFUSED, 0, 0, url, steps, depth, parent_id, start_id)
        elif is_pdf_link(url):
            self._put(NEW_PDF, -steps, 0, url, steps, depth, parent_id, start_id)
        else:
            self._put(NEW_PAGE, -steps, 0 if preferred else 1, url, steps, depth, parent_id, start_id)

    def _load(self):
        now = self.fetcher.now()
        # every active start address whose page is due, whatever its row says, at its start's depth (D3 details)
        for start_id, url, depth, page_id, next_check, fetched, steps in _rows(
                self.conn, "SELECT s.id, s.url, s.depth, p.id, p.next_check_at, p.fetched_at IS NOT NULL, "
                           "COALESCE(p.steps_left, COALESCE(rs.depth, 3) - p.depth) "
                           "FROM start_urls s LEFT JOIN pages p ON p.brand_id = s.brand_id AND p.url_sha = s.url_sha "
                           "LEFT JOIN start_urls rs ON rs.id = p.start_url_id "
                           "WHERE s.brand_id = %s AND s.status = 'active' AND s.kind = 'page' ORDER BY s.id",
                (self.brand_id,)):
            url = urldefrag(url)[0]
            if foreign_section(url) and _sha(url) not in self.starts:
                continue
            due = next_check is None or next_check <= now
            if page_id is not None and (steps is None or steps < depth):
                _rows(self.conn, "UPDATE pages SET steps_left = %s WHERE id = %s", (depth, page_id))
                if not due:  # D3: a known page that became a start, or a start made deeper: its links once more
                    self._put(RELINK, 0, 0, url, depth, 0, None, start_id, page_id)
            if due:
                self._put_waiting(url, depth, 0, None, start_id, bool(fetched))
        # what is waiting: new pages, due rechecks, retries, and links back in reach (D1, D9)
        for row_id, url, depth, fetched, state, decided_by, decision, steps, start_id, parent_id, leads in _rows(
                self.conn,
                "SELECT p.id, p.url, p.depth, p.fetched_at IS NOT NULL, p.fetch_state, p.decided_by, p.decision, "
                "COALESCE(p.steps_left, COALESCE(s.depth, 3) - p.depth), p.start_url_id, p.parent_id, "
                # a page read before, one step past the limit, that links to a document: a new manual may appear on it
                # (prod 2026-12-27: 1,729 such pages were weeks late; those that lead to no document stay left out)
                "CASE WHEN p.fetch_state = 'fetched' AND COALESCE(p.steps_left, COALESCE(s.depth, 3) - p.depth) = -1 THEN "
                "EXISTS (SELECT 1 FROM page_links l JOIN document_urls u ON u.page_id = l.to_page_id "
                "WHERE l.from_page_id = p.id) ELSE FALSE END "
                "FROM pages p JOIN start_urls s ON s.id = p.start_url_id "
                "WHERE p.brand_id = %s AND s.status = 'active' AND s.kind = 'page' AND p.decision IS DISTINCT FROM 'skip' AND ("
                " p.fetch_state IN ('queued', 'over_limit')"
                " OR (p.fetch_state IN ('failed', 'refused') AND (p.next_check_at IS NULL OR p.next_check_at <= %s))"
                " OR (p.fetch_state = 'fetched' AND p.next_check_at <= %s)"
                " OR (p.fetch_state = 'beyond_depth' AND (COALESCE(p.steps_left, COALESCE(s.depth, 3) - p.depth) >= 0"
                "  OR (COALESCE(p.steps_left, COALESCE(s.depth, 3) - p.depth) = -1"
                "      AND " + PDF_LINK_SQL.format("p.url") + "))))"
                " ORDER BY p.next_check_at NULLS FIRST, p.id",
                (self.brand_id, now, now)):
            if not (_steps_ok(steps, url) or leads) or not in_scope(url, self.approved) or self._held_back(url, row_id):
                continue
            if self._other_address(row_id, url, state) or (foreign_section(url) and _sha(url) not in self.starts):
                continue
            if state == "beyond_depth":  # back in reach: decided like any link now
                if not self._judge_back(row_id, url, parent_id):
                    continue
            self._put_waiting(url, steps, depth, parent_id, start_id, bool(fetched), refused=state == "refused",
                              preferred=decided_by == "rule" and decision == "crawl")

    def _known_other_language(self):
        """The brand's PDFs due for a check that the library already read and that are not English, by the AI's tag or else
        by their text, are not asked for again (user, 2026-12-27: about 16,000 on prod, 11 seconds each, every month). They
        stay in the library. One with an English page is still checked."""
        now, done = self.fetcher.now(), []
        for row_id, tagged in _rows(
                self.conn, "SELECT p.id, d.language FROM pages p JOIN documents d ON d.content_sha = p.content_sha "
                           "WHERE p.brand_id = %s AND p.is_pdf AND p.fetch_state = 'fetched' AND p.next_check_at <= %s "
                           "AND d.language IS DISTINCT FROM 'en'", (self.brand_id, now)):
            texts = [r[0] or "" for r in _rows(
                self.conn, "SELECT body FROM page_text WHERE page_id = %s ORDER BY page_number", (row_id,))]
            if texts and (not language.has_english(texts) if tagged else language.not_english(texts)):
                done.append(row_id)
        if done:
            _rows(self.conn, "UPDATE pages SET next_check_at = %s WHERE id = ANY (%s)", (now + NEVER, done))

    def _known_files(self):
        """The brand's PDFs on sites that put a changing code in the address (samefile.py): one row stands for each file,
        the last one checked. Its other addresses take its next check, so a file is checked once a month, not once per
        address."""
        now, best, others = self.fetcher.now(), {}, []
        rows = _rows(self.conn, "SELECT id, url, content_sha, next_check_at FROM pages WHERE brand_id = %s AND is_pdf "
                                "AND fetch_state = 'fetched' AND content_sha IS NOT NULL AND host_id IN (SELECT host_id "
                                "FROM pages WHERE brand_id = %s AND is_pdf AND fetch_state = 'fetched' AND url LIKE '%%?%%') "
                                "ORDER BY next_check_at DESC NULLS LAST, id DESC", (self.brand_id, self.brand_id))
        self.codes = learn((url, sha) for _, url, sha, _ in rows)
        for row_id, url, _, next_check in rows if self.codes else ():
            key = file_key(url, self.codes)
            if key is None:
                continue
            if key not in best:
                best[key] = next_check
                self.files[key] = [row_id, url, next_check is not None and next_check <= now]
            elif next_check is not None and next_check <= now < (best[key] or now):
                others.append((row_id, best[key]))
        if others:
            _rows(self.conn, "UPDATE pages p SET next_check_at = o.next_check FROM unnest(%s::bigint[], %s::timestamp[]) "
                             "AS o (id, next_check) WHERE p.id = o.id", ([o[0] for o in others], [o[1] for o in others]))

    def _other_address(self, row_id, url, state):
        """True for a stored address of a file that another row stands for: it is not fetched."""
        key = file_key(url, self.codes)
        if key is None:
            return False
        if key not in self.files:
            if is_pdf_link(url):
                self.files[key] = [row_id, url, True]
            return False
        if self.files[key][0] == row_id:
            return False
        if state in ("queued", "over_limit"):
            self._set(row_id, False, Decision("skip", f"the same file as page {self.files[key][0]}", "rule"), "skipped_rule")
        return True

    def _same_file(self, from_id, url, text):
        """True when a link is a file already known or waiting under another code: it is linked, not fetched. A file due for
        its check takes the new address first, as an old code may have run out."""
        known = self.files.get(file_key(url, self.codes))
        if known is None or known[1] == url:
            return False
        row_id, old, may_change = known
        if may_change and _seen_key(old) not in self.seen and _rows(
                self.conn, "UPDATE pages SET url = %s, url_sha = %s WHERE id = %s AND NOT EXISTS (SELECT 1 FROM pages o "
                           "WHERE o.brand_id = %s AND o.url_sha = %s) RETURNING 1",
                (url, _sha(url), row_id, self.brand_id, _sha(url))):
            self.seen.add(_seen_key(old))  # the old address may be on the turn's list
            known[1:] = [url, False]
            return False
        self._link(from_id, row_id, text)
        return True

    def _judge_back(self, row_id, url, parent_id):
        """A row left beyond the depth that is in reach again: the rules decide it, as the walk would have."""
        if is_pdf_link(url):
            decision = Decision("crawl", "a PDF", "rule")
        else:
            text = _rows(self.conn, "SELECT link_text FROM page_links WHERE from_page_id = %s AND to_page_id = %s",
                         (parent_id, row_id))
            decision = decide(url, text[0][0] if text else None, keywords=self.keywords)
        if decision.verdict == "unsure":
            _rows(self.conn, "UPDATE pages SET fetch_state = 'ask_ai' WHERE id = %s", (row_id,))
            return False
        self._set(row_id, False, decision, "queued" if decision.verdict == "crawl" else decision.state)
        return decision.verdict == "crawl"

    def _deeper(self, page_id):
        """True when this turn's link gives a page already read more steps than any link before it (D9)."""
        steps = self.steps
        return bool(_rows(self.conn, "UPDATE pages SET steps_left = %s WHERE id = %s AND (steps_left IS NULL OR "
                                     "steps_left < %s) RETURNING 1", (steps, page_id, steps)))

    def _already_read(self):
        """A waiting address that another page redirected to was read then: it is that page, so it takes its next check
        instead of being fetched again (prod 2026-12-26: all 3,805 of Toshiba's waiting pages, about 800 on other brands).
        One that allows more steps than the page that led to it still waits: its links go deeper."""
        _rows(self.conn,
              "UPDATE pages w SET fetch_state = 'fetched', fetched_at = f.fetched_at, next_check_at = f.next_check_at, "
              "content_sha = f.content_sha, final_url = w.url, http_status = 200, extraction_status = 'skipped' "
              "FROM pages f LEFT JOIN start_urls fs ON fs.id = f.start_url_id, start_urls ws "
              "WHERE f.brand_id = %s AND w.brand_id = f.brand_id AND w.url = f.final_url AND w.id <> f.id "
              "AND f.fetch_state = 'fetched' AND NOT f.is_pdf AND f.content_sha IS NOT NULL AND f.next_check_at > %s "
              "AND w.fetch_state IN ('queued', 'over_limit') AND w.fetched_at IS NULL AND ws.id = w.start_url_id "
              "AND COALESCE(w.steps_left, COALESCE(ws.depth, 3) - w.depth) <= "
              "COALESCE(f.steps_left, COALESCE(fs.depth, 3) - f.depth)", (self.brand_id, self.fetcher.now()))

    def _release_held(self):
        """A host approved (by the AI host judge before this turn, by you, or a trial topped up): its PDFs held as out of
        scope join the list (the walk used to find them). Returns the rows released."""
        released = []
        for row_id, url, steps, depth, parent_id, start_id in _rows(
                self.conn, "SELECT p.id, p.url, COALESCE(p.steps_left, COALESCE(s.depth, 3) - p.depth), p.depth, "
                           "p.parent_id, p.start_url_id FROM pages p JOIN start_urls s ON s.id = p.start_url_id "
                           "WHERE p.brand_id = %s AND s.status = 'active' AND s.kind = 'page' "
                           "AND p.fetch_state = 'out_of_scope' ORDER BY p.id",
                (self.brand_id,)):
            if in_scope(url, self.approved) and not self._held_back(url, row_id):
                ok = _steps_ok(steps, url)
                _rows(self.conn, "UPDATE pages SET fetch_state = %s WHERE id = %s", ("queued" if ok else "beyond_depth", row_id))
                if ok:
                    released.append((row_id, url, steps, depth, parent_id, start_id))
        return released

    def _ask_waiting(self):
        """D6: links waiting for the AI link check are asked now, grouped by the page that links them, under the same
        money limits; the walk only asked when it passed that page."""
        if self.link_checker is None:
            return
        groups = {}
        for row_id, url, parent_id, parent_url, text, steps in _rows(
                self.conn, "SELECT p.id, p.url, p.parent_id, f.url, l.link_text, "
                           "COALESCE(p.steps_left, COALESCE(s.depth, 3) - p.depth) FROM pages p "
                           "JOIN start_urls s ON s.id = p.start_url_id JOIN pages f ON f.id = p.parent_id "
                           "LEFT JOIN page_links l ON l.from_page_id = p.parent_id AND l.to_page_id = p.id "
                           "WHERE p.brand_id = %s AND s.status = 'active' AND s.kind = 'page' AND p.fetch_state = 'ask_ai' "
                           "ORDER BY p.parent_id, p.id", (self.brand_id,)):
            if _steps_ok(steps, url):
                groups.setdefault((parent_id, parent_url), []).append((url, text, row_id, False, steps))
        for (parent_id, parent_url), rows in groups.items():
            if time_up():
                break
            title = _rows(self.conn, "SELECT title FROM page_text WHERE page_id = %s AND page_number = 1", (parent_id,))
            context = {"url": parent_url, "title": (title[0][0] or "") if title else "", "heading": "", "article": False}
            self.child_steps = max(r[4] for r in rows)
            self._ask(parent_id, self.child_steps, [r[:4] for r in rows], context)

    # ------------------------------------------------------------ the turn

    def go(self):
        started = self.fetcher.now()
        turn_id = _rows(self.conn, "INSERT INTO brand_turns (run_id, brand_id, started_at) VALUES (%s, %s, %s) "
                                   "RETURNING id", (self.run_id, self.brand_id, started))[0][0]
        self._release_held()
        self._release_refused()
        self._already_read()
        self._known_other_language()  # before _known_files: a file's other addresses take its next check
        self._known_files()
        self._ask_waiting()
        zendesk.skip_unedited(self.conn, self.fetcher, self.brand_id, self.approved, time_up, RECHECK_AFTER)
        self._load()
        fetched = 0
        while self._rested() or self.heap:
            item = heapq.heappop(self.heap)
            url, steps, depth, parent_id, start_id, relink_id = item[4:]
            if relink_id is None:
                if _seen_key(url) in self.seen:
                    continue
                if self.max_pages is not None and fetched >= self.max_pages:
                    break
            if not _brand_active(self.conn, self.brand_id) or time_up():
                break
            if self._newly_approved():
                heapq.heappush(self.heap, item)  # judged again after the PDFs that came into scope
                continue
            if relink_id is None:
                if self._rests(item, url) or self.turned_away.get(_filtered_list(url), 0) >= TURNED_AWAY_AFTER:
                    continue
                host = (urlsplit(url).hostname or "").lower()
                if host in self.only_leads_away or self.bot_checks.get(host, 0) >= BOT_CHECKS_AFTER:
                    continue
                self.seen.add(_seen_key(url))
            fetched += self._take(url, steps, depth, parent_id, start_id, relink_id)
        waiting = _rows(self.conn, "SELECT COUNT(*) FROM pages p JOIN start_urls s ON s.id = p.start_url_id "
                                   "WHERE p.brand_id = %s AND s.status = 'active' AND p.fetch_state IN ('queued', 'over_limit') "
                                   "AND p.decision IS DISTINCT FROM 'skip'", (self.brand_id,))[0][0]
        _rows(self.conn, "UPDATE brand_turns SET finished_at = %s, pages_fetched = %s, pages_waiting = %s WHERE id = %s",
              (self.fetcher.now(), fetched, waiting, turn_id))

    def _refused(self, url, depth, parent_id, why, landed=None):
        super()._refused(url, depth, parent_id, why, landed)
        if why != "scope" or landed is None:
            return
        host = (urlsplit(url).hostname or "").lower()
        self.led_away[host] = self.led_away.get(host, 0) + 1
        if self.led_away[host] == LED_AWAY_AFTER and not _rows(
                self.conn, "SELECT 1 FROM pages p JOIN hosts h ON h.id = p.host_id WHERE p.brand_id = %s AND h.host = %s "
                           "AND p.fetched_at IS NOT NULL AND p.fail_reason IS NULL "
                           "AND COALESCE(p.content_type, '') !~* '/(xml|(rss|atom)[+]xml)' LIMIT 1", (self.brand_id, host)):
            self.only_leads_away.add(host)

    def _rests(self, item, url):
        """True for a page of a resting site: held until the rest ends if the turn lasts that long, else left as it is for
        the next turn. The worker goes on with the brand's other sites (Blue-White held one for 3 hours a run)."""
        host, now = (urlsplit(url).hostname or "").lower(), self.fetcher.now()
        if host not in self.resting:
            row = _rows(self.conn, "SELECT rest_until FROM hosts WHERE host = %s AND rest_until > %s", (host, now))
            if not row:
                return False
            self.resting[host] = row[0][0]
        self.held.setdefault(host, []).append(item)
        return True

    def _rested(self):
        """Puts back the pages of every site whose rest is over. True when there were any."""
        over = [host for host, until in self.resting.items() if until <= self.fetcher.now()]
        for host in over:
            del self.resting[host]
            for item in self.held.pop(host, []):
                heapq.heappush(self.heap, item)
        return bool(over)

    def _take(self, url, steps, depth, parent_id, start_id, relink_id):
        self.start_id = start_id
        # -1 at the least: a PDF new on a page past the limit is taken (_steps_ok), its web pages are not
        self.steps, self.child_steps, self.child_depth = steps, max(steps - 1, -1), (depth or 0) + 1
        if relink_id is not None:  # a known page that gained steps: its stored links, nothing fetched
            links = self._known_children(relink_id)
            if links:
                title = _rows(self.conn, "SELECT title FROM page_text WHERE page_id = %s AND page_number = 1", (relink_id,))
                context = {"url": url, "title": (title[0][0] or "") if title else "", "heading": "", "article": False}
                self._children(relink_id, self.child_depth, links, context, "page")
            return 0
        if not self.fetcher.due_info(self.brand_id, url)[0]:
            return 0  # read under another spelling earlier in the turn
        attempted = self._visit(url, depth or 0, parent_id, "page")
        page = _filtered_list(url)
        if attempted:
            state = _rows(self.conn, "SELECT fetch_state, http_status, fail_reason FROM pages WHERE brand_id = %s "
                                     "AND url_sha = %s", (self.brand_id, _sha(url)))
            host = (urlsplit(url).hostname or "").lower()
            checked = bool(state) and state[0][0] == "failed" and state[0][2] == "bot_check"
            self.bot_checks[host] = self.bot_checks.get(host, 0) + 1 if checked else 0
            if page:
                self.turned_away[page] = self.turned_away.get(page, 0) + 1 if state and state[0][:2] == ("failed", 403) else 0
        _rows(self.conn, "UPDATE pages SET steps_left = %s WHERE brand_id = %s AND url_sha = %s "
                         "AND (steps_left IS NULL OR steps_left < %s)", (steps, self.brand_id, _sha(url), steps))
        return attempted

    def _newly_approved(self):
        approved = self.fetcher._approved(self.brand_id)
        if set(approved) <= set(self.approved):
            return False
        self.approved = approved
        self._limits()
        released = self._release_held()
        for row_id, url, steps, depth, parent_id, start_id in released:
            self._put_waiting(url, steps, depth, parent_id, start_id, False)
        return bool(released)

    # ------------------------------------------------------------ links of a fetched page

    def _row(self, url, depth, parent_id, state="queued"):
        """As the walk's, plus the row's steps left and next check; a new row gets this link's steps."""
        found = _rows(self.conn, "SELECT p.id, p.fetch_state, p.decision, p.decided_by, p.fetched_at IS NOT NULL, p.url, "
                                 "COALESCE(p.steps_left, COALESCE(s.depth, 3) - p.depth), p.next_check_at FROM pages p "
                                 "LEFT JOIN start_urls s ON s.id = p.start_url_id "
                                 "WHERE p.brand_id = %s AND p.url_sha = ANY (%s) ORDER BY p.fetched_at IS NULL, p.id",
                      (self.brand_id, [_sha(c) for c in _spellings(url)]))
        if found:
            return found[0]
        host_id = self.fetcher._host_row(normalize_host(urlsplit(url).hostname or ""))["id"]
        return _rows(self.conn,
                     "INSERT INTO pages (brand_id, host_id, start_url_id, parent_id, url, url_sha, depth, fetch_state, "
                     "steps_left) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                     "ON CONFLICT (brand_id, url_sha) DO UPDATE SET url = pages.url "
                     "RETURNING id, fetch_state, decision, decided_by, fetched_at IS NOT NULL, url, steps_left, next_check_at",
                     (self.brand_id, host_id, self.start_id, parent_id, url, _sha(url), depth, state, self.child_steps))[0]

    def _raise(self, row, steps):
        """D9: a row's steps only go up. True when they did."""
        if row[6] is not None and steps <= row[6]:
            return False
        _rows(self.conn, "UPDATE pages SET steps_left = %s WHERE id = %s", (steps, row[0]))
        return True

    def _children(self, from_id, depth, links, context, from_kind):
        steps, now = self.child_steps, self.fetcher.now()
        unsure, first_text = [], {}
        for url, text in links:
            first_text.setdefault(_seen_key(url), (url, text))
        for url, text in first_text.values():
            if not in_scope(url, self.approved):
                if is_pdf_link(url):
                    try:
                        row = self._row(url, depth, from_id, state="out_of_scope")
                    except ValueError:
                        continue  # an address with no usable host name: nothing to record
                    self._link(from_id, row[0], text)
                    self._raise(row, steps)
                continue
            if self._too_far(url, context.get("url")):
                continue
            if self._held_back(url):  # a web page of a PDF-only host, or a PDF of a host on trial
                if not is_pdf_link(url):
                    continue
                row = self._row(url, depth, from_id, state="out_of_scope")
                if self._held_back(url, row[0]):  # not one of the trial's PDFs: it waits, still out of scope
                    self._link(from_id, row[0], text)
                    self._raise(row, steps)
                    continue
            if self._same_file(from_id, url, text):
                continue
            row = self._row(url, depth, from_id)
            row_id, state, stored_decision, decided_by, fetched, url, _, next_check = row
            key = file_key(url, self.codes)
            if key is not None and is_pdf_link(url):
                self.files.setdefault(key, [row_id, url, False])
            self._link(from_id, row_id, text)
            rose = self._raise(row, steps)
            if _seen_key(url) in self.seen:
                continue
            if not _steps_ok(steps, url):
                if not fetched and state in ("queued", "over_limit", "ask_ai"):
                    _rows(self.conn, "UPDATE pages SET fetch_state = 'beyond_depth' WHERE id = %s", (row_id,))
                continue
            if decided_by == "user":
                decision = Decision(stored_decision, "your verdict", "user", "skipped_user")
            elif any(_sha(form) in self.starts for form in _spellings(url)):
                decision = Decision("crawl", "a start address", "rule")
            elif is_not_document(url):  # before a stored AI yes, which would keep it retried for weeks
                decision = decide(url, text, keywords=self.keywords)
            elif decided_by == "ai" and stored_decision:
                decision = Decision(stored_decision, None, "ai", "skipped_ai")
            else:
                decision = decide(url, text, keywords=self.keywords, page_is_article=context.get("article", False))
            if decision.verdict == "unsure":
                unsure.append((url, text, row_id, fetched))
                continue
            crawl = decision.verdict == "crawl"
            target = "queued" if crawl else decision.state
            changed = (stored_decision != ("crawl" if crawl else "skip") or decided_by != decision.by
                       or (not fetched and state != target and not (state in ("failed", "over_limit") and crawl)))
            if changed and (decision.reason is not None or decision.by != "ai"):  # a write that changes nothing is not made
                self._set(row_id, fetched, decision, target)
            if crawl:
                if fetched and next_check is not None and next_check > now:
                    if rose:  # a known page that gained steps: its links once more, nothing fetched (D9)
                        self._put(RELINK, 0, 0, url, steps, depth, from_id, self.start_id, row_id)
                    continue
                self._put_waiting(url, steps, depth, from_id, self.start_id, fetched, preferred=decision.preferred)
        if unsure:
            self._ask(from_id, steps, unsure, context)

    def _enqueue(self, url, steps, from_id, kind, decision):
        """A link the AI said yes to (the walk's _ask calls this with the child's steps in place of a depth)."""
        found = _rows(self.conn, "SELECT fetched_at IS NOT NULL, next_check_at, start_url_id, depth FROM pages "
                                 "WHERE brand_id = %s AND url_sha = %s", (self.brand_id, _sha(url)))
        fetched, next_check, start_id, depth = found[0] if found else (False, None, self.start_id, self.child_depth)
        if fetched and next_check is not None and next_check > self.fetcher.now():
            return
        # the row's own start address: links asked from the list are taken before any page of the turn sets one
        self._put_waiting(url, steps, depth, from_id, start_id or self.start_id, fetched, preferred=decision.preferred)

    def _learned(self, host, folder):
        for row_id, url, steps, depth, parent_id, start_id in redecide(self.conn, self.brand_id, host=host, folder=folder):
            if _steps_ok(steps, url) and in_scope(url, self.approved) and not self._held_back(url, row_id):
                self._put_waiting(url, steps, depth, parent_id, start_id, False, preferred=True)
