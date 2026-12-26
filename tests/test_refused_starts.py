"""Refused start addresses and the admin Brands tab's status (2026-12-26, prod: the Brands tab took 16 s).

- A refused fetch (robots.txt, a site not approved, a resting site) used to write no page row for an address that had
  none, so a refused start address looked never visited forever and the reason was lost (1,024 of them on 80 brands on
  prod). Now it gets a 'refused' row that says why, and it is still tried again on the next turn.
- control.brand_crawl_state is the Brands tab's status, worked out cheaply: paused / removed, waiting, discovering as
  brand_status says them; crawling when a page is queued or due, or a start address was added since the brand's last
  turn began; else current. It does not look for start addresses with no row (the slow test, 8.8 s on prod).

Each test runs in a transaction that is rolled back (world fixture).
"""
from p11support import crawl, paths, serve, start, world  # noqa: F401  (world is a fixture)
from p3support import q

ROBOTS_TEXT = {"Content-Type": "text/plain"}


def _row(world, host, path):
    return q(world.conn, "SELECT fetch_state, fail_reason, start_url_id IS NOT NULL FROM pages "
                         "WHERE brand_id = %s AND url = %s", (world.brand_id, world.url(host, path)))


def _control_id(world):
    return q(world.conn, "SELECT id FROM control.brands WHERE crawl_brand_id = %s", (world.brand_id,))[0][0]


def _crawl_state(world):
    return q(world.conn, "SELECT crawl_state FROM control.brand_crawl_state WHERE id = %s", (_control_id(world),))[0][0]


def _discovered(world):
    q(world.conn, "UPDATE brands SET discovered_at = now() WHERE id = %s", (world.brand_id,))


def _on_the_real_clock(world):
    """The test world's fetcher runs on a fake clock (2026-01-01) while start addresses get the database's time; on prod
    both are the real UTC time. Puts the turn and the rechecks the crawl just made on the real clock."""
    # now() stands still inside the test's transaction: the turn is put a second after the start addresses made so far
    q(world.conn, "UPDATE brand_turns SET started_at = (now() AT TIME ZONE 'UTC') + interval '1 second' "
                  "WHERE brand_id = %s", (world.brand_id,))
    q(world.conn, "UPDATE pages SET next_check_at = (now() AT TIME ZONE 'UTC') + interval '30 days' WHERE brand_id = %s "
                  "AND fetch_state IN ('fetched', 'failed')", (world.brand_id,))


# ---------------------------------------------------------------- refused start addresses keep a row

def test_a_start_address_robots_refuses_gets_a_refused_row_that_says_why(world):
    world.site.route("/robots.txt", b"User-agent: *\nDisallow: /private/\n", headers=ROBOTS_TEXT)
    serve(world, "/private/start")
    start(world, "/private/start")
    crawl(world)
    assert "/private/start" not in paths(world)  # still never asked for
    assert _row(world, "ruud.test", "/private/start") == (("refused", "robots", True),)


def test_a_start_address_on_a_site_not_approved_gets_a_refused_row_and_is_fetched_once_approved(world):
    serve(world, "/start", host="other.test")
    start(world, "/start", host="other.test")
    crawl(world)
    assert _row(world, "other.test", "/start") == (("refused", "scope", True),)
    world.approve("other.test")
    crawl(world)  # the next turn tries it again, so an approval acts at once
    assert _row(world, "other.test", "/start")[0][0] == "fetched"


def test_a_linked_page_that_is_refused_keeps_why_too(world):
    world.site.route("/robots.txt", b"User-agent: *\nDisallow: /private/\n", headers=ROBOTS_TEXT)
    serve(world, "/start", "/private/manuals")
    serve(world, "/private/manuals")
    start(world)
    crawl(world)
    assert _row(world, "ruud.test", "/private/manuals")[0][:2] == ("refused", "robots")


# ---------------------------------------------------------------- the Brands tab's status

def test_status_is_current_when_its_only_start_was_refused_on_the_last_turn(world):
    world.site.route("/robots.txt", b"User-agent: *\nDisallow: /private/\n", headers=ROBOTS_TEXT)
    serve(world, "/private/start")
    start(world, "/private/start")
    _discovered(world)
    assert _crawl_state(world) == "crawling"  # a start no turn has had yet
    crawl(world)
    _on_the_real_clock(world)
    assert _crawl_state(world) == "current"  # refused: nothing left to crawl until something changes


def test_status_is_crawling_when_a_start_is_added_after_the_last_turn(world):
    serve(world, "/start")
    start(world)
    _discovered(world)
    crawl(world)
    _on_the_real_clock(world)
    assert _crawl_state(world) == "current"
    serve(world, "/more")
    start(world, "/more")
    q(world.conn, "UPDATE start_urls SET created_at = (now() AT TIME ZONE 'UTC') + interval '2 seconds' "
                  "WHERE brand_id = %s AND url = %s", (world.brand_id, world.url("ruud.test", "/more")))
    assert _crawl_state(world) == "crawling"


def test_status_is_crawling_when_a_page_is_queued_or_due(world):
    serve(world, "/start")
    start(world)
    _discovered(world)
    crawl(world)
    _on_the_real_clock(world)
    assert _crawl_state(world) == "current"
    page = q(world.conn, "SELECT id FROM pages WHERE brand_id = %s AND url = %s",
             (world.brand_id, world.url("ruud.test", "/start")))[0][0]
    q(world.conn, "UPDATE pages SET next_check_at = (now() AT TIME ZONE 'UTC') - interval '1 hour' WHERE id = %s", (page,))
    assert _crawl_state(world) == "crawling"  # due for its recheck
    q(world.conn, "UPDATE pages SET next_check_at = (now() AT TIME ZONE 'UTC') + interval '30 days' WHERE id = %s", (page,))
    assert _crawl_state(world) == "current"
    q(world.conn, "UPDATE pages SET fetch_state = 'queued' WHERE id = %s", (page,))
    assert _crawl_state(world) == "crawling"


def test_status_says_paused_waiting_and_discovering_as_brand_status_does(world):
    control_id = _control_id(world)
    assert _crawl_state(world) == "discovering"  # no website found yet and no start address
    q(world.conn, "UPDATE control.brands SET state = 'paused' WHERE id = %s", (control_id,))
    assert _crawl_state(world) == "paused"
    nobody = q(world.conn, "INSERT INTO control.brands (name) VALUES ('Brand Nobody Crawled') RETURNING id")[0][0]
    assert q(world.conn, "SELECT crawl_state FROM control.brand_crawl_state WHERE id = %s", (nobody,))[0][0] == "waiting"
