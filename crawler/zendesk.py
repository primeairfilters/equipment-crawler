"""Help centers (Zendesk): an article page is read through the site's own help-center API.

Some help centers turn the crawler away on their article pages but answer on the help-center API, which their
robots.txt also allows (support.trane.com, 2026-11-21: 403 on all 2,494 article pages, 200 on the API). An address
like /hc/en-us/articles/123-title is asked for as /api/v2/help_center/en-us/articles/123.json, and the article is kept
as a small web page (its title and its body) under its own address. The fetcher falls back to the page when the API
does not answer with one article.
"""
import json
import re
from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import urlsplit, urlunsplit

from crawler.hosts import in_scope, normalize_host

_ARTICLE = re.compile(r"^/hc/([a-z]{2}(?:-[a-z0-9]{2,4})?)/articles/(\d+)(?:-[^/]*)?/?$", re.IGNORECASE)


def article_api(url):
    """The help-center API address for a help-center article page, else None."""
    parts = urlsplit(url)
    found = _ARTICLE.match(parts.path)
    if not found or parts.path.lower().endswith(".pdf"):
        return None
    return urlunsplit((parts.scheme, parts.netloc,
                       f"/api/v2/help_center/{found.group(1).lower()}/articles/{found.group(2)}.json", "", ""))


def article_html(body):
    """The API's answer as a small web page (title and body), or None when it is not one article."""
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return None
    article = data.get("article") if isinstance(data, dict) else None
    if not isinstance(article, dict) or not isinstance(article.get("body"), str):
        return None
    title = escape(str(article.get("title") or ""))
    return f"<html><head><title>{title}</title></head><body><h1>{title}</h1>{article['body']}</body></html>".encode()


LIST_FROM = 5  # articles due on one help center before its list is read instead
LIST_PAGES = 100  # of 100 articles; the API gives no more this way
EDIT_MARGIN = timedelta(hours=1)  # an article edited this close to when it was read is read again


def skip_unedited(conn, fetcher, brand_id, approved, time_up, again):
    """Moves the next check of every read article its help center's list says was not edited since, so only the edited
    ones, and those no longer listed, are asked for (prod 2026-12-27: Trane's 2,698 took 7.5 hours a month to say
    'unchanged'; its list is 26 requests). edited_at is the article's own text; updated_at also moves with a vote. again: how long an
    unedited one waits."""
    centers = {}
    with conn.cursor() as cur:
        cur.execute("SELECT id, url, fetched_at, next_check_at FROM pages WHERE brand_id = %s AND fetch_state = 'fetched' "
                    "AND content_sha IS NOT NULL AND NOT is_pdf AND url LIKE '%%/hc/%%/articles/%%'", (brand_id,))
        for row_id, url, read_at, next_check in cur.fetchall():
            api = article_api(url)
            if api and in_scope(url, approved):
                folder, number = api.rsplit("/", 1)
                centers.setdefault(folder, []).append((number.split(".")[0], row_id, read_at, next_check))
    for folder, rows in centers.items():
        now = fetcher.now()
        due = sum(1 for r in rows if r[3] is None or r[3] <= now)
        page = 1
        while due >= LIST_FROM and page <= LIST_PAGES and not time_up():
            result = fetcher.get_json(f"{folder}.json?per_page=100&page={page}", [normalize_host(urlsplit(folder).hostname)])
            edited, pages = _edited(result.body) if result.outcome == "fetched" else ({}, 0)
            same = [row_id for number, row_id, read_at, _ in rows if number in edited and edited[number] < read_at - EDIT_MARGIN]
            if same:
                with conn.cursor() as cur:
                    cur.execute("UPDATE pages SET next_check_at = %s WHERE id = ANY (%s)", (now + again, same))
            if page >= pages or pages >= due:  # read, refused, or longer than asking for each one
                break
            page += 1


def _edited(body):
    """({article number: when its text was last edited, UTC}, pages in the list) of one page of the list."""
    try:
        data = json.loads(body)
        return {str(a["id"]): datetime.fromisoformat(a["edited_at"]).astimezone(timezone.utc).replace(tzinfo=None)
                for a in data["articles"] if a.get("edited_at")}, int(data["page_count"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return {}, 0
