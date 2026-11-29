"""Cached prompt text is logged at its real price (2026-11-29).

The client counts cache reads inside input_tokens (crawler/ai.py, "so the logged cost is never too low"), but they are
billed at a fraction of the input price: 0.1x on Haiku 5.5, 0.05x on Sonnet 5.5 (claude-api pricing, read 2026-11-29).
Logged at full price, November 2026's 61.5M cached tokens counted $3.71 against the $50 cap that was never spent.
Each paid step that logs a call is checked here with a reply whose whole prompt came from the cache.
"""
from datetime import datetime
from decimal import Decimal

from crawler.ai import BatchResult, DiscoverReply
from p3support import new_brand, q

HAIKU = "claude-haiku-5-5"
NOW = datetime(2031, 5, 10, 9, 0)
CACHED = 100_000  # every prompt token read from the cache
FULL = Decimal("0.01")  # what 100,000 Haiku input tokens cost uncached
REAL = Decimal("0.001")  # the same tokens read from the cache (0.1x)


def reply(output):
    return DiscoverReply(output=output, raw_text="{}", input_tokens=CACHED, output_tokens=0, searches=0,
                         cache_read_tokens=CACHED)


def logged(conn, purpose, brand_id):
    rows = q(conn, "SELECT cost_usd FROM ai_calls WHERE purpose = %s AND brand_id = %s", (purpose, brand_id))
    assert len(rows) == 1
    return Decimal(str(rows[0][0]))


def test_the_link_check_logs_cached_text_at_its_cached_price(runtime_conn):
    from crawler.linkcheck import LinkChecker

    class Client:
        def ask_links(self, model, context, links, max_tokens):
            return reply({"answers": [{"n": 1, "crawl": True, "reason": "a product page"}], "suggest_skip": []})

    name, brand_id = new_brand(runtime_conn)
    LinkChecker(Client(), cap_usd=Decimal("50"), now=lambda: NOW).check(
        runtime_conn, brand_id, None, {"url": "https://x.test/", "title": "", "heading": ""},
        [("https://x.test/a", "a")])
    assert logged(runtime_conn, "link_check", brand_id) == REAL


def test_tagging_logs_cached_text_at_its_cached_batch_price(runtime_conn):
    from crawler.extract import _log_call
    name, brand_id = new_brand(runtime_conn)
    result = BatchResult("p1-0", {"doc_type": "other", "models": []}, "{}", CACHED, 0, cache_read_tokens=CACHED)
    _log_call(runtime_conn, brand_id, None, HAIKU, result, NOW)
    assert logged(runtime_conn, "extract", brand_id) == REAL / 2


def test_the_host_check_logs_cached_text_at_its_cached_price(runtime_conn):
    from crawler.hostjudge import _ask

    class Client:
        def ask_host(self, model, text, max_tokens):
            return reply({"approve": True, "reason": "the brand's own file server"})

    name, brand_id = new_brand(runtime_conn)
    _ask(runtime_conn, Client(), HAIKU, brand_id, name, "files.x.test",
         {"pdf_links": 3, "linking_pages": 1, "examples": []}, Decimal("50"), NOW)
    assert logged(runtime_conn, "host_check", brand_id) == REAL


def test_the_website_lookup_logs_cached_text_at_its_cached_price(runtime_conn):
    from crawler.discover import discover

    class Client:
        def supports_web_search(self, model):
            return True

        def discover(self, model, brand, max_uses, max_tokens, trades=(), known=()):
            return reply({"domains": [], "document_hosts": [], "start_urls": []})

    name, brand_id = new_brand(runtime_conn)
    discover(runtime_conn, Client(), name, now=NOW, cap_usd=Decimal("50"))
    assert logged(runtime_conn, "discover", brand_id) == REAL


def test_the_missing_manual_search_logs_cached_text_at_its_cached_price(runtime_conn):
    from crawler.brands import approve_host
    from crawler.gapfill import search_family

    class Client:
        def supports_web_search(self, model):
            return True

        def find_documents(self, model, brand, query, hosts, max_uses, max_tokens):
            return reply({"documents": []})

    name, brand_id = new_brand(runtime_conn)
    approve_host(runtime_conn, "cached.test", brand=name)
    search_family(runtime_conn, Client(), brand_id, "QCACHE", now=NOW, cap_usd=Decimal("50"))
    assert logged(runtime_conn, "gapfill", brand_id) == REAL
