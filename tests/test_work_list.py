"""CRAWLER_WORK_LIST.md (HVACApp vault, locked 2026-12-06): a brand's turn takes its work from `pages` instead of
re-walking every known page from every start address, and follows links only on pages it actually fetches.

Prod 2026-11-30: half of a run's crawl time walked known pages and fetched nothing; `pages` had 88.9 M row updates and
3.66 billion lookups. Several tests here guard behaviour the old walk already had (marked "guard"): the work list must
keep it. The rest failed against the walk.
"""
import hashlib

import pytest

import crawler.crawl as crawl_mod
from p11support import Checker, crawl, page, paths, serve, serve_pdf, start, state, world  # noqa: F401

HOUR = 3600
DAY = 24 * HOUR


def _sha(url):
    return hashlib.sha256(url.encode()).hexdigest()


def _set(world, path, sql, args=()):
    with world.conn.cursor() as cur:
        cur.execute(f"UPDATE pages SET {sql} WHERE brand_id = %s AND url = %s",
                    (*args, world.brand_id, world.url("ruud.test", path)))
        assert cur.rowcount == 1, path


def _row(world, path, host="ruud.test", **cols):
    """A page row as an earlier run left it."""
    host_id = world.fetcher()._host_row(host)["id"]
    url = world.url(host, path)
    cols = {"brand_id": world.brand_id, "host_id": host_id, "url": url, "url_sha": _sha(url), "depth": 1, **cols}
    with world.conn.cursor() as cur:
        cur.execute(f"INSERT INTO pages ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) RETURNING id",
                    tuple(cols.values()))
        return cur.fetchone()[0]


@pytest.fixture
def walks(monkeypatch):
    """Counts reads of a known page's stored links (the walk of a page that isn't fetched)."""
    calls = []
    real = crawl_mod._StartCrawl._known_children

    def spy(self, page_id):
        calls.append(page_id)
        return real(self, page_id)

    monkeypatch.setattr(crawl_mod._StartCrawl, "_known_children", spy)
    return calls


# ---------------------------------------------------------------- D1: the turn's work comes from `pages`

def test_a_waiting_page_under_known_pages_is_fetched_without_walking_them(world, walks):
    sid = start(world)
    serve(world, "/start", "/a")
    serve(world, "/a", "/b")
    serve(world, "/b", "/c")
    serve(world, "/c")
    crawl(world)
    _set(world, "/c", "fetch_state = 'queued', fetched_at = NULL, next_check_at = NULL")  # left waiting
    world.clock.advance(HOUR)
    walks.clear()
    crawl(world)
    assert paths(world).count("/c") == 2 and paths(world).count("/a") == 1
    known = {r[0] for r in world.one("SELECT id FROM pages WHERE brand_id = %s AND url = ANY (%s)", (
        world.brand_id, [world.url("ruud.test", p) for p in ("/start", "/a", "/b")]))}
    assert len(known) == 3 and not known & set(walks)  # known and not due: their links are not read again
    assert sid


def test_with_nothing_due_a_turn_reads_no_stored_links_and_records_the_turn(world, walks):
    start(world)
    serve(world, "/start", "/a", "/b")
    serve(world, "/a")
    serve(world, "/b")
    crawl(world)
    world.clock.advance(HOUR)
    walks.clear()
    before = len(paths(world))
    crawl(world)
    assert len(paths(world)) == before and walks == []
    turns = world.one("SELECT pages_fetched, finished_at IS NOT NULL FROM brand_turns WHERE brand_id = %s "
                      "ORDER BY id", (world.brand_id,))
    assert turns[-1] == (0, True) and turns[0][0] == 3


def test_a_start_page_judged_as_a_link_earlier_is_still_fetched(world):  # guard
    _row(world, "/zone/other/", fetch_state="skipped_ai", decision="skip", decided_by="ai", decision_reason="fake no")
    start(world, "/zone/other/")
    serve(world, "/zone/other/")
    crawl(world)
    assert paths(world) == ["/zone/other/"]


def test_a_fetched_page_you_skipped_later_is_not_rechecked(world):  # guard
    start(world)
    serve(world, "/start", "/a")
    serve(world, "/a")
    crawl(world)
    _set(world, "/a", "decision = 'skip', decided_by = 'user', decision_reason = 'your verdict'")
    world.clock.advance(31 * DAY)
    crawl(world)
    assert paths(world).count("/a") == 1 and paths(world).count("/start") == 2


def test_sitemap_files_and_uploads_are_never_rechecked_as_pages(world):  # guard
    start(world)
    serve(world, "/start")
    world.site.route("/sitemap.xml", b"<urlset></urlset>", headers={"Content-Type": "application/xml"})
    past = world.clock.now()
    _row(world, "/sitemap.xml", fetch_state="fetched", fetched_at=past, next_check_at=past)
    _row(world, "/upload-1", fetch_state="fetched", fetched_at=past, url="upload://1/manual.pdf",
         url_sha=_sha("upload://1/manual.pdf"))
    world.clock.advance(DAY)
    crawl(world)
    assert "/sitemap.xml" not in paths(world)


def test_a_page_first_found_by_a_stopped_start_is_left_alone(world):  # guard (D7)
    sid = start(world, "/old")
    _row(world, "/left", fetch_state="queued", decision="crawl", decided_by="rule", start_url_id=sid)
    with world.conn.cursor() as cur:
        cur.execute("UPDATE start_urls SET status = 'stopped' WHERE id = %s", (sid,))
    start(world)
    serve(world, "/start")
    serve(world, "/left")
    crawl(world)
    assert paths(world) == ["/start"]


# ---------------------------------------------------------------- D4 and D10: the order and the limit

def test_new_pdfs_then_new_pages_then_rechecks(world):
    sid = start(world)
    serve(world, "/start", ("/old", "Old"))
    serve(world, "/old")
    crawl(world)
    world.clock.advance(31 * DAY)  # /start and /old are due for their recheck
    _row(world, "/new-page", fetch_state="queued", decision="crawl", decided_by="ai", start_url_id=sid)
    _row(world, "/new.pdf", fetch_state="over_limit", decision="crawl", decided_by="rule", start_url_id=sid, depth=2)
    serve(world, "/new-page")
    serve_pdf(world, "/new.pdf")
    crawl(world)
    assert paths(world)[2:] == ["/new.pdf", "/new-page", "/start", "/old"]


def test_a_manual_page_cap_counts_for_the_brand_not_each_start(world):
    start(world)
    start(world, "/second")
    serve(world, "/start", "/p1", "/p2", "/p3")
    serve(world, "/second", "/q1", "/q2", "/q3")
    for p in ("/p1", "/p2", "/p3", "/q1", "/q2", "/q3"):
        serve(world, p)
    crawl(world, max_pages=4)
    assert len(paths(world)) == 4
    states = [state(world, p)[0] for p in ("/p1", "/p2", "/p3", "/q1", "/q2", "/q3")]
    assert "over_limit" not in states and states.count("queued") == 4
    turn = world.one("SELECT pages_fetched, pages_waiting FROM brand_turns WHERE brand_id = %s", (world.brand_id,))
    assert turn == ((4, 4),)


# ---------------------------------------------------------------- D6: waiting link checks are asked from the list

def test_a_link_waiting_for_the_ai_is_asked_though_its_page_is_not_due(world):  # guard
    start(world)
    serve(world, "/start", ("/about", "About us"))
    serve(world, "/about")
    crawl(world, checker=None)
    assert state(world, "/about")[0] == "ask_ai"
    world.clock.advance(HOUR)
    checker = Checker()
    crawl(world, checker=checker)
    assert checker.asked() == [world.url("ruud.test", "/about")]
    assert "/about" in paths(world) and paths(world).count("/start") == 1


def test_pages_reached_through_a_link_asked_from_the_list_keep_a_start_address(world):
    sid = start(world)
    serve(world, "/start", ("/about", "About us"))
    serve(world, "/about", ("/team", "Our team"))
    serve(world, "/team")
    crawl(world, checker=None)
    world.clock.advance(HOUR)
    crawl(world, checker=Checker())
    assert "/team" in paths(world)
    assert world.one("SELECT start_url_id FROM pages WHERE brand_id = %s AND url = %s",
                     (world.brand_id, world.url("ruud.test", "/team"))) == ((sid,),)


# ---------------------------------------------------------------- D9: steps left

def test_a_deeper_start_reaching_a_known_page_lets_its_links_go_further(world):  # guard
    start(world, "/p", depth=1)  # like a sitemap start
    serve(world, "/p", "/q")
    serve(world, "/q", "/r")
    serve(world, "/r")
    crawl(world)
    assert state(world, "/r")[0] == "beyond_depth"
    world.clock.advance(HOUR)
    start(world)  # depth 3, and it links /p
    serve(world, "/start", "/p")
    crawl(world)
    assert paths(world).count("/r") == 1 and paths(world).count("/p") == 1
    assert state(world, "/r")[0] == "fetched"


# ---------------------------------------------------------------- D2 and the details: changes act at once

def test_an_approved_host_s_waiting_pdf_is_fetched_on_the_next_turn(world):  # guard
    start(world)
    serve(world, "/start", (world.url("files.other.test", "/manual.pdf"), "Manual"))
    serve_pdf(world, "/manual.pdf", host="files.other.test")
    crawl(world)
    assert world.site.hits(host="files.other.test") == []
    world.approve("files.other.test")
    world.clock.advance(HOUR)
    crawl(world)
    assert len(world.site.hits("/manual.pdf", host="files.other.test")) == 1


def test_a_learned_folder_rule_decides_that_folder_s_stored_links_in_the_same_turn(world):
    start(world)
    first = [(f"/range/m{n}", f"Model {n}") for n in range(5)]
    serve(world, "/start", *first, ("/range/latest", "Read more"))  # "Read more": a rule says skip
    for p, _ in first + [("/range/latest", "")]:
        serve(world, p)
    crawl(world)
    assert "/range/latest" in paths(world)  # the learned "range" rule beats the link text, at once
    assert state(world, "/range/latest")[1] == "rule"


def test_a_skip_keyword_you_add_takes_waiting_pages_off_the_list_at_once(world):
    from crawler.brands import set_keyword
    sid = start(world)
    _row(world, "/careers/apply", fetch_state="queued", decision="crawl", decided_by="rule", start_url_id=sid)
    set_keyword(world.conn, "careers", "skip", brand=world.brand)
    assert state(world, "/careers/apply")[:2] == ("skipped_keyword", "rule")
    serve(world, "/start")
    serve(world, "/careers/apply")
    crawl(world)
    assert "/careers/apply" not in paths(world)


def test_a_change_to_the_rules_code_decides_stored_links_again(world):
    sid = start(world)
    _row(world, "/zone/unit.dwg", fetch_state="queued", decision="crawl", decided_by="rule", start_url_id=sid,
         decision_reason="an older rule")
    with world.conn.cursor() as cur:
        cur.execute("UPDATE rules_applied SET rules_version = 0")
    serve(world, "/start")
    world.site.route("/zone/unit.dwg", b"AC1027", headers={"Content-Type": "application/octet-stream"})
    crawl(world)
    assert "/zone/unit.dwg" not in paths(world)
    assert state(world, "/zone/unit.dwg")[:2] == ("skipped_rule", "rule")


# ---------------------------------------------------------------- D4: the status line

def test_status_shows_pages_waiting_instead_of_starts_at_the_limit(world):
    from crawler.brands import status
    sid = start(world)
    _row(world, "/w1", fetch_state="queued", decision="crawl", decided_by="rule", start_url_id=sid)
    _row(world, "/w2", fetch_state="over_limit", decision="crawl", decided_by="rule", start_url_id=sid)
    row = next(r for r in status(world.conn) if r["brand"] == world.brand)
    assert row["pages_waiting"] == 2 and "starts_at_limit" not in row
