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


# ---------------------------------------------------------------- a refusal that cost a request waits (2026-12-26, F4)
# Prod run 88: Tripp Lite's 750 start addresses redirect to www.eaton.com, not approved: 2 h 18 min of requests a run,
# nothing fetched. Doosan's 253 pages read before now redirect to bobcat.com: 47 min a run.

def _redirects_away(world, path, to_path="/moved", to_host="other.test"):
    world.site.route(path, b"", status=302, headers={"Location": world.url(to_host, to_path)}, host="ruud.test")


def test_a_start_that_redirects_to_a_site_not_approved_is_asked_once_not_every_turn(world):
    _redirects_away(world, "/start")
    start(world, "/start")
    crawl(world)
    assert _row(world, "ruud.test", "/start") == (("refused", "scope", True),)
    world.clock.advance(12 * 3600)
    crawl(world)
    assert paths(world) == ["/start"]  # one request in two turns
    world.clock.advance(30 * 86400)
    crawl(world)
    assert paths(world) == ["/start", "/start"]  # the site may have changed: asked again after a while


def test_approving_the_site_it_redirects_to_acts_on_the_next_turn(world):
    _redirects_away(world, "/start")
    serve(world, "/moved", host="other.test")
    start(world, "/start")
    crawl(world)
    world.approve("other.test")
    world.clock.advance(3600)
    crawl(world)
    assert _row(world, "ruud.test", "/start")[0][0] == "fetched"


def test_a_page_read_before_that_now_redirects_away_waits_too_and_an_approval_still_acts(world):
    serve(world, "/start")
    start(world, "/start")
    crawl(world)
    _redirects_away(world, "/start")
    serve(world, "/moved", host="other.test")
    world.clock.advance(31 * 86400)
    crawl(world)
    world.clock.advance(12 * 3600)
    crawl(world)
    assert paths(world) == ["/start", "/start"]  # read once, refused once
    assert _row(world, "ruud.test", "/start")[0][0] == "fetched"  # what was read is kept
    world.approve("other.test")
    crawl(world)
    assert paths(world)[-1] == "/moved"


def test_a_refusal_that_sent_nothing_is_still_tried_every_turn(world):
    serve(world, "/start", host="other.test")
    start(world, "/start", host="other.test")
    crawl(world)
    assert q(world.conn, "SELECT next_check_at FROM pages WHERE brand_id = %s", (world.brand_id,)) == ((None,),)


# ---------------------------------------------------------------- a site that only leads away (2026-12-27)
# Tripp Lite's 750 addresses all lead to www.eaton.com and its site has never given a page: 5 tell enough.

def _starts_leading_away(world, count):
    for n in range(count):
        _redirects_away(world, f"/away{n}", to_path=f"/moved{n}")
        start(world, f"/away{n}")


def test_a_site_that_only_leads_away_is_left_after_a_few_and_a_few_others_are_asked_next_turn(world):
    _starts_leading_away(world, 12)
    crawl(world)
    assert paths(world) == [f"/away{n}" for n in range(5)]
    assert _row(world, "ruud.test", "/away5") == ()  # not marked: simply not reached
    world.clock.advance(12 * 3600)
    crawl(world)
    assert paths(world) == [f"/away{n}" for n in range(10)]


def test_the_brands_other_sites_go_on_when_one_only_leads_away(world):
    _starts_leading_away(world, 12)
    world.approve("other2.test")
    serve(world, "/good", host="other2.test")
    start(world, "/good", host="other2.test")
    crawl(world)
    assert paths(world) == [f"/away{n}" for n in range(5)] + ["/good"]


def test_a_site_that_ever_gave_a_page_is_read_to_the_end(world):
    # prod: Arctic Spas 92 addresses lead away, 345 pages of the same site were read
    serve(world, "/start")
    start(world, "/start")
    _starts_leading_away(world, 8)
    serve(world, "/last")
    start(world, "/last")
    crawl(world)
    assert "/last" in paths(world) and "/away7" in paths(world)


def test_a_sitemap_is_not_a_page_the_site_gave(world):
    serve(world, "/sitemap.xml")
    start(world, "/sitemap.xml")
    crawl(world)
    q(world.conn, "UPDATE pages SET content_type = 'text/xml' WHERE brand_id = %s", (world.brand_id,))
    _starts_leading_away(world, 12)
    world.clock.advance(12 * 3600)
    crawl(world)
    assert paths(world) == ["/sitemap.xml"] + [f"/away{n}" for n in range(5)]


def test_an_xhtml_page_is_a_page_the_site_gave(world):
    serve(world, "/start")
    start(world, "/start")
    crawl(world)
    q(world.conn, "UPDATE pages SET content_type = 'application/xhtml+xml' WHERE brand_id = %s", (world.brand_id,))
    _starts_leading_away(world, 8)
    world.clock.advance(12 * 3600)
    crawl(world)
    assert "/away7" in paths(world)


def test_approving_the_site_it_leads_to_reads_them_all(world):
    _starts_leading_away(world, 12)
    for n in range(12):
        serve(world, f"/moved{n}", host="other.test")
    crawl(world)
    world.approve("other.test")
    world.clock.advance(3600)
    crawl(world)
    assert {f"/moved{n}" for n in range(12)} <= set(paths(world))


# ---------------------------------------------------------------- a site that asks for a long wait (F5)

def test_a_long_retry_after_does_not_hold_the_worker(world):
    # prod: Blue-White answered 503 asking for an hour or more; a worker slept through 3-hour turns for 4-7 pages
    world.site.route("/start", b"later", status=503, headers={"Retry-After": "7200"}, host="ruud.test")
    serve(world, "/b")
    world.approve("other.test")
    serve(world, "/c", host="other.test")
    start(world, "/start")
    start(world, "/b")
    start(world, "/c", host="other.test")
    began = world.clock.now()
    crawl(world)
    assert paths(world) == ["/start", "/c"]  # the site is left alone, the brand's other site goes on
    assert (world.clock.now() - began).total_seconds() < 120
    assert _row(world, "ruud.test", "/b") == ()  # not marked refused: simply not reached
    world.clock.advance(3601)
    crawl(world)
    assert "/b" in paths(world)


def test_pages_held_for_a_resting_site_are_taken_when_its_rest_ends_in_the_same_turn(world):
    world.site.route("/start", b"later", status=503, headers={"Retry-After": "600"}, host="ruud.test")
    serve(world, "/b")
    world.approve("other.test")
    serve(world, "/c", *[f"/c{n}" for n in range(80)], host="other.test")
    for n in range(80):
        serve(world, f"/c{n}", host="other.test")
    start(world, "/start")
    start(world, "/b")
    start(world, "/c", host="other.test")
    crawl(world)
    hits = paths(world)
    assert "/b" in hits and hits.index("/b") > 50  # after the 10 minutes, not before
    assert (world.site.hits("/b")[0]["t"] - world.site.hits("/start")[0]["t"]).total_seconds() >= 600


def test_a_short_retry_after_is_waited_out(world):
    world.site.route("/start", b"later", status=503, headers={"Retry-After": "120"}, host="ruud.test")
    serve(world, "/b")
    start(world, "/start")
    start(world, "/b")
    crawl(world)
    assert paths(world) == ["/start", "/b"]
    assert (world.site.hits("/b")[0]["t"] - world.site.hits("/start")[0]["t"]).total_seconds() >= 120


# ---------------------------------------------------------------- filtered lists the site turns away (F6)

def test_filter_addresses_of_a_list_the_site_answers_403_are_left_after_a_few(world):
    # prod: www.hayward.com answers 403 to every pool-pumps.html?total_hp=... since 2026-12-20 (7,828 failed, 17,516
    # queued) and 200 to every plain address: 77% of its 3-hour turns went to them
    combos = [f"/products/pumps.html?hp={n}" for n in range(30)]
    serve(world, "/start", *combos, "/products/heaters.html?btu=1", "/products/pump-sp3400")
    world.site.route("/products/pumps.html", b"no", status=403, host="ruud.test")
    serve(world, "/products/heaters.html")
    serve(world, "/products/pump-sp3400")
    start(world, "/start")
    crawl(world)
    asked = paths(world)
    assert sum(1 for p in asked if p.startswith("/products/pumps.html")) == 5
    assert "/products/heaters.html?btu=1" in asked and "/products/pump-sp3400" in asked
    left = q(world.conn, "SELECT COUNT(*) FROM pages WHERE brand_id = %s AND fetch_state = 'queued'", (world.brand_id,))
    assert left == ((25,),)  # not lost: the next turn tries a few again, so a site that opens up is noticed


def test_a_list_where_some_filters_work_is_read_to_the_end(world):
    combos = [f"/products/pumps.html?hp={n}" for n in range(12)]
    serve(world, "/start", *combos)
    for n in range(12):
        if n % 4:
            world.site.route(f"/products/pumps.html?hp={n}", b"no", status=403, host="ruud.test")
        else:
            serve(world, f"/products/pumps.html?hp={n}")
    start(world, "/start")
    crawl(world)
    assert sum(1 for p in paths(world) if p.startswith("/products/pumps.html")) == 12
