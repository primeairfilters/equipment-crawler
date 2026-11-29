"""Gap-fill: a targeted web search for ENERGY STAR models that still have no document (D15), then for models the
crawler found in its own documents that still have no install or service manual (2026-11-21: 31,365 of 42,077 such
models on prod were only in spec sheets, parts lists or brochures), and ENERGY STAR models whose only documents are
such (2026-11-29).

One search per model family, limited to the brand's approved hosts. ENERGY STAR families get a free check of the text
we already hold first; a found family is in that text by definition, so it has none. At most 2,000 searches a month;
a search that finds nothing is not repeated for 6 months. The nightly searches leave TAGGING_RESERVE_USD for tagging,
shrinking to nothing by the month's end; a Breeze-miss search (search_family) does not. Nothing here commits unless
the caller does.
"""
import os
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from crawler import ai
from crawler.brands import UnknownTarget, find_brand
from crawler.db import try_lock, unlock
from crawler.discover import _clean_url
from crawler.hosts import in_scope
from crawler.store import HAS_NO_DOCUMENT_SQL, HAS_NO_MANUAL_SQL, alias_key

import hashlib

MAX_SEARCHES_PER_MONTH = 2000  # about a penny each (200 cost $2.29 in Nov 2026); the dollar cap still holds
WANT_ANY = "spec sheet or installation manual"
WANT_MANUAL = "installation manual, service manual or owner's manual (use and care)"  # owner's: D15, for Tech Support users
# A Breeze miss on a model with no manual (search_family): anything that answers the person at the unit, the owner's
# manual too (D15, open from 2026-11-23 until 2026-11-29). Still one search.
WANT_MISS = "spec sheet, installation manual, service manual or owner's manual (use and care)"
MAX_TOKENS = 4000
ASSUMED_INPUT_TOKENS = 60_000
MISS_BACKOFF = timedelta(days=180)
HELD_RECHECK = timedelta(days=30)  # a family found in our page text is checked again after this (2026-11-29)
DEFAULT_CAP_USD = "50"
# Money the nightly searches leave for tagging, all of it on the 1st and none at the month's end (the user,
# 2026-11-29). Prod before Dec 1 2026: ~$11 to tag the 22,795 documents waiting, ~$20 a month for new ones (about
# 1,500 PDFs a day at $0.00048 a request); the searches could take ~$25 (2,000 at 1.24 cents) and ran first.
TAGGING_RESERVE_USD = Decimal("30")


def tagging_reserve(now):
    """The part of TAGGING_RESERVE_USD still kept at `now`: in step with the time left in the calendar month."""
    start, end = _month_bounds(now)
    return TAGGING_RESERVE_USD * Decimal((end - now).total_seconds()) / Decimal((end - start).total_seconds())

GAP_SYSTEM = (
    "You look for official documents (spec sheets, installation manuals, data sheets) for one equipment model family "
    "of one brand. Use web search, limited to the sites you are allowed. Report only documents you actually saw "
    "in the results, each with the page where you saw it (evidence_url). If you saw none, answer with an empty list. "
    "Answer with JSON only."
)
GAP_SCHEMA = {
    "type": "object",
    "properties": {"documents": {"type": "array", "items": {
        "type": "object", "properties": {"url": {"type": "string"}, "evidence_url": {"type": "string"}},
        "required": ["url", "evidence_url"], "additionalProperties": False}}},
    "required": ["documents"], "additionalProperties": False,
}


def family(model_key):
    return model_key[:6]


def _rows(conn, sql, args=()):
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchall()


def _exec(conn, sql, args=()):
    with conn.cursor() as cur:
        cur.execute(sql, args)


def _holds_text(conn, fam):
    """True when stored page text mentions the family, with or without stray spaces or hyphens in it."""
    pattern = r"[\s-]*".join(re.escape(c) for c in fam)
    return bool(_rows(conn, "SELECT 1 FROM page_text WHERE body ~ %s LIMIT 1", (pattern,)))


def _held(conn, brand_id, fam, now):
    """_holds_text, remembered for HELD_RECHECK: a family found in our text was checked again on every brand turn, and
    one check reads all of page_text (prod 2026-11-29: 1.3 GB, over 10 s for a family that is not there). Only a found
    family is remembered; one that is not found is searched next, and then waits MISS_BACKOFF."""
    if _rows(conn, "SELECT 1 FROM gapfill_held_text WHERE brand_id = %s AND family = %s AND checked_at > %s",
             (brand_id, fam, now - HELD_RECHECK)):
        return True
    if not _holds_text(conn, fam):
        return False
    _exec(conn, "INSERT INTO gapfill_held_text (brand_id, family, checked_at) VALUES (%s, %s, %s) "
                "ON CONFLICT (brand_id, family) DO UPDATE SET checked_at = EXCLUDED.checked_at", (brand_id, fam, now))
    return True


def _month_bounds(now):
    start = datetime(now.year, now.month, 1)
    return start, datetime(now.year + (now.month == 12), now.month % 12 + 1, 1)


def lock_name(brand_id):
    """One lock per brand (2026-11-29): the nightly run's workers each fill a different brand at the same time. With one
    lock for all, prod lost 229 brand turns' coverage step to "Another gapfill is already running" from 2026-11-06 to
    11-29. Two workers starting together may each go a few searches past MAX_SEARCHES_PER_MONTH (each counts at its
    start); the dollar cap is read again before every search."""
    return f"crawler-gapfill-{brand_id}"


def gap_fill(conn, client, **kwargs):
    """A gap fill for one brand (brand=) is refused while another is going for the same brand; for every brand, a brand
    being filled elsewhere is skipped."""
    return _gap_fill(conn, client, **kwargs)


def _gap_fill(conn, client, *, brand=None, now=None, cap_usd=None, max_searches=MAX_SEARCHES_PER_MONTH, after_search=None,
              limit=None):
    """limit: at most this many searches in this call (the nightly run's share, P20); the monthly cap holds too."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    cap = Decimal(str(cap_usd if cap_usd is not None else os.environ.get("AI_MONTHLY_CAP_USD", DEFAULT_CAP_USD)))
    summary = {"searched": 0, "found": 0, "held_text": 0, "backed_off": 0, "busy": 0}

    if brand is not None:
        brand_id = find_brand(conn, brand)
        if brand_id is None:
            raise UnknownTarget(f"No brand called {brand}.")
        brands = _rows(conn, "SELECT id, name FROM brands WHERE id = %s AND status = 'active'", (brand_id,))
    else:
        brands = _rows(conn, "SELECT id, name FROM brands WHERE status = 'active' ORDER BY id")

    start, end = _month_bounds(now)
    used = int(_rows(conn, "SELECT COALESCE(SUM(searches), 0) FROM ai_calls WHERE purpose = 'gapfill' "
                           "AND created_at >= %s AND created_at < %s", (start, end))[0][0])
    state = {"used": used, "model": None}  # shared by the brands of this call: the month's searches, the model

    for brand_id, brand_name in brands:
        if not try_lock(conn, lock_name(brand_id)):
            if brand is not None:
                raise RuntimeError(f"Another gapfill is already running for {brand_name}.")
            summary["busy"] += 1
            continue
        try:
            if _fill_brand(conn, client, brand_id, brand_name, now, cap, max_searches, after_search, limit, summary,
                           state):
                return summary
        finally:
            unlock(conn, lock_name(brand_id))
    return summary


def _fill_brand(conn, client, brand_id, brand_name, now, cap, max_searches, after_search, limit, summary, state):
    """One brand's families, under its lock. True when this call's searches are over (the month's count, `limit`, the
    time, the cap)."""
    hosts = tuple(sorted(r[0] for r in _rows(
        conn, "SELECT host FROM brand_domains WHERE brand_id = %s AND status = 'approved'", (brand_id,))))
    if not hosts:
        return False
    keys = [r[0] for r in _rows(
        conn,
        "SELECT em.model_key FROM models em WHERE em.energy_star_confirmed AND em.manufacturer_id IN "
        "(SELECT id FROM manufacturers WHERE name_key = %s UNION "
        " SELECT manufacturer_id FROM manufacturer_aliases WHERE alias_key = %s) "
        "AND " + HAS_NO_DOCUMENT_SQL,
        (alias_key(brand_name), alias_key(brand_name)))]
    from crawler.coverage import brand_trades, in_trades
    trades = brand_trades(conn, brand_id)
    if trades:  # P23: only families whose ENERGY STAR category is in the brand's trades
        listed = dict(_rows(conn, "SELECT family, min(category) FROM public_models WHERE brand_id = %s GROUP BY family",
                            (brand_id,)))
        keys = [k for k in keys if in_trades(listed.get(family(k)), trades)]
    listed_families = {family(k) for k in keys}
    found_families = {family(r[0]) for r in _rows(  # found in our documents, with no manual; in the brand's trades
        conn,
        "SELECT em.model_key FROM models em WHERE NOT em.energy_star_confirmed AND em.hidden_at IS NULL "
        "AND em.manufacturer_id IN (SELECT id FROM manufacturers WHERE name_key = %s UNION "
        " SELECT manufacturer_id FROM manufacturer_aliases WHERE alias_key = %s) "
        "AND (cardinality(%s::text[]) = 0 OR em.trade = ANY (%s::text[])) AND " + HAS_NO_MANUAL_SQL,
        (alias_key(brand_name), alias_key(brand_name), sorted(trades), sorted(trades)))}
    # an ENERGY STAR model with a document but no manual (a spec sheet or brochure only) is searched for its manual
    # too (2026-11-29: prod, 81 of 900 sampled); in the brand's trades by its listed category, as above, since
    # ENERGY STAR rows mostly have no trade of their own (16,261 of 17,171)
    documented = [r[0] for r in _rows(
        conn,
        "SELECT em.model_key FROM models em WHERE em.energy_star_confirmed AND em.hidden_at IS NULL "
        "AND em.manufacturer_id IN (SELECT id FROM manufacturers WHERE name_key = %s UNION "
        " SELECT manufacturer_id FROM manufacturer_aliases WHERE alias_key = %s) "
        "AND NOT " + HAS_NO_DOCUMENT_SQL + " AND " + HAS_NO_MANUAL_SQL,
        (alias_key(brand_name), alias_key(brand_name)))]
    if trades:
        documented = [k for k in documented if in_trades(listed.get(family(k)), trades)]
    found_families |= {family(k) for k in documented}
    work =[(f, True) for f in sorted(listed_families)] + [(f, False) for f in sorted(found_families - listed_families)]
    for fam, listed_family in work:
        from crawler.clock import time_up
        if state["used"] >= max_searches or (limit is not None and summary["searched"] >= limit) or time_up():
            return True
        last = _rows(conn, "SELECT searched_at, found FROM gapfill_searches WHERE brand_id = %s AND family = %s",
                     (brand_id, fam))
        if last and now - last[0][0] < MISS_BACKOFF:
            summary["backed_off"] += 1
            continue
        if state["model"] is None:
            state["model"] = ai.HAIKU if client.supports_web_search(ai.HAIKU) else ai.SONNET
        if not _can_pay(conn, state["model"], cap, now, tagging_reserve(now)):
            return True  # before the free check, which reads all page text (2026-11-29)
        if listed_family and _held(conn, brand_id, fam, now):
            summary["held_text"] += 1
            continue
        done = _search(conn, client, state["model"], brand_id, brand_name, fam, hosts, cap, now,
                       want=WANT_ANY if listed_family else WANT_MANUAL, keep=tagging_reserve(now))
        if done is None:
            return True
        state["used"] += done[1]
        summary["searched"] += 1
        summary["found"] += 1 if done[0] else 0
        if after_search:
            after_search()
    return False


def search_family(conn, client, brand_id, fam, *, now=None, cap_usd=None, purpose="gapfill"):
    """One search for one family of the brand (a Breeze miss on a model with no manual, P21). Returns how many
    documents it queued, or None when it could not search (no approved host, the monthly cap)."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    cap = Decimal(str(cap_usd if cap_usd is not None else os.environ.get("AI_MONTHLY_CAP_USD", DEFAULT_CAP_USD)))
    name = _rows(conn, "SELECT name FROM brands WHERE id = %s", (brand_id,))[0][0]
    hosts = tuple(sorted(r[0] for r in _rows(
        conn, "SELECT host FROM brand_domains WHERE brand_id = %s AND status = 'approved'", (brand_id,))))
    if not hosts:
        return None
    model = ai.HAIKU if client.supports_web_search(ai.HAIKU) else ai.SONNET
    done = _search(conn, client, model, brand_id, name, fam, hosts, cap, now, purpose, want=WANT_MISS)
    return None if done is None else done[0]


def _can_pay(conn, model, cap, now, keep=Decimal(0)):
    """Room under the monthly cap, less `keep` (money left for tagging), for one search at its worst."""
    worst = ai.cost(model, input_tokens=ASSUMED_INPUT_TOKENS, output_tokens=MAX_TOKENS, searches=1)
    reserved = Decimal(_rows(conn, "SELECT COALESCE(SUM(ai_reserved_usd), 0) FROM pages "
                             "WHERE ai_batch_id IS NOT NULL")[0][0])
    return ai.monthly_spend(conn, now) + reserved + worst + keep <= cap


def _search(conn, client, model, brand_id, brand_name, fam, hosts, cap, now, purpose="gapfill", want=WANT_ANY,
            keep=Decimal(0)):
    """(documents queued, searches used) for one family, or None at the monthly cap less `keep` (money left for
    tagging)."""
    if not _can_pay(conn, model, cap, now, keep):
        return None
    query = f"{brand_name} {fam} {want}"
    reply = client.find_documents(model, brand_name, query, hosts, 1, MAX_TOKENS)
    answer = reply.output if isinstance(reply.output, dict) else None
    _exec(conn,
          "INSERT INTO ai_calls (purpose, brand_id, page_id, model, input_tokens, output_tokens, cache_read_tokens, "
          "cache_write_tokens, searches, is_batch, rejected, cost_usd, created_at) "
          "VALUES (%s, %s, NULL, %s, %s, %s, %s, %s, %s, false, %s, %s, %s)",
          (purpose, brand_id, model, reply.input_tokens, reply.output_tokens, reply.cache_read_tokens,
           reply.cache_write_tokens, reply.searches, answer is None,
           ai.cost(model, reply.input_tokens, reply.output_tokens, searches=reply.searches,
                   cache_read_tokens=reply.cache_read_tokens), now))
    stored = 0
    for entry in (answer or {}).get("documents", []) if isinstance(answer, dict) and isinstance(
            answer.get("documents"), list) else []:
        url = _clean_url(entry.get("url")) if isinstance(entry, dict) else None
        if url is None or not in_scope(url, list(hosts)):
            continue
        _exec(conn, "INSERT INTO start_urls (brand_id, url, url_sha, found_by) VALUES (%s, %s, %s, 'gapfill') "
                    "ON CONFLICT (brand_id, url_sha) DO NOTHING", (brand_id, url, hashlib.sha256(url.encode("utf-8")).hexdigest()))
        stored += 1
    _exec(conn, "INSERT INTO gapfill_searches (brand_id, family, searched_at, found) VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (brand_id, family) DO UPDATE SET searched_at = EXCLUDED.searched_at, found = EXCLUDED.found",
          (brand_id, fam, now, bool(stored)))
    return stored, max(reply.searches, 1)
