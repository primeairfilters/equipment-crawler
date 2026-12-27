"""Free discovery: `Sitemap:` lines in an approved host's cached robots.txt, read through the safe fetcher.

A sitemap is asked for only when it is due (its recheck date, or its retry wait after a failure), and then read in full
even when it has not changed, so an unchanged index still leads to its sitemaps and a start address added since gets
its pages (2026-11-21: an unchanged one came back with no body and was dropped, and every sitemap was asked for every
night)."""
import hashlib
import re
from urllib.parse import urljoin, urlsplit

from defusedxml import ElementTree

from crawler.brands import UnknownTarget, find_brand
from crawler.control import brand_word, own_site
from crawler.fetch import RECHECK_AFTER, _Refused
from crawler.hosts import in_scope, normalize_host
from crawler.language import foreign_file, foreign_section, foreign_sitemap
from crawler.rules import is_pdf_link

MAX_SITEMAP_URLS = 5000
MAX_LISTED_PDFS = 20_000  # of one sitemap of a site with no start address (assets.lutron.com lists 9,576)
_SITEMAP_LINE = re.compile(r"^\s*sitemap\s*:\s*(\S+)", re.I | re.M)


def _rows(conn, sql, args=()):
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchall()


def _locs(body, max_urls=None):
    """(kind, [loc, ...]) from sitemap XML: kind is 'urlset' or 'index'. Anything odd gives (None, []). Every address
    unless max_urls is given (the body itself is capped by the fetcher)."""
    try:
        root = ElementTree.fromstring(body, forbid_dtd=True)
    except Exception:  # not XML, a DTD, entities, or a bomb
        return None, []
    kind = {"urlset": "urlset", "sitemapindex": "index"}.get(root.tag.rsplit("}", 1)[-1])
    if kind is None:
        return None, []
    locs = []
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1] == "loc" and node.text and node.text.strip():
            locs.append(node.text.strip())
            if max_urls is not None and len(locs) >= max_urls:
                break
    return kind, locs


def _host_and_path(url):
    try:
        parts = urlsplit(url)
        return normalize_host(parts.hostname or ""), parts.path or "/"
    except ValueError:
        return None, None


def _wait(conn, fetcher, brand_id, url, result):
    """A sitemap that was asked for and led to a site not approved is asked for again in 30 days, not every turn: refused
    sitemaps kept no row (as pages did, crawl.py _refused)."""
    host_id = fetcher._host_row(_host_and_path(url)[0])["id"]
    with conn.cursor() as cur:
        cur.execute("INSERT INTO pages (brand_id, host_id, url, url_sha, fetch_state, fail_reason, final_url, next_check_at) "
                    "VALUES (%s, %s, %s, %s, 'refused', %s, %s, %s) ON CONFLICT (brand_id, url_sha) DO UPDATE SET "
                    "fail_reason = EXCLUDED.fail_reason, final_url = EXCLUDED.final_url, next_check_at = EXCLUDED.next_check_at",
                    (brand_id, host_id, url, hashlib.sha256(url.encode("utf-8")).hexdigest(), (result.reason or "")[:40],
                     (result.url or url)[:2000], fetcher.now() + RECHECK_AFTER))


def _home(host, scheme="https"):
    return f"{scheme}://{host}/"


def _learn_robots(fetcher, host, approved):
    """Reads the robots.txt of an approved site that no page is asked of, once in RECHECK_AFTER."""
    row = fetcher._host_row(host)
    asked = _rows(fetcher.conn, "SELECT robots_fetched_at FROM hosts WHERE id = %s", (row["id"],))[0][0]
    if asked is not None and fetcher.now() - asked < RECHECK_AFTER:
        return
    try:
        for home in (_home(host), _home(host, "http")):  # an old site may only answer http
            fetcher._robots_allows(row["id"], fetcher._target(home, approved), home, approved)
            if _rows(fetcher.conn, "SELECT robots_status FROM hosts WHERE id = %s", (row["id"],))[0][0]:
                return
            if home.startswith("https:"):
                fetcher._exec("UPDATE hosts SET robots_fetched_at = NULL WHERE id = %s", (row["id"],))
    except _Refused:
        pass  # resting, or not a site the crawler may ask


def read_sitemaps(conn, fetcher, brand_name, *, max_urls=MAX_SITEMAP_URLS):
    brand_id = find_brand(conn, brand_name)
    if brand_id is None:
        raise UnknownTarget(f"No brand called {brand_name}.")
    scopes = dict(_rows(conn, "SELECT host, scope FROM brand_domains WHERE brand_id = %s AND status = 'approved' "
                              "AND scope <> 'near'", (brand_id,)))
    approved = list(scopes)  # near: another company's site, its list is not this brand's
    sections, sites = [], {}
    for (start,) in _rows(conn, "SELECT url FROM start_urls WHERE brand_id = %s AND status = 'active'", (brand_id,)):
        host, path = _host_and_path(start)
        sites.setdefault(host, start)
        folder = path[: path.rfind("/") + 1]  # the start URL's own folder; a site's top folder is too wide to use
        if host and folder not in ("", "/"):
            sections.append((host, folder))
    # approved sites no start address is on: nothing ever asked them (prod 2026-12-27: 241 sites; Lutron's documents site
    # lists 9,576 PDFs). Only the PDFs they list are taken; from a site that is not plainly the brand's, those that name it
    listing = {host for host in approved if host not in sites and scopes[host] == "all"}
    if not sections and not listing:
        return 0
    for host in sorted(listing):
        _learn_robots(fetcher, host, approved)
    word, own = brand_word(brand_name), {host for host in listing if own_site(brand_name, host)}

    def listed_pdf(host, path, loc):
        return host in listing and is_pdf_link(loc) and not foreign_file(loc) and (
            host in own or any(w in re.sub(r"[^a-z0-9/]", "", path.lower()) for w in word))

    sitemap_urls = []
    for host in approved:
        rows = _rows(conn, "SELECT robots_body, robots_status FROM hosts WHERE host = %s", (host,))
        if rows and rows[0][0] and rows[0][1] is not None and 200 <= rows[0][1] < 300:
            # some write only a path ("Sitemap: /sitemap.xml", 20 of them on prod 2026-12-27)
            sitemap_urls += [urljoin(sites.get(host, _home(host)), u) for u in _SITEMAP_LINE.findall(rows[0][0])]

    added = 0

    def take(locs):
        """At most max_urls of one sitemap's addresses that are under a start section: the limit counts the matches,
        not the sitemap's first addresses (2026-11-21: a big sitemap listing the section late gave nothing)."""
        nonlocal added
        matched = pdfs = 0
        for loc in locs:
            if matched >= max_urls or pdfs >= MAX_LISTED_PDFS:
                break
            host, path = _host_and_path(loc)
            if host is None or len(loc) > 2048 or not in_scope(loc, approved) or foreign_section(loc):
                continue
            if any(host == h and path.startswith(p) for h, p in sections):
                matched += 1
            elif listed_pdf(host, path, loc):
                pdfs += 1
            else:
                continue
            with conn.cursor() as cur:
                # a listed page is its own start, so one link deep reaches its documents (D60)
                cur.execute("INSERT INTO start_urls (brand_id, url, url_sha, found_by, depth) VALUES (%s, %s, %s, 'sitemap', 1) "
                            "ON CONFLICT (brand_id, url_sha) DO NOTHING",
                            (brand_id, loc, hashlib.sha256(loc.encode("utf-8")).hexdigest()))
                added += 1 if cur.rowcount == 1 else 0

    def read(url):
        if foreign_sitemap(url) or not in_scope(url, approved) or not fetcher.is_due(brand_id, url):
            return None, []
        result = fetcher.fetch(url, brand_id, xml=True)
        if result.outcome == "refused" and result.asked:
            _wait(conn, fetcher, brand_id, url, result)
        if result.outcome not in ("fetched", "not_modified") or not result.body:
            return None, []
        kind, locs = _locs(result.body)
        return kind, locs[:max_urls] if kind == "index" else locs  # an index: at most max_urls sitemaps to read

    seen = set()
    for url in dict.fromkeys(sitemap_urls):
        kind, locs = read(url)
        if kind == "urlset":
            take(locs)
        elif kind == "index":
            for child in locs:  # one level down only; an index inside an index is looked at but not followed
                if child not in seen:
                    seen.add(child)
                    child_kind, child_locs = read(child)
                    if child_kind == "urlset":
                        take(child_locs)
    return added
